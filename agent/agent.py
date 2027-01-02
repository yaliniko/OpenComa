#!/usr/bin/env python3
"""The agent that runs inside the VM: model loop, internet forwarder and file exchange.

It comes from the host for every task, so changing it does not require reinstalling the VM."""
import json
import os
import platform
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import urllib.parse

PORT = 5001
PROXY_PORT = 3128
PROXY = f"http://127.0.0.1:{PROXY_PORT}"
OUTPUT_LIMIT = 12000

INSTRUCTIONS = """You are an agent working in an isolated Debian 13 (XFCE desktop) virtual machine on the user's computer.
- Do the task with the `terminal` tool. You can use sudo without a password.
- The internet is reachable only through the HTTP proxy (http_proxy is set). apt, pip, curl and git over https work; ping, ssh and the home network do not.
- A "[host: ...]" note in a command result means the host refused the connection. If it says permission is needed, call the `request_permission` tool first and run the command again once it is allowed; if it is not allowed, try another way. If it says the site is denied, do not try to get around it.
- curl, git, jq, ripgrep, python3-venv and Google Chrome are installed. Install other packages with `sudo apt-get install -y package`. Use a virtual environment for pip.
- The files the user gave you are in the `input/` folder. Put the files you deliver in the `output/` folder; nothing else reaches the user.
- Do not open interactive programs. Apart from site permissions you cannot ask questions; pick the reasonable option and continue.
- Verify the result with a command before finishing.
- When the work is done, or it is certain that it cannot be done, call the `finish` tool. Do not call something successful if you have not verified it.
- Write to the user in the language of the task."""

TOOLS = [
    {"type": "function", "function": {
        "name": "terminal",
        "description": "Runs a Bash command and returns its output and exit code. Every call is a new shell.",
        "parameters": {"type": "object", "required": ["command"], "properties": {
            "command": {"type": "string"},
            "timeout_s": {"type": "integer", "description": "Timeout in seconds, 60 by default, at most 600"}}}}},
    {"type": "function", "function": {
        "name": "request_permission",
        "description": "Asks the user for permission for a site the proxy answered with 428. The answer may take minutes.",
        "parameters": {"type": "object", "required": ["site"], "properties": {
            "site": {"type": "string", "description": "Only the domain name, for example: api.site.com"}}}}},
    {"type": "function", "function": {
        "name": "finish",
        "description": "Ends the task.",
        "parameters": {"type": "object", "required": ["success", "result"], "properties": {
            "success": {"type": "boolean"},
            "permission_needed": {"type": "boolean", "description": "true if the work is unfinished because the user did not answer a permission question"},
            "result": {"type": "string", "description": "A short result to show to the user"}}}}},
]


def connect():
    s = socket.socket(socket.AF_VSOCK, socket.SOCK_STREAM)
    try:
        s.connect((socket.VMADDR_CID_HOST, PORT))
    except OSError:
        s.close()
        raise
    return s


def read_line(f):
    line = f.readline()
    if not line:
        raise ConnectionError("The host rejected the message.")
    return json.loads(line)


def host(message):
    with connect() as s, s.makefile("rb") as f:
        s.sendall(json.dumps(message).encode() + b"\n")
        return read_line(f)


def receive_input():
    with connect() as s, s.makefile("rb") as f:
        s.sendall(b'{"type": "input"}\n')
        for d in read_line(f)["files"]:
            path = os.path.join("input", d["name"])
            os.makedirs(os.path.dirname(path), exist_ok=True)
            remaining = d["size"]
            with open(path, "wb") as target:
                while remaining:
                    chunk = f.read(min(remaining, 1 << 20))
                    if not chunk:
                        raise ConnectionError(f"{d['name']} arrived incomplete")
                    target.write(chunk)
                    remaining -= len(chunk)


def send_output():
    """Returns a note to show to the user about files that could not be delivered."""
    files = []
    for folder, _, names in os.walk("output"):
        for name in names:
            path = os.path.join(folder, name)
            if os.path.isfile(path) and not os.path.islink(path):
                files.append((path, os.path.getsize(path)))
    if not files:
        return ""
    listing = [{"name": os.path.relpath(p, "output"), "size": n} for p, n in files]
    with connect() as s, s.makefile("rb") as f:
        s.sendall(json.dumps({"type": "output", "files": listing}).encode() + b"\n")
        for path, size in files:
            with open(path, "rb") as source:
                if size and s.sendfile(source, count=size) != size:
                    raise OSError(f"{path} changed while being sent")
        skipped = read_line(f)["skipped"]
    return f"\n\nFiles not delivered because their names are not valid on Windows: {', '.join(skipped)}" if skipped else ""


REFUSAL = re.compile(rb"HTTP/1\.1 4\d\d [^\r]*\r\nX-OpenComa: (ask|deny) ([\w.-]+)\r\n")
refusals = {}  # names the host refused during the last command: name -> decision


def forward(source, target, from_host=False):
    try:
        while chunk := source.recv(65536):
            if from_host:
                from_host = False
                if (m := REFUSAL.match(chunk)) and len(refusals) < 20:
                    refusals[m[2].decode()] = m[1].decode()
            target.sendall(chunk)
        target.shutdown(socket.SHUT_WR)
    except OSError:
        for s in (source, target):
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass


def proxy_connection(client):
    try:
        with client, connect() as h:
            h.sendall(b'{"type": "net"}\n')
            t = threading.Thread(target=forward, args=(client, h), daemon=True)
            t.start()
            forward(h, client, from_host=True)
            t.join()
    except OSError:
        pass


