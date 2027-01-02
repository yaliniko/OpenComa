"""What the UI reads from disk (rules, past tasks) and the windows it opens.

The API key is not read here; only whether its file exists is checked."""
import json
import os
import re
import subprocess
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from process import NO_WINDOW, POWERSHELL, SYSTEM32, clean

CODES = {0: "Done", 1: "Could not start", 5: "Failed", 6: "No answer to a permission question", 7: "Limit reached",
         8: "The VM or the agent crashed", 9: "Cancelled"}
LAST_LINE = re.compile(r"Exit code: (\d+) \| (?:steps: (\d+) \| cost: \$([\d.]+)|.*)")


def code_meaning(code) -> str:
    return "Not finished" if code is None else CODES.get(code, "Unknown error")


def service_path(root: Path) -> Path:
    return root / "service" / "target" / "release" / "service.exe"


def rules_error(root: Path) -> str | None:
    """Checks the rules with the same program that the tasks use."""
    env = {k: v for k, v in os.environ.items() if k != "OPENCOMA_JSON"}
    try:
        r = subprocess.run([str(service_path(root)), str(root / "rules.json")], capture_output=True,
                           env=env, timeout=20, creationflags=NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired) as e:
        return clean(e)
    return clean(r.stderr.decode("utf-8", "replace").strip()) or f"code {r.returncode}" if r.returncode else None


def status(root: Path) -> list[tuple[str, str, str | None]]:
    """A list of (name, description, command that fixes it); the command is None when nothing is missing."""
    key = (root / "secrets" / "api-key.txt").is_file()
    built = service_path(root).is_file()
    error = rules_error(root) if built else None
    return [
        ("API key", "saved" if key else "not saved", None if key else "key"),
        ("Service", "built" if built else "not built", None if built else "build"),
        ("Rules", error or ("valid" if built else "will be checked once the service is built"), "rules" if error else None),
    ]


def rules_text(root: Path) -> str:
    try:
        return clean((root / "rules.json").read_text("utf-8-sig", "replace"))
    except OSError as e:
        return clean(e)


def limits(root: Path) -> dict:
    try:
        v = json.loads(rules_text(root))["limits"]
        return v if isinstance(v, dict) else {}
    except (ValueError, KeyError, TypeError):
        return {}


@dataclass
class Result:
    text: str
    code: int | None = None
    steps: str | None = None
    cost: str | None = None


def read_result(folder: Path) -> Result:
    try:
        text = (folder / "result.txt").read_text("utf-8-sig", "replace")
    except OSError:
        return Result("There is no result file: the task was interrupted or is still running.")
    # The result text comes from the VM; only the last line, written by the service, is trusted.
    body, _, last = text.rstrip("\r\n").rpartition("\n")
    m = LAST_LINE.fullmatch(last.rstrip("\r"))
    if not m:
        return Result(clean(text))
    return Result(clean(body).rstrip("\n"), int(m[1]), m[2], m[3])


def first_line(folder: Path) -> str:
    try:
        with open(folder / "task.txt", encoding="utf-8-sig", errors="replace") as f:
            text = clean(f.read(500)).strip()
    except OSError:
        return ""
    return text.split("\n")[0]


def date(name: str) -> str:
    try:
        return datetime.strptime(name, "%Y%m%d-%H%M%S").strftime("%Y-%m-%d %H:%M")
    except ValueError:
        return clean(name)


def history(root: Path, limit: int = 100) -> list[Path]:
    """Task folders, newest first."""
    folder = root / "tasks"
    if not folder.is_dir():
        return []
    return sorted((p for p in folder.iterdir() if p.is_dir()), reverse=True)[:limit]


def outputs(folder: Path, limit: int = 200) -> list[str]:
    output = folder / "output"
    names = []
    for parent, _, files in os.walk(output):
        for name in files:
            names.append(clean((Path(parent) / name).relative_to(output).as_posix()))
            if len(names) == limit:
                return sorted(names) + ["..."]
    return sorted(names)


def new_window(root: Path, which: str):
    """key, install or build: in a new PowerShell window."""
    def quote(path):
        return "'" + str(path).replace("'", "''") + "'"

    command = {"key": f"& {quote(root / 'save-key.ps1')}",
               "install": f"& {quote(root / 'vm' / 'install.ps1')}",
               "build": f"Set-Location -LiteralPath {quote(root / 'service')}; cargo build --release"}[which]
    # With -Command, an `exit` in the script does not close the window and the output stays readable.
    subprocess.Popen([POWERSHELL, "-NoProfile", "-NoExit", "-ExecutionPolicy", "Bypass", "-Command", command],
                     creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0))


def edit_rules(root: Path):
    subprocess.Popen([str(SYSTEM32 / "notepad.exe"), str(root / "rules.json")])


def watch_screen():
    subprocess.Popen([str(SYSTEM32 / "vmconnect.exe"), "localhost", "opencoma"])


def open_folder(folder: Path):
    os.startfile(folder)
