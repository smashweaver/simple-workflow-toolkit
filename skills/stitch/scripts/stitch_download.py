#!/usr/bin/env python3
"""Fetch one Stitch screen artifact (screenshot PNG or HTML) to a local file.

Stitch download URLs are not public files: an unauthenticated GET fails with
401. The authenticated REST GET, with the API key in an X-Goog-Api-Key header
taken from an environment variable, returns a small JSON envelope
{"dataString": ..., "imageMetadata": {"mimeType": ...}}. For images the
dataString is base64; for HTML it is the raw markup. This script performs
that request (or decodes a saved envelope offline with --input-json), writes
the artifact, and optionally crops an image to its content.

The API key is read from the named environment variable and never printed.
"""

import argparse
import base64
import hashlib
import io
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path


def build_download_url(project: str, file: str) -> str:
    project_id = project[len("projects/"):] if project.startswith("projects/") else project
    file_id = file[len("files/"):] if file.startswith("files/") else file
    return f"https://stitch.googleapis.com/v1/projects/{project_id}/files/{file_id}:download"


def decode_envelope(payload: dict) -> tuple[bytes, str]:
    data = payload.get("dataString")
    if not isinstance(data, str) or not data:
        raise SystemExit(f"envelope has no dataString; keys: {sorted(payload)}")
    if data.lstrip().startswith("<"):
        return data.encode("utf-8"), "text/html"
    try:
        raw = base64.b64decode(data, validate=True)
    except Exception as exc:
        raise SystemExit(f"dataString is neither HTML nor valid base64: {exc}") from exc
    mime = (payload.get("imageMetadata") or {}).get("mimeType", "")
    mime = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "webp": "image/webp"}.get(mime, mime)
    if not mime:
        if raw.startswith(b"\x89PNG"):
            mime = "image/png"
        elif raw.startswith(b"\xff\xd8"):
            mime = "image/jpeg"
    return raw, mime or "application/octet-stream"


def crop_to_content(data: bytes, pad: int) -> bytes:
    try:
        from PIL import Image
    except ImportError as exc:
        raise SystemExit(
            "--crop-to-content requires Pillow (run with: uv run --with pillow python ...)"
        ) from exc
    im = Image.open(io.BytesIO(data)).convert("RGB")
    bg = im.getpixel((0, 0))
    small = im.resize((min(im.width, 640), max(1, round(im.height * min(im.width, 640) / im.width))))
    px = small.load()
    minx, miny, maxx, maxy = small.width, small.height, -1, -1
    for y in range(small.height):
        for x in range(small.width):
            r, g, b = px[x, y]
            if abs(r - bg[0]) + abs(g - bg[1]) + abs(b - bg[2]) > 30:
                minx, maxx = min(minx, x), max(maxx, x)
                miny, maxy = min(miny, y), max(maxy, y)
    if maxx < 0:
        raise SystemExit("no non-background content found to crop to")
    sx = im.width / small.width
    sy = im.height / small.height
    box = (
        max(0, int(minx * sx) - pad),
        max(0, int(miny * sy) - pad),
        min(im.width, int((maxx + 1) * sx) + pad),
        min(im.height, int((maxy + 1) * sy) + pad),
    )
    buf = io.BytesIO()
    im.crop(box).save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def fetch_envelope(url: str, api_key: str) -> dict:
    req = urllib.request.Request(url, headers={"X-Goog-Api-Key": api_key})
    try:
        with urllib.request.urlopen(req) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise SystemExit(f"download failed: HTTP {exc.code} for {url}") from exc
    except urllib.error.URLError as exc:
        raise SystemExit(f"download failed: {exc.reason} for {url}") from exc


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--url", help="Stitch file download URL (from get_screen)")
    src.add_argument("--project", help="Project ID or resource name, with --file")
    src.add_argument("--input-json", help="Saved download envelope JSON to decode offline")
    ap.add_argument("--file", help="File ID or resource name, with --project")
    ap.add_argument("--out", required=True, help="Output artifact path")
    ap.add_argument("--env", default="STITCH_API_KEY", help="Environment variable holding the API key")
    ap.add_argument("--crop-to-content", action="store_true", help="Crop images to non-background content")
    ap.add_argument("--pad", type=int, default=60, help="Crop padding in pixels (default 60)")
    args = ap.parse_args(argv)

    if args.input_json:
        payload = json.loads(Path(args.input_json).read_text())
    else:
        api_key = os.environ.get(args.env)
        if not api_key:
            raise SystemExit(f"{args.env} is not set; refusing to fetch without authentication")
        url = args.url
        if url is None:
            if not args.file:
                raise SystemExit("--project requires --file")
            url = build_download_url(args.project, args.file)
        payload = fetch_envelope(url, api_key)

    data, mime = decode_envelope(payload)
    if args.crop_to_content:
        if not mime.startswith("image/"):
            raise SystemExit(f"--crop-to-content needs an image, got {mime}")
        data = crop_to_content(data, args.pad)

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(data)
    print(f"{out} {mime} {len(data)} bytes sha256:{hashlib.sha256(data).hexdigest()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
