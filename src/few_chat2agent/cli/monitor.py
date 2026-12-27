"""Read-only terminal monitor: no control, persistent state or background daemon."""
import argparse
import base64
import curses
import shlex
import sys
import textwrap
import time
from dataclasses import dataclass

from few_chat2agent.coordination.task_registry import TTL
from few_chat2agent.notifications.duration import format_duration
from few_chat2agent.orchestration import monitor
from few_chat2agent.system.bundle import public_command
from few_chat2agent.system.remote_control import refresh_prompt


FOOTER = "Up/Down Scroll | PgUp/PgDn Page | R Redraw | P Prompt | Q Quit"
PROMPT_FOOTER = "Up/Down Scroll | PgUp/PgDn Page | R Redraw | C Copy | Esc/P Monitor | Q Quit"
PROMPT_HEADING = "=== COPY THIS PROMPT INTO YOUR ACTIVE CONVERSATIONS ==="


@dataclass(frozen=True)
class Line:
    text: str
    tone: str = "normal"


def progress(row, width=20):
    done = row.done * width // max(1, row.maximum)
    active = (row.done + row.current) * width // max(1, row.maximum) - done
    bar = "█" * done + "▓" * active + "░" * (width - done - active)
    return f"{bar}  [{row.current}/{row.done}/{row.maximum}]"


def date_label(finished):
    if finished is None:
        return "—".ljust(19)
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(finished))


def age_label(finished, now):
    if finished is None:
        return "—"
    return f"{format_duration(max(0, int(now - finished)))} ago"


def tone(status):
    if status in ("succeeded", "END", "SUCCESS"):
        return "success"
    if status in ("failed", "error", "ERROR", "aborted", "cancelled"):
        return "error"
    if status in ("warning", "partial", "blocked", "unknown", "skipped"):
        return "warning"
    return "active"


def kind_icon(task):
    return "✦" if task.mode == "ChatGPT" else "●"


def task_label(task):
    return textwrap.shorten(task.label, width=64, placeholder="…")


def work_sections(snapshot):
    active = [
        (task.started, task) for task in snapshot.tasks if task.finished is None
    ] + [
        (row.updated, row) for row in snapshot.batches if row.status is None
    ]
    recent = [
        (task.finished, task) for task in snapshot.tasks if task.finished is not None
    ] + [
        (row.finished if row.finished is not None else row.updated, row)
        for row in snapshot.batches if row.status is not None
    ]

    return active, recent


@dataclass(frozen=True)
class TitleSummary:
    active: int
    done: int
    last: float | None

    def text(self, pending=False):
        clock = (
            time.strftime("%H:%M:%S", time.localtime(self.last))
            if self.last is not None else "--:--:--"
        )
        marker = "🔔︎" if pending else "✓" if self.last is not None else ""
        return f"{marker}{clock} ⚙︎{self.active} ⚐{self.done}"


def title_summary(snapshot, now):
    active, recent = work_sections(snapshot)
    recent = [(stamp, item) for stamp, item in recent if now - stamp < TTL]
    last = max(
        (item.finished for _, item in recent if item.finished is not None),
        default=None,
    )
    return TitleSummary(len(active), len(recent), last)


class FocusNotice:
    """An ephemeral, initially unarmed notice for completions outside focus."""

    def __init__(self):
        self.away_since = None
        self.pending = False
        self.prefix = ""

    def observe(self, last):
        if self.away_since is not None and last is not None and last > self.away_since:
            self.pending = True

    def report(self, focused, now):
        self.prefix = ""
        if focused:
            self.away_since = None
            self.pending = False
        elif self.away_since is None:
            self.away_since = now

    def key(self, key, now):
        # Extended terminfo may translate focus reports to terminal-specific
        # key codes. Resolve by name, never by a hard-coded numeric value.
        if key >= curses.KEY_MIN:
            try:
                name = curses.keyname(key)
            except curses.error:
                name = b""
            if name in (b"kxIN", b"kxOUT"):
                self.report(name == b"kxIN", now)
                return True
        # Other terminals expose the original report as separate bytes.
        if self.prefix == "\x1b[" and key in (ord("I"), ord("O")):
            self.report(key == ord("I"), now)
            return True
        if self.prefix == "\x1b" and key == ord("["):
            self.prefix = "\x1b["
            return True
        self.prefix = "\x1b" if key == 27 else ""
        return key == 27


