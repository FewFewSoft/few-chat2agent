"""Read-only terminal monitor: no control, persistent state or background daemon."""

import argparse
import base64
import curses
import os
import shlex
import sys
import textwrap
import time
import unicodedata
from collections import Counter
from dataclasses import dataclass

from few_chat2agent.client import monitor
from few_chat2agent.client.banner import refresh_prompt
from few_chat2agent.shared.bundle import public_command
from few_chat2agent.shared.config.common import TitleSettings
from few_chat2agent.shared.contracts.monitor import TTL
from few_chat2agent.shared.contracts.quota import valid_timestamp
from few_chat2agent.shared.notifications.duration import format_duration
from few_chat2agent.worker.engines import handoff_config

FOOTER = "R Redraw | P Prompt | Q Quit"
RECENT_HEADING = "RECENT COMPLETIONS"
PROMPT_FOOTER = "R Redraw | Esc/P Monitor | C Copy | Q Quit"
PROMPT_HEADING = "=== COPY THIS PROMPT INTO YOUR ACTIVE CONVERSATIONS ==="


@dataclass(frozen=True)
class Line:
    text: str
    tone: str = "normal"


def progress(row, width=20):
    done = row.done * width // max(1, row.maximum)
    active = (row.done + row.current) * width // max(1, row.maximum) - done
    bar = "█" * done + "▓" * active + "░" * (width - done - active)
    pending = row.pending if row.pending is not None else "?"
    counters = f"🔄 {row.current} ✅ {row.done} 🕒 {pending}"
    if row.unknown:
        counters += f" ❓ {row.unknown}"
    return f"{bar}  {counters}"


def started_age(started, now):
    if not valid_timestamp(started) or started > now:
        return ""
    age = format_duration(int(now - started), max_units=1)
    return f"  ⏳ Started {age} ago"


def date_label(finished):
    if not valid_timestamp(finished):
        return "—"
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(finished))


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


def char_width(char):
    if unicodedata.category(char) in ("Mn", "Me", "Cf"):
        return 0
    return 2 if unicodedata.east_asian_width(char) in ("W", "F") else 1


def cell_width(text):
    return sum(map(char_width, text))


def pad_cells(text, width):
    return text + " " * max(0, width - cell_width(text))


def cell_window(text, start, width):
    """Slice terminal columns without cutting a wide character in half."""
    end = start + width
    column = 0
    visible = []
    previous_visible = False
    for char in text:
        size = char_width(char)
        if size == 0:
            if previous_visible:
                visible.append(char)
            continue
        if column >= end:
            break
        next_column = column + size
        previous_visible = start <= column and next_column <= end
        if previous_visible:
            visible.append(char)
        elif next_column > start:
            visible.append(" " * (min(end, next_column) - max(start, column)))
        column = next_column
    return "".join(visible)


def work_sections(snapshot):
    active = [
        (task.started, task) for task in snapshot.tasks if task.finished is None
    ] + [(row.updated, row) for row in snapshot.batches if row.status is None]
    recent = [
        (task.finished, task) for task in snapshot.tasks if task.finished is not None
    ] + [
        (row.finished if row.finished is not None else row.updated, row)
        for row in snapshot.batches
        if row.status is not None
    ]

    return active, recent


@dataclass(frozen=True)
class TitleSummary:
    active: int | None
    quota: monitor.QuotaView
    options: TitleSettings

    def text(self, unread=0):
        if not self.options.enabled:
            return ""
        segments = []
        if self.options.completions and unread > 0:
            segments.append(f"🔔{unread}")
        if self.options.working:
            active = self.active if self.active is not None else "?"
            segments.append(f"🤖{active}")
        if self.options.quota:
            segments.extend(self.quota.title)
        return " ".join(segments)


def title_summary(snapshot, now, options=TitleSettings(), notice=None):
    if notice is not None:
        notice.observe(snapshot, now)
    return TitleSummary(snapshot.active_count, snapshot.quota, options)


