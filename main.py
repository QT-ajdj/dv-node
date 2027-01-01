#!/usr/bin/env python3
"""Tiny web endpoint + xray VLESS/WS behind a Cloudflare quick tunnel.

The container answers plain HTTP on $PORT (so the platform health check is
happy) and in the background runs xray on 127.0.0.1:8080 behind a
cloudflared quick tunnel. The vless:// link is printed to stdout once the
tunnel URL is known.
"""

import json
import os
import re
import subprocess
import sys
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = int(os.environ.get("PORT", "3000"))
NODE_UUID = os.environ.get("NODE_UUID") or str(uuid.uuid4())
WS_PATH = "/ws"
XRAY_PORT = 8080
LOOP = asyncio_loop = None

XRAY_CFG = {
    "log": {"loglevel": "warning"},
    "inbounds": [
        {
            "listen": "127.0.0.1",
            "port": XRAY_PORT,
            "protocol": "vless",
            "settings": {
                "clients": [{"id": NODE_UUID, "flow": ""}],
                "decryption": "none",
            },
            "streamSettings": {
                "network": "ws",
                "wsSettings": {"path": WS_PATH},
            },
        }
    ],
    "outbounds": [{"protocol": "freedom"}],
}


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        body = b"ok\n"
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_HEAD(self):
        self.send_response(200)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, fmt, *args):
        pass


def serve_http():
    srv = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    print(f"[main] http listening on 0.0.0.0:{PORT}", flush=True)
    srv.serve_forever()


def start_xray():
    with open("/tmp/xray-config.json", "w", encoding="utf-8") as f:
        json.dump(XRAY_CFG, f)
    proc = subprocess.Popen(
        ["xray", "run", "-c", "/tmp/xray-config.json"],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
    )
    threading.Thread(target=_pump, args=(proc, "[xray]"), daemon=True).start()
    return proc


def start_cloudflared():
    proc = subprocess.Popen(
        [
            "cloudflared",
            "tunnel",
            "--no-autoupdate",
            "--url",
            f"http://127.0.0.1:{XRAY_PORT}",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
    )
    threading.Thread(
        target=_watch_cloudflared, args=(proc,), daemon=True
    ).start()
    return proc


def _pump(proc, prefix):
    for line in proc.stdout:
        print(f"{prefix} {line.rstrip()}", flush=True)


URL_RE = re.compile(r"https://([a-z0-9-]+\.[a-z0-9.-]*trycloudflare\.com)")


def _watch_cloudflared(proc):
    announced = False
    for line in proc.stdout:
        print(f"[cf] {line.rstrip()}", flush=True)
        if not announced:
            m = URL_RE.search(line)
            if m:
                host = m.group(1)
                link = (
                    f"vless://{NODE_UUID}@{host}:443"
                    f"?encryption=none&security=tls&sni={host}"
                    f"&type=ws&host={host}&path=%2Fws#DeployVera-TR"
                )
                print("=" * 60, flush=True)
                print(f"VLESS_LINK {link}", flush=True)
                print("=" * 60, flush=True)
                announced = True


def main():
    print(f"[main] starting, node uuid={NODE_UUID}", flush=True)
    threading.Thread(target=serve_http, daemon=True).start()
    xray = start_xray()
    time.sleep(2)
    cf = start_cloudflared()
    while True:
        time.sleep(60)
        if xray.poll() is not None:
            print(f"[main] xray exited ({xray.returncode}), restarting", flush=True)
            xray = start_xray()
        if cf.poll() is not None:
            print(f"[main] cloudflared exited ({cf.returncode}), restarting", flush=True)
            cf = start_cloudflared()


if __name__ == "__main__":
    main()