class TerminalTitle:
    """Best-effort terminal operations, independent of curses and monitor state."""

    def __init__(self, stream):
        self.stream = stream
        self.current = None
        self.started = False
        self.disabled = False
        self.focus_reporting = False

    def write(self, sequence):
        try:
            self.stream.write(sequence)
            self.stream.flush()
            return True
        except (OSError, UnicodeError, ValueError):
            return False

    def update(self, title):
        if self.disabled or title == self.current:
            return
        prefix = "" if self.started else "\x1b[22;0t"
        self.started = True
        if self.write(f"{prefix}\x1b]0;{title}\x07"):
            self.current = title
        else:
            self.disabled = True

    def enable_focus(self):
        if not self.focus_reporting:
            self.focus_reporting = True
            return self.write("\x1b[?1004h")
        return True

    def copy_prompt(self, prompt):
        try:
            payload = base64.b64encode(prompt.encode("utf-8")).decode("ascii")
        except UnicodeError:
            return False
        return self.write(f"\x1b]52;c;{payload}\x07")

    def close(self):
        if self.focus_reporting:
            self.write("\x1b[?1004l")
            self.focus_reporting = False
        if self.started:
            self.write("\x1b[23;0t")
            self.started = False
            self.current = None


def lines(snapshot, now):
    inline = (
        "unavailable" if snapshot.inline_working is None
        else "working" if snapshot.inline_working else "idle"
    )
    inline_tone = (
        "warning" if snapshot.inline_working is None
        else "active" if snapshot.inline_working else "muted"
    )
    rows = [Line(f"ChatGPT  {'●' if snapshot.inline_working else '○'} {inline.title()}", inline_tone), Line("")]
    if snapshot.quota:
        rows.append(Line("CODEX USAGE", "heading"))
        rows.extend(Line(line) for line in snapshot.quota)
        rows.append(Line(""))
    rows.extend(Line(f"! {message}", "warning") for message in snapshot.errors)
    active, recent = work_sections(snapshot)

    rows.append(Line(f"ACTIVE  ({len(active)})", "heading"))
    if not active:
        rows.append(Line("  No active work", "muted"))
    for _, item in sorted(active, key=lambda pair: pair[0], reverse=True):
        if isinstance(item, monitor.BatchView):
            rows.append(Line(f"  ◆ Batch    {item.projects}  ·  {item.id[:12]}", "active"))
            rows.append(Line(f"    {progress(item)}", "active"))
        else:
            duration = format_duration(max(0, int(now - item.started)))
            status = f"  {item.status.upper()}" if item.status != "running" else ""
            rows.append(Line(
                f"  {kind_icon(item)} {item.mode:<8} {item.project}  ·  {duration}{status}",
                tone(item.status),
            ))
            if item.label:
                rows.append(Line(f"    {task_label(item)}", "muted"))

    rows.extend((Line(""), Line("RECENT COMPLETIONS", "heading")))
    if not recent:
        rows.append(Line("  No recent completions", "muted"))
    for _, item in sorted(recent, key=lambda pair: pair[0], reverse=True):
        if isinstance(item, monitor.BatchView):
            status = item.status or "unknown"
            timestamp = date_label(item.finished)
            age = age_label(item.finished, now)
            counts = f"[{item.current}/{item.done}/{item.maximum}]"
            rows.append(Line(
                f"  {timestamp}  {age:<11}  ◆ Batch    {status.upper():<10} "
                f"{counts:<12} {item.projects}",
                tone(status),
            ))
            if status == "unknown":
                rows.append(Line("    Execution evidence unconfirmed", "warning"))
        else:
            assert item.finished is not None
            duration = format_duration(max(0, int(item.finished - item.started)))
            status = {"succeeded": "END", "failed": "ERROR"}.get(
                item.status, item.status.upper()
            )
            timestamp = date_label(item.finished)
            age = age_label(item.finished, now)
            label = f"  ·  {task_label(item)}" if item.label else ""
            rows.append(Line(
                f"  {timestamp}  {age:<11}  {kind_icon(item)} {item.mode:<8} {status:<10} "
                f"{duration:<12} {item.project}{label}", tone(item.status),
            ))
    return rows


def palette():
    styles = {
        "normal": 0,
        "heading": curses.A_BOLD,
        "active": curses.A_BOLD,
        "success": 0,
        "warning": curses.A_BOLD,
        "error": curses.A_BOLD,
        "muted": curses.A_DIM,
    }
    try:
        if not curses.has_colors():
            return styles
        curses.start_color()
        try:
            curses.use_default_colors()
            background = -1
        except curses.error:
            background = curses.COLOR_BLACK
        for index, (name, color) in enumerate((
            ("heading", curses.COLOR_CYAN),
            ("active", curses.COLOR_CYAN),
            ("success", curses.COLOR_GREEN),
            ("warning", curses.COLOR_YELLOW),
            ("error", curses.COLOR_RED),
        ), 1):
            curses.init_pair(index, color, background)
            styles[name] |= curses.color_pair(index)
    except curses.error:
        pass
    return styles


