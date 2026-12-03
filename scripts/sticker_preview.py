"""Prepare local background and text-contrast previews for WeChat stickers."""

import argparse
from io import BytesIO
import json
from pathlib import Path
import re
from statistics import median

from PIL import Image, ImageChops, ImageColor, ImageDraw, ImageFont, ImageOps


LIGHT_BACKGROUND = "#F6F7F9"
DARK_BACKGROUND = "#202225"


def read_image(path: Path, *, static_only: bool = False) -> Image.Image:
    with Image.open(path) as source:
        if static_only and getattr(source, "n_frames", 1) != 1:
            raise ValueError("This operation requires a static source image.")
        image = ImageOps.exif_transpose(source).convert("RGBA")
        if source.mode not in {"RGB", "RGBA", "P"}:
            image.info.pop("icc_profile", None)
        return image


def save_png(image: Image.Image, path: Path) -> None:
    if path.suffix.lower() != ".png":
        raise ValueError("The output file must end in .png.")
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    try:
        with path.open("xb") as output:
            output.write(buffer.getbuffer())
    except FileExistsError:
        raise ValueError(f"Output already exists: {path}") from None


def image_region(
    size: tuple[int, int], region: tuple[int, int, int, int]
) -> tuple[int, int, int, int]:
    width, height = size
    x, y, region_width, region_height = region
    right = x + region_width
    bottom = y + region_height
    if not (0 <= x < right <= width and 0 <= y < bottom <= height):
        raise ValueError(f"Region must fit the oriented {width} x {height} image.")
    return x, y, right, bottom


def read_mask(path: Path, size: tuple[int, int]) -> Image.Image:
    with Image.open(path) as source:
        mask = ImageOps.exif_transpose(source)
        if mask.size != size:
            raise ValueError("Mask dimensions must match the oriented source image.")
        if mask.mode not in {"1", "L"}:
            rgb = mask.convert("RGB")
            red, green, blue = rgb.split()
            if ImageChops.difference(red, green).getbbox() or ImageChops.difference(red, blue).getbbox():
                raise ValueError("Use a grayscale mask: white retains, black removes.")
        return mask.convert("L")


def rectangle_mask(image: Image.Image, box: tuple[int, int, int, int]) -> Image.Image:
    if image_region(image.size, box) == (0, 0, *image.size):
        raise ValueError("The rectangle must leave some background outside it.")
    try:
        import cv2
        import numpy as np
    except ImportError as error:
        raise ValueError("Rectangle cutout needs OpenCV. The --mask option uses Pillow only.") from error

    photo = np.asarray(image.convert("RGB"))
    mask = np.zeros(photo.shape[:2], dtype=np.uint8)
    background = np.zeros((1, 65), dtype=np.float64)
    foreground = np.zeros((1, 65), dtype=np.float64)
    try:
        cv2.grabCut(photo, mask, box, background, foreground, 5, cv2.GC_INIT_WITH_RECT)
    except cv2.error as error:
        raise ValueError("Could not isolate the subject from this rectangle. Try a grayscale mask.") from error
    selected = (mask == cv2.GC_FGD) | (mask == cv2.GC_PR_FGD)
    return Image.fromarray(selected.astype(np.uint8) * 255)


def cutout(args: argparse.Namespace) -> None:
    image = read_image(args.source, static_only=True)
    if args.mask is not None:
        mask = read_mask(args.mask, image.size)
    else:
        mask = rectangle_mask(image, tuple(args.box))

    alpha = ImageChops.multiply(image.getchannel("A"), mask)
    if alpha.getextrema()[1] == 0:
        raise ValueError("The mask removes all visible pixels.")
    image.putalpha(alpha)
    save_png(image, args.output)


def parse_size(value: str) -> tuple[int, int]:
    match = re.fullmatch(r"([1-9]\d*)x([1-9]\d*)", value, flags=re.IGNORECASE)
    if match is None:
        raise argparse.ArgumentTypeError("Use WIDTHxHEIGHT, for example 240x240.")
    width, height = match.groups()
    return int(width), int(height)


