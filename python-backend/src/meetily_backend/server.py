"""Entry point of the sidecar. The Tauri app starts it; see docs/architecture/system-design.md 4.3."""

import argparse
import os
import sys
import threading
import time
from pathlib import Path

from . import __version__


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="meetily-own-backend")
    p.add_argument("--version", action="store_true", help="print the version and exit")
    p.add_argument("--port", type=int, default=0)
    # The app passes the token in MEETILY_BACKEND_TOKEN: process arguments are visible to every user in `ps`.
    p.add_argument("--token", default=os.environ.get("MEETILY_BACKEND_TOKEN", ""))
    p.add_argument("--parent-pid", type=int, default=0, help="exit when this process stops (0: no watchdog)")
    p.add_argument("--data-dir", type=Path)
    p.add_argument("--ffmpeg-path", type=Path)
    return p.parse_args(argv)


def pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def watch_parent(pid: int, interval: float = 1.0) -> None:
    # os.getppid() does not work here: in a PyInstaller onefile build the parent is the bootloader, not the app.
    while pid_alive(pid):
        time.sleep(interval)
    os._exit(0)


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    if args.version:
        print(__version__)
        return
    if not args.token:
        sys.exit("meetily-own-backend: no token (--token or MEETILY_BACKEND_TOKEN)")
    if not 0 < args.port < 65536:
        sys.exit("meetily-own-backend: --port must be 1-65535")
    if args.parent_pid:
        threading.Thread(target=watch_parent, args=(args.parent_pid,), daemon=True).start()
    if args.data_dir:
        args.data_dir.mkdir(parents=True, exist_ok=True)

    # Imported here, so --version does not load FastAPI.
    import uvicorn

    from .app import create_app

    app = create_app(args.token, args.data_dir, args.ffmpeg_path)
    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="info", access_log=False)


if __name__ == "__main__":
    main()