def start_proxy():
    """The HTTP proxy at 127.0.0.1:3128; carries every connection to the host as is, the host decides."""
    listener = socket.create_server(("127.0.0.1", PROXY_PORT), backlog=64)

    def loop():
        while True:
            client, _ = listener.accept()
            threading.Thread(target=proxy_connection, args=(client,), daemon=True).start()

    threading.Thread(target=loop, daemon=True).start()
    for name in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY"):
        os.environ[name] = PROXY
    os.environ["no_proxy"] = os.environ["NO_PROXY"] = "localhost,127.0.0.1"


def prepare_system():
    """Writes the apt sources and the proxy setting under sudo. Runs only in the agent's own VM."""
    if socket.gethostname() != "agent-vm":
        return
    repo = "http://deb.debian.org"
    release = platform.freedesktop_os_release()["VERSION_CODENAME"]
    files = {
        "/etc/apt/apt.conf.d/90agent": f'Acquire::http::Proxy "{PROXY}";\nAcquire::https::Proxy "{PROXY}";\n'
                                       'Acquire::http::Pipeline-Depth "0";\nAPT::Get::Assume-Yes "true";\n',
        "/etc/apt/sources.list": f"deb {repo}/debian {release} main\ndeb {repo}/debian {release}-updates main\n"
                                 f"deb {repo}/debian-security {release}-security main\n",
        "/etc/sudoers.d/agent-proxy": 'Defaults env_keep += "http_proxy https_proxy HTTP_PROXY HTTPS_PROXY no_proxy NO_PROXY"\n',
    }
    for path, content in files.items():
        subprocess.run(["sudo", "tee", path], input=content, text=True, stdout=subprocess.DEVNULL, check=True)
    os.environ["DEBIAN_FRONTEND"] = "noninteractive"


def log(text):
    host({"type": "log", "text": text})


def terminal(command, timeout_s=60):
    timeout = max(1, min(int(timeout_s), 600))
    refusals.clear()
    # The output goes to a file: a process left in the background cannot keep a pipe open and block the agent.
    with tempfile.TemporaryFile() as output:
        p = subprocess.Popen(["bash", "-c", command], stdin=subprocess.DEVNULL, stdout=output,
                             stderr=subprocess.STDOUT, start_new_session=True)
        try:
            status = f"exit code: {p.wait(timeout)}"
        except subprocess.TimeoutExpired:
            os.killpg(p.pid, signal.SIGKILL)
            p.wait()
            status = f"not finished in {timeout} seconds, stopped"
        size = output.seek(0, os.SEEK_END)
        output.seek(0)
        if size <= OUTPUT_LIMIT:
            text = output.read().decode(errors="replace")
        else:
            head = output.read(OUTPUT_LIMIT // 2).decode(errors="replace")
            output.seek(-(OUTPUT_LIMIT // 2), os.SEEK_END)
            text = f"{head}\n... {size - OUTPUT_LIMIT} bytes skipped ...\n{output.read().decode(errors='replace')}"
    notes = {"ask": "needs the user's permission. This is not a connection error; call the request_permission tool, then repeat the command",
             "deny": "is denied by the host. Do not try to get around it"}
    extras = [f"\n[host: {name} {notes[decision]}.]" for name, decision in list(refusals.items())]
    return f"{text}\n[{status}]{''.join(extras)}"


def request_permission(site):
    # The model sometimes gives the whole address.
    name = urllib.parse.urlsplit(site if "//" in site else "//" + site).hostname
    return host({"type": "permission", "site": name or site})


def work(task):
    """Returns (code, result)."""
    messages = [{"role": "system", "content": INSTRUCTIONS}, {"role": "user", "content": task}]
    without_tool = 0
    while True:
        r = host({"type": "model", "messages": messages, "tools": TOOLS})
        if not r["ok"]:
            return r["code"], r["error"]
        content, calls = r.get("content") or "", r.get("tool_calls") or []
        answer = {"role": "assistant", "content": content}
        if calls:
            answer["tool_calls"] = calls
        messages.append(answer)
        if content.strip():
            log(content.strip())

        if not calls:
            without_tool += 1
            if without_tool == 3:
                return 5, "The model stopped without calling a tool. Its last answer: " + content
            messages.append({"role": "user", "content": "Call a tool. If the work is done, use the `finish` tool."})
            continue
        without_tool = 0

        for call in calls:
            name = call["function"]["name"]
            try:
                args = json.loads(call["function"]["arguments"] or "{}")
                if name == "finish":
                    code = 0 if args["success"] is True else 6 if args.get("permission_needed") is True else 5
                    return code, str(args["result"])
                if name == "terminal":
                    log("$ " + args["command"])
                    result = terminal(**args)
                    log(result[-1500:])
                elif name == "request_permission":
                    result = json.dumps(request_permission(**args), ensure_ascii=False)
                else:
                    raise ValueError(f"unknown tool: {name}")
            except (ValueError, TypeError, KeyError) as e:
                result = f"Invalid tool call: {e!r}"
                log(result)
            messages.append({"role": "tool", "tool_call_id": call["id"], "content": result})


def main(run):
    """run(task) -> (code, result)"""
    task = sys.stdin.read()
    for folder in ("input", "output"):  # left over from the previous task
        shutil.rmtree(folder, ignore_errors=True)
        if os.path.exists(folder):  # the agent may have left root files with sudo
            subprocess.run(["sudo", "-n", "rm", "-rf", folder], check=True)
        os.makedirs(folder)
    start_proxy()
    prepare_system()
    receive_input()
    code, result = run(task)
    try:
        result += send_output()
    except (OSError, ValueError) as e:
        code, result = code or 5, f"{result}\n\nCould not deliver the output files: {e}"
    # Only the host gives 7; if a limit was reached it applies that code itself.
    host({"type": "done", "code": 5 if code == 7 else code, "result": result})


if __name__ == "__main__":
    main(work)
