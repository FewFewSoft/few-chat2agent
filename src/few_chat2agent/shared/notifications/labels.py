"""Bounded task labels for human-readable notices."""

LABEL_LIMIT = 120


def clean(value, limit):
    return "".join(c if c.isprintable() else " " for c in value)[:limit]


def task_label(value):
    label = clean(value, LABEL_LIMIT)
    if len(value) > LABEL_LIMIT:
        label += "..."
    return label
