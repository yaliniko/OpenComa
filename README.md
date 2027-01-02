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

Type `opencoma` in any terminal. It asks for administrator permission and opens in a new window; in an administrator terminal it opens in place. The UI is a single screen with a chat layout: write the task in the box at the bottom and press Enter; what the agent does flows above. Every task is independent, the agent does not remember the previous one.

Python 3.12 or newer is required ([python.org](https://www.python.org/downloads/)). On the first start the packages are installed into `ui/.venv` (needs internet); later starts work offline.

| Key | Action |
| --- | --- |
| Enter | Send |
| Ctrl+J | New line |
| `/` | Command menu (`/file`, `/history`, `/folder`, `/screen`, `/status`, `/rules`, `/help`...) |
| ↑ | Bring back the previous task |
| Ctrl+O | Expand or collapse long output |
| PageUp, PageDown | Scroll |
| Esc (twice) | Cancel the running task |
| Ctrl+Q | Quit (twice if a task is running; the task is cancelled) |

To add a file, just paste its path into the box. Permission questions appear in place of the input box. No option is selected at first: pick one with the arrows or its number and press Enter; Esc denies.

A single task can also be run without the UI (administrator PowerShell, in the project folder):

```powershell
.\run.ps1 -Task "Summarize this table" -File C:\data.csv
```

## Files

| Path | Contents |
| --- | --- |
| `cli/` | The `opencoma` command: opens the UI (asks for administrator permission) |
| `ui/` | The UI (Python, Textual). Tests: in the `ui` folder, with the packages installed, `python -m unittest test_ui` |
| `run.ps1` | Runs one task (administrator) |
| `service/` | The Rust service: model calls, limits, internet gateway, file transfer |
| `service/settings.json` | The model and its price |
| `rules.json` | Internet rules, limits, approval timeout |
| `agent/agent.py` | The agent in the VM; sent from the host for every task |
| `tasks/<id>/` | `task.txt`, `input/`, `output/`, `log.txt`, `network.txt`, `result.txt` |
| `vm/install.ps1` | Installs the `opencoma` VM with Debian 13, XFCE and Chrome (administrator) |
| `vm/uninstall.ps1` | Deletes the VM and its disk (administrator) |
| `save-key.ps1` | Encrypts the API key and saves it in the `secrets/` folder |
| `deneme/02-ajan` | The first agent experiment (in Turkish); no longer used |

## Installation

1. Put the [Debian 13.8 netinst ISO](https://cdimage.debian.org/cdimage/archive/13.8.0/amd64/iso-cd/) in the project folder.
2. Run `cargo build --release` in the `service` folder.
3. Save the API key with `save-key.ps1`.
4. Run `vm/install.ps1` in an administrator PowerShell.
5. Run `cargo install --path cli` in the project folder to install the `opencoma` command. Run it again if you move the folder.

The installation has three stages: Debian without internet, XFCE and Chrome through the host, then a check. The model is not used. If the second or third stage is interrupted, the same command continues from that stage. VM: 4 cores, 6 GB RAM, at most 40 GB of disk, US keyboard layout, UTC. To watch it live: `vmconnect localhost opencoma`.

There is no password in the VM: automatic login and passwordless `sudo` are on.

A VM installed by the older Turkish version does not work with this one. Run `vm/uninstall.ps1`, then `vm/install.ps1`.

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
