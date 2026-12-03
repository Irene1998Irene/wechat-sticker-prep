import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import zipfile

from PIL import Image, ImageDraw

CLI = Path(__file__).resolve().parents[1] / "scripts" / "sticker_prep.py"


def png(path, size, transparent=False):
    mode = "RGBA" if transparent else "RGB"
    image = Image.new(mode, size, (0, 0, 0, 0) if transparent else "#39a8da")
    if transparent:
        ImageDraw.Draw(image).ellipse((15, 8, size[0] - 16, size[1] - 9), fill="#D65044")
    image.save(path)
    return path


class PreparationTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.originals = self.root / "originals"
        self.originals.mkdir()
        self.plan = self.root / "plan.json"
        self.output = self.root / "result"

    def cli(self, *arguments):
        result = subprocess.run(
            [sys.executable, str(CLI), *map(str, arguments)], capture_output=True,
            text=True, encoding="utf-8", check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def build(self, assets, mode="partial", want_zip=False, **options):
        self.plan.write_text(json.dumps({"mode": mode, "assets": assets, **options}), encoding="utf-8")
        flags = ["--zip"] if want_zip else []
        return self.cli("build", self.plan, "--out", self.output, *flags)

    def test_inspect_reads_true_alpha_and_skips_directories(self):
        png(self.originals / "transparent.png", (400, 200), True)
        png(self.originals / "photo.png", (200, 200))
        (self.originals / "nested").mkdir()
        png(self.originals / "nested" / "extra.png", (200, 200))
        result = self.cli("inspect", self.originals)
        self.assertEqual([(item["name"], item["transparent"]) for item in result["images"]],
                         [("photo.png", False), ("transparent.png", True)])

    def test_partial_build_preserves_input_and_reuses_exact_package(self):
        original = png(self.originals / "original.png", (240, 240), True)
        data = original.read_bytes()
        assets = [{"role": "main", "source": "originals/original.png"}]
        first = self.build(assets)
        self.assertEqual(first["status"], "ready")
        produced = Path(first["directory"]) / "main/01.png"
        self.assertEqual(produced.read_bytes(), data)
        self.assertEqual(original.read_bytes(), data)
        second = self.build(assets)
        self.assertTrue(second["reused"])
        self.assertEqual(second["directory"], first["directory"])
        produced.write_bytes(b"manual change")
        third = self.build(assets)
        self.assertNotEqual(third["directory"], first["directory"])
        self.assertEqual(produced.read_bytes(), b"manual change")
        self.assertEqual((Path(third["directory"]) / "main/01.png").read_bytes(), data)

    def test_opaque_cover_and_transparent_banner_need_decisions(self):
        opaque = png(self.originals / "opaque.png", (300, 200))
        transparent = png(self.originals / "alpha.png", (400, 240), True)
        initial = self.build([{"role": "cover", "source": str(opaque)},
                              {"role": "banner", "source": str(transparent)}])
        self.assertEqual(initial["status"], "needs_review")
        self.assertEqual([row["state"] for row in initial["assets"]], ["pending", "pending"])
        revised = self.build([
            {"role": "cover", "source": str(opaque), "edited_source": str(transparent),
             "background": "transparent"},
            {"role": "banner", "source": str(transparent), "background": "solid", "color": "#225577"},
        ])
        self.assertEqual(revised["status"], "ready")
        output = Path(revised["directory"])
        with Image.open(output / "cover.png") as cover, Image.open(output / "banner.png") as banner:
            self.assertEqual(cover.getchannel("A").getextrema(), (0, 255))
            self.assertEqual((banner.size, banner.getpixel((0, 0))[:3]), ((750, 400), (34, 85, 119)))

    def test_album_package_is_complete_and_only_ready_album_is_zipped(self):
        opaque = png(self.originals / "banner.png", (750, 400))
        sources = []
        for i in range(8):
            path = png(self.originals / f"sticker_{i}.png", (320, 200), True)
            sources.append({"role": "main", "source": str(path)})
        incomplete = self.build(sources, mode="album", want_zip=True)
        self.assertEqual(incomplete["status"], "needs_review")
        self.assertFalse((Path(incomplete["directory"]) / "submission.zip").exists())
        assets = sources + [{"role": "cover", "source": sources[0]["source"]},
                            {"role": "icon", "source": sources[1]["source"]},
                            {"role": "banner", "source": str(opaque)}]
        complete = self.build(assets, mode="album", want_zip=True)
        self.assertEqual(complete["status"], "ready")
        with zipfile.ZipFile(Path(complete["directory"]) / "submission.zip") as archive:
            self.assertEqual(set(archive.namelist()),
                             {"banner.png", "cover.png", "chat_icon.png",
                              *(f"main/{i:02d}.png" for i in range(1, 9))})

    def test_mixed_album_waits_for_user_choice(self):
        static = png(self.originals / "still.png", (120, 120))
        animated = self.originals / "moving.gif"
        frames = [Image.new("RGB", (120, 120), color) for color in ("red", "blue")]
        frames[0].save(animated, save_all=True, append_images=frames[1:], loop=0, duration=[90, 120])
        assets = [{"role": "main", "source": str(path)} for path in (static, animated)]
        outcome = self.build(assets, mode="album")
        self.assertEqual(outcome["status"], "needs_review")
        self.assertIn("MIXED_ALBUM", [issue["code"] for issue in outcome["issues"]])
        self.assertTrue(all(item["state"] == "pending" for item in outcome["assets"]))


    def test_approved_gif_frame_is_usable_for_icon_without_erasing_provenance(self):
        animated = self.originals / "moving.gif"
        left = Image.new("RGBA", (100, 100))
        right = left.copy()
        ImageDraw.Draw(left).rectangle((10, 15, 35, 55), fill="red")
        ImageDraw.Draw(right).rectangle((35, 15, 60, 55), fill="red")
        left.save(animated, save_all=True, append_images=[right], duration=80, loop=0, disposal=2)
        selected = self.originals / "selected.png"
        right.save(selected)
        result = self.build([{"role": "icon", "source": str(animated), "edited_source": str(selected)}])
        self.assertEqual(result["status"], "ready")
        row = result["assets"][0]
        self.assertTrue(row["input"]["animated"])
        self.assertFalse(row["output"]["animated"])
        self.assertTrue(row["output"]["transparent"])

    def test_fully_empty_transparent_main_is_held_for_review(self):
        source = self.originals / "empty.png"
        Image.new("RGBA", (240, 240)).save(source)
        result = self.build([{"role": "main", "source": str(source)}])
        self.assertEqual(result["status"], "needs_review")
        self.assertIsNone(result["assets"][0]["output"])

    def test_same_original_can_supply_different_approved_expressions(self):
        original = png(self.originals / "portrait.png", (240, 240))
        approved = []
        for i, color in enumerate(("red", "blue")):
            new = self.originals / f"caption_{i}.png"
            with Image.open(original) as image:
                ImageDraw.Draw(image).text((30, 33), str(i), fill=color)
                image.save(new)
            approved.append({"role": "main", "source": str(original), "edited_source": str(new)})
        result = self.build(approved)
        self.assertEqual(result["status"], "ready")
        self.assertNotEqual(*(row["output"]["sha256"] for row in result["assets"]))


    def test_cover_requires_fully_transparent_background_not_a_faint_rectangle(self):
        source = self.originals / "faint.png"
        Image.new("RGBA", (240, 240), (20, 40, 60, 220)).save(source)
        result = self.build([{"role": "cover", "source": str(source)}])
        self.assertEqual(result["status"], "needs_review")
        self.assertIsNone(result["assets"][0]["output"])


if __name__ == "__main__":
    unittest.main()