class FocusNotice:
    """An ephemeral, initially unarmed notice for completions outside focus."""

    def __init__(self):
        self.away_since = None
        self.seen = Counter()
        self.prefix = ""

    @property
    def unread(self):
        return sum(self.seen.values())

    def observe(self, snapshot, now):
        if self.away_since is None:
            return
        occurrences = Counter()
        for item in (*snapshot.tasks, *snapshot.batches):
            if item.status not in (
                "succeeded",
                "warning",
                "failed",
                "partial",
                "blocked",
                "skipped",
                "aborted",
            ):
                continue
            if isinstance(item, monitor.BatchView) and item.current:
                continue
            stamp = item.finished
            if valid_timestamp(stamp) and stamp > self.away_since and now - stamp < TTL:
                occurrences[item] += 1
        # Keep the largest observed multiplicity even when history disappears.
        self.seen |= occurrences

    def report(self, focused, now):
        self.prefix = ""
        if focused:
            self.away_since = None
            self.seen.clear()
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
        if not title:
            self.restore()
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
        self.restore()

    def restore(self):
        if self.started:
            self.write("\x1b[23;0t")
            self.started = False
            self.current = None


def display_project(project):
    home = os.environ.get("HOME", os.path.expanduser("~"))
    if not home.startswith("/"):
        return project
    home = home.rstrip("/") or "/"
    if project == home:
        return "~"
    prefix = home.rstrip("/") + "/"
    if project.startswith(prefix):
        return "~/" + project[len(prefix) :]
    return project


def display_projects(projects):
    return ", ".join(display_project(project) for project in projects.split(", "))


def lines(snapshot, now):
    rows = [Line("")]
    if snapshot.quota.rows:
        rows.append(Line(f"{snapshot.quota.engine} USAGE".strip(), "heading"))
        rows.extend(Line(line) for line in snapshot.quota.rows)
        rows.append(Line(""))
    for message in snapshot.errors:
        if message.startswith(
            ("Unconfirmed execution for ", "Unavailable evidence for ")
        ):
            message = message.partition(" for ")[0]
        rows.append(Line(f"! {message}", "warning"))
    active, recent = work_sections(snapshot)

    rows.append(Line("ACTIVE", "heading"))
    if not active and snapshot.active_count is not None:
        rows.append(Line("  No active work", "muted"))
    for _, item in sorted(active, key=lambda pair: pair[0] or 0, reverse=True):
        if isinstance(item, monitor.BatchView):
            rows.append(
                Line(f"  ◆ Batch    {display_projects(item.projects)}", "active")
            )
            age = started_age(item.submitted, now)
            rows.append(Line(f"    {progress(item)}{age}", "active"))
        else:
            age = started_age(item.started, now)
            status = f"  {item.status.upper()}" if item.status != "running" else ""
            rows.append(
                Line(
                    f"  {kind_icon(item)} {item.mode:<8} {display_project(item.project)}{age}{status}",
                    tone(item.status),
                )
            )

    rows.extend((Line(""), Line(RECENT_HEADING, "heading")))
    if recent or snapshot.active_count is not None:
        rows.extend(completion_lines(recent))
    return rows


