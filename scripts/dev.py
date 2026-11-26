#!/usr/bin/env python
"""Cross-platform replacement for the Makefile: works on Windows, macOS and Linux without `make`.

    python scripts/dev.py install   # create .env, install Python + frontend dependencies
    python scripts/dev.py dev       # API (:8000) and UI (:5173) together; Ctrl+C stops both
    python scripts/dev.py run|web|seed|test|lint|build|init-env

Only the standard library is used, so any Python 3.8+ can start it (or `uv run --no-project python scripts/dev.py ...`).
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FRONT = ROOT / "frontend"
ENV = {**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"}  # Windows consoles default to cp1252/cp437


def need(tool: str, hint: str) -> str:
    path = shutil.which(tool)  # on Windows this resolves npm -> npm.cmd, which subprocess cannot find by bare name
    if not path:
        sys.exit(f"'{tool}' was not found on PATH. {hint}")
    return path


def uv() -> str:
    return need("uv", "Install uv: https://docs.astral.sh/uv/getting-started/installation/ (Windows: powershell -c \"irm https://astral.sh/uv/install.ps1 | iex\")")


def npm() -> str:
    return need("npm", "Install Node.js 20+ from https://nodejs.org/")


def run(cmd: list[str], cwd: Path = ROOT, check: bool = True) -> int:
    print("$", " ".join(cmd), flush=True)
    code = subprocess.run(cmd, cwd=cwd, env=ENV).returncode
    if check and code:
        sys.exit(code)
    return code


def init_env() -> None:
    env, example = ROOT / ".env", ROOT / ".env.example"
    if not env.exists() and example.exists():
        shutil.copyfile(example, env)
        print("Created .env from .env.example")


def install() -> None:
    init_env()
    run([uv(), "sync", "--extra", "dev"])
    run([npm(), "install"], FRONT)


def api_cmd() -> list[str]:
    return [uv(), "run", "uvicorn", "backend.app.main:app", "--reload", "--port", "8000"]


def stop(proc: subprocess.Popen) -> None:
    if proc.poll() is not None:
        return
    if os.name == "nt":  # npm.cmd spawns node as a child; terminate() would leave it running
        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True)
    else:
        proc.terminate()


def dev() -> None:
    if not (ROOT / ".venv").exists() or not (FRONT / "node_modules").exists():
        install()
    init_env()
    procs = [subprocess.Popen(api_cmd(), cwd=ROOT, env=ENV), subprocess.Popen([npm(), "run", "dev"], cwd=FRONT, env=ENV)]
    print("\nAPI  http://127.0.0.1:8000  (docs at /docs)\nUI   http://localhost:5173\nPress Ctrl+C to stop both.\n", flush=True)
    try:
        while all(p.poll() is None for p in procs):
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        for p in procs:
            stop(p)


COMMANDS = {
    "install": install,
    "init-env": init_env,
    "dev": dev,
    "run": lambda: run(api_cmd()),
    "web": lambda: run([npm(), "run", "dev"], FRONT),
    "seed": lambda: run([uv(), "run", "python", "scripts/seed_demo_data.py"]),
    "test": lambda: run([uv(), "run", "pytest", "-q"]),
    "lint": lambda: run([uv(), "run", "ruff", "check", "backend", "scripts"]),
    "build": lambda: run([npm(), "run", "build"], FRONT),
}

if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "dev"
    if cmd not in COMMANDS:
        sys.exit(f"Unknown command '{cmd}'. Choose one of: {', '.join(COMMANDS)}")
    COMMANDS[cmd]()
