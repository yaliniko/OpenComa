"""The OpenComa UI: a single-screen chat layout. The conversation flows above, the input box stays at the bottom.

No text from the VM is ever interpreted as markup: always markup=False.
The permission question appears in place of the input box, not in the feed; text in the feed cannot write there."""
import json
import os
import queue
import re
import sys
import time
from pathlib import Path

from textual import events
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.content import Content
from textual.theme import Theme
from textual.widgets import OptionList, Static, TextArea

import records
from process import Process, clean

ROOT = Path(__file__).resolve().parent.parent
COMMANDS = {
    "file": r"Add a file to the task: /file C:\data.csv (pasting the path also works)",
    "history": "Show past tasks",
    "folder": "Open the folder of the last task",
    "screen": "Watch the VM's screen",
    "status": "Key, service, rules and limits",
    "rules": "Edit the rules in Notepad",
    "key": "Save the API key",
    "install": "Install or update the VM",
    "build": "Build the service",
    "clear": "Clear the screen and the added files",
    "cancel": "Cancel the running task",
    "help": "Keys and commands",
    "quit": "Quit",
}
HELP = "\n".join([
    "Enter sends, Ctrl+J starts a new line, ↑ brings back the previous task.",
    "Esc twice: cancel the task. Ctrl+O: expand/collapse long output. PageUp/PageDown: scroll. Ctrl+Q: quit.",
    "Every task is a clean page; the agent does not remember the previous one.", "",
    *(f"/{name:<10} {description}" for name, description in COMMANDS.items())])
EXIT_CODE = re.compile(r"\n*\[exit code: (-?\d+)\]")
WINDOWS_PATH = re.compile(r'"?[A-Za-z]:[\\/][^\n]*')
MAX_BLOCKS = 400
THEME = Theme(name="coma", primary="#a78bfa", secondary="#7dd3fc", accent="#a78bfa", warning="#fbbf24", error="#f87171",
              success="#4ade80", foreground="#d4d4d8", background="#0e0e11", surface="#18181c", panel="#222228")


def plain(text="", id: str | None = None, classes: str = "") -> Static:
    return Static(text, id=id, classes=classes, markup=False)


def duration(seconds: float) -> str:
    return f"{int(seconds) // 60}:{int(seconds) % 60:02d}"


class Mascot(Static):
    """The computer in a coma. Only its face and the z's change with its mood."""
    FACES = {"asleep": "-_-", "working": "o_o", "asking": "o_?", "happy": "^_^", "error": "x_x"}
    SNORES = (("  z", " z"), ("", ""), ("", " z"))

    def __init__(self):
        super().__init__(markup=False, classes="mascot")
        self.mood, self.frame = "asleep", 0

    def on_mount(self):
        self.draw()
        self.set_interval(1, self.next_frame)

    def set_mood(self, mood: str):
        self.mood = mood
        self.draw()

    def next_frame(self):
        self.frame = (self.frame + 1) % len(self.SNORES)
        if self.mood == "asleep":
            self.draw()

    def draw(self):
        top, middle = self.SNORES[self.frame] if self.mood == "asleep" else ("", "")
        self.update(f"   ▄▄▄▄▄▄▄{top}\n   █ {self.FACES[self.mood]} █{middle}\n   ▀▀▀▀▀▀▀\n     ▀▀▀")


def mascot_mood(code: int | None) -> str:
    return "happy" if code == 0 else "asleep" if code in (None, 6, 9) else "error"


