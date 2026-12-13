"""Generate a local thumbnail picker for WeChat album, reward, and artist assets."""

import argparse
from base64 import b64encode
from dataclasses import dataclass
from io import BytesIO
import json
from pathlib import Path, PureWindowsPath
import re
import sys
from uuid import uuid4

from PIL import Image, ImageDraw, ImageFont, ImageOps, features

from sticker_prep import SOURCE_EXTENSIONS


TEMPLATE = Path(__file__).resolve().parents[1] / "assets" / "sticker-picker.html"
ROLES = {
    "cover": ("封面", "240 × 240 · 透明 PNG"),
    "banner": ("详情页横幅", "750 × 400 · JPG 或 PNG"),
    "icon": ("聊天页图标", "50 × 50 · 透明 PNG"),
    "reward_guide": ("赞赏引导图", "750 × 560 · JPG 或 PNG 或 GIF · 超过 500 KB 平台会压缩"),
    "reward_thanks": ("赞赏致谢图", "750 × 750 · JPG 或 PNG 或 GIF · 超过 500 KB 平台会压缩"),
    "artist_avatar": ("艺术家头像", "640 × 640 · PNG 或 JPEG · ≤ 500 KB"),
    "artist_banner": ("艺术家主页横幅", "750 × 400 · PNG 或 JPEG · ≤ 80 KB"),
}
DEFAULT_ROLES = ("cover", "banner", "icon")
MAX_FRAGMENT_BYTES = 1024 * 1024
THUMBNAIL_RENDERINGS = ((192, 88), (152, 83), (120, 77), (88, 70))


@dataclass
class Candidate:
    name: str
    width: int
    height: int
    thumbnail: Image.Image


def natural_name(path: Path) -> list[str | int]:
    chunks = re.split(r"([0-9]+)", path.name.casefold())
    return [int(chunk) if index % 2 else chunk for index, chunk in enumerate(chunks)]


def read_candidates(source: Path, exclude: tuple[str, ...] = ()) -> list[Candidate]:
    images = sorted(
        (path for path in source.iterdir() if path.is_file() and path.suffix.lower() in SOURCE_EXTENSIONS),
        key=natural_name,
    )
    image_names = {path.name.casefold() for path in images}
    excluded_names = set()
    for name in exclude:
        if name in ("", ".", "..") or PureWindowsPath(name).name != name:
            raise ValueError(f"--exclude 只能填写原图文件名：{name}")
        normalized = name.casefold()
        if normalized not in image_names:
            raise ValueError(f"找不到要排除的原图：{name}")
        excluded_names.add(normalized)

    candidates = []
    largest_size = THUMBNAIL_RENDERINGS[0][0]
    for path in images:
        if path.name.casefold() in excluded_names:
            continue
        try:
            with Image.open(path) as original:
                image = ImageOps.exif_transpose(original)
                width, height = image.size
                image.thumbnail((largest_size, largest_size), Image.Resampling.LANCZOS)
                thumbnail = image.convert("RGBA")
        except (OSError, ValueError, SyntaxError, EOFError, Image.DecompressionBombError):
            print(f"跳过无法读取的图片：{path.name}", file=sys.stderr)
            continue
        candidates.append(Candidate(path.name, width, height, thumbnail))
    if not candidates:
        if excluded_names:
            raise ValueError(f"排除指定原图后没有剩余候选：{source}")
        raise ValueError(f"素材目录里没有可读取的图片：{source}")
    return candidates


def encode_thumbnail(candidate: Candidate, size: int, quality: int) -> str:
    image = candidate.thumbnail.copy()
    image.thumbnail((size, size), Image.Resampling.LANCZOS)
    buffer = BytesIO()
    if image.getchannel("A").getextrema()[0] == 255:
        mime = "jpeg"
        image.convert("RGB").save(buffer, format="JPEG", quality=quality, optimize=True)
    elif features.check("webp"):
        mime = "webp"
        image.save(buffer, format="WEBP", quality=quality, method=4)
    else:
        mime = "png"
        image.save(buffer, format="PNG", optimize=True)
    return f"data:image/{mime};base64,{b64encode(buffer.getvalue()).decode('ascii')}"


