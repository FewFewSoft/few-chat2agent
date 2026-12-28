"""Aligned public help rows for commands with custom usage."""


def help_rows(heading, entries, *, width=None):
    if width is None:
        width = max(len(label) for label, _ in entries)
    return "\n".join(
        [heading + ":"]
        + [f"  {label:<{width}}  {description}" for label, description in entries]
    )
