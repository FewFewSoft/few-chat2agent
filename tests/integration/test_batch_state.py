"""Offline tests for the manifest and frozen service resources."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from isolated_tests import require_isolation


class BatchStateTests(unittest.TestCase):
    def setUp(self):
        require_isolation()
        from few_chat2agent.shared import runtime as runtime_context

        self.enterContext(
            patch.object(
                runtime_context, "coordination_path", return_value=Path("/fixture-data")
            )
        )
        from few_chat2agent.shared.contracts import manifest

        self.manifest = manifest
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def test_manifest_resolves_alias_and_keeps_task_order(self):
        project = self.root / "repo"
        project.mkdir()
        (self.root / "alias").symlink_to(project, target_is_directory=True)
        tasks = [
            {"id": "b", "project": "alias", "prompt": "First"},
            {"id": "a", "project": "alias", "prompt": "Second", "depends_on": ["b"]},
        ]
        raw = json.dumps(
            dict(type="few-chat2agent.batch-manifest", version=2, tasks=tasks)
        )
        self.assertEqual(
            self.manifest.parse_manifest(raw, base=self.root),
            dict(
                type="few-chat2agent.batch-manifest",
                version=2,
                max_parallel=1,
                tasks=[
                    dict(
                        tasks[0],
                        project=str(project),
                        depends_on=[],
                        repositories_ro=[],
                        repositories_rw=[],
                    ),
                    dict(
                        tasks[1],
                        project=str(project),
                        repositories_ro=[],
                        repositories_rw=[],
                    ),
                ],
            ),
        )

    def test_manifest_refuses_unsupported_or_ambiguous_input(self):
        task = dict(id="a", project=".", prompt="x")
        for raw in (
            '{"version":4,"version":4,"tasks":[]}',
            json.dumps(
                dict(type="few-chat2agent.batch-manifest", version=True, tasks=[task])
            ),
            json.dumps(dict(version=1, tasks=[task])),
            json.dumps(
                dict(type="few-chat2agent.batch-state", version=2, tasks=[task])
            ),
            json.dumps(
                dict(type="few-chat2agent.batch-manifest", version=1, tasks=[task])
            ),
            json.dumps(dict(type="few-chat2agent.batch-manifest", version=2, tasks=[])),
            json.dumps(
                dict(
                    type="few-chat2agent.batch-manifest", version=2, tasks=[task, task]
                )
            ),
            json.dumps(
                dict(
                    type="few-chat2agent.batch-manifest",
                    version=2,
                    tasks=[dict(task, mode="read")],
                )
            ),
            json.dumps(
                dict(
                    type="few-chat2agent.batch-manifest",
                    version=2,
                    tasks=[dict(task, repositories=["extra"])],
                )
            ),
            json.dumps(
                dict(
                    type="few-chat2agent.batch-manifest",
                    version=2,
                    tasks=[dict(task, repositories_ro="extra")],
                )
            ),
            json.dumps(
                dict(
                    type="few-chat2agent.batch-manifest",
                    version=2,
                    tasks=[dict(task, repositories_rw=["extra", "extra"])],
                )
            ),
            json.dumps(
                dict(
                    type="few-chat2agent.batch-manifest",
                    version=2,
                    tasks=[
                        dict(task, repositories_ro=["extra"], repositories_rw=["extra"])
                    ],
                )
            ),
            json.dumps(
                dict(
                    type="few-chat2agent.batch-manifest",
                    version=2,
                    tasks=[dict(task, id="../a")],
                )
            ),
        ):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                self.manifest.parse_manifest(raw, base=self.root)

    def test_snapshot_requires_per_task_selection_and_bound_resources(self):
        project = str(self.root / "primary")
        external = str(self.root / "external")
        task = dict(
            id="a",
            project=project,
            prompt="work",
            depends_on=[],
            repositories_ro=["extra"],
            repositories_rw=[],
        )
        ancestry = [[1, index + 10] for index in range(len(Path(project).parts) - 1)]
        primary = dict(mode="rw", identity=[[1, 2], *ancestry])
        extra = dict(mode="ro", identity=[[1, 3], *ancestry])
        snapshot = dict(
            type="few-chat2agent.resource-snapshot",
            version=1,
            roots={project: primary, external: extra},
            bindings={"extra": external},
        )
        self.manifest.validate_resources([task], {"a": snapshot})
        for group in (
            dict(snapshot, type="few-chat2agent.resource-root"),
            dict(snapshot, version=True),
            {key: value for key, value in snapshot.items() if key != "type"},
            dict(snapshot, bindings={}),
            dict(snapshot, bindings={"extra": project}),
            dict(snapshot, roots={project: primary}),
            dict(
                snapshot,
                roots={project: dict(primary, identity=[[1, 2]]), external: extra},
            ),
            dict(snapshot, roots={project: primary, external: dict(extra, mode="rw")}),
            dict(snapshot, roots={project: extra, external: primary}),
        ):
            with self.subTest(group=group), self.assertRaises(ValueError):
                self.manifest.validate_resources([task], {"a": group})
        with self.assertRaisesRegex(ValueError, "Invalid resource snapshot"):
            self.manifest.validate_resources([task], {project: snapshot["roots"]})

    def test_runtime_directory_overlap_refused(self):
        from few_chat2agent.shared import resources
        from few_chat2agent.shared import runtime as runtime_context

        data = self.root / "data"
        (data / "child").mkdir(parents=True)
        with patch.object(runtime_context, "coordination_path", return_value=data):
            for project in (self.root, data, data / "child"):
                with self.assertRaisesRegex(ValueError, "overlaps"):
                    resources.checked_root(project)

    def test_missing_paths_use_anchor_identity_and_directory_components(self):
        from few_chat2agent.shared import resources

        anchor = [[7, 42], [7, 2]]
        missing = [resources.MISSING_DIRECTORY, *anchor]
        child = [resources.MISSING_DIRECTORY, *missing]
        distinct = Path("/mount-two/treehouse")
        parent = Path("/mount-one/tree")
        descendant = Path("/mount-two/tree/child")
        self.assertTrue(resources.overlaps(parent, missing, descendant, child))
        self.assertTrue(resources.overlaps(descendant, child, parent, missing))
        self.assertFalse(resources.overlaps(parent, missing, distinct, missing))
        self.assertTrue(
            resources.overlaps(parent, missing, Path("/mount-two/TREE"), missing)
        )

    def test_scoped_manifest_refuses_incompatible_saved_resources(self):
        from few_chat2agent.shared import resources

        project = self.root / "primary"
        project.mkdir()
        task = dict(id="a", project=str(project), prompt="work", write_scopes=["/tree"])
        manifest = self.manifest.normalize_manifest(
            dict(type="few-chat2agent.batch-manifest", version=2, tasks=[task]),
            self.root,
        )
        snapshot = resources.task_snapshot(project, write_scopes=["/tree"])
        tasks = manifest["tasks"]
        self.manifest.validate_resources(tasks, {"a": snapshot})
        for scopes in (
            {},
            {"/other": snapshot["roots"][str(project)]["scopes"]["/tree"]},
            {"/tree": [[1, 2]]},
        ):
            incompatible = json.loads(json.dumps(snapshot))
            incompatible["roots"][str(project)]["scopes"] = scopes
            with self.subTest(scopes=scopes), self.assertRaises(ValueError):
                self.manifest.validate_resources(tasks, {"a": incompatible})
