"""
Cosmos 1.5 Desktop Launcher
==========================

Thin native window that hosts the existing Cosmos Observatory
(`tools/reference_observatory.py`) in a WebView2 surface on Windows.

Design intent
-------------
This module is a *window wrapper* only. It does not introduce a new
visual world, a new font, or a new layout. The Observatory's existing
`tools/observatory/index.html` and `app.js` remain the single source
of visual truth, byte-for-byte.

Impeccable mode: Operate (tool wrapper). Refinement, not new work.
The visitor is the operator; the visitor's success looks like seeing
the Observatory open in a native window when they click the launcher.
"""

from __future__ import annotations

import argparse
import os
import socket
from tools import cosmos_proc as subprocess
import sys
import time
import urllib.request
from contextlib import closing
from pathlib import Path

import webview

COSMOS_ROOT = Path(__file__).resolve().parent.parent
if str(COSMOS_ROOT) not in sys.path:
    sys.path.insert(0, str(COSMOS_ROOT))

from tools import cosmos_background as bg  # noqa: E402

OBSERVATORY_TOOL = COSMOS_ROOT / "tools" / "reference_observatory.py"
LAUNCHER_LOG = COSMOS_ROOT / "logs" / "cosmos_launcher.log"


def _pick_free_port() -> int:
    """Bind to port 0 so the OS picks a free TCP port."""
    with closing(socket.socket(socket.AF_INET, socket.SOCK_STREAM)) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _wait_for_http(url: str, timeout_s: float = 15.0) -> bool:
    """Poll the Observatory until it serves a 200, or time out."""
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=1.0) as r:
                if r.status == 200:
                    return True
        except Exception:
            time.sleep(0.2)
    return False


def _spawn_observatory(
    port: int,
    manifests: list[Path],
    attached_root: Path | None,
) -> subprocess.Popen:
    """Start the Observatory HTTP server on a free port.

    The subprocess is given every attached-world input the operator
    declared (manifests and/or a recursive scan root) so the desktop
    window shows the same multi-world view as the CLI Observatory.
    """
    LAUNCHER_LOG.parent.mkdir(parents=True, exist_ok=True)
    log_fp = open(LAUNCHER_LOG, "ab", buffering=0)
    cmd: list[str] = [
        sys.executable,
        str(OBSERVATORY_TOOL),
        "--host",
        "127.0.0.1",
        "--port",
        str(port),
    ]
    db_candidate = COSMOS_ROOT / ".cosmos" / "runtime.sqlite3"
    if db_candidate.is_file():
        cmd += ["--runtime-db", str(db_candidate)]
    for m in manifests:
        cmd += ["--manifest", str(m)]
    if attached_root is not None:
        cmd += ["--attached-root", str(attached_root)]
    return subprocess.Popen(
        cmd,
        cwd=str(COSMOS_ROOT),
        stdout=log_fp,
        stderr=log_fp,
        env={
            **os.environ,
            "PYTHONUNBUFFERED": "1",
            "PYTHONPATH": str(COSMOS_ROOT),
        },
        # W3.04: the Observatory HTTP server is a background child — it must
        # not open a console. The desktop UI the launcher opens afterwards is
        # a separate, user-visible launch and is deliberately untouched.
        **bg.spawn_kwargs(background=True),
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Cosmos Observatory desktop launcher")
    parser.add_argument(
        "--width", type=int, default=1280, help="Window width (default 1280)"
    )
    parser.add_argument(
        "--height", type=int, default=820, help="Window height (default 820)"
    )
    parser.add_argument(
        "--manifest",
        action="append",
        type=Path,
        default=[],
        help=(
            "Attached project manifest (cosmos.environment.json). "
            "Repeatable. Forwarded to the Observatory as --manifest."
        ),
    )
    parser.add_argument(
        "--attached-root",
        type=Path,
        help=(
            "Directory to recursively scan for cosmos.environment.json. "
            "Forwarded to the Observatory as --attached-root."
        ),
    )
    args = parser.parse_args()

    port = _pick_free_port()
    splash_url = f"http://127.0.0.1:{port}/launcher.html?port={port}"
    root_url = f"http://127.0.0.1:{port}/"
    print(f"[cosmos-launcher] spawning Observatory on {root_url}")
    proc = _spawn_observatory(
        port=port,
        manifests=args.manifest,
        attached_root=args.attached_root,
    )

    try:
        if not _wait_for_http(root_url, timeout_s=20.0):
            print(
                f"[cosmos-launcher] Observatory did not become ready on {root_url}; "
                f"see {LAUNCHER_LOG}"
            )
            return 1

        webview.create_window(
            title="Cosmos Observatory",
            url=splash_url,
            width=args.width,
            height=args.height,
            resizable=True,
            confirm_close=False,
            text_select=True,
        )
        # gui=None picks the platform default (WebView2 on Windows).
        webview.start()
        return 0
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()


if __name__ == "__main__":
    raise SystemExit(main())
