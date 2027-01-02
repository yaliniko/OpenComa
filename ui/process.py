"""Starts run.ps1 in the background, reads its events, sends answers.

Only {"event": ...} lines on stdout are events; the service writes those itself. Every other line is plain
log text and triggers nothing. Text from the VM only ever arrives inside an event."""
import json
import os
import queue
import subprocess
import tempfile
import threading
import unicodedata
import uuid
from pathlib import Path

# Full paths, so that program names are not looked up on the search path.
SYSTEM32 = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
POWERSHELL = str(SYSTEM32 / "WindowsPowerShell" / "v1.0" / "powershell.exe")
# One administrator helper (vm/control.ps1) serves all tasks of this program; it exits together with it.
PIPE = f"opencoma-{uuid.uuid4().hex}"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
DIRECTION_CHARACTERS = {0x061C, 0x200E, 0x200F, *range(0x202A, 0x202F), *range(0x2066, 0x206A)}


def clean(text) -> str:
    """Drops characters that could drive the screen or change the reading direction of the text."""
    return "".join(c for c in str(text)
                   if c in "\n\t" or (unicodedata.category(c) != "Cc" and ord(c) not in DIRECTION_CHARACTERS))


def helper_running() -> bool:
    return PIPE in os.listdir("\\\\.\\pipe\\")


def parse_line(line: str, stdout: bool):
    """("event", dict) or ("text", line)."""
    if stdout and line.startswith("{"):
        try:
            data = json.loads(line)
        except (ValueError, RecursionError):
            data = None
        if isinstance(data, dict) and isinstance(data.get("event"), str):
            return "event", data
    return "text", line


class Process:
    """A single task. The `events` queue receives ("event", ...), ("text", ...) and finally ("end", exit code)."""

    def __init__(self, root: Path, task: str, files: list[str]):
        self.events = queue.Queue()
        self.tasks = root / "tasks"
        self.before = self._folders()
        self.task = task
        # The task text and the paths do not go through the command line.
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".json", delete=False) as f:
            json.dump({"task": task, "files": files}, f, ensure_ascii=False)
        self.request = f.name
        try:
            self.p = subprocess.Popen(
                [POWERSHELL, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                 "-File", str(root / "run.ps1"), "-RequestFile", self.request,
                 "-Pipe", PIPE, "-Owner", str(os.getpid()), *(["-HelperRunning"] if helper_running() else [])],
                cwd=root, env={**os.environ, "OPENCOMA_JSON": "1"}, creationflags=NO_WINDOW,
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        except OSError:
            os.remove(self.request)
            raise
        self.readers = [threading.Thread(target=self._read, args=a, daemon=True)
                        for a in ((self.p.stdout, True), (self.p.stderr, False))]
        for t in self.readers:
            t.start()
        threading.Thread(target=self._wait, daemon=True).start()

    def _read(self, stream, stdout):
        for raw in iter(stream.readline, b""):
            line = raw.decode("utf-8", "replace").rstrip("\r\n").lstrip("\ufeff")
            self.events.put(parse_line(line, stdout))

    def _wait(self):
        code = self.p.wait()
        for t in self.readers:
            t.join(2)
        try:
            self.p.stdin.close()  # so that an unsent answer does not print an error on exit
        except OSError:
            pass
        try:
            os.remove(self.request)
        except OSError:
            pass
        self.events.put(("end", code))

    def _folders(self):
        return {p for p in self.tasks.iterdir() if p.is_dir()} if self.tasks.is_dir() else set()

    def folder(self) -> Path | None:
        """The folder created for this task."""
        for p in sorted(self._folders() - self.before, reverse=True):
            try:
                text = (p / "task.txt").read_text("utf-8-sig", "replace")
            except OSError:
                continue
            if text.split() == self.task.split():
                return p
        return None

    def _send(self, message):
        try:
            self.p.stdin.write(json.dumps(message).encode() + b"\n")
            self.p.stdin.flush()
        except (OSError, ValueError):
            pass  # the process has ended

    def answer(self, question: int, answer: str):
        self._send({"id": question, "answer": answer})

    def cancel(self):
        self._send({"cancel": True})