def make_picker(source: Path, candidates: list[Candidate], role_keys: list[str]) -> bytes:
    template = TEMPLATE.read_text(encoding="utf-8-sig")
    if "__PICKER_ROOT__" not in template or template.count("__PICKER_DATA__") != 1:
        raise ValueError("选图模板缺少数据位置。")
    template = template.replace("__PICKER_ROOT__", f"wechat-picker-{uuid4().hex}")
    roles = [{"key": key, "label": ROLES[key][0], "spec": ROLES[key][1]} for key in role_keys]
    for size, quality in THUMBNAIL_RENDERINGS:
        images = [
            {
                "id": str(index),
                "name": item.name,
                "url": encode_thumbnail(item, size, quality),
                "width": item.width,
                "height": item.height,
            }
            for index, item in enumerate(candidates, 1)
        ]
        data = json.dumps({"source": str(source), "roles": roles, "images": images}, ensure_ascii=False)
        script_safe = data.translate({ord("<"): r"\u003c", ord(">"): r"\u003e", ord("&"): r"\u0026"})
        output = template.replace("__PICKER_DATA__", script_safe).encode("utf-8")
        if len(output) < MAX_FRAGMENT_BYTES:
            return output
    raise ValueError("选图面板超过 1 MiB。请拆分素材目录，或使用缩略图总览。")


def contact_font() -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for font in (
        "C:/Windows/Fonts/msyh.ttc",
        "/System/Library/Fonts/PingFang.ttc",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    ):
        if Path(font).is_file():
            return ImageFont.truetype(font, 16)
    return ImageFont.load_default(size=16)


def fit_filename(name: str, font: ImageFont.FreeTypeFont | ImageFont.ImageFont, width: int) -> str:
    if font.getlength(name) <= width:
        return name
    while name and font.getlength(f"{name}…") > width:
        name = name[:-1]
    return f"{name}…"


def make_contact_sheet(candidates: list[Candidate]) -> bytes:
    columns = min(3, len(candidates))
    rows = (len(candidates) + columns - 1) // columns
    tile_width, tile_height, gap = 176, 156, 12
    sheet = Image.new(
        "RGB",
        (columns * tile_width + (columns + 1) * gap, rows * tile_height + (rows + 1) * gap),
        "#f5f5f5",
    )
    draw = ImageDraw.Draw(sheet)
    font = contact_font()
    for index, candidate in enumerate(candidates):
        row, column = divmod(index, columns)
        x = gap + column * (tile_width + gap)
        y = gap + row * (tile_height + gap)
        draw.rectangle((x, y, x + tile_width - 1, y + tile_height - 1), fill="#ffffff")
        tile = candidate.thumbnail.copy()
        tile.thumbnail((tile_width - 12, 114), Image.Resampling.LANCZOS)
        position = (x + (tile_width - tile.width) // 2, y + 7 + (114 - tile.height) // 2)
        sheet.paste(tile, position, tile)
        caption = fit_filename(f"{index + 1}  {candidate.name}", font, tile_width - 16)
        draw.text((x + 8, y + 126), caption, font=font, fill="#242424")
    buffer = BytesIO()
    sheet.save(buffer, format="PNG", optimize=True)
    return buffer.getvalue()


def write_new_files(products: dict[Path, bytes]) -> None:
    created = []
    try:
        for path, content in products.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as output:
                created.append(path)
                output.write(content)
    except OSError:
        for path in created:
            path.unlink(missing_ok=True)
        raise


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="Original image directory.")
    parser.add_argument("--out", type=Path, required=True, help="New HTML fragment path.")
    parser.add_argument(
        "--roles", choices=list(ROLES), nargs="+", default=DEFAULT_ROLES,
        help="Requested asset roles. Defaults to cover, banner, and icon.",
    )
    parser.add_argument("--exclude", action="append", default=[], metavar="FILE",
                        help="Omit a source filename. Can be used multiple times.")
    parser.add_argument("--contact-sheet", type=Path, help="Optional new PNG contact-sheet path.")
    args = parser.parse_args()

    source = args.source.resolve()
    output = args.out.resolve()
    targets = {output: ".html"}
    if args.contact_sheet:
        sheet = args.contact_sheet.resolve()
        if sheet == output:
            parser.error("请选择两个不同的输出路径。")
        targets[sheet] = ".png"

    try:
        if not source.is_dir():
            raise ValueError(f"找不到素材目录：{source}")
        for target, suffix in targets.items():
            if target.suffix.lower() != suffix:
                raise ValueError(f"输出应使用 {suffix} 扩展名：{target}")
            if target.exists():
                raise ValueError(f"输出文件已存在：{target}")
            if target.is_relative_to(source):
                raise ValueError(f"请将选图输出保存到素材目录之外：{target}")
        candidates = read_candidates(source, tuple(args.exclude))
        roles = list(dict.fromkeys(args.roles))
        products = {}
        if args.contact_sheet:
            products[sheet] = make_contact_sheet(candidates)
        products[output] = make_picker(source, candidates, roles)
        write_new_files(products)
    except (OSError, ValueError) as error:
        parser.error(str(error))

    for path in products:
        print(path)


if __name__ == "__main__":
    main()