class Block(Vertical):
    """A single entry in the feed: a task, the agent's words, a command and its output, a warning or a result. Click to expand/collapse."""

    def __init__(self, kind: str, text: str, icon: str = "●", max_lines: int = 0):
        super().__init__(classes=f"block {kind}")
        self.text, self.max_lines = text, max_lines
        self.output: str | None = None
        self.expanded = self.ready = False
        self.body, self.output_body = plain(classes="body"), plain(classes="body")
        self.output_row = Horizontal(plain("└", classes="icon"), self.output_body, classes="output")
        self.icon = icon

    def compose(self) -> ComposeResult:
        yield Horizontal(plain(self.icon, classes="icon"), self.body)
        yield self.output_row

    def on_mount(self):
        self.ready = True
        self.draw()

    def shorten(self, text: str, max_lines: int) -> str:
        lines = text.split("\n")
        if self.expanded or not max_lines or (len(lines) <= max_lines and all(len(s) <= 300 for s in lines)):
            return text
        short = "\n".join(s if len(s) <= 300 else s[:300] + "…" for s in lines[:max_lines])
        rest = len(lines) - max_lines
        return short + (f"\n… +{rest} lines (Ctrl+O)" if rest > 0 else "")

    def draw(self):
        if self.ready:
            self.body.update(self.shorten(self.text, self.max_lines))
            self.output_row.display = self.output is not None
            self.output_body.update(self.shorten(self.output or "", 4))

    def set_output(self, text: str):
        m = EXIT_CODE.search(text)
        if m:
            text = text[:m.start()] + ("" if m[1] == "0" else f"\nexit code {m[1]}") + text[m.end():]
            self.add_class("ok" if m[1] == "0" else "failed")
        self.output = text.strip("\n") or "(no output)"
        self.draw()

    def set_expanded(self, expanded: bool):
        self.expanded = expanded
        self.draw()

    def on_click(self):
        if not self.screen.get_selected_text():  # do not toggle while selecting text
            self.set_expanded(not self.expanded)


class Prompt(TextArea):
    """The input box."""

    async def _on_key(self, event: events.Key):
        app, key = self.app, event.key
        if key == "enter":
            app.submit()
        elif key in ("ctrl+j", "shift+enter", "ctrl+enter", "alt+enter"):
            self.insert("\n")
        elif key in ("up", "down") and app.menu_kind:
            app.move_menu(-1 if key == "up" else 1)
        elif key == "tab":
            app.complete_menu()
        elif key == "up" and app.previous and self.text in ("", app.previous):
            self.write(app.previous)
        else:
            return
        event.stop()
        event.prevent_default()

    async def _on_paste(self, event: events.Paste):
        text = event.text.strip()
        if WINDOWS_PATH.fullmatch(text) and os.path.exists(text.strip('"')):
            self.app.add_file(text)
            event.stop()
            event.prevent_default()

    def write(self, text: str):
        self.text = text
        self.move_cursor(self.document.end)


class Choice(Static):
    def __init__(self, index: int, label: str):
        super().__init__(markup=False, classes="choice")
        self.index, self.label = index, label

    def on_click(self):
        self.app.question.answer(self.index)


class PermissionPanel(Vertical, can_focus=True):
    """The question that takes the place of the input box. Nothing is selected at first, and keys do not count until
    the keyboard has been quiet for a second: a user who is typing at that moment cannot allow something by accident."""

    def __init__(self, number: int, site: str, always: bool, timeout_s: int):
        super().__init__()  # no id: a new one can open while the old one is being removed
        self.number, self.site = number, clean(site)
        self.deadline = time.monotonic() + timeout_s
        self.quiet_until = time.monotonic() + 1
        self.selected: int | None = None
        self.remaining = plain(id="remaining")
        self.choices = [("once", "1", "Yes, just once"), ("task", "2", "Yes, for this task")]
        if always:
            self.choices.append(("always", "3", "Yes, always (added to the rules)"))
        self.choices.append(("deny", "0", "No (Esc)"))

    def compose(self) -> ComposeResult:
        yield plain("The agent wants to connect to this site:", classes="heading")
        yield plain(self.site, "site")
        for i, (_, key, label) in enumerate(self.choices):
            yield Choice(i, f"{key}. {label}")
        yield self.remaining

    def on_mount(self):
        self.draw()
        self.tick()
        self.set_interval(1, self.tick)
        self.focus()

    def tick(self):
        self.remaining.update(
            f"↑↓ or number: select · Enter: confirm · denied if not answered within {duration(max(0, self.deadline - time.monotonic()))}")

    def draw(self):
        for c in self.query(Choice):
            c.set_class(c.index == self.selected, "selected")
            c.update(("› " if c.index == self.selected else "  ") + c.label)

    def _on_key(self, event: events.Key):
        key, now = event.key, time.monotonic()
        if not (event.is_printable or key in ("enter", "escape", "up", "down", "tab", "backspace")):
            return
        event.stop()
        event.prevent_default()
        if now < self.quiet_until:
            self.quiet_until = now + 1
            return
        n = len(self.choices)
        if key == "escape":
            self.answer(n - 1)
        elif key == "enter":
            if self.selected is not None:
                self.answer(self.selected)
        elif key in ("down", "tab"):
            self.selected = 0 if self.selected is None else (self.selected + 1) % n
        elif key == "up":
            self.selected = n - 1 if self.selected is None else (self.selected - 1) % n
        else:
            self.selected = next((i for i, c in enumerate(self.choices) if c[1] == event.character), None)
        self.draw()

    def answer(self, index: int):
        self.app.answer_question(self.number, self.choices[index][0])


