import base64
from io import BytesIO
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

from PIL import Image


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "sticker_picker.py"


class StickerPickerTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / "素材"
        self.source.mkdir()

    def call_picker(self, *options):
        return subprocess.run(
            [sys.executable, "-B", "-X", "utf8", str(SCRIPT), str(self.source), *map(str, options)],
            capture_output=True, text=True, encoding="utf-8",
        )

    def test_picker_contains_actual_thumbnails_and_only_requested_roles(self):
        original = self.source / "2.jpg"
        exif = Image.Exif()
        exif[274] = 6
        Image.new("RGB", (400, 250), (220, 48, 27)).save(original, exif=exif)
        transparent = self.source / "10&透明.png"
        image = Image.new("RGBA", (80, 60))
        image.paste((18, 40, 170, 255), (20, 15, 60, 45))
        image.save(transparent)
        hashes = [path.read_bytes() for path in (original, transparent)]
        output = self.root / "picker.html"

        result = self.call_picker("--out", output, "--roles", "banner", "icon")

        self.assertEqual(result.returncode, 0, result.stderr)
        content = output.read_text(encoding="utf-8")
        self.assertLess(output.stat().st_size, 1024 * 1024)
        data_script = re.search(r'<script\b[^>]*type="application/json"[^>]*>(.*?)</script>', content, re.S)
        self.assertIsNotNone(data_script, "Picker data is not embedded in a JSON script")
        self.assertIn(r"\u0026", data_script.group(1))
        data = json.loads(data_script.group(1))
        self.assertEqual(data["source"], str(self.source.resolve()))
        self.assertEqual([role["key"] for role in data["roles"]], ["banner", "icon"])
        self.assertEqual([item["name"] for item in data["images"]], [original.name, transparent.name])
        first, second = data["images"]
        self.assertEqual((first["width"], first["height"]), (250, 400))
        for item, needs_alpha in ((first, False), (second, True)):
            mime, encoded = item["url"].split(",", maxsplit=1)
            self.assertTrue(mime.startswith("data:image/"))
            with Image.open(BytesIO(base64.b64decode(encoded))) as thumbnail:
                self.assertLessEqual(max(thumbnail.size), 192)
                if needs_alpha:
                    self.assertEqual(thumbnail.convert("RGBA").getchannel("A").getextrema(), (0, 255))
                else:
                    self.assertLess(thumbnail.width, thumbnail.height)
                    self.assertGreater(thumbnail.convert("RGB").getpixel((10, 10))[0], 200)
        self.assertEqual([path.read_bytes() for path in (original, transparent)], hashes)

    def test_picker_skips_invalid_images_and_creates_optional_contact_sheet(self):
        (self.source / "bad.jpg").write_text("not an image", encoding="utf-8")
        Image.new("RGB", (52, 35), "blue").save(self.source / "横幅.jpg")
        output = self.root / "picker.html"
        sheet = self.root / "images.png"

        result = self.call_picker("--out", output, "--contact-sheet", sheet)

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("bad.jpg", result.stderr)
        self.assertNotIn("bad.jpg", output.read_text(encoding="utf-8"))
        with Image.open(sheet) as image:
            self.assertEqual(image.format, "PNG")
            self.assertGreater(image.width, 52)

    def test_picker_offers_reward_and_artist_roles_only_when_requested(self):
        Image.new("RGB", (180, 160), "orange").save(self.source / "原稿.jpg")
        original_roles = ["cover", "banner", "icon"]
        new_roles = {
            "reward_guide": ("赞赏引导图", "750 × 560", "JPG 或 PNG 或 GIF", "超过 500 KB 平台会压缩"),
            "reward_thanks": ("赞赏致谢图", "750 × 750", "JPG 或 PNG 或 GIF", "超过 500 KB 平台会压缩"),
            "artist_avatar": ("艺术家头像", "640 × 640", "PNG 或 JPEG", "≤ 500 KB"),
            "artist_banner": ("艺术家主页横幅", "750 × 400", "PNG 或 JPEG", "≤ 80 KB"),
        }
        for name, options, expected_keys in (
            ("default.html", [], original_roles),
            ("new.html", ["--roles", *new_roles], list(new_roles)),
        ):
            with self.subTest(output=name):
                output = self.root / name
                result = self.call_picker("--out", output, *options)
                self.assertEqual(result.returncode, 0, result.stderr)
                data_script = re.search(
                    r'<script\b[^>]*type="application/json"[^>]*>(.*?)</script>',
                    output.read_text(encoding="utf-8"), re.S,
                )
                self.assertIsNotNone(data_script, "Picker data is not embedded in a JSON script")
                roles = json.loads(data_script.group(1))["roles"]
                self.assertEqual([role["key"] for role in roles], expected_keys)
                for role in roles:
                    if role["key"] in new_roles:
                        label, dimensions, formats, size_limit = new_roles[role["key"]]
                        self.assertEqual(role["label"], label)
                        for spec in (dimensions, formats, size_limit):
                            self.assertIn(spec, role["spec"])

    def test_picker_does_not_overwrite_an_existing_artifact(self):
        Image.new("RGB", (20, 20), "red").save(self.source / "image.jpg")
        output = self.root / "picker.html"
        sheet = self.root / "sheet.png"
        sheet.write_bytes(b"keep")

        result = self.call_picker("--out", output, "--contact-sheet", sheet)

        self.assertNotEqual(result.returncode, 0)
        self.assertIn(str(sheet.resolve()), result.stderr)
        self.assertEqual(sheet.read_bytes(), b"keep")
        self.assertFalse(output.exists())

    def test_banner_picker_excludes_previously_rejected_sources(self):
        for name, color in (("1.jpg", "red"), ("2.JPG", "green"), ("3.jpg", "blue"), ("4.jpg", "yellow")):
            Image.new("RGB", (140, 140), color).save(self.source / name)
        output = self.root / "picker.html"
        sheet = self.root / "sheet.png"

        result = self.call_picker(
            "--out", output, "--roles", "banner",
            "--exclude", "2.jpg", "--exclude", "4.JPG", "--contact-sheet", sheet,
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        content = output.read_text(encoding="utf-8")
        data_script = re.search(r'<script\b[^>]*type="application/json"[^>]*>(.*?)</script>', content, re.S)
        self.assertIsNotNone(data_script, "Picker data is not embedded in a JSON script")
        data = json.loads(data_script.group(1))
        self.assertEqual([role["key"] for role in data["roles"]], ["banner"])
        self.assertEqual([(item["id"], item["name"]) for item in data["images"]], [("1", "1.jpg"), ("2", "3.jpg")])
        with Image.open(sheet) as image:
            colors = set(image.getdata())
            self.assertTrue(any(red > 240 and green < 20 and blue < 20 for red, green, blue in colors))
            self.assertTrue(any(blue > 240 and red < 20 and green < 20 for red, green, blue in colors))
            self.assertFalse(any(red > 240 and green > 240 and blue < 20 for red, green, blue in colors))
            self.assertFalse(any(green > 90 and red < 20 and blue < 20 for red, green, blue in colors))

    def test_picker_rejects_invalid_exclusions_without_writing_outputs(self):
        Image.new("RGB", (20, 20), "red").save(self.source / "1.jpg")
        output = self.root / "picker.html"
        sheet = self.root / "sheet.png"
        for name, diagnostic in (
            ("subdir/1.jpg", "只能填写原图文件名"),
            ("subdir\\1.jpg", "只能填写原图文件名"),
            ("missing.jpg", "找不到要排除的原图"),
            ("1.jpg", "没有剩余候选"),
        ):
            with self.subTest(name=name):
                result = self.call_picker("--out", output, "--exclude", name, "--contact-sheet", sheet)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(diagnostic, result.stderr)
                self.assertFalse(output.exists())
                self.assertFalse(sheet.exists())


if __name__ == "__main__":
    unittest.main()
