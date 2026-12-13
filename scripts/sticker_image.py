"""Inspect and normalize local WeChat sticker images without modifying the source."""

from __future__ import annotations

from io import BytesIO
from pathlib import Path
import re
import struct
import zlib

from PIL import GifImagePlugin, Image, ImageChops, ImageColor, ImageOps, ImageSequence, PngImagePlugin


SUPPORTED_OUTPUTS = {"PNG", "JPEG", "GIF"}
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def inspect_image(path: Path) -> dict:
    path = Path(path)
    with Image.open(path) as image:
        width, height = image.size
        image_format = image.format
        frame_count = getattr(image, "n_frames", 1)
        loop = image.info.get("loop")
        orientation = image.getexif().get(274, 1) if frame_count == 1 else 1
        durations = []
        transparent, clear_background, visible = False, False, False
        for frame in ImageSequence.Iterator(image):
            lowest, highest = frame.convert("RGBA").getchannel("A").getextrema()
            transparent = transparent or lowest < 255
            clear_background = clear_background or lowest == 0
            visible = visible or highest > 0
            durations.append(int(frame.info.get("duration", 0) or 0))
    return {
        "width": width,
        "height": height,
        "format": image_format,
        "frames": frame_count,
        "animated": frame_count > 1,
        "transparent": transparent,
        "clear_background": clear_background,
        "visible": visible,
        "bytes": path.stat().st_size,
        "loop": loop,
        "durations": durations,
        "orientation": orientation,
    }


def _fit(image: Image.Image, size: tuple[int, int], fit: str, color: tuple | None) -> Image.Image:
    rgba = image.convert("RGBA")
    width, height = image.size
    target_width, target_height = size
    if fit == "crop":
        scale = max(target_width / width, target_height / height)
        method = Image.Resampling.BOX if scale < 1 else Image.Resampling.BICUBIC
        fitted = ImageOps.fit(rgba, size, method=method)
    else:
        scale = min(target_width / width, target_height / height)
        fitted_size = (max(1, round(width * scale)), max(1, round(height * scale)))
        method = Image.Resampling.BOX if scale < 1 else Image.Resampling.BICUBIC
        resized = rgba.resize(fitted_size, method) if fitted_size != rgba.size else rgba
        fitted = Image.new("RGBA", size)
        left = (target_width - fitted_size[0]) // 2
        top = (target_height - fitted_size[1]) // 2
        # The resized pixels already carry alpha. Pasting with an alpha mask
        # would multiply their coverage on partially transparent edges.
        fitted.paste(resized, (left, top))
    if color is not None:
        backdrop = Image.new("RGBA", size, color + (255,))
        return Image.alpha_composite(backdrop, fitted).convert("RGB")
    return fitted


def _png_chunk(kind: bytes, value: bytes) -> bytes:
    return struct.pack(">I", len(value)) + kind + value + struct.pack(">I", zlib.crc32(kind + value))


def _optimize_png_bytes(data: bytes) -> bytes:
    """Recompress the filtered raster while retaining every metadata chunk."""
    raster = []
    prefix = []
    suffix = []
    stream = BytesIO(data[len(PNG_SIGNATURE) :])
    while header := stream.read(8):
        length, kind = struct.unpack(">I4s", header)
        payload = stream.read(length)
        checksum = stream.read(4)
        if kind == b"IDAT":
            raster.append(payload)
        elif raster:
            suffix.append(header + payload + checksum)
        else:
            prefix.append(header + payload + checksum)
    recompressed = zlib.compress(zlib.decompress(b"".join(raster)), level=9)
    candidate = PNG_SIGNATURE + b"".join(prefix) + _png_chunk(b"IDAT", recompressed) + b"".join(suffix)
    if len(candidate) < len(data):
        with Image.open(BytesIO(data)) as original, Image.open(BytesIO(candidate)) as optimized:
            if original.mode == optimized.mode and original.tobytes() == optimized.tobytes():
                return candidate
    return data


def _appearance_metadata(original: Image.Image) -> dict:
    data = original.info
    result = {}
    if "dpi" in data:
        result["dpi"] = data["dpi"]
    if data.get("icc_profile") and original.mode in {"RGB", "RGBA", "RGBX", "P", "PA"}:
        result["icc_profile"] = data["icc_profile"]
    if original.format == "PNG":
        pnginfo = PngImagePlugin.PngInfo()
        if "gamma" in data:
            pnginfo.add(b"gAMA", struct.pack(">I", round(data["gamma"] * 100000)))
        if "chromaticity" in data:
            values = (round(value * 100000) for value in data["chromaticity"])
            pnginfo.add(b"cHRM", struct.pack(">8I", *values))
        if "srgb" in data:
            pnginfo.add(b"sRGB", bytes((data["srgb"],)))
        result["pnginfo"] = pnginfo
    return result


