"""Run the Telegram polling bot and FastAPI game server in one Liara container."""
import os
import signal
import subprocess
import sys
import time

children = []
stopping = False

def stop_all(*_):
    global stopping
    stopping = True
    for child in children:
        if child.poll() is None:
            child.terminate()

def main():
    required = ("BOT_TOKEN", "GAME_SIGNING_SECRET", "GAME_URL")
    missing = [key for key in required if not os.getenv(key, "").strip()]
    if missing:
        raise SystemExit("Missing Liara environment variables: " + ", ".join(missing))
    if len(os.environ["GAME_SIGNING_SECRET"]) < 32:
        raise SystemExit("GAME_SIGNING_SECRET must contain at least 32 characters.")
    if not os.environ["GAME_URL"].startswith("https://"):
        raise SystemExit("GAME_URL must start with https://")

    port = os.getenv("PORT", "8080")
    env = os.environ.copy()
    signal.signal(signal.SIGTERM, stop_all)
    signal.signal(signal.SIGINT, stop_all)
    commands = [
        [sys.executable, "-m", "uvicorn", "server:app", "--host", "0.0.0.0", "--port", port],
        [sys.executable, "bot.py"],
    ]
    for command in commands:
        children.append(subprocess.Popen(command, env=env))
    print("KHALE services started: FastAPI + Telegram bot", flush=True)
    try:
        while not stopping:
            for child in children:
                code = child.poll()
                if code is not None:
                    print(f"Service exited with code {code}; stopping container for Liara restart.", flush=True)
                    stop_all()
                    return code or 1
            time.sleep(2)
    finally:
        stop_all()
        deadline = time.time() + 15
        for child in children:
            if child.poll() is None:
                try:
                    child.wait(timeout=max(0.1, deadline - time.time()))
                except subprocess.TimeoutExpired:
                    child.kill()
        print("KHALE services stopped.", flush=True)
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
