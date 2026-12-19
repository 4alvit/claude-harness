#!/usr/bin/env python3
"""Serve built Workbench assets with read-only synthetic data on loopback."""

import argparse
import json
import mimetypes
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "workbench/ui/dist"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=43822)
    args = parser.parse_args()
    manifest = json.loads((DIST / "asset-manifest.json").read_text())
    assets = {"index.html", *manifest["assets"]}
    fixture = (ROOT / "docs/screenshots/fixture-state.json").read_bytes()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            route = urlsplit(self.path).path
            if route == "/api/state":
                body, media = fixture, "application/json"
            else:
                asset = "index.html" if route == "/" else route.lstrip("/")
                if asset not in assets:
                    self.send_error(404)
                    return
                body = (DIST / asset).read_bytes()
                media = mimetypes.guess_type(asset)[0] or "application/octet-stream"
            self.send_response(200)
            self.send_header("Content-Type", media)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; connect-src 'self'; img-src 'self' data:; object-src 'none'; base-uri 'none'; frame-ancestors 'none'")
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    # Loopback only: the server above binds 127.0.0.1 and serves a read-only synthetic preview.
    print(f"Synthetic read-only preview: http://127.0.0.1:{server.server_port}", flush=True)  # NOSONAR
    try:
        server.serve_forever()  # NOSONAR
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