def _gif_infinite_loop(data: bytes) -> bytes:
    """Adjust loop metadata in place while preserving the encoded frame blocks."""
    result = bytearray(data)
    result[3:6] = b"89a"
    packed = result[10]
    first_block = 13 + (3 * (2 << (packed & 7)) if packed & 128 else 0)
    offset = first_block
    found = False
    try:
        while result[offset] != 0x3B:
            marker = result[offset]
            if marker == 0x21:
                if (
                    result[offset + 1 : offset + 3] == b"\xff\x0b"
                    and result[offset + 3 : offset + 14] in (b"NETSCAPE2.0", b"ANIMEXTS1.0")
                    and result[offset + 14 : offset + 16] == b"\x03\x01"
                ):
                    result[offset + 16 : offset + 18] = b"\x00\x00"
                    found = True
                offset += 2
            elif marker == 0x2C:
                packed = result[offset + 9]
                offset += 11 + (3 * (2 << (packed & 7)) if packed & 128 else 0)
            else:
                raise ValueError("unrecognized GIF data block")
            while result[offset]:
                offset += 1 + result[offset]
            offset += 1
    except IndexError as error:
        raise ValueError("incomplete GIF data block") from error
    if not found:
        result[first_block:first_block] = b"!\xff\x0bNETSCAPE2.0\x03\x01\x00\x00\x00"
    with Image.open(BytesIO(result)) as image:
        if image.info.get("loop") != 0:
            raise ValueError("GIF loop metadata could not be set")
    return bytes(result)


def _palette_frame(frame: Image.Image, reserve_transparency: bool) -> tuple[Image.Image, bool]:
    rgba = frame.convert("RGBA")
    rgb = rgba.convert("RGB")
    if reserve_transparency:
        alpha = rgba.getchannel("A")
        invisible = alpha.point([255] * 128 + [0] * 128)
        rgb.paste((0, 0, 0), mask=invisible)
        indexed = rgb.quantize(colors=255, dither=Image.Dither.NONE)
        indexed.paste(255, mask=invisible)
        palette = indexed.getpalette()
        indexed.putpalette(palette + [0] * (768 - len(palette)))
        indexed.info["transparency"] = 255
        changed_alpha = any(alpha.histogram()[1:255])
    else:
        indexed = rgb.quantize(colors=256, dither=Image.Dither.NONE)
        changed_alpha = False
    changed_colors = ImageChops.difference(rgb, indexed.convert("RGB")).getbbox() is not None
    return indexed, changed_colors or changed_alpha


def _gif_bytes(frames: list[Image.Image], durations: list[int], loop: int | None) -> tuple[bytes, bool]:
    transparent = any(frame.convert("RGBA").getchannel("A").getextrema()[0] < 255 for frame in frames)
    palette_frames = [_palette_frame(frame, transparent) for frame in frames]
    first = palette_frames[0][0]
    info = {"optimize": False}
    if loop is not None:
        info["loop"] = loop
    if transparent:
        info.update(background=255, transparency=255)
    header, _ = GifImagePlugin.getheader(first, info=info)
    output = BytesIO()
    output.writelines(header)
    for (frame, _), duration in zip(palette_frames, durations):
        params = {"duration": duration, "disposal": 2, "include_color_table": True}
        if transparent:
            params["transparency"] = 255
        # Encode complete frames individually to preserve duplicates and their delays.
        output.writelines(GifImagePlugin.getdata(frame, **params))
    output.write(b";")
    data = output.getvalue()
    with Image.open(BytesIO(data)) as decoded:
        if decoded.n_frames != len(frames) or decoded.info.get("loop") != loop:
            raise ValueError("GIF frame count or loop could not be preserved")
        for index, (frame, _) in enumerate(palette_frames):
            decoded.seek(index)
            if int(decoded.info.get("duration", 0)) != durations[index]:
                raise ValueError("GIF frame duration could not be preserved")
            expected = frame.convert("RGBA")
            actual = decoded.convert("RGBA")
            # Ignore RGB values beneath fully transparent pixels.
            if (expected.getchannel("A").tobytes() != actual.getchannel("A").tobytes()
                or ImageChops.difference(
                    Image.alpha_composite(Image.new("RGBA", actual.size), expected).convert("RGB"),
                    Image.alpha_composite(Image.new("RGBA", actual.size), actual).convert("RGB"),
                ).getbbox()):
                raise ValueError("GIF rendering could not preserve the encoded frames")
    return data, any(changed for _, changed in palette_frames)


def _still_bytes(
    image: Image.Image,
    output_format: str,
    metadata: dict,
    max_bytes: int | None,
    allow_lossy: bool,
    jpeg_min_quality: int,
) -> tuple[bytes, bool]:
    metadata = metadata.copy()
    if output_format == "PNG":
        buffer = BytesIO()
        if image.convert("RGBA").getchannel("A").getextrema()[0] == 255:
            image = image.convert("RGB")
        image.save(buffer, format="PNG", optimize=True, **metadata)
        return buffer.getvalue(), False
    if image.convert("RGBA").getchannel("A").getextrema()[0] < 255:
        raise ValueError("JPEG cannot preserve transparency; use PNG or choose an opaque background")
    metadata.pop("pnginfo", None)
    rgb = image.convert("RGB")
    step = 5 if jpeg_min_quality == 60 else 1
    for quality in range(95, jpeg_min_quality - 1, -step):
        buffer = BytesIO()
        try:
            rgb.save(buffer, format="JPEG", quality=quality, subsampling=0, optimize=True, **metadata)
        except OSError:
            # Optimized encoding can exhaust Pillow's buffer on very detailed images.
            buffer = BytesIO()
            rgb.save(buffer, format="JPEG", quality=quality, subsampling=0, **metadata)
        data = buffer.getvalue()
        if not allow_lossy or max_bytes is None or len(data) <= max_bytes:
            break
    return data, quality < 95