class OpenComa(App):
    TITLE = "OpenComa"
    ENABLE_COMMAND_PALETTE = False
    BINDINGS = [Binding("ctrl+q", "quit", priority=True), Binding("ctrl+o", "toggle_blocks", priority=True),
                Binding("escape", "escape"), Binding("pageup", "scroll_feed(-1)", priority=True),
                Binding("pagedown", "scroll_feed(1)", priority=True)]
    CSS = """
    Screen { background: $background; align: center top; }
    #column { width: 100%; max-width: 120; height: 100%; }
    .empty #feed { height: 45%; align: center bottom; }
    #feed { height: 1fr; padding: 1 2 0 2; scrollbar-size-vertical: 1; scrollbar-color: $panel;
            scrollbar-background: $background; }
    #welcome { height: auto; margin-bottom: 1; align-horizontal: center; }
    .mascot { width: 13; height: 4; margin-bottom: 1; color: $primary; }  /* body exactly centered, z's on the right */
    #intro { width: 100%; height: auto; text-align: center; color: $text-muted; }
    .block { height: auto; margin-bottom: 1; }
    .block Horizontal { height: auto; }
    .icon { width: 2; color: $text-muted; }
    .body { width: 1fr; height: auto; }
    .output, .output .icon { color: $text-muted; }
    .output { padding-left: 2; }
    .task { background: $surface; border-left: outer $primary; padding: 0 1; }
    .task .icon { color: $primary; }
    .command > Horizontal > .body { color: $secondary; }
    .ok > Horizontal > .icon, .success .icon { color: $success; }
    .ok > .output > .icon { color: $text-muted; }
    .failed > Horizontal > .icon, .error .icon, .error .body { color: $error; }
    .warning .icon, .warning .body { color: $warning; }
    .info .body { color: $text-muted; }
    #progress { height: 1; margin: 0 2; color: $primary; display: none; }
    #menu { height: auto; max-height: 9; margin: 0 2; border: none; background: $surface; display: none;
            scrollbar-size-vertical: 1; }
    #box { height: auto; margin: 0 1; border: round $panel; padding: 0 1; }
    #box:focus-within { border: round $primary; }
    #mark { width: 2; color: $primary; text-style: bold; }
    #prompt { height: auto; min-height: 1; max-height: 8; border: none; padding: 0; background: $background; }
    #prompt:focus { border: none; }
    #files { height: auto; margin: 0 2; color: $secondary; display: none; }
    #footer { height: 1; margin: 0 2; color: $text-muted; }
    #footer_left { width: 1fr; height: 1; text-wrap: nowrap; text-overflow: ellipsis; }
    #footer_right { width: auto; height: 1; }
    PermissionPanel { height: auto; margin: 0 1; border: round $warning; padding: 0 1; }
    PermissionPanel .heading { text-style: bold; }
    #site { color: $warning; text-style: bold; margin: 0 0 1 2; }
    .choice:hover { background: $panel; }
    .selected { color: $warning; text-style: bold; }
    #remaining { color: $text-muted; margin-top: 1; }
    """

    def __init__(self, root: Path = ROOT, make_process=Process):
        super().__init__()
        self.root, self.make_process = root, make_process
        self.process = None
        self.question: PermissionPanel | None = None
        self.command_block: Block | None = None  # the command whose output is awaited
        self.done: dict | None = None
        self.last_folder: Path | None = None
        self.files: list[str] = []
        self.previous = ""
        self.menu_kind: str | None = None
        self.menu_data: list = []
        self.phase, self.steps, self.cost, self.started, self.limits = "", 0, 0.0, 0.0, {}
        self.cancelling = self.quitting = self.all_expanded = False
        self.last_press = ("", 0.0)

    def compose(self) -> ComposeResult:
        # On a wide screen everything stays in the middle column; with no conversation ("empty") the input box is mid-screen.
        with Vertical(id="column", classes="empty"):
            with VerticalScroll(id="feed", can_focus=False):
                with Vertical(id="welcome"):
                    yield Mascot()
                    yield plain(id="intro")
            yield plain(id="progress")
            yield plain(id="files")
            with Horizontal(id="box"):
                yield plain("›", "mark")
                yield Prompt(id="prompt", compact=True, highlight_cursor_line=False, placeholder="What should I do?  ( / for commands )")
            menu = OptionList(id="menu", markup=False, compact=True)
            menu.can_focus = False
            yield menu
            with Horizontal(id="footer"):
                yield plain(id="footer_left")
                yield plain("Ctrl+O expand/collapse · Ctrl+Q quit", "footer_right")

    def on_mount(self):
        self.register_theme(THEME)
        self.theme = "coma"
        self.prompt = self.query_one(Prompt)
        self.feed = self.query_one("#feed")
        self.feed.anchor()
        try:
            model = json.loads((self.root / "service" / "settings.json").read_text("utf-8-sig"))["model"]
        except (OSError, ValueError, KeyError, TypeError):
            model = "unknown model"
        self.query_one("#footer_left", Static).update(f"{clean(model).split('/')[-1]} · VM without a network adapter")
        self.show_welcome()
        self.prompt.focus()
        self.set_interval(1, self.tick)
        self.set_interval(0.1, self.read_events)

    def on_click(self):
        (self.question or self.prompt).focus()

    # --- Feed ---

    def add(self, kind: str, text, icon: str = "●", max_lines: int = 0) -> Block:
        block = Block(kind, clean(text), icon, max_lines)
        block.expanded = self.all_expanded
        self.query_one("#column").remove_class("empty")
        self.feed.mount(block)
        blocks = self.feed.query(Block)
        if len(blocks) > MAX_BLOCKS:
            blocks.first().remove()
        return block

    def show_welcome(self):
        lines = [Content.styled("OpenComa", "bold $foreground"), Content("Waiting in a coma. Write a task to wake it up.")]
        for name, description, fix in records.status(self.root):
            if fix:
                lines.append(Content.styled(f"✗ {name}: {clean(description)} → /{fix}", "$warning"))
        self.query_one("#intro", Static).update(Content("\n").join(lines))

    def action_toggle_blocks(self):
        self.all_expanded = not self.all_expanded
        for block in self.query(Block):
            block.set_expanded(self.all_expanded)

    def action_scroll_feed(self, direction: int):
        if direction < 0:
            self.feed.release_anchor()  # new lines must not pull the view down while reading
            self.feed.scroll_page_up(animate=False)
        else:
            self.feed.scroll_page_down(animate=False)

    # --- Input and command menu ---

    def on_text_area_changed(self):
        text = self.prompt.text
        if text.startswith("/") and not re.search(r"\s", text):
            self.open_menu("command", [(name, f"/{name:<10} {d}") for name, d in COMMANDS.items() if name.startswith(text[1:].lower())])
        elif self.menu_kind == "command" or text:
            self.close_menu()

    def open_menu(self, kind: str, items: list[tuple]):
        if not items:
            self.close_menu()
            return
        menu = self.query_one("#menu", OptionList)
        self.menu_kind, self.menu_data = kind, [data for data, _ in items]
        menu.clear_options()
        menu.add_options([Content(label) for _, label in items])
        menu.highlighted = 0
        menu.display = True

    def close_menu(self):
        self.menu_kind = None
        self.query_one("#menu").display = False

    def move_menu(self, direction: int):
        menu = self.query_one("#menu", OptionList)
        menu.highlighted = ((menu.highlighted or 0) + direction) % len(self.menu_data)

    def complete_menu(self):
        if self.menu_kind == "command":
            self.prompt.write(f"/{self.menu_data[self.query_one('#menu', OptionList).highlighted or 0]} ")

    def on_option_list_option_selected(self, event: OptionList.OptionSelected):
        self.pick_from_menu(event.option_index)

    def pick_from_menu(self, index: int):
        kind, data = self.menu_kind, self.menu_data[index]
        self.close_menu()
        if kind == "history":
            self.show_past_task(data)
        elif data == "file":
            self.prompt.write("/file ")
        else:
            self.prompt.write("")
            self.run_command(data)

    def submit(self):
        if self.menu_kind:
            self.pick_from_menu(self.query_one("#menu", OptionList).highlighted or 0)
            return
        text = self.prompt.text.strip()
        if not text:
            return
        if text.startswith("/"):
            name, _, arg = text[1:].partition(" ")
            if name.lower() in COMMANDS:
                self.prompt.write("")
                self.run_command(name.lower(), arg.strip())
            else:
                self.notify(f"Unknown command: /{clean(name)[:40]}", severity="error", markup=False)
        elif self.process:
            self.notify("A task is running. Press Enter again when it ends.", severity="warning")
        else:
            self.start_task(text)

    def run_command(self, name: str, arg: str = ""):
        try:
            if name == "file":
                self.add_file(arg)
            elif name == "history":
                self.open_history()
            elif name == "folder":
                if self.last_folder:
                    records.open_folder(self.last_folder)
                else:
                    self.notify("Run a task first or pick one with /history.")
            elif name == "screen":
                records.watch_screen()
            elif name == "status":
                self.show_status()
            elif name == "rules":
                records.edit_rules(self.root)
                self.notify("After saving, check them with /status.")
            elif name in ("key", "install", "build"):
                records.new_window(self.root, name)
                self.notify("Opened in a new window.")
            elif name == "clear":
                self.feed.query(Block).remove()
                self.query_one("#column").set_class(self.process is None, "empty")
                if not self.process:
                    self.query_one(Mascot).set_mood("asleep")
                self.command_block = None
                self.files = []
                self.show_files()
                self.show_welcome()
            elif name == "cancel":
                if self.process:
                    self.cancel_task()
                else:
                    self.notify("No task is running.")
            elif name == "help":
                self.add("info", HELP, "?")
            elif name == "quit":
                self.request_quit()
        except (OSError, AttributeError) as e:
            self.notify(str(e), severity="error", markup=False)

    def add_file(self, path: str):
        path = path.strip().strip('"')
        if not path:
            self.notify(r"Example: /file C:\data.csv")
        elif not os.path.exists(path):
            self.notify(f"Not found: {clean(path)}", severity="error", markup=False)
        else:
            path = os.path.abspath(path)
            if path not in self.files:
                self.files.append(path)
            self.show_files()

    def show_files(self):
        row = self.query_one("#files", Static)
        row.display = bool(self.files)
        row.update("Added: " + ", ".join(clean(Path(f).name or f) for f in self.files) + "  (/clear removes them)")

    def show_status(self):
        l = records.limits(self.root)
        lines = [f"{'✗' if fix else '✓'} {name}: {d}" + (f" → /{fix}" if fix else "") for name, d, fix in records.status(self.root)]
        self.add("info", "\n".join(lines) + f"\nLimits: {l.get('time_min', '?')} min, {l.get('steps', '?')} steps, "
                 f"${l.get('cost_usd', '?')}, output {l.get('output_mb', '?')} MB")
        self.show_welcome()

    def open_history(self):
        items = []
        for folder in records.history(self.root, 50):
            r = records.read_result(folder)
            items.append((folder, f"{records.date(folder.name)}  {records.code_meaning(r.code)}  {records.first_line(folder)[:80]}"))
        if items:
            self.open_menu("history", items)
        else:
            self.notify("No tasks yet.")

    def show_past_task(self, folder: Path):
        self.add("task", records.first_line(folder), "›")
        r = records.read_result(folder)
        self.show_result(folder, r.code, r.text, f"{r.steps} steps · ${r.cost}" if r.steps else "")

    # --- Task ---

    def start_task(self, task: str):
        missing = [f"✗ {name}: {d} → /{fix}" for name, d, fix in records.status(self.root) if fix]
        missing += [f"✗ File not found: {f}" for f in self.files if not os.path.exists(f)]
        if missing:
            self.add("warning", "The task was not started:\n" + "\n".join(missing), "!")
            return
        try:
            self.process = self.make_process(self.root, task, list(self.files))
        except OSError as e:
            self.notify(str(e), severity="error", markup=False)
            return
        files = "".join(f"\n+ {Path(f).name or f}" for f in self.files)
        self.add("task", task + files, "›", max_lines=12)
        self.previous, self.files = task, []
        self.show_files()
        self.prompt.write("")
        self.feed.anchor()
        self.phase, self.steps, self.cost, self.started = "The VM is waking up", 0, 0.0, time.monotonic()
        self.limits = records.limits(self.root)
        self.done = self.command_block = None
        self.cancelling = False
        self.query_one(Mascot).set_mood("working")
        self.tick()

    def tick(self):
        if not self.is_running:  # widgets are removed while closing, the timer may fire once more
            return
        row = self.query_one("#progress", Static)
        row.display = self.process is not None
        if not self.process:
            return
        elapsed, l = time.monotonic() - self.started, self.limits
        face = "o_?" if self.question else "-_-" if int(elapsed) % 5 == 4 else "o_o"
        phase = "Cancelling, the VM is shutting down" if self.cancelling else "Waiting for your permission" if self.question else self.phase
        row.update(f"{face} {phase}… {duration(elapsed)}/{l.get('time_min', '?')} min · step {self.steps}/{l.get('steps', '?')} · "
                   f"${self.cost:.4f}" + ("" if self.question or self.cancelling else " · Esc Esc: cancel"))

    def read_events(self):
        if not self.process or not self.is_running:
            return
        received = []
        while len(received) < 5000:
            try:
                received.append(self.process.events.get_nowait())
            except queue.Empty:
                break
        # A flood of log lines must not freeze the screen: only the last ones are drawn, questions and the result always are.
        lines = [i for i, (kind, v) in enumerate(received) if kind == "text" or kind == "event" and v["event"] in ("log", "net")]
        skipped = set(lines[:-60])
        if skipped:
            self.add("info", f"{len(skipped)} lines skipped; all of them are in log.txt in the task folder.", "…")
        for i, (kind, data) in enumerate(received):
            if i in skipped:
                continue
            if kind == "text":
                if data.strip():
                    self.add("info", data, " ")
            elif kind == "end":
                self.finish(data)
                return
            else:
                self.handle(data)

    def handle(self, e: dict):
        name = e["event"]
        if name == "ready":
            self.phase = "Working"
        elif name == "log":
            self.show_log(str(e.get("text", "")))
        elif name == "net":
            parts = str(e.get("text", "")).split(maxsplit=2)
            if len(parts) > 1 and parts[0] == "block":
                self.add("warning", f"Blocked: {parts[1]} {parts[2] if len(parts) > 2 else ''}", "⊘")
        elif name == "status":
            self.steps, self.cost = e.get("steps", 0), float(e.get("cost", 0))
        elif name == "permission":
            self.close_question()
            self.close_menu()
            self.question = PermissionPanel(e["id"], e["site"], e.get("always") is True, e.get("timeout_s", 0))
            self.query_one("#box").display = False
            self.query_one("#column").mount(self.question, before="#box")
            self.query_one(Mascot).set_mood("asking")
            self.bell()
        elif name == "permission_done":
            if self.question and self.question.number == e.get("id"):
                self.add("warning", f"Permission · {self.question.site}: {e.get('result', '')}", "?")
                self.close_question()
        elif name == "done":
            self.done = e
        elif name == "error":
            self.add("error", e.get("text", ""), "✗")
        self.tick()

    def show_log(self, text: str):
        # The service's permission lines also arrive as events; they are not shown twice.
        if text.startswith("? PERMISSION: ") or self.question and text.startswith(f"? {self.question.site}: "):
            return
        if text.startswith("$ "):
            self.command_block = self.add("command", text[2:], max_lines=3)
        elif self.command_block:
            self.command_block.set_output(clean(text))
            self.command_block = None
        elif text.strip():
            self.add("agent", text.strip())

    def answer_question(self, number: int, answer: str):
        if self.question and self.question.number == number and self.process:
            self.process.answer(number, answer)  # the service's permission_done event closes the panel

    def close_question(self):
        if self.question:
            self.question.remove()
            self.question = None
            self.query_one("#box").display = True
            self.prompt.focus()
            self.query_one(Mascot).set_mood("working")

    def finish(self, code: int):
        self.close_question()
        if self.quitting:
            self.exit()
            return
        folder, done = self.process.folder(), self.done or {}
        self.process = self.command_block = None
        details = f"{self.steps} steps · ${self.cost:.4f} · {duration(time.monotonic() - self.started)}"
        self.show_result(folder, code, str(done.get("result") or ""), details)
        self.query_one(Mascot).set_mood(mascot_mood(code))
        self.tick()
        self.bell()

    def show_result(self, folder: Path | None, code: int | None, text: str, details: str):
        self.last_folder = folder or self.last_folder
        if text.strip():
            self.add("result", text.strip()[:100_000])
        summary = records.code_meaning(code) + (f" (code {code})" if code else "") + (f" · {details}" if details else "")
        names = records.outputs(folder) if folder else []
        if names:
            summary += "\nFiles: " + ", ".join(names) + "  → /folder"
        self.add("success" if code == 0 else "warning" if code in (None, 6, 9) else "error", summary, "✓" if code == 0 else "✗", max_lines=6)

    # --- Cancelling and quitting ---

    def pressed_twice(self, action: str, warning: str) -> bool:
        """Warns on the first press, returns True on the second one within three seconds."""
        now = time.monotonic()
        twice = self.last_press[0] == action and now - self.last_press[1] < 3
        self.last_press = ("", 0.0) if twice else (action, now)
        if not twice:
            self.notify(warning, timeout=3)
        return twice

    def cancel_task(self):
        if self.process and not self.cancelling:
            self.cancelling = True
            self.process.cancel()
            self.tick()

    def action_escape(self):
        if self.menu_kind:
            self.close_menu()
        elif self.process and not self.cancelling and self.pressed_twice("cancel", "Press Esc again to cancel the task."):
            self.cancel_task()

    def action_help_quit(self):
        """Ctrl+C: Textual copies if text is selected, otherwise it ends up here."""
        if self.process:
            if not self.cancelling and self.pressed_twice("cancel", "Press Ctrl+C again to cancel the task."):
                self.cancel_task()
        elif self.pressed_twice("quit", "Press Ctrl+C again to quit."):
            self.exit()

    async def action_quit(self):
        self.request_quit()

    def request_quit(self):
        if not self.process:
            self.exit()
        elif self.quitting:
            if self.pressed_twice("leave", "The VM is shutting down. Press again to quit without waiting."):
                self.exit()
        elif self.pressed_twice("quit", "A task is running. Press again to cancel it and quit."):
            self.quitting = True
            self.cancel_task()


if __name__ == "__main__":
    app = OpenComa()
    app.run()
    sys.exit(app.return_code or 0)