def completion_lines(recent):
    if not recent:
        return [Line("  No recent completions", "muted")]
    entries = []
    for _, item in sorted(recent, key=lambda pair: pair[0] or 0, reverse=True):
        status = (item.status or "unknown").upper()
        if isinstance(item, monitor.BatchView):
            kind = "◆ Batch"
            accepted, total = item.accepted, item.maximum
            started = item.submitted
            detail = display_projects(item.projects)
        else:
            kind = f"{kind_icon(item)} {item.mode}"
            total = 1
            accepted = None
            if status in ("SUCCEEDED", "WARNING"):
                accepted = 1
            elif status in ("FAILED", "PARTIAL", "BLOCKED", "SKIPPED", "ABORTED"):
                accepted = 0
            started = item.started
            detail = display_project(item.project)

        ratio = "—"
        if (
            status != "UNKNOWN"
            and accepted is not None
            and total > 0
            and 0 <= accepted <= total
        ):
            marker = "✅" if accepted == total else "❌"
            ratio = f"{marker} {accepted}/{total}"
        duration = "—"
        if (
            valid_timestamp(started)
            and valid_timestamp(item.finished)
            and item.finished >= started
        ):
            duration = f"⌛ {format_duration(int(item.finished - started))}"
        columns = (date_label(item.finished), kind, status, ratio, duration)
        entries.append((columns, detail, tone(item.status), status == "UNKNOWN"))

    widths = [
        max(cell_width(value) for value in column)
        for column in zip(*(entry[0] for entry in entries), strict=True)
    ]
    rows = []
    for columns, detail, style, unconfirmed in entries:
        padded = "  ".join(
            pad_cells(value, width)
            for value, width in zip(columns, widths, strict=True)
        )
        rows.append(Line(f"  {padded}  {detail}", style))
        if unconfirmed:
            rows.append(Line("    Execution evidence unconfirmed", "warning"))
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
        for index, (name, color) in enumerate(
            (
                ("heading", curses.COLOR_CYAN),
                ("active", curses.COLOR_CYAN),
                ("success", curses.COLOR_GREEN),
                ("warning", curses.COLOR_YELLOW),
                ("error", curses.COLOR_RED),
            ),
            1,
        ):
            curses.init_pair(index, color, background)
            styles[name] |= curses.color_pair(index)
    except curses.error:
        pass
    return styles


def monitor_footer(horizontal, vertical, actions=FOOTER):
    axes = "/".join(
        axis for axis, enabled in (("←/→", horizontal), ("↑/↓", vertical)) if enabled
    )
    parts = []
    if axes:
        parts.append(f"{axes} Scroll")
    if vertical:
        parts.append("PgUp/PgDn Page")
    parts.append(actions)
    return " | ".join(parts)


def draw(
    screen, body, offset, styles=None, *, prompt=None, copy_status="", horizontal=0
):
    styles = styles or {}
    height, width = screen.getmaxyx()
    screen.erase()
    if height < 4 or width < 18:
        put(screen, 0, "Resize | Q Quit", max(0, width - 1))
        screen.refresh()
        return offset, 0, horizontal
    width -= 1
    headings = ["Few chat to agent — Monitor"]
    heading_style = curses.A_BOLD
    fixed = []
    active_rows = range(0)
    feedback = []
    if prompt is not None:
        headings = textwrap.wrap(PROMPT_HEADING, width, break_long_words=False)
        heading_style = styles.get("heading", curses.A_BOLD)
        feedback_tone = "success" if copy_status.startswith("✅") else "error"
        fixed = [Line("")]
        body = [Line(line) for line in textwrap.wrap(prompt, width)]
        feedback = [Line(""), Line(copy_status, feedback_tone)]
        actions = PROMPT_FOOTER
        max_horizontal = 0
    else:
        # Keep every row through the history heading anchored to the screen.
        separator = next(
            (index for index, line in enumerate(body) if line.text == RECENT_HEADING),
            len(body) - 1,
        )
        fixed, body = body[: separator + 1], body[separator + 1 :]
        active_start = next(
            (index + 1 for index, line in enumerate(fixed) if line.text == "ACTIVE"),
            separator,
        )
        active_rows = range(active_start, separator)
        content = fixed[active_start:separator] + body
        max_horizontal = max(
            0, max((cell_width(line.text) for line in content), default=0) - width
        )
        horizontal = min(max(0, horizontal), max_horizontal)
        actions = FOOTER
    footer = textwrap.wrap(
        monitor_footer(max_horizontal > 0, False, actions),
        width,
        break_long_words=False,
    )
    available = height - len(headings) - len(fixed) - len(feedback)
    if len(body) > available - len(footer):
        footer = textwrap.wrap(
            monitor_footer(max_horizontal > 0, True, actions),
            width,
            break_long_words=False,
        )
    page = available - len(footer)
    if prompt is not None and page < 1:
        put(screen, 0, "Resize | Q Quit", width)
        screen.refresh()
        return offset, 0, horizontal
    if prompt is None and page < 1:
        # There is no history viewport: keep as much fixed information as fits
        # and request a resize instead of silently scrolling the active section.
        footer = textwrap.wrap(f"Resize | {FOOTER}", width, break_long_words=False)
        fixed = fixed[: max(0, height - len(headings) - len(footer))]
        page = 0
    offset = min(max(0, offset), max(0, len(body) - page))
    for index, heading in enumerate(headings):
        put(screen, index, heading, width, heading_style)
    for index, line in enumerate(fixed):
        text = (
            cell_window(line.text, horizontal, width)
            if index in active_rows
            else line.text
        )
        put(screen, index + len(headings), text, width, styles.get(line.tone, 0))
    visible = body[offset : offset + page] + feedback
    for index, line in enumerate(visible, len(headings) + len(fixed)):
        text = (
            cell_window(line.text, horizontal, width) if prompt is None else line.text
        )
        put(screen, index, text, width, styles.get(line.tone, 0))
    for index, line in enumerate(footer, height - len(footer)):
        put(screen, index, line, width, curses.A_REVERSE)
        try:
            # Paint through the last cell without writing to the lower-right
            # corner, which can trigger curses scrolling or an error.
            screen.chgat(index, 0, -1, curses.A_REVERSE)
        except curses.error:
            pass  # The terminal may have resized during this frame.
    screen.refresh()
    return offset, page, horizontal


