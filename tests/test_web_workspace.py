from importlib.util import find_spec
from io import BytesIO
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

from PIL import Image, ImageDraw

from web_app.workspace import Workspace


def encoded(image):
    target = BytesIO()
    image.save(target, format="PNG")
    return target.getvalue()


class WorkspaceTest(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.workspace = Workspace(Path(temporary.name))

    def upload(self, image, name="source.png"):
        return self.workspace.upload(name, encoded(image))

    def test_partial_zip_contains_same_bytes_as_previews_in_role_directories(self):
        image = Image.new("RGB", (120, 80), "blue")
        source = self.upload(image)
        roles = {"main": "01_表情主图/", "artist_avatar": "04_艺术家图片/", "reward_guide": "03_赞赏图片/"}
        previews = [self.workspace.preview({"id": source["id"], "role": role}) for role in roles]
        self.assertTrue(all(p["state"] == "ready" and not p["requires_confirmation"] for p in previews))
        data = self.workspace.export({"mode": "partial", "items": [{"id": p["id"], "confirmed": False} for p in previews]})
        with ZipFile(BytesIO(data)) as archive:
            self.assertIn("质检报告.md", archive.namelist())
            for preview, directory in zip(previews, roles.values()):
                image_files = [name for name in archive.namelist() if name.startswith(directory)]
                self.assertEqual(len(image_files), 1)
                path, mime = self.workspace.media(preview["url"].split("/")[-1])
                self.assertEqual(mime, "image/png")
                self.assertEqual(archive.read(image_files[0]), path.read_bytes())

    def test_render_transform_requires_explicit_approval(self):
        source = self.upload(Image.new("RGB", (80, 60), "blue"))
        preview = self.workspace.preview({"id": source["id"], "role": "banner", "fit": "crop"})
        self.assertEqual(preview["state"], "ready")
        self.assertTrue(preview["requires_confirmation"])
        with self.assertRaisesRegex(ValueError, "确认"):
            self.workspace.export({"mode": "partial", "items": [{"id": preview["id"], "confirmed": False}]})
        self.assertTrue(self.workspace.export({"mode": "partial", "items": [{"id": preview["id"], "confirmed": True}]}))

    def test_mask_preview_retains_transparency_and_must_be_confirmed(self):
        image = Image.new("RGB", (80, 60), "blue")
        mask = Image.new("L", image.size)
        ImageDraw.Draw(mask).rectangle((14, 15, 65, 45), fill=255)
        source = self.upload(image)
        mask_source = self.upload(mask, "mask.png")
        result = self.workspace.preview({"id": source["id"], "role": "cover", "cutout": {"mask": mask_source["id"]}})
        self.assertEqual(result["state"], "ready")
        self.assertTrue(result["info"]["clear_background"])
        self.assertTrue(result["requires_confirmation"])

    @unittest.skipUnless(find_spec("cv2"), "rectangle cutout requires optional OpenCV")
    def test_rectangle_cutout_is_available_in_the_preview_pipeline(self):
        image = Image.new("RGB", (130, 100), "#7ba878")
        ImageDraw.Draw(image).ellipse((32, 20, 92, 80), fill="#b32548")
        source = self.upload(image)
        result = self.workspace.preview({"id": source["id"], "role": "icon", "cutout": {"box": [24, 12, 79, 78]}})
        self.assertEqual(result["state"], "ready", result["reason"])
        self.assertTrue(result["info"]["clear_background"])
        self.assertTrue(result["requires_confirmation"])

    def test_artist_size_cap_and_approved_compression(self):
        size = (750, 400)
        image = Image.frombytes("RGB", size, Random(7).randbytes(size[0] * size[1] * 3))
        source = self.upload(image)
        settings = {"id": source["id"], "role": "artist_banner"}
        pending = self.workspace.preview(settings)
        self.assertEqual(pending["state"], "pending")
        self.assertIn("80 KB", pending["reason"])
        result = self.workspace.preview({**settings, "format": "JPEG", "allow_lossy": True})
        self.assertEqual(result["state"], "ready")
        self.assertLessEqual(result["info"]["bytes"], 80_000)
        self.assertTrue(result["requires_confirmation"])

    def test_incomplete_album_is_blocked_while_partial_can_export(self):
        source = self.upload(Image.new("RGB", (240, 240), "blue"))
        result = self.workspace.preview({"id": source["id"], "role": "main"})
        with self.assertRaisesRegex(ValueError, "主图共有 1 张"):
            self.workspace.export({"mode": "album", "items": [{"id": result["id"], "confirmed": True}]})


if __name__ == "__main__":
    unittest.main()
