import base64
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import stitch_download


def write_envelope(test, payload):
    path = Path(test.tempdir.name) / "envelope.json"
    path.write_text(json.dumps(payload))
    return path


class StitchDownloadTests(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tempdir.cleanup()

    def test_build_download_url_normalizes_resource_names(self):
        want = "https://stitch.googleapis.com/v1/projects/123/files/abc:download"
        self.assertEqual(stitch_download.build_download_url("123", "abc"), want)
        self.assertEqual(stitch_download.build_download_url("projects/123", "files/abc"), want)

    def test_png_envelope_decodes_to_bytes(self):
        raw = b"\x89PNG\r\n\x1a\n" + b"synthetic"
        src = write_envelope(self, {
            "dataString": base64.b64encode(raw).decode(),
            "imageMetadata": {"mimeType": "png"},
        })
        out = Path(self.tempdir.name) / "shot.png"
        self.assertEqual(stitch_download.main(["--input-json", str(src), "--out", str(out)]), 0)
        self.assertEqual(out.read_bytes(), raw)

    def test_html_envelope_writes_raw_html_not_base64(self):
        html = "<!DOCTYPE html>\n<html><body>card</body></html>\n"
        src = write_envelope(self, {"dataString": html})
        out = Path(self.tempdir.name) / "screen.html"
        self.assertEqual(stitch_download.main(["--input-json", str(src), "--out", str(out)]), 0)
        self.assertEqual(out.read_text(), html)

    def test_missing_api_key_refuses_before_network(self):
        out = Path(self.tempdir.name) / "shot.png"
        with self.assertRaises(SystemExit):
            stitch_download.main([
                "--url", "https://stitch.googleapis.com/v1/projects/1/files/2:download",
                "--out", str(out),
                "--env", "STITCH_TEST_DEFINITELY_MISSING_KEY",
            ])
        self.assertFalse(out.exists())

    def test_crop_to_content(self):
        try:
            from PIL import Image, ImageDraw
        except ImportError:
            self.skipTest("Pillow not available")
        im = Image.new("RGB", (200, 100), "white")
        ImageDraw.Draw(im).rectangle([80, 20, 119, 79], fill="black")
        buf = io.BytesIO()
        im.save(buf, format="PNG")
        src = write_envelope(self, {
            "dataString": base64.b64encode(buf.getvalue()).decode(),
            "imageMetadata": {"mimeType": "png"},
        })
        out = Path(self.tempdir.name) / "cropped.png"
        rc = stitch_download.main([
            "--input-json", str(src), "--out", str(out),
            "--crop-to-content", "--pad", "10",
        ])
        self.assertEqual(rc, 0)
        with Image.open(out) as cropped:
            self.assertEqual(cropped.size, (60, 80))


if __name__ == "__main__":
    unittest.main()
