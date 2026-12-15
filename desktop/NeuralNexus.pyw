"""Neural Nexus desktop app (Windows): runs the offline server in-process and shows it in its own app window.

Started by the Start-menu / desktop shortcut that desktop/install.ps1 creates (pythonw.exe, so no console).
Closing the window stops the server. Everything stays on 127.0.0.1; nothing is downloaded.
"""
from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent.parent       # nn-app/
LOG = APP_DIR / "desktop" / "last_run.log"
PROFILE = APP_DIR / "desktop" / ".window-profile"         # separate browser profile: own window, no history mixing

for k, v in {"HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1", "HF_DATASETS_OFFLINE": "1",
             "HF_HUB_DISABLE_TELEMETRY": "1", "DO_NOT_TRACK": "1", "NO_PROXY": "127.0.0.1,localhost",
             "OLLAMA_HOST": "127.0.0.1:11434"}.items():
    os.environ.setdefault(k, v)

log_f = open(LOG, "w", encoding="utf-8", buffering=1)
sys.stdout = sys.stderr = log_f                          # pythonw has no console


def say(msg: str):
    print(time.strftime("%H:%M:%S"), msg, flush=True)


def up(url: str, timeout: float = 1.5) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return r.status == 200
    except Exception:  # noqa: BLE001
        return False


def start_ollama():
    if up("http://127.0.0.1:11434/api/version"):
        say("Ollama already running")
        return
    exe = shutil.which("ollama") or str(Path(os.environ.get("LOCALAPPDATA", "")) / "Programs/Ollama/ollama.exe")
    if not Path(exe).exists():
        say("Ollama not installed: answers will show sources only")
        return
    subprocess.Popen([exe, "serve"], creationflags=subprocess.CREATE_NO_WINDOW,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(30):
        if up("http://127.0.0.1:11434/api/version"):
            say("Ollama started")
            return
        time.sleep(0.5)
    say("Ollama did not answer in 15 s")


def free_port(start: int = 8765) -> int:
    for p in range(start, start + 20):
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", p)) != 0:
                return p
    raise RuntimeError("no free port")


def window_alive(profile: Path) -> bool:
    import psutil
    key = str(profile).lower()
    for pr in psutil.process_iter(["name", "cmdline"]):
        try:
            if (pr.info["name"] or "").lower() in ("chrome.exe", "msedge.exe") and \
                    key in " ".join(pr.info["cmdline"] or []).lower():
                return True
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return False


def find_edge() -> str | None:
    """Google Chrome first (project default), Microsoft Edge as fallback."""
    local = os.environ.get("LOCALAPPDATA", "")
    for p in (r"C:\Program Files\Google\Chrome\Application\chrome.exe",
              r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
              local + r"\Google\Chrome\Application\chrome.exe",
              r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
              r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"):
        if Path(p).exists():
            return p
    return None


def main():
    threading.Thread(target=start_ollama, daemon=True).start()
    import uvicorn
    sys.path.insert(0, str(APP_DIR))
    os.chdir(APP_DIR)
    port = free_port()
    server = uvicorn.Server(uvicorn.Config("server:app", host="127.0.0.1", port=port, log_level="warning",
                                           log_config=None))
    threading.Thread(target=server.run, daemon=True).start()
    url = f"http://127.0.0.1:{port}"
    for _ in range(240):                                  # first start loads the index and embeddings
        if up(url + "/api/status"):
            break
        time.sleep(0.25)
    say(f"server ready on {url}")

    edge = find_edge()
    if not edge:
        import webbrowser
        webbrowser.open(url)
        say("Chrome/Edge not found, opened default browser; close this process from Task Manager to stop")
        while True:
            time.sleep(3600)
    profile = PROFILE.with_name(f"{PROFILE.name}-{Path(edge).stem}")   # Chrome and Edge profiles do not mix
    profile.mkdir(exist_ok=True)
    win = subprocess.Popen([edge, f"--app={url}", f"--user-data-dir={profile}", "--window-size=1440,900",
                            "--no-first-run", "--no-default-browser-check", "--disable-sync",
                            "--disable-background-networking", "--disable-component-update",
                            "--disable-features=Translate,msEdgeSidebar,msShoppingExp,EdgeCollections"])
    win.wait()                  # Chrome may hand off to a child and return at once, so also watch the profile:
    time.sleep(3)
    while window_alive(profile):                          # returns when the app window is closed
        time.sleep(1)
    say("window closed, stopping server")
    server.should_exit = True
    time.sleep(1)


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # noqa: BLE001
        say(f"FAILED: {type(e).__name__}: {e}")
        raise