def draw(screen, body, offset, styles=None, *, prompt=None, copy_status=""):
    styles = styles or {}
    height, width = screen.getmaxyx()
    screen.erase()
    if height < 4 or width < 18:
        put(screen, 0, "Resize | Q Quit", max(0, width - 1))
        screen.refresh()
        return 0, 1
    footer = textwrap.wrap(
        FOOTER if prompt is None else PROMPT_FOOTER,
        max(1, width - 1), break_long_words=False,
    )
    headings = ["Few chat to agent — Monitor"]
    heading_style = curses.A_BOLD
    if prompt is not None:
        headings = textwrap.wrap(PROMPT_HEADING, width - 1, break_long_words=False)
        heading_style = styles.get("heading", curses.A_BOLD)
        feedback_tone = "success" if copy_status.startswith("✅") else "error"
        body = [
            Line(""),
            *(Line(line) for line in textwrap.wrap(prompt, width - 1)),
            Line(""),
            Line(copy_status, feedback_tone),
        ]
    page = height - len(footer) - len(headings)
    if page < 2:
        put(screen, 0, "Resize | Q Quit", width - 1)
        screen.refresh()
        return 0, 1
    offset = min(max(0, offset), max(0, len(body) - page))
    for index, heading in enumerate(headings):
        put(screen, index, heading, width - 1, heading_style)
    for index, line in enumerate(body[offset:offset + page], len(headings)):
        put(screen, index, line.text, width - 1, styles.get(line.tone, 0))
    for index, line in enumerate(footer, height - len(footer)):
        put(screen, index, line, width - 1, curses.A_REVERSE)
    screen.refresh()
    return offset, page


def put(screen, row, text, width, attrs=0):
    try:
        screen.addnstr(row, 0, text, width, attrs)
    except curses.error:
        # Terminal resize between getmaxyx and drawing is benign.
        pass


def run(screen, title=None):
    try:
        curses.curs_set(0)
    except curses.error:
        pass
    try:
        curses.set_escdelay(100)
    except curses.error:
        pass
    screen.keypad(True)
    screen.timeout(1000)
    styles = palette()
    offset = other_offset = 0
    prompt = None
    copy_status = ""
    copy_deadline = None
    next_refresh = 0.0
    body = []
    summary = None
    notice = FocusNotice() if title is not None and title.enable_focus() else None
    while True:
        now = time.monotonic()
        if copy_deadline is not None and now >= copy_deadline:
            copy_status = ""
            copy_deadline = None
        if now >= next_refresh:
            snapshot = monitor.snapshot()
            wall_time = time.time()
            body = lines(snapshot, wall_time)
            if title is not None:
                summary = title_summary(snapshot, wall_time)
                if notice is not None:
                    notice.observe(summary.last)
                title.update(summary.text(notice is not None and notice.pending))
            next_refresh = now + 1
        offset, page = draw(
            screen, body, offset, styles, prompt=prompt, copy_status=copy_status
        )
        key = screen.getch()
        escaped = key == 27
        if notice is not None:
            # Raw focus reports start with Esc. Wait briefly for continuation
            # before interpreting a lone Esc as a navigation key.
            previous = notice.prefix
            consumed = notice.key(key, time.time())
            screen.timeout(150 if notice.prefix and prompt is not None else 1000)
            if consumed:
                if summary is not None:
                    title.update(summary.text(notice.pending))
                continue
            escaped = previous == "\x1b"
        if escaped and prompt is not None:
            prompt = None
            copy_status = ""
            copy_deadline = None
            offset, other_offset = other_offset, offset
            if key in (-1, 27):
                continue
        if key in (ord("q"), ord("Q")):
            return 0
        if key in (ord("r"), ord("R")):
            screen.clearok(True)
            next_refresh = 0.0
        elif key in (ord("p"), ord("P")):
            prompt = refresh_prompt() if prompt is None else None
            copy_status = ""
            copy_deadline = None
            offset, other_offset = other_offset, offset
        elif prompt is not None and key in (ord("c"), ord("C")):
            copy_status = (
                "✅ Copied" if title is not None and title.copy_prompt(prompt)
                else "❌ Copy unavailable"
            )
            copy_deadline = time.monotonic() + 5.0
        elif key == curses.KEY_UP:
            offset -= 1
        elif key == curses.KEY_DOWN:
            offset += 1
        elif key == curses.KEY_PPAGE:
            offset -= page
        elif key == curses.KEY_NPAGE:
            offset += page


def main(args):
    parser = argparse.ArgumentParser(
        prog=shlex.join(public_command("monitor")), description=__doc__
    )
    parser.parse_args(args)
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        print("Monitor requires an interactive terminal.", file=sys.stderr)
        return 2
    title = TerminalTitle(sys.stdout)
    try:
        return curses.wrapper(run, title)
    except curses.error as error:
        print(f"Monitor: {error}", file=sys.stderr)
        return 2
    finally:
        title.close()