def render_image(
    source: Path,
    destination: Path,
    *,
    size: tuple[int, int],
    background: str = "preserve",
    color: str | None = None,
    fit: str = "contain",
    output_format: str = "PNG",
    max_bytes: int | None = None,
    allow_lossy: bool = False,
    preserve_gif_loop: bool = False,
    jpeg_min_quality: int = 60,
) -> list[str]:
    """Write a derivative and return notes describing metadata and visual changes."""
    source, destination = Path(source), Path(destination)
    if source.resolve() == destination.resolve():
        raise ValueError("the output must differ from the original image path")
    if fit not in {"contain", "crop"} or background not in {"preserve", "transparent", "solid"}:
        raise ValueError("unknown fit or background")
    output_format = output_format.upper().replace("JPG", "JPEG")
    if output_format not in SUPPORTED_OUTPUTS:
        raise ValueError("unsupported output format")
    if not all(isinstance(value, int) and value > 0 for value in size):
        raise ValueError("output dimensions must be positive integers")
    if not 1 <= jpeg_min_quality <= 95:
        raise ValueError("minimum JPEG quality must be between 1 and 95")
    if background == "solid" and (color is None or not re.fullmatch(r"#[0-9a-fA-F]{6}", color)):
        raise ValueError("solid backgrounds require an explicit #RRGGBB color")
    solid_color = ImageColor.getrgb(color) if background == "solid" else None

    original = inspect_image(source)
    gif_loop = original["loop"]
    if original["animated"] and not preserve_gif_loop:
        gif_loop = 0
    if background == "transparent" and not (original["transparent"] and original["visible"]):
        raise ValueError("the source needs an approved cutout before it can have a transparent background")
    if original["animated"] and (original["format"] != "GIF" or output_format != "GIF"):
        raise ValueError("animated input requires an existing GIF exported as GIF")

    notes = []
    source_size = (original["width"], original["height"])
    same_raster = source_size == size and original["orientation"] in {None, 1}
    needs_jpeg_reduction = (
        output_format == "JPEG" and allow_lossy and max_bytes is not None and original["bytes"] > max_bytes
    )
    if (same_raster and original["format"] == output_format and background != "solid"
        and not needs_jpeg_reduction):
        data = source.read_bytes()
        if output_format == "PNG" and max_bytes is not None and len(data) > max_bytes:
            data = _optimize_png_bytes(data)
            if len(data) < original["bytes"]:
                notes.append("已无损优化 PNG，保留原像素和附带信息")
        if output_format == "GIF" and original["loop"] != gif_loop:
            data = _gif_infinite_loop(data)
            notes.append("保留 GIF 图像数据，将循环标记设为无限播放")
        if not notes:
            notes.append("符合规格，直接复制原文件内容")
    else:
        with Image.open(source) as image:
            metadata = _appearance_metadata(image)
            if original["animated"]:
                frames = [
                    _fit(frame, size, fit, solid_color) for frame in ImageSequence.Iterator(image)
                ]
            else:
                frames = [_fit(ImageOps.exif_transpose(image), size, fit, solid_color)]
        if not same_raster:
            notes.append("等比缩放并居中补边" if fit == "contain" else "等比缩放并居中裁切")
        if original["orientation"] not in {None, 1}:
            notes.append("应用原图方向标记")
        if background == "solid":
            notes.append(f"使用指定底色 {color}")
        if output_format == "GIF":
            output_loop = gif_loop if original["animated"] or preserve_gif_loop else None
            data, quantized = _gif_bytes(frames, original["durations"], output_loop)
            if quantized:
                notes.append("GIF 编码使用有限色板及单级透明，已保留帧数和时长")
            if original["loop"] != gif_loop:
                notes.append("将 GIF 设置为无限循环")
            if max_bytes is not None and len(data) > max_bytes and len(frames) > 1:
                notes.append("保留帧数及节奏，待确认进一步的 GIF 体积优化")
        else:
            data, reduced_quality = _still_bytes(
                frames[0], output_format, metadata, max_bytes, allow_lossy, jpeg_min_quality
            )
            if reduced_quality:
                notes.append("按已选的有损压缩选项降低 JPEG 文件体积")

    if max_bytes is not None and len(data) > max_bytes:
        notes.append("超过文件体积提示值")
    destination.write_bytes(data)
    return notes
