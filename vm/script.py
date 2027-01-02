

def script(_task):
    """Takes the model's place while the VM is being installed: runs a fixed script from the host. install.ps1 appends this to agent.py."""
    p = subprocess.Popen(["bash", "input/run.sh"], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT, text=True, errors="replace")
    last = []
    for line in p.stdout:
        last = (last + [line])[-15:]
        if line.startswith("== "):
            log(line.strip())
    if p.wait():
        return 5, f"The script stopped with code {p.returncode}. Last lines:\n{''.join(last)}"
    return 0, "OK."


main(script)
