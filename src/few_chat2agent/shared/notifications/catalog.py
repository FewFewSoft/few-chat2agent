"""Shared catalog presentation for connections and execution notices."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Selection:
    name: str
    effort: str | None = None
    native: bool = False
    warning: str | None = None


@dataclass(frozen=True)
class Catalog:
    client: str = ""
    models: dict | None = None
    model: str | None = None
    effort: str | None = None
    stale: bool = False
    diff: dict | None = None
    warning: str | None = None
    diagnostic: str = ""
    unavailable_reason: str = ""


def summary(selection):
    name, reasoning, native = selection.name, selection.effort, selection.native
    details = [value for value in (reasoning, "native" if native else None) if value]
    summary = f"model: {name}"
    if details:
        summary += f" ({', '.join(details)})"
    if selection.warning:
        summary += f" | WARNING: {selection.warning}"
    return summary


EFFORT_ORDER = ("low", "medium", "high", "xhigh", "max", "ultra")


def display_banner(view, stream, *, color=False):
    if view.diagnostic:
        stream.write(view.diagnostic)
    model = view.model
    effort = view.effort
    models = view.models or {}
    selected = models.get(model) if model else None

    def styled(value, *codes):
        return f"\033[{';'.join(codes)}m{value}\033[0m" if color and codes else value

    if view.models is None:
        reason = f" ({view.unavailable_reason})" if view.unavailable_reason else ""
        print(f"⚠️ Model catalog: Unavailable{reason}", file=stream)
        if view.model is None and view.effort is None and not view.warning:
            return
    else:
        freshness = " (stale)" if view.stale else ""
        print(
            f"📚 Model catalog · {view.client}{freshness}",
            file=stream,
        )
        diff = view.diff or {}
        added = set(diff.get("added", []))
        removed = set(diff.get("removed", []))
        names = sorted(models.keys() | removed)
        width = max(map(len, names), default=0)
        levels = {
            level for info in models.values() for level in info.get("efforts", ())
        }
        ordered = [level for level in EFFORT_ORDER if level in levels]
        ordered.extend(sorted(levels.difference(EFFORT_ORDER)))
        for name in names:
            if name in removed:
                print(f"  {styled('- ' + name, '31')}", file=stream)
                continue
            info = models[name]
            mark = styled("+", "32") if name in added else " "
            label = (
                styled(" " + name + " ", "30", "46")
                if name == model
                else " " + name + " "
            )
            label += " " * (width - len(name))
            cells = []
            for level in ordered:
                if level not in info.get("efforts", ()):
                    cells.append(" " * (len(level) + 2))
                    continue
                codes = []
                if level == info.get("default_effort"):
                    codes.append("1")
                if name == model and level == effort:
                    codes.extend(("30", "46"))
                cells.append(styled(" " + level + " ", *codes))
            suffix = (
                ""
                if color or "efforts" not in info
                else f"  (default: {info.get('default_effort') or 'Unknown'})"
            )
            print(f"  {mark}{label} {''.join(cells).rstrip()}{suffix}", file=stream)
        if diff.get("changed"):
            print(
                "⚠️ Catalog capabilities changed: " + ", ".join(sorted(diff["changed"])),
                file=stream,
            )
        if model and selected is None:
            print(
                f"⚠️ Configured model {model} is absent from the last visible catalog.",
                file=stream,
            )
        if (
            selected is not None
            and effort
            and effort not in selected.get("efforts", ())
        ):
            print(
                f"⚠️ Configured reasoning effort {effort} is absent for {model}.",
                file=stream,
            )

    if not color or selected is None:
        print(f"🤖 Model: {model or 'Unknown'}", file=stream)
    if (
        effort is not None
        or view.warning
        or any("efforts" in info for info in models.values())
    ):
        if not color or selected is None or effort not in selected.get("efforts", ()):
            print(f"🧠 Reasoning effort: {effort or 'Unknown'}", file=stream)
    if view.warning:
        print(f"⚠️ {view.warning}", file=stream)
