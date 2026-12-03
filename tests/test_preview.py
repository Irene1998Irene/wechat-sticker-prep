import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from PIL import Image


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "sticker_preview.py"


class PreviewToolsTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def cli(self, *args, success=True):
        result = subprocess.run(
            [sys.executable, str(SCRIPT), *(str(arg) for arg in args)],
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        if success:
            self.assertEqual(result.returncode, 0, result.stderr)
        else:
            self.assertNotEqual(result.returncode, 0, result.stdout)
        return result

    def test_cutout_combines_mask_and_original_alpha(self):
        original = self.root / "source.png"
        mask_path = self.root / "mask.png"
        output = self.root / "cutout.png"
        Image.new("RGBA", (3, 1), (20, 70, 180, 200)).save(original)
        mask = Image.new("L", (3, 1))
        mask.putdata([255, 128, 0])
        mask.save(mask_path)
        before = original.read_bytes()

        self.cli("cutout", original, output, "--mask", mask_path)

        with Image.open(output) as image:
            self.assertEqual(list(image.getchannel("A").getdata()), [200, 100, 0])
            self.assertEqual(image.getpixel((1, 0))[:3], (20, 70, 180))
        self.assertEqual(original.read_bytes(), before)
        result = self.cli("cutout", original, output, "--mask", mask_path, success=False)
        self.assertIn("already exists", result.stderr)

    def test_cutout_mask_uses_exif_oriented_coordinates(self):
        original = self.root / "source.jpg"
        mask_path = self.root / "mask.png"
        output = self.root / "cutout.png"
        exif = Image.Exif()
        exif[274] = 6
        Image.new("RGB", (7, 3), (70, 120, 45)).save(original, exif=exif)
        mask = Image.new("L", (3, 7), 255)
        mask.putpixel((0, 0), 0)
        mask.save(mask_path)

        self.cli("cutout", original, output, "--mask", mask_path)

        with Image.open(output) as image:
            self.assertEqual(image.size, (3, 7))
            self.assertEqual(image.getpixel((0, 0))[3], 0)
            self.assertEqual(image.getpixel((0, 1))[3], 255)

    @unittest.skipUnless(importlib.util.find_spec("cv2"), "OpenCV is optional")
    def test_grabcut_rectangle_creates_local_candidate(self):
        original = self.root / "source.jpg"
        output = self.root / "cutout.png"
        image = Image.new("RGB", (40, 32), (20, 50, 210))
        image.paste((200, 30, 15), (12, 9, 28, 23))
        image.save(original, quality=95)

        self.cli("cutout", original, output, "--box", 6, 5, 28, 24)

        with Image.open(output) as cutout:
            self.assertEqual(cutout.getpixel((0, 0))[3], 0)
            self.assertEqual(cutout.getpixel((20, 16))[3], 255)

    def test_preview_shows_transparency_against_both_backgrounds(self):
        original = self.root / "source.png"
        candidate = self.root / "candidate.png"
        output = self.root / "preview.png"
        Image.new("RGB", (50, 50), (30, 230, 120)).save(original)
        Image.new("RGBA", (50, 50), (0, 0, 0, 0)).save(candidate)

        self.cli(
            "preview", output, "--original", original, "--candidate", candidate, "--size", "50x50"
        )

        with Image.open(output) as sheet:
            colors = set(sheet.getdata())
            self.assertIn((30, 230, 120), colors)
            self.assertIn((246, 247, 249), colors)
            self.assertIn((32, 34, 37), colors)

    def test_contrast_picks_readable_foreground_and_warns_on_busy_crop(self):
        source = self.root / "contrast.png"
        image = Image.new("RGB", (30, 10), "white")
        image.paste("black", (10, 0, 20, 10))
        image.save(source)

        dark_area = self.cli("contrast", source, "--region", 10, 0, 10, 10)
        result = json.loads(dark_area.stdout)
        self.assertEqual(result["suggested_text"], "#FFFFFF")
        self.assertFalse(result["needs_backing"])

        busy_area = self.cli("contrast", source, "--region", 0, 0, 20, 10)
        self.assertTrue(json.loads(busy_area.stdout)["needs_backing"])


    def test_caption_uses_local_chinese_font_and_only_changes_its_region(self):
        font = Path("C:/Windows/Fonts/msyh.ttc")
        if not font.is_file():
            self.skipTest("Microsoft YaHei not available")
        source = self.root / "subject.png"
        output = self.root / "caption.png"
        Image.new("RGBA", (240, 240), (20, 30, 40, 190)).save(source)
        phrase = self.root / "text.txt"
        phrase.write_text("我没事", encoding="utf-8")
        original = source.read_bytes()
        args = ("caption", source, output, "--region", 50, 120, 130, 60,
                "--text-file", phrase, "--font", font, "--color", "#FFFFFF",
                "--stroke", "#000000", "--stroke-width", 1)
        self.cli(*args)
        with Image.open(output) as after:
            self.assertEqual(after.getpixel((49, 120)), (20, 30, 40, 190))
            self.assertEqual(after.getpixel((180, 170)), (20, 30, 40, 190))
            self.assertIn((255, 255, 255, 255), set(after.crop((50, 120, 180, 180)).getdata()))
        self.assertEqual(source.read_bytes(), original)
        self.cli(*args, success=False)


if __name__ == "__main__":
    unittest.main()
