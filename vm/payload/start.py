#!/usr/bin/env python3
"""When the VM boots, gets the task and the current agent code from the host and runs it. Reports code 8 if the agent crashes."""
import json
import os
import socket
import subprocess
import sys
import time


def host(message, timeout=120):
    deadline = time.monotonic() + timeout
    while True:
        try:
            with socket.socket(socket.AF_VSOCK, socket.SOCK_STREAM) as s:
                s.settimeout(10)
                s.connect((socket.VMADDR_CID_HOST, 5001))
                s.sendall(json.dumps(message).encode() + b"\n")
                with s.makefile("rb") as f:
                    return json.loads(f.readline())
        except (OSError, ValueError) as e:
            if time.monotonic() >= deadline:
                sys.exit(f"Could not reach the host: {e}")
            time.sleep(1)


received = host({"type": "get_task"})
folder = os.path.expanduser("~/work")
os.makedirs(folder, exist_ok=True)
p = subprocess.run([sys.executable, "-c", received["agent"]], input=received["task"], text=True,
                   cwd=folder, stderr=subprocess.PIPE, errors="replace")
if p.returncode:
    print(p.stderr, file=sys.stderr)
    host({"type": "done", "code": 8, "result": "The agent crashed:\n" + p.stderr[-2000:]}, 10)