def put(screen, row, text, width, attrs=0):
    try:
        visible = cell_window(text, 0, width)
        screen.addnstr(row, 0, visible, len(visible), attrs)
    except curses.error:
        # Terminal resize between getmaxyx and drawing is benign.
        pass


def run(screen, title=None, options=TitleSettings()):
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
    offset = other_offset = horizontal = 0
    prompt = None
    copy_status = ""
    copy_deadline = None
    next_refresh = 0.0
    body = []
    summary = None
    notice = None
    if (
        title is not None
        and options.enabled
        and options.completions
        and title.enable_focus()
    ):
        notice = FocusNotice()
    while True:
        now = time.monotonic()
        if copy_deadline is not None and now >= copy_deadline:
            copy_status = ""
            copy_deadline = None
        if now >= next_refresh:
            snapshot = monitor.snapshot()
            wall_time = time.time()
            body = lines(snapshot, wall_time)
            if title is not None and options.enabled:
                summary = title_summary(snapshot, wall_time, options, notice)
                title.update(summary.text(notice.unread if notice is not None else 0))
            next_refresh = now + 1
        offset, page, horizontal = draw(
            screen,
            body,
            offset,
            styles,
            prompt=prompt,
            copy_status=copy_status,
            horizontal=horizontal,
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
                if summary is not None and title is not None:
                    title.update(summary.text(notice.unread))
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
                "✅ Copied"
                if title is not None and title.copy_prompt(prompt)
                else "❌ Copy unavailable"
            )
            copy_deadline = time.monotonic() + 5.0
        elif page and key == curses.KEY_UP:
            offset -= 1
        elif page and key == curses.KEY_DOWN:
            offset += 1
        elif page and key == curses.KEY_PPAGE:
            offset -= page
        elif page and key == curses.KEY_NPAGE:
            offset += page
        elif prompt is None and key == curses.KEY_LEFT:
            horizontal -= 4
        elif prompt is None and key == curses.KEY_RIGHT:
            horizontal += 4


def main(args):
    parser = argparse.ArgumentParser(
        prog=shlex.join(public_command("monitor")),
        description="Open the interactive worker monitor.",
    )
    parser.parse_args(args)
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        print("Monitor requires an interactive terminal.", file=sys.stderr)
        return 2
    options = handoff_config.load().monitor.title
    title = TerminalTitle(sys.stdout)
    try:
        return curses.wrapper(run, title, options)
    except curses.error as error:
        print(f"Monitor: {error}", file=sys.stderr)
        return 2
    finally:
        title.close()
