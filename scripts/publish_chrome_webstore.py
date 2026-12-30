#!/usr/bin/env python3
"""Upload and publish a built Chrome Companion ZIP to the Chrome Web Store."""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.parse
import urllib.request
from pathlib import Path

USER_AGENT = "kinocut-cws-publish/1.0"
TOKEN_URL = "https://oauth2.googleapis.com/token"  # noqa: S105 - OAuth endpoint URL, not a secret
UPLOAD_URL = "https://www.googleapis.com/upload/chromewebstore/v1.1/items/{ext_id}"
PUBLISH_URL = "https://www.googleapis.com/chromewebstore/v1.1/items/{ext_id}/publish"


def publish_archive(
    archive: Path,
    *,
    extension_id: str,
    client_id: str,
    client_secret: str,
    refresh_token: str,
    opener=urllib.request.urlopen,
) -> dict:
    """Exchange OAuth refresh token, upload *archive*, and trigger publish."""
    token_data = urllib.parse.urlencode(
        {
            "client_id": client_id.strip(),
            "client_secret": client_secret.strip(),
            "refresh_token": refresh_token.strip(),
            "grant_type": "refresh_token",
        }
    ).encode("utf-8")
    token_req = urllib.request.Request(
        TOKEN_URL,
        data=token_data,
        method="POST",
        headers={"User-Agent": USER_AGENT},
    )
    with opener(token_req, timeout=30) as resp:
        access_token = json.loads(resp.read().decode("utf-8"))["access_token"]

    quoted_id = urllib.parse.quote(extension_id.strip(), safe="")
    upload_req = urllib.request.Request(
        UPLOAD_URL.format(ext_id=quoted_id),
        data=archive.read_bytes(),
        method="PUT",
        headers={
            "Authorization": f"Bearer {access_token}",
            "x-goog-api-version": "2",
            "Content-Type": "application/zip",
            "User-Agent": USER_AGENT,
        },
    )
    with opener(upload_req, timeout=120) as resp:
        upload_res = json.loads(resp.read().decode("utf-8"))
    if upload_res.get("uploadState") != "SUCCESS":
        raise RuntimeError(f"Chrome Web Store upload failed: {upload_res.get('uploadState')!r}")

    pub_req = urllib.request.Request(
        PUBLISH_URL.format(ext_id=quoted_id),
        data=b"",
        method="POST",
        headers={
            "Authorization": f"Bearer {access_token}",
            "x-goog-api-version": "2",
            "User-Agent": USER_AGENT,
        },
    )
    with opener(pub_req, timeout=60) as resp:
        return json.loads(resp.read().decode("utf-8"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dist-dir", type=Path, default=Path("chrome-dist"), help="Directory containing built ZIP")
    args = parser.parse_args(argv)

    zip_paths = sorted(args.dist_dir.glob("kinocut-chrome-companion-*.zip"))
    if len(zip_paths) != 1:
        print(f"error: expected exactly 1 Chrome zip in {args.dist_dir}, found {len(zip_paths)}", file=sys.stderr)
        return 1

    try:
        pub_res = publish_archive(
            zip_paths[0],
            extension_id=os.environ["CWS_EXTENSION_ID"],
            client_id=os.environ["CWS_CLIENT_ID"],
            client_secret=os.environ["CWS_CLIENT_SECRET"],
            refresh_token=os.environ["CWS_REFRESH_TOKEN"],
        )
    except (KeyError, RuntimeError, OSError, json.JSONDecodeError) as exc:
        print(f"error: Chrome Web Store publish failed ({type(exc).__name__}): {exc}", file=sys.stderr)
        return 1
    print("Chrome Web Store publish response:", pub_res.get("status"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
