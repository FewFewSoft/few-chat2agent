"""Parse handoff arguments and prepare task labels."""

import os
import re
import stat

from few_chat2agent.config import handoff_config
from few_chat2agent.coordination import project_lock, task_registry

USAGE = (
    "Usage: few-chat2agent run PROJECT_DIR [--resume SESSION_ID] [--repo-ro NAME ...] "
    '[--repo-rw NAME ...] [--write-scope /DIR ...] (--task-file TASK_FILE | --task "instructions")'
)


def task_input(args, settings=None):
    if not args:
        raise ValueError(USAGE)
    project, *args = args
    resume = None
    scopes = []
    repositories = {"--repo-ro": [], "--repo-rw": []}
    while args and (
        args[0] in ("--resume", "--write-scope") or args[0] in repositories
    ):
        option = args[0]
        if len(args) < 3:
            raise ValueError(USAGE)
        value = args[1]
        if option == "--write-scope":
            scopes.append(value)
        elif option in repositories:
            repositories[option].append(value)
        else:
            if resume is not None or not re.fullmatch(
                r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}", value
            ):
                raise ValueError("Expected one valid resume session UUID")
            resume = value
        args = args[2:]
    if len(args) == 2 and args[0] == "--task":
        prompt = os.fsencode(args[1])
        body = prompt
    elif len(args) == 2 and args[0] == "--task-file":
        try:
            fd = os.open(args[-1], os.O_RDONLY | os.O_NONBLOCK)
            with os.fdopen(fd, "rb") as task:
                if not stat.S_ISREG(os.fstat(task.fileno()).st_mode):
                    raise ValueError("Task file must be readable")
                prompt = task.read().replace(b"\0", b"")
        except OSError as error:
            raise ValueError("Task file must be readable") from error
        body = prompt.rstrip(b"\n")
    else:
        raise ValueError(USAGE)
    if not body:
        raise ValueError("Task must not be empty")
    project = project_lock.canonical_project(project or ".")
    return (
        task_from_prompt(project, resume, body, prompt, settings),
        project_lock.repository_selection(
            repositories["--repo-ro"], repositories["--repo-rw"]
        ),
        project_lock.normalize_scopes(scopes or ["/"]),
    )


def task_from_prompt(project, resume, body, prompt, settings=None):
    full = (
        settings if settings is not None else handoff_config.load()
    ).notifications.broadcast.show_full_prompt
    # Only the full-prompt option needs more than the preview and truncation sentinel.
    label = os.fsdecode(prompt if full else body[: 4 * (task_registry.LABEL_LIMIT + 1)])
    return project, resume, body, label, full
