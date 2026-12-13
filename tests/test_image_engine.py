from __future__ import annotations

from pathlib import Path
from random import Random
import sys
import tempfile
import unittest

from PIL import GifImagePlugin, Image, PngImagePlugin

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from sticker_image import inspect_image, render_image


class ImageEngineTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.folder = Path(self.temp.name)
        self.addCleanup(self.temp.cleanup)

    def test_non_square_transparent_png_keeps_proportions_and_partial_alpha(self):
        source = self.folder / "original.png"
        picture = Image.new("RGBA", (320, 160), "red")
        picture.putpixel((0, 0), (255, 0, 0, 50))
        picture.save(source)
        destination = self.folder / "square.png"
        render_image(source, destination, size=(240, 240))
        with Image.open(destination) as image:
            self.assertEqual(image.size, (240, 240))
            self.assertEqual(image.getchannel("A").getbbox(), (0, 60, 240, 180))
            self.assertLess(image.getpixel((0, 60))[3], 255)
            self.assertEqual(image.getpixel((20, 54))[3], 0)
        self.assertTrue(inspect_image(destination)["transparent"])

    def test_unchanged_transparent_source_is_copied_byte_for_byte(self):
        source = self.folder / "input.png"
        destination = self.folder / "output.png"
        data = PngImagePlugin.PngInfo()
        data.add_text("Author", "Original drawing")
        image = Image.new("RGBA", (240, 240))
        image.paste("blue", (10, 10, 220, 220))
        image.save(source, pnginfo=data)
        render_image(source, destination, size=(240, 240), background="transparent")
        self.assertEqual(destination.read_bytes(), source.read_bytes())

    def test_opaque_source_requires_cutout_for_transparent_mode(self):
        source = self.folder / "opaque.jpg"
        Image.new("RGB", (40, 20), "red").save(source)
        destination = self.folder / "out.png"
        with self.assertRaisesRegex(ValueError, "cutout"):
            render_image(source, destination, size=(240, 240), background="transparent")
        self.assertFalse(destination.exists())

    def test_solid_background_keeps_selected_colour(self):
        source = self.folder / "input.png"
        image = Image.new("RGBA", (100, 200))
        image.paste("red", (20, 30, 80, 170))
        image.save(source)
        destination = self.folder / "output.png"
        render_image(source, destination, size=(240, 240), background="solid", color="#112233")
        with Image.open(destination) as image:
            self.assertEqual(image.mode, "RGB")
            self.assertEqual(image.getpixel((0, 0)), (17, 34, 51))
            self.assertEqual(image.getpixel((120, 120)), (255, 0, 0))
        self.assertFalse(inspect_image(destination)["transparent"])

    def test_preserve_will_not_discard_alpha_for_jpeg(self):
        source = self.folder / "input.png"
        Image.new("RGBA", (25, 15)).save(source)
        destination = self.folder / "output.jpg"
        with self.assertRaisesRegex(ValueError, "JPEG"):
            render_image(source, destination, size=(240, 240), output_format="JPEG")
        self.assertFalse(destination.exists())

    def test_threshold_optimization_preserves_pixels_and_text(self):
        source = self.folder / "uncompressed.png"
        destination = self.folder / "optimized.png"
        info = PngImagePlugin.PngInfo()
        info.add_text("Comment", "Original metadata")
        original = Image.new("RGBA", (240, 240), (20, 20, 50, 200))
        original.save(source, compress_level=0, pnginfo=info)
        render_image(source, destination, size=(240, 240), max_bytes=1024)
        self.assertLess(destination.stat().st_size, source.stat().st_size)
        with Image.open(destination) as image:
            self.assertEqual(image.info["Comment"], "Original metadata")
            self.assertEqual(image.tobytes(), original.tobytes())

    def test_gif_resize_preserves_duplicate_frames_and_animation_timing(self):
        source = self.folder / "input.gif"
        destination = self.folder / "resized.gif"
        first = Image.new("P", (80, 40), 255)
        first.putpalette([255, 0, 0, 0, 255, 0] + [0] * (256 * 3 - 6))
        first.paste(0, (0, 2, 20, 37))
        last = first.copy()
        last.paste(255, (0, 2, 20, 37))
        last.paste(1, (60, 3, 80, 36))
        with source.open("wb") as fp:
            header, _ = GifImagePlugin.getheader(first, info={"background": 255, "transparency": 255})
            fp.write(b"".join(header))
            for frame, duration in [(first, 50), (first, 70), (last, 130)]:
                fp.write(b"".join(GifImagePlugin.getdata(
                    frame, duration=duration, transparency=255, disposal=2, include_color_table=True
                )))
            fp.write(b";")
        self.assertEqual(inspect_image(source)["frames"], 3)
        render_image(source, destination, size=(240, 240), output_format="GIF")
        details = inspect_image(destination)
        self.assertEqual((details["width"], details["height"]), (240, 240))
        self.assertEqual(details["frames"], 3)
        self.assertEqual(details["durations"], [50, 70, 130])
        self.assertEqual(details["loop"], 0)
        self.assertTrue(details["transparent"])
        with Image.open(destination) as image:
            self.assertEqual(image.convert("RGBA").getpixel((20, 100)), (255, 0, 0, 255))
            image.seek(2)
            self.assertEqual(image.convert("RGBA").getpixel((20, 100))[3], 0)
            self.assertEqual(image.convert("RGBA").getpixel((220, 100)), (0, 255, 0, 255))

    def test_same_size_gif_updates_loop_metadata_without_reencoding(self):
        source = self.folder / "finite.gif"
        destination = self.folder / "looping.gif"
        frames = [Image.new("RGB", (240, 240), color) for color in ("red", "blue")]
        frames[0].save(source, save_all=True, append_images=frames[1:], loop=1, duration=[40, 90])
        original = source.read_bytes()
        finite = b"!\xff\x0bNETSCAPE2.0\x03\x01\x01\x00\x00"
        infinite = b"!\xff\x0bNETSCAPE2.0\x03\x01\x00\x00\x00"
        self.assertEqual(original.count(finite), 1)
        render_image(source, destination, size=(240, 240), output_format="GIF")
        self.assertEqual(destination.read_bytes(), original.replace(finite, infinite))
        self.assertEqual(inspect_image(destination)["loop"], 0)

    def test_gif_can_keep_finite_or_absent_loop_after_resize(self):
        for loop in (None, 2):
            with self.subTest(loop=loop):
                source = self.folder / f"loop-{loop}.gif"
                resized = self.folder / f"resized-{loop}.gif"
                unchanged = self.folder / f"unchanged-{loop}.gif"
                frames = [Image.new("RGB", (70, 35), color) for color in ("red", "blue")]
                options = {} if loop is None else {"loop": loop}
                frames[0].save(
                    source, save_all=True, append_images=frames[1:], duration=[40, 90], **options
                )

                render_image(source, resized, size=(140, 70), output_format="GIF", preserve_gif_loop=True)
                render_image(source, unchanged, size=(70, 35), output_format="GIF", preserve_gif_loop=True)
                details = inspect_image(resized)
                self.assertEqual((details["width"], details["height"]), (140, 70))
                self.assertEqual(details["durations"], [40, 90])
                self.assertEqual(details["loop"], loop)
                self.assertEqual(unchanged.read_bytes(), source.read_bytes())

    def test_jpeg_quality_search_can_reach_strict_banner_limit(self):
        source = self.folder / "detailed.png"
        default = self.folder / "default.jpg"
        reduced = self.folder / "reduced.jpg"
        untouched = self.folder / "untouched.jpg"
        size = (750, 400)
        pixels = Random(755).randbytes(size[0] * size[1])
        Image.frombytes("L", size, pixels).convert("RGB").save(source)
        options = dict(size=size, output_format="JPEG", max_bytes=80_000, allow_lossy=True)

        render_image(source, default, **options)
        self.assertGreater(default.stat().st_size, 80_000)
        render_image(source, reduced, **options, jpeg_min_quality=1)
        self.assertLessEqual(reduced.stat().st_size, 80_000)
        render_image(reduced, untouched, **options, jpeg_min_quality=1)
        self.assertEqual(untouched.read_bytes(), reduced.read_bytes())

    def test_exif_oriented_photo_is_transposed_once(self):
        source = self.folder / "oriented.jpg"
        destination = self.folder / "converted.png"
        image = Image.new("RGB", (40, 20), "green")
        tags = image.getexif()
        tags[274] = 6
        image.save(source, exif=tags.tobytes())
        self.assertEqual(inspect_image(source)["orientation"], 6)
        render_image(source, destination, size=(40, 40))
        with Image.open(destination) as result:
            self.assertEqual(result.getchannel("A").getbbox(), (10, 0, 30, 40))
            self.assertEqual(result.getexif().get(274, 1), 1)


if __name__ == "__main__":
    unittest.main()
