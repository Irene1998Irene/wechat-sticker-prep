import json
import tempfile
import threading
import unittest
from http.client import HTTPConnection
from io import BytesIO
from pathlib import Path, PurePosixPath
from random import Random
from urllib.parse import quote
from zipfile import ZipFile

from PIL import Image, ImageDraw

from web_app.server import make_server


def png_bytes(image):
    buffer = BytesIO()
    image.save(buffer, "PNG")
    return buffer.getvalue()


class LocalWebTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temporary = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temporary.cleanup)
        server = make_server(root=Path(temporary.name), port=0)
        cls.addClassCleanup(server.server_close)
        cls.port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        def stop_server():
            server.shutdown()
            thread.join(timeout=5)

        cls.addClassCleanup(stop_server)

    def request(self, method, path, body=None, content_type=None):
        headers = {"Origin": f"http://127.0.0.1:{self.port}"}
        if content_type:
            headers["Content-Type"] = content_type
        connection = HTTPConnection("127.0.0.1", self.port, timeout=20)
        try:
            connection.request(method, path, body=body, headers=headers)
            response = connection.getresponse()
            return response.status, response.getheader("Content-Type"), response.read()
        finally:
            connection.close()

    def upload(self, image, name="原图.png"):
        status, _, result = self.request(
            "POST", f"/api/upload?name={quote(name)}", png_bytes(image), "application/octet-stream"
        )
        self.assertIn(status, (200, 201), result)
        return json.loads(result)

    def post(self, uri, payload):
        return self.request("POST", uri, json.dumps(payload).encode("utf-8"), "application/json")

    def preview(self, upload, role, **options):
        status, _, result = self.post("/api/preview", {"id": upload["id"], "role": role, **options})
        self.assertEqual(status, 200, result)
        return json.loads(result)

    def export(self, *items, mode="partial"):
        return self.post("/api/export", {
            "mode": mode, "items": [{"id": preview["id"], "confirmed": confirmed}
                                    for preview, confirmed in items],
        })

    def test_home_and_upload_preview_preserve_real_transparency(self):
        status, content_type, page = self.request("GET", "/")
        self.assertEqual(status, 200)
        self.assertTrue(content_type.startswith("text/html"))
        self.assertIn("拖".encode("utf-8"), page)
        original = Image.new("RGBA", (180, 180))
        ImageDraw.Draw(original).ellipse((25, 25, 150, 150), fill="#216043")
        uploaded = self.upload(original)
        self.assertEqual(uploaded["name"], "原图.png")
        self.assertTrue(uploaded["info"]["transparent"])
        preview = self.preview(uploaded, "cover")
        self.assertEqual(preview["state"], "ready", preview)
        self.assertFalse(preview["requires_confirmation"])
        status, _, data = self.request("GET", preview["url"])
        self.assertEqual(status, 200)
        with Image.open(BytesIO(data)) as output:
            self.assertEqual(output.size, (240, 240))
            self.assertEqual(output.convert("RGBA").getchannel("A").getextrema(), (0, 255))

    def test_background_preview_requires_confirmation_and_zip_matches_candidate(self):
        original = self.upload(Image.new("RGB", (150, 150), "#216043"))
        preview = self.preview(original, "banner", background="solid", color="#EFDB75")
        self.assertEqual(preview["state"], "ready", preview)
        self.assertTrue(preview["requires_confirmation"])
        status, _, candidate = self.request("GET", preview["url"])
        self.assertEqual(status, 200)
        with Image.open(BytesIO(candidate)) as output:
            self.assertEqual(output.size, (750, 400))
            self.assertEqual(output.convert("RGB").getpixel((0, 0)), (239, 219, 117))

        status, _, data = self.export((preview, False))
        self.assertGreaterEqual(status, 400)
        self.assertTrue(json.loads(data)["error"])
        status, content_type, data = self.export((preview, True))
        self.assertEqual(status, 200, data[:100])
        self.assertTrue(content_type.startswith("application/zip"))
        with ZipFile(BytesIO(data)) as archive:
            exported = [name for name in archive.namelist() if name.startswith("02_专辑配图/")]
            self.assertEqual(len(exported), 1)
            self.assertEqual(archive.read(exported[0]), candidate)
            self.assertTrue(any(Path(name).suffix == ".md" for name in archive.namelist()))

    def test_partial_zip_has_four_role_folders_and_full_album_rejects_missing_assets(self):
        opaque = self.upload(Image.new("RGB", (240, 240), "#216043"))
        alpha = Image.new("RGBA", (240, 240))
        ImageDraw.Draw(alpha).rectangle((10, 20, 200, 215), fill="#9AAE71")
        transparent = self.upload(alpha)
        previews = [self.preview(opaque, "main"), self.preview(transparent, "cover"),
                    self.preview(opaque, "reward_guide"), self.preview(opaque, "artist_avatar")]
        self.assertTrue(all(item["state"] == "ready" for item in previews), previews)
        items = [(preview, False) for preview in previews]
        status, _, data = self.export(*items, mode="album")
        self.assertGreaterEqual(status, 400)
        self.assertTrue(json.loads(data)["error"])

        status, _, data = self.export(*items)
        self.assertEqual(status, 200, data[:100])
        with ZipFile(BytesIO(data)) as archive:
            groups = {PurePosixPath(name).parts[0] for name in archive.namelist() if "/" in name}
            self.assertEqual(groups, {"01_表情主图", "02_专辑配图", "03_赞赏图片", "04_艺术家图片"})

    def test_cover_from_opaque_photo_requires_cutout_preview_and_approval(self):
        original = Image.new("RGB", (120, 120), "#EFDB75")
        ImageDraw.Draw(original).ellipse((20, 20, 100, 100), fill="#216043")
        uploaded = self.upload(original)
        self.assertEqual(self.preview(uploaded, "cover")["state"], "pending")

        mask = Image.new("L", original.size)
        ImageDraw.Draw(mask).ellipse((20, 20, 100, 100), fill=255)
        uploaded_mask = self.upload(mask, "灰度蒙版.png")
        preview = self.preview(uploaded, "cover", cutout={"mask": uploaded_mask["id"]})
        self.assertEqual(preview["state"], "ready", preview)
        self.assertTrue(preview["info"]["clear_background"])
        self.assertTrue(preview["requires_confirmation"])
        status, _, _ = self.export((preview, False))
        self.assertGreaterEqual(status, 400)

    def test_mismatched_banner_can_be_center_cropped_after_preview(self):
        photo = Image.new("RGB", (400, 600), "#216043")
        ImageDraw.Draw(photo).rectangle((0, 0, 399, 75), fill="#EFDB75")
        uploaded = self.upload(photo)
        self.assertEqual(self.preview(uploaded, "banner")["state"], "pending")
        preview = self.preview(uploaded, "banner", fit="crop")
        self.assertEqual(preview["state"], "ready", preview)
        self.assertTrue(preview["requires_confirmation"])
        status, _, data = self.request("GET", preview["url"])
        self.assertEqual(status, 200)
        with Image.open(BytesIO(data)) as output:
            self.assertEqual(output.size, (750, 400))
            self.assertEqual(output.convert("RGB").getpixel((0, 0)), (33, 96, 67))

    def test_artist_banner_uses_real_80kb_cap_and_jpeg_preview_requires_confirmation(self):
        size = (750, 400)
        pixels = Random(71).randbytes(size[0] * size[1] * 3)
        original = self.upload(Image.frombytes("RGB", size, pixels))
        baseline = self.preview(original, "artist_banner")
        self.assertEqual(baseline["state"], "pending", baseline)
        self.assertIn("80 KB", baseline["reason"])

        compressed = self.preview(original, "artist_banner", format="JPEG", allow_lossy=True)
        self.assertEqual(compressed["state"], "ready", compressed)
        self.assertLessEqual(compressed["info"]["bytes"], 80_000)
        self.assertTrue(compressed["requires_confirmation"])


if __name__ == "__main__":
    unittest.main()
