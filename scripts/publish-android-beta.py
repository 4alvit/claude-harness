#!/usr/bin/env python3
"""Create or update the rolling Android beta prerelease with built assets."""
from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

TAG = "device-agent-beta"
TITLE = "Harness Device Agent Android beta"


def request(method, url, token, data=None, content_type="application/json"):
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "claude-harness-android-beta",
        "Content-Type": content_type,
    }
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=120) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as error:
        return error.code, error.read()


def expect(status, wanted, action, body):
    if status not in wanted:
        raise SystemExit(
            f"{action} failed with HTTP {status}: {body.decode('utf-8', 'replace')}"
        )


def main():
    if len(sys.argv) != 2:
        raise SystemExit("usage: publish-android-beta.py ASSET_DIR")
    asset_dir = Path(sys.argv[1])
    assets = sorted(path for path in asset_dir.iterdir() if path.is_file())
    if not assets:
        raise SystemExit(f"no beta assets in {asset_dir}")

    token = os.environ["GITHUB_TOKEN"]
    repository = os.environ["GITHUB_REPOSITORY"]
    sha = os.environ["GITHUB_SHA"]
    ref = os.environ["GITHUB_REF_NAME"]
    api = f"https://api.github.com/repos/{repository}"
    notes = (
        f"Debug-signed Android beta APK built from `{sha}` on `{ref}`.\n\n"
        f"Install with `adb install -r HarnessDeviceAgent-*-beta.apk` "
        f"(Android 8.0 / API 26 or newer). This is a test build, not a "
        f"Play Store release."
    )

    status, body = request("GET", f"{api}/releases/tags/{TAG}", token)
    if status == 404:
        payload = json.dumps(
            {
                "tag_name": TAG,
                "target_commitish": sha,
                "name": TITLE,
                "body": notes,
                "draft": False,
                "prerelease": True,
            }
        ).encode()
        status, body = request("POST", f"{api}/releases", token, payload)
        expect(status, {201}, "create release", body)
        release = json.loads(body)
    else:
        expect(status, {200}, "read release", body)
        release = json.loads(body)
        payload = json.dumps(
            {"name": TITLE, "body": notes, "prerelease": True}
        ).encode()
        status, body = request(
            "PATCH", f"{api}/releases/{release['id']}", token, payload
        )
        expect(status, {200}, "update release", body)
        release = json.loads(body)
        names = {path.name for path in assets}
        for old in release.get("assets", []):
            if old["name"] in names:
                status, body = request(
                    "DELETE", f"{api}/releases/assets/{old['id']}", token
                )
                expect(status, {204, 404}, "delete old asset", body)

    upload_base = release["upload_url"].split("{", 1)[0]
    for path in assets:
        url = upload_base + "?name=" + urllib.parse.quote(path.name)
        status, body = request(
            "POST", url, token, path.read_bytes(), "application/octet-stream"
        )
        expect(status, {201}, f"upload {path.name}", body)
        print(f"Uploaded {path.name}")

    print(release["html_url"])


if __name__ == "__main__":
    main()
