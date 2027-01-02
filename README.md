# OpenComa

```text
 ▄▄▄▄▄▄▄  z
 █ -_- █ z
 ▀▀▀▀▀▀▀
   ▀▀▀
```

An agent that runs on the user's computer, in a Hyper-V VM without a network adapter. The VM's only connection to the outside world is the Rust service on the host.

```text
agent.py (VM) --hvsocket--> service (host) --> model API
                                           --> internet (except the home network)
                                           --> tasks/<id>/ input, output
```

## Usage

Type `opencoma` in any terminal. It opens in place, with normal rights. Windows asks for administrator permission once, at the first task (see [Administrator rights](#administrator-rights)). The UI is a single screen with a chat layout: write the task in the box at the bottom and press Enter; what the agent does flows above. Every task is independent, the agent does not remember the previous one.

Python 3.12 or newer is required ([python.org](https://www.python.org/downloads/)). On the first start the packages are installed into `ui/.venv` (needs internet); later starts work offline.

| Key | Action |
| --- | --- |
| Enter | Send |
| Ctrl+J | New line |
| `/` | Command menu (`/file`, `/history`, `/folder`, `/screen`, `/status`, `/rules`, `/help`...) |
| ↑ | Bring back the previous task |
| Ctrl+A, Ctrl+X | Select all, cut (in the input box) |
| Ctrl+C | Copy the selected text (select with the mouse); `/copy` copies the last answer |
| Ctrl+V | Paste |
| Right-click | Copy if text is selected in the conversation, otherwise paste |
| Ctrl+O | Expand or collapse long output |
| PageUp, PageDown | Scroll |
| Esc (twice) | Cancel the running task |
| Ctrl+Q | Quit (twice if a task is running; the task is cancelled) |

To add a file, just paste its path into the box. Permission questions appear in place of the input box. No option is selected at first: pick one with the arrows or its number and press Enter; Esc denies.

A single task can also be run without the UI (PowerShell, in the project folder; Windows asks for administrator permission):

```powershell
.\run.ps1 -Task "Summarize this table" -File C:\data.csv
```

## Files

| Path | Contents |
| --- | --- |
| `cli/` | The `opencoma` command: opens the UI |
| `ui/` | The UI (Python, Textual). Tests: in the `ui` folder, with the packages installed, `python -m unittest test_ui` |
| `setup.cmd`, `setup.ps1` | Installs everything |
| `run.ps1` | Runs one task |
| `service/` | The Rust service: model calls, limits, internet gateway, file transfer |
| `service/settings.json` | The model and its price |
| `rules.json` | Internet rules, limits, approval timeout |
| `agent/agent.py` | The agent in the VM; sent from the host for every task |
| `tasks/<id>/` | `task.txt`, `input/`, `output/`, `log.txt`, `network.txt`, `result.txt` |
| `vm/control.ps1` | Starts and stops the VM (administrator, opened by `run.ps1`) |
| `vm/install.ps1` | Installs or deletes the `opencoma` VM with Debian 13, XFCE and Chrome (administrator, opened by `setup.ps1`) |
| `secrets/` | The API key, encrypted for your Windows user |
| `deneme/02-ajan` | The first agent experiment (in Turkish); no longer used |

## Installation

Double-click `setup.cmd`. It lists what it will do, waits for Enter, asks for the API key and does the rest:

- Installs what is missing with winget: Visual Studio C++ Build Tools, Rust, Python.
- Builds the service and installs the `opencoma` command.
- Turns on Hyper-V if it is off. This needs a restart; open `setup.cmd` again afterwards.
- Downloads Debian 13.8 and installs the VM.

It needs Windows 11 Pro, Enterprise or Education, virtualization turned on in the BIOS/UEFI, and 30 GB of free disk space; 16 GB of RAM is recommended. Windows asks for administrator permission on the way. If something fails, open it again: finished parts are skipped. Run it again if you move the folder.

| Command | Action |
| --- | --- |
| `.\setup.cmd -Only Key` | Only saves the API key |
| `.\setup.cmd -Only Build` | Only builds the service and the command |
| `.\setup.cmd -Only Vm` | Only installs or updates the VM |
| `.\setup.cmd -Uninstall` | Deletes the VM and its disk |

The VM installation has three stages: Debian without internet, XFCE and Chrome through the host, then a check. The model is not used. If the second or third stage is interrupted, the setup continues from that stage. VM: 4 cores, 6 GB RAM, at most 40 GB of disk, US keyboard layout, UTC. To watch it live: `vmconnect localhost opencoma`.

There is no password in the VM: automatic login and passwordless `sudo` are on.

A VM installed by the older Turkish version does not work with this one. Run `.\setup.cmd -Uninstall`, then `setup.cmd`.

## Administrator rights

The UI, the Rust service and `run.ps1` run with normal rights. Only `vm/control.ps1` runs as administrator, because Hyper-V requires it:

- It is opened at the first task and closes with the UI, so Windows asks once per session.
- It accepts only `start` and `stop`, only for the `opencoma` VM, and only from your Windows user. If the task is interrupted, it stops the VM.
- `/screen` and `/install` also need administrator rights and ask separately.

The scripts are in a folder your user can write to. A program running under your user could change them before you approve the prompt; this separation does not protect against that.

## Internet rules

These are fixed in code and cannot be changed:

- Only ports 80 and 443, only IPv4.
- The home network, `localhost` and the host's own address are blocked. The decision is based on the IP the name resolves to, and the connection goes to that same IP.

The rest is in `rules.json`. The decision of a rule is `allow`, `ask` or `deny`. When several rules match, deny > ask > allow; when none matches, `default` applies.

| `when` | Covers |
| --- | --- |
| absent | Every site |
| `"domain": ["site.com"]` | `site.com` and its subdomains |
| `"exact_domain": ["site.com"]` | Only `site.com` |
| `"package": ["apt", "pip", "npm"]` | The repositories of that package manager |

- **Strict mode:** Delete the `internet` rule. Every site you have not allowed is asked.
- **Asking:** When the agent requests permission, the question appears in the UI (or in the `run.ps1` window if you used the command line). Without an answer within `approval.timeout_min`, the request is denied; if the work cannot be done without it, the task ends with code 6. The task's time keeps running while it waits.
- **Broken file:** If there is an unknown field or value, the task does not start.
- Every decision is written to `network.txt` with the id of the rule that made it.

A site ban looks at the name: while there is a general `allow`, the agent may reach the same content at another address. Use strict mode if you want a firm boundary.

## Exit codes

| Code | Meaning |
| --- | --- |
| 0 | Done |
| 1 | Could not start |
| 5 | Failed |
| 6 | No answer to a permission question |
| 7 | The time, step or cost limit was reached |
| 8 | The VM or the agent crashed |
| 9 | Cancelled by the user |

## Limits of the protection

This project separates your computer and personal files from the agent. It does not guarantee that files you give to the agent, or accounts you open in the VM, will not leak to the internet.

## License

[Apache 2.0](LICENSE)