def preview(args: argparse.Namespace) -> None:
    size = args.size
    paths = [args.original, *args.candidate]
    width, height = size
    gap = 14
    label_height = 22
    row_height = height + label_height + gap
    lefts = (gap, width + 2 * gap)
    sheet = Image.new(
        "RGB",
        (2 * width + 3 * gap, len(paths) * row_height + label_height + gap),
        "#DBE1E8",
    )
    draw = ImageDraw.Draw(sheet)
    for left, title in zip(lefts, ("Light", "Dark")):
        draw.text((left, 6), title, fill="#171717")

    for index, path in enumerate(paths):
        source = ImageOps.contain(read_image(path), size, Image.Resampling.BOX)
        top = label_height + index * row_height
        label = "Original" if index == 0 else f"Option {index}"
        draw.text((gap, top + 2), label, fill="#171717")
        offset = ((width - source.width) // 2, (height - source.height) // 2)
        for left, color in zip(lefts, (LIGHT_BACKGROUND, DARK_BACKGROUND)):
            sample = Image.new("RGBA", size, color)
            sample.alpha_composite(source, offset)
            sheet.paste(sample.convert("RGB"), (left, top + label_height))
    save_png(sheet, args.output)


def luminance(color: tuple[int, int, int]) -> float:
    red, green, blue = (channel / 255 for channel in color)
    linear = [
        value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4
        for value in (red, green, blue)
    ]
    return sum(weight * value for weight, value in zip((0.2126, 0.7152, 0.0722), linear))


def contrast(args: argparse.Namespace) -> None:
    image = read_image(args.source)
    box = image_region(image.size, tuple(args.region))
    sample = ImageOps.contain(image.crop(box), (96, 96), Image.Resampling.NEAREST)
    backdrop = Image.new("RGBA", sample.size, ImageColor.getcolor(args.backdrop, "RGB"))
    backdrop.alpha_composite(sample)
    background = [luminance(color) for color in backdrop.convert("RGB").getdata()]
    choices = []
    for color in ("#171717", "#FFFFFF"):
        ink = luminance(ImageColor.getrgb(color))
        scores = sorted(
            (max(ink, background_value) + 0.05) / (min(ink, background_value) + 0.05)
            for background_value in background
        )
        choices.append(
            {
                "color": color,
                "median_ratio": round(median(scores), 2),
                "lower_decile_ratio": round(scores[(len(scores) - 1) // 10], 2),
            }
        )
    preferred = max(choices, key=lambda item: (item["lower_decile_ratio"], item["median_ratio"]))
    backing = preferred["lower_decile_ratio"] < 4.5
    print(
        json.dumps(
            {
                "region": args.region,
                "backdrop": args.backdrop,
                "choices": choices,
                "suggested_text": preferred["color"],
                "needs_backing": backing,
                "suggested_backing": next(
                    (choice["color"] for choice in choices if backing and choice != preferred), None
                ),
            },
            indent=2,
        )
    )



def caption(args: argparse.Namespace) -> None:
    text = args.text_file.read_text(encoding="utf-8-sig").rstrip("\r\n")
    if not text.strip():
        raise ValueError("The caption text is empty.")
    if args.stroke_width < 0 or (args.stroke_width and args.stroke is None):
        raise ValueError("A positive stroke width requires a stroke color.")

    image = read_image(args.source, static_only=True)
    left, top, right, bottom = image_region(image.size, tuple(args.region))
    width, height = right - left, bottom - top
    overlay = Image.new("RGBA", (width, height))
    draw = ImageDraw.Draw(overlay)
    padding = max(2, min(width, height) // 12) if args.backing else 0
    best = None
    smallest, largest = 8, height * 2
    while smallest <= largest:
        size = (smallest + largest) // 2
        font = ImageFont.truetype(args.font, size)
        spacing = max(1, size // 8)
        bounds = draw.multiline_textbbox(
            (0, 0), text, font=font, align="center", spacing=spacing, stroke_width=args.stroke_width,
        )
        text_width, text_height = bounds[2] - bounds[0], bounds[3] - bounds[1]
        if text_width + 2 * padding <= width and text_height + 2 * padding <= height:
            best = font, spacing, bounds
            smallest = size + 1
        else:
            largest = size - 1
    if best is None:
        raise ValueError("The caption is too large for this region. Choose a larger region or use line breaks.")
    font, spacing, bounds = best
    text_width, text_height = bounds[2] - bounds[0], bounds[3] - bounds[1]
    x, y = (width - text_width) // 2, (height - text_height) // 2
    if args.backing:
        draw.rounded_rectangle(
            (x - padding, y - padding, x + text_width + padding - 1, y + text_height + padding - 1),
            radius=padding,
            fill=args.backing,
        )
    draw.multiline_text(
        (x - bounds[0], y - bounds[1]), text, font=font, fill=args.color, align="center",
        spacing=spacing, stroke_width=args.stroke_width, stroke_fill=args.stroke,
    )
    image.alpha_composite(overlay, (left, top))
    save_png(image, args.output)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    region_labels = ("X", "Y", "WIDTH", "HEIGHT")

    cutout_parser = commands.add_parser("cutout", help="Create a static transparent PNG candidate.")
    cutout_parser.add_argument("source", type=Path)
    cutout_parser.add_argument("output", type=Path)
    selection = cutout_parser.add_mutually_exclusive_group(required=True)
    selection.add_argument("--mask", type=Path, help="Grayscale mask matching oriented source dimensions.")
    selection.add_argument("--box", type=int, nargs=4, metavar=region_labels, help="Approximate subject rectangle.")
    cutout_parser.set_defaults(run=cutout)

    preview_parser = commands.add_parser("preview", help="Compare the first frames on light and dark backgrounds.")
    preview_parser.add_argument("output", type=Path)
    preview_parser.add_argument("--original", type=Path, required=True)
    preview_parser.add_argument("--candidate", type=Path, action="append", required=True)
    preview_parser.add_argument("--size", type=parse_size, default=(240, 240))
    preview_parser.set_defaults(run=preview)

    contrast_parser = commands.add_parser("contrast", help="Compare text colors against the proposed placement.")
    contrast_parser.add_argument("source", type=Path)
    contrast_parser.add_argument("--region", type=int, nargs=4, metavar=region_labels, required=True)
    contrast_parser.add_argument("--backdrop", default="#FFFFFF", help="Backdrop for transparent pixels.")
    contrast_parser.set_defaults(run=contrast)


    caption_parser = commands.add_parser("caption", help="Lay approved text over the selected region of a clean static image.")
    caption_parser.add_argument("source", type=Path)
    caption_parser.add_argument("output", type=Path)
    caption_parser.add_argument("--region", type=int, nargs=4, metavar=region_labels, required=True)
    caption_parser.add_argument("--text-file", type=Path, required=True, help="UTF-8 text with the approved wording.")
    caption_parser.add_argument("--font", type=Path, required=True, help="Local TTF, OTF or TTC font file.")
    caption_parser.add_argument("--color", default="#FFFFFF", help="Caption color.")
    caption_parser.add_argument("--stroke", help="Optional stroke color.")
    caption_parser.add_argument("--stroke-width", type=int, default=0)
    caption_parser.add_argument("--backing", help="Optional backing color.")
    caption_parser.set_defaults(run=caption)

    args = parser.parse_args()
    try:
        args.run(args)
    except (OSError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
