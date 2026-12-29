

def betik(_gorev):
    """VM kurulurken modelin yerine geçer: host'tan gelen sabit script'i çalıştırır. kur.ps1, ajan.py'nin sonuna ekler."""
    p = subprocess.Popen(["bash", "girdi/calistir.sh"], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT, text=True, errors="replace")
    son = []
    for satir in p.stdout:
        son = (son + [satir])[-15:]
        if satir.startswith("== "):
            gunluk(satir.strip())
    if p.wait():
        return 5, f"Script {p.returncode} koduyla durdu. Son satırlar:\n{''.join(son)}"
    return 0, "Tamam."


ana(betik)
