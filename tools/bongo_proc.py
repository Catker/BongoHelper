# By Lvv

"""Process discovery helper shared by the analysis probes and the client."""
import subprocess


def find_pid(name: str) -> int:
    out = subprocess.run(["tasklist", "/FI", f"IMAGENAME eq {name}", "/FO", "CSV", "/NH"],
                         capture_output=True, text=True, encoding="gbk", errors="replace",
                         creationflags=subprocess.CREATE_NO_WINDOW).stdout
    for line in out.splitlines():
        parts = [p.strip('"') for p in line.split('","')]
        if len(parts) >= 2 and parts[0].lower() == name.lower():
            return int(parts[1])
    raise LookupError(f"{name} is not running")
