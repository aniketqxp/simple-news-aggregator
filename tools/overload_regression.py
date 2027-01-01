"""Run the real app against a held synthetic feed and a headless browser.

    python -m tools.overload_regression

Requires the application requirements, Node 22+, and Chrome/Chromium (set CHROME
if not at a supported default location). The server binds to loopback on an ephemeral port only.
"""
import shutil
import socket
import subprocess
import threading
from pathlib import Path
from types import SimpleNamespace

import uvicorn
from fastapi import APIRouter
from src.main import app
from src.services import news_service as ns

ROOT = Path(__file__).resolve().parent.parent
RSS = b'''<rss><channel><item><title>Controlled story</title>
<link>https://example.invalid/story</link><description>Synthetic summary</description>
<source>Test source</source></item></channel></rss>'''


def main():
    release = threading.Event()
    lock = threading.Lock()
    entered = 0

    def upstream(url, **kwargs):
        nonlocal entered
        with lock:
            entered += 1
        if not release.wait(30):
            raise RuntimeError('Timed out waiting for the regression to release the feed')
        return SimpleNamespace(content=RSS)

    ns.bounded_get = upstream
    ns.ENABLE_GNEWS_DECODER = False
    ns.ENABLE_PUBLISHER_FETCH = False
    controls = APIRouter()

    @controls.get('/__regression/state')
    def state():
        with lock:
            return {'entered': entered}

    @controls.post('/__regression/release')
    def unblock():
        release.set()
        return {'released': True}

    # The production static mount is last and would otherwise consume these paths.
    app.router.routes[0:0] = controls.routes
    sock = socket.socket()
    sock.bind(('127.0.0.1', 0))
    sock.listen(128)
    port = sock.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, log_level='error', access_log=False))
    thread = threading.Thread(target=server.run, kwargs={'sockets': [sock]}, daemon=True)
    thread.start()
    try:
        node = shutil.which('node')
        if not node:
            raise RuntimeError('Node 22 or newer is required')
        subprocess.run([node, str(ROOT / 'tools' / 'overload_regression.mjs'), str(port)],
                       cwd=ROOT, check=True, timeout=60)
    finally:
        release.set()
        server.should_exit = True
        thread.join(timeout=10)
        sock.close()


if __name__ == '__main__':
    main()
