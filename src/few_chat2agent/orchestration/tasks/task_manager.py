"""Scoped list, abort and status operations for the conversation's Task Manager."""

from few_chat2agent.coordination import emergency_abort, project_lock, task_registry
from few_chat2agent.orchestration.batch import batch, batch_scheduler
from few_chat2agent.persistence.json_records import write_state


def task_status(task):
    if task.get("uncertain"):
        status = dict(status="unknown")
        if "exit_code" in task:
            status["exit_code"] = task["exit_code"]
        return status
    if "finished" in task:
        code = task["exit_code"]
        return dict(
            status="cancelled" if task.get("cancelled") else "finished", exit_code=code
        )
    if task_registry.stale(task):
        return dict(status="unknown")
    if task.get("abort"):
        return dict(status="cancellation_requested")
    return dict(status=task.get("quota_wait", "running"))


def task_action(action, scope, target):
    with task_registry.locked_registry(write=action == "abort" or action == "list") as (
        directory,
        state,
    ):
        if action == "list":
            return [
                dict(id=token, label=task["label"], **task_status(task))
                for token, task in state.items()
                if task.get("scope") == scope
                and "finished" not in task
                and not task.get("batch_id")
            ]
        task = state.get(target)
        if (
            not task
            or task.get("scope") != scope
            or task_registry.stale(task)
            and "finished" in task
        ):
            raise ValueError("No matching task in this conversation and project")
        if action == "abort" and task.get("batch_id"):
            raise ValueError(f"Use the batch target {task['batch_id']}")
        if (
            action == "abort"
            and "finished" not in task
            and not task.get("abort")
            and not task_registry.stale(task)
        ):
            task["abort"] = True
            task_registry.mark_quota_wait_cancelled(task)
            task_registry.save(directory, state)
        return dict(id=target, **task_status(task))


def batch_action(action, scope, target, additional_projects=()):
    directory = batch.batch_directory(target)
    state = batch.load_batch(directory)
    projects = {task["project"] for task in state["manifest"]["tasks"]}
    authorized = {scope[1], *additional_projects}
    if (
        not scope[0]
        or batch.batch_conversation(directory) != scope[0]
        or projects != authorized
    ):
        raise ValueError(
            "No matching batch entirely in this conversation and authorized projects"
        )
    for task in state["manifest"]["tasks"]:
        project = task["project"]
        canonical = project_lock.canonical_project(project)
        expected = state["resources"][task["id"]]["roots"][project]["identity"]
        if (
            str(canonical) != project
            or project_lock.root_identity(canonical) != expected
        ):
            raise ValueError(f"Batch project identity changed: {project}")
    with task_registry.locked_registry(write=True):
        rows = [
            batch_scheduler.task_row(directory, state, rank, live=True)
            for rank in range(len(state["manifest"]["tasks"]))
        ]
        marker = directory / "aborted.json"
        if (
            action == "abort"
            and not emergency_abort.batch_abort_requested(directory)
            and any(
                row["status"]
                in (
                    "running",
                    "pending",
                    "unknown",
                    "failed",
                    "partial",
                    "blocked",
                    "skipped",
                )
                for row in rows
            )
        ):
            write_state(
                marker,
                {"type": "few-chat2agent.batch-abort", "version": 1, "requested": True},
            )
    return batch_scheduler.show_status(directory, state)
