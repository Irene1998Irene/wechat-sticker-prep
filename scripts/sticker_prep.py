"""Inspect source images and build a local WeChat sticker package from an approved plan."""

import argparse
from collections import Counter
from hashlib import file_digest, sha256
import json
import os
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

from PIL import Image

from sticker_image import inspect_image, render_image


ROLES = {
    "main": ((240, 240), 500 * 1024, "表情主图"),
    "cover": ((240, 240), 500 * 1024, "表情封面图"),
    "icon": ((50, 50), 100 * 1024, "聊天页图标"),
    "banner": ((750, 400), 500 * 1024, "详情页横幅"),
    "reward_guide": ((750, 560), 500 * 1024, "赞赏引导图"),
    "reward_thanks": ((750, 750), 500 * 1024, "赞赏致谢图"),
    "artist_avatar": ((640, 640), 500_000, "艺术家头像"),
    "artist_banner": ((750, 400), 80_000, "艺术家主页横幅"),
}
ALBUM_COMPANIONS = ("cover", "icon", "banner")
REWARD_ROLES = {"reward_guide", "reward_thanks"}
ARTIST_ROLES = {"artist_avatar", "artist_banner"}
ANIMATED_ROLES = {"main", *REWARD_ROLES}
EXTENSIONS = {"PNG": "png", "JPEG": "jpg", "GIF": "gif"}
SOURCE_EXTENSIONS = {
    ".png", ".apng", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".tif", ".tiff", ".heic", ".heif",
}
OPTIONS = {"role", "source", "edited_source", "background", "color", "fit", "format", "allow_lossy"}
REPORT_VERSION = 1


def digest(path):
    with path.open("rb") as handle:
        return file_digest(handle, "sha256").hexdigest()


def orientation_size(info):
    width, height = info["width"], info["height"]
    return (height, width) if info["orientation"] in (5, 6, 7, 8) else (width, height)


def read_source(path):
    try:
        checksum = digest(path)
    except OSError as error:
        return {"sha256": None, "info": None, "error": str(error)}
    try:
        return {"sha256": checksum, "info": inspect_image(path), "error": None}
    except (OSError, ValueError, SyntaxError, EOFError, Image.DecompressionBombError) as error:
        return {"sha256": checksum, "info": None, "error": str(error)}


def inspect_path(path):
    path = path.resolve()
    if path.is_file():
        paths = [path]
    elif path.is_dir():
        paths = sorted(
            (child for child in path.iterdir() if child.is_file() and child.suffix.lower() in SOURCE_EXTENSIONS),
            key=lambda child: child.name.casefold(),
        )
    else:
        raise ValueError(f"找不到素材路径 {path}")
    images, unreadable = [], []
    for item in paths:
        record = read_source(item)
        if record["info"] is None:
            unreadable.append({"name": item.name, "path": str(item), "error": record["error"]})
        else:
            images.append({"name": item.name, "path": str(item), **record["info"]})
    return {"images": images, "unreadable": unreadable}


def load_plan(path):
    raw = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(raw, dict) or raw.keys() - {"mode", "album_type", "assets"}:
        raise ValueError("计划接受 mode、album_type 和 assets 三个字段。")
    mode = raw.get("mode", "album")
    album_type = raw.get("album_type")
    if mode not in ("album", "partial") or album_type not in (None, "static", "animated"):
        raise ValueError("mode 应为 album 或 partial，album_type 应为 static 或 animated。")
    if not isinstance(raw.get("assets"), list) or not raw["assets"]:
        raise ValueError("assets 必须至少含一个素材。")
    assets = []
    for index, item in enumerate(raw["assets"], 1):
        label = f"assets 第 {index} 项"
        if not isinstance(item, dict) or item.keys() - OPTIONS:
            raise ValueError(f"{label}含有未知字段。")
        role = item.get("role")
        background = item.get("background", "preserve")
        fit = item.get("fit", "contain")
        color = item.get("color")
        output_format = item.get("format")
        allow_lossy = item.get("allow_lossy", False)
        if not isinstance(role, str) or role not in ROLES:
            raise ValueError(f"{label}的 role 不受支持。")
        if background not in ("preserve", "transparent", "solid") or fit not in ("contain", "crop"):
            raise ValueError(f"{label}的 background 或 fit 不受支持。")
        if background == "solid":
            if not isinstance(color, str) or re.fullmatch(r"#[0-9a-fA-F]{6}", color) is None:
                raise ValueError(f"{label}使用纯色底时请提供 #RRGGBB。")
            color = color.upper()
        elif color is not None:
            raise ValueError(f"{label}的 color 只用于 solid 背景。")
        if output_format not in (None, "PNG", "JPEG", "GIF") or type(allow_lossy) is not bool:
            raise ValueError(f"{label}的 format 或 allow_lossy 不受支持。")
        source = item.get("source")
        edited = item.get("edited_source")
        if not isinstance(source, str) or not source.strip():
            raise ValueError(f"{label}需要原始 source 路径。")
        if edited is not None and (not isinstance(edited, str) or not edited.strip()):
            raise ValueError(f"{label}的 edited_source 必须是经过确认的衍生图路径。")
        assets.append({
            "role": role,
            "source": str((path.parent / source).resolve()),
            "edited_source": str((path.parent / edited).resolve()) if edited else None,
            "background": background, "color": color, "fit": fit,
            "format": output_format, "allow_lossy": allow_lossy,
        })
    return {"mode": mode, "album_type": album_type, "assets": assets}


def package_issues(plan, records):
    issues = []
    counts = Counter(item["role"] for item in plan["assets"])
    repeated = {role for role in ROLES if role != "main" and counts[role] > 1}
    for role in ROLES:
        if role in repeated:
            issues.append({"code": "MULTIPLE_CANDIDATES", "message": f"请为{ROLES[role][2]}从候选中选定一张。"})
    if plan["mode"] == "album":
        for role in ALBUM_COMPANIONS:
            if counts[role] == 0:
                issues.append({"code": "MISSING_ROLE", "message": f"缺少{ROLES[role][2]}。"})
        count = counts["main"]
        if count < 8 or count > 24:
            message = f"主图共有 {count} 张，还差 {8 - count} 张。" if count < 8 else f"主图共有 {count} 张，请从中选出至多 24 张。"
            issues.append({"code": "STICKER_COUNT", "message": message})
    main_inputs = [item for item in plan["assets"] if item["role"] == "main"]
    effective_inputs = Counter(item["edited_source"] or item["source"] for item in main_inputs)
    duplicates = {path for path, count in effective_inputs.items() if count > 1}
    if duplicates:
        issues.append({"code": "DUPLICATE_SOURCE", "message": "同一源图被重复用作主图，请确认选材。"})
    types = set()
    for item in main_inputs:
        info = records[item["edited_source"] or item["source"]]["info"]
        if info:
            types.add("animated" if info["animated"] else "static")
    album_type = plan["album_type"]
    mixed = plan["mode"] == "album" and len(types) > 1 and album_type is None
    if mixed:
        issues.append({"code": "MIXED_ALBUM", "message": "主图包含静态图和动图，请先选定专辑类型。"})
    elif plan["mode"] == "album" and len(types) == 1 and album_type is None:
        album_type = next(iter(types))
    return issues, repeated, duplicates, album_type, mixed


def output_filename(role, index, output_format):
    extension = EXTENSIONS[output_format]
    if role == "main":
        return f"main/{index:02d}.{extension}"
    return f"{'chat_icon' if role == 'icon' else role}.{extension}"


def asset_settings(item, original, source):
    role = item["role"]
    background, fit = item["background"], item["fit"]
    size = ROLES[role][0]
    width, height = orientation_size(source)
    same_aspect = width * size[1] == height * size[0]
    if not source["visible"]:
        raise ValueError("素材没有可见主体，请检查原图或抠图选区。")
    if role in ANIMATED_ROLES and original["animated"] and not source["animated"]:
        raise ValueError("衍生图缺少原动图的动画，请选用动态衍生图。")
    if role not in ANIMATED_ROLES and source["animated"]:
        raise ValueError("请先从动图选定一帧作为此项的静态源图。")
    if background == "transparent" and not source["clear_background"]:
        raise ValueError("源图没有透明像素，请提供确认后的抠图版本。")
    if role in ("cover", "icon") and (not source["clear_background"] or background == "solid"):
        raise ValueError("此项需要真正的透明底，请选择透明源图或确认抠图预览。")
    if role == "banner":
        if background == "transparent":
            raise ValueError("横幅请选择已有不透明构图或有色背景。")
        if background == "preserve" and (source["transparent"] or (fit == "contain" and not same_aspect)):
            raise ValueError("横幅需要不透明的横向画面，请预览裁切或选择底色。")

    output_format = item["format"]
    if output_format is None:
        if role in ("cover", "icon"):
            output_format = "PNG"
        elif source["animated"]:
            output_format = "GIF"
        elif source["format"] == "GIF" and role in ANIMATED_ROLES and (width, height) == size and background != "solid":
            output_format = "GIF"
        elif source["format"] == "JPEG" and not source["transparent"] and (same_aspect or fit == "crop" or background == "solid"):
            output_format = "JPEG"
        else:
            output_format = "PNG"
    if role in ("cover", "icon"):
        allowed = {"PNG"}
    elif role in ANIMATED_ROLES:
        allowed = EXTENSIONS.keys()
    else:
        allowed = {"PNG", "JPEG"}
    if output_format not in allowed or (source["animated"] and output_format != "GIF"):
        raise ValueError("选定用途与输出格式不匹配。")
    return output_format


def banner_has_white_border(path):
    with Image.open(path) as image:
        rgb = image.convert("RGB")
        width, height = rgb.size
        edge = [rgb.getpixel((x, y)) for x in range(0, width, 10) for y in (0, height - 1)]
        edge.extend(rgb.getpixel((x, y)) for y in range(0, height, 10) for x in (0, width - 1))
        return sum(min(pixel) >= 245 for pixel in edge) >= len(edge) * 0.85


def verify_asset(path, role, output_format, original_info):
    info = inspect_image(path)
    if not info["visible"]:
        raise ValueError("输出图没有可见像素，请检查裁切和透明区域。")
    if (info["width"], info["height"]) != ROLES[role][0] or info["format"] != output_format:
        raise ValueError("输出图的实际尺寸或格式有误。")
    if role in ("cover", "icon") and not info["clear_background"]:
        raise ValueError("输出图没有实际透明像素。")
    if role == "banner" and info["transparent"]:
        raise ValueError("横幅仍含透明像素，请选用不透明构图。")
    if info["animated"] != original_info["animated"]:
        raise ValueError("输出图的静态或动态类型发生变化。")
    if info["animated"]:
        if info["frames"] != original_info["frames"] or info["durations"] != original_info["durations"]:
            raise ValueError("输出 GIF 的帧数或播放节奏发生变化。")
        if role == "main" and info["loop"] != 0:
            raise ValueError("输出 GIF 没有设为循环播放。")
        if role in REWARD_ROLES and info["loop"] != original_info["loop"]:
            raise ValueError("输出 GIF 的循环设置发生变化。")
    return info


def prepare_asset(staging, item, index, records, repeated, duplicates, album_type, mixed):
    original = records[item["source"]]
    source_path = item["edited_source"] or item["source"]
    source = records[source_path]
    role = item["role"]
    row = {**item, "input": original["info"], "output": None, "notes": [], "warnings": []}
    destination = None
    try:
        if original["info"] is None or source["info"] is None:
            raise ValueError(f"素材无法读取。{original['error'] or source['error']}")
        if role in repeated or (role == "main" and source_path in duplicates):
            raise ValueError("请先选定要使用的素材。")
        if role == "main" and mixed:
            raise ValueError("等待选定专辑的动静类型。")
        if role == "main" and album_type and source["info"]["animated"] != (album_type == "animated"):
            raise ValueError(f"素材与已选专辑类型 {album_type} 不匹配，请选择对应素材。")

        output_format = asset_settings(item, original["info"], source["info"])
        output = output_filename(role, index, output_format)
        destination = staging / output
        destination.parent.mkdir(parents=True, exist_ok=True)
        size, max_bytes, _ = ROLES[role]
        hard_limit = role in ARTIST_ROLES
        row["notes"] = render_image(
            Path(source_path), destination, size=size, background=item["background"], color=item["color"],
            fit=item["fit"], output_format=output_format, max_bytes=max_bytes, allow_lossy=item["allow_lossy"],
            preserve_gif_loop=role in REWARD_ROLES, jpeg_min_quality=1 if hard_limit else 60,
        )
        info = verify_asset(destination, role, output_format, source["info"])
        if role == "banner" and banner_has_white_border(destination):
            row["warnings"].append("横幅边缘大部分接近白色，请查看横幅预览。")
        if info["bytes"] > max_bytes:
            if hard_limit:
                raise ValueError(f"文件为 {info['bytes']} 字节，超过 {max_bytes // 1000} KB 上限。请确认更小的编码版本或另选素材。")
            row["warnings"].append(f"文件大于 {max_bytes // 1024} KB，平台可能压缩。")
        row.update({"state": "ready", "output": {"file": output, "sha256": digest(destination), **info}})
    except (OSError, ValueError, SyntaxError, EOFError, Image.DecompressionBombError) as error:
        if destination is not None:
            destination.unlink(missing_ok=True)
        row.update({"state": "pending", "reason": str(error)})
    return row


def fingerprint(plan, records, want_zip):
    inputs = {source: value["sha256"] for source, value in records.items()}
    info = {"plan": plan, "inputs": inputs, "zip": want_zip, "version": REPORT_VERSION}
    return sha256(json.dumps(info, ensure_ascii=True, sort_keys=True).encode("ascii")).hexdigest()


def read_existing(directory, run_id):
    if not directory.is_dir() or directory.is_symlink():
        return None
    try:
        report = json.loads((directory / "report.json").read_text(encoding="utf-8"))
        if report["fingerprint"] != run_id:
            return None
        files = [(row["output"]["file"], row["output"]["sha256"])
                 for row in report["assets"] if row["output"]]
        files.append(("report.md", report["report_sha256"]))
        if report["archive"]:
            files.append((report["archive"]["file"], report["archive"]["sha256"]))
        for name, expected in files:
            path = (directory / name).resolve()
            if directory not in path.parents or digest(path) != expected:
                return None
        return report
    except (OSError, TypeError, KeyError, ValueError):
        return None


def matching_versions(requested):
    pattern = re.compile(re.escape(requested.name) + r"-v([2-9]|[1-9][0-9]+)\Z", re.IGNORECASE)
    versions = []
    for directory in requested.parent.iterdir():
        match = pattern.fullmatch(directory.name)
        if match:
            versions.append((int(match[1]), directory))
    return [requested, *(path for _, path in sorted(versions, key=lambda version: version[0]))]


def next_output(requested):
    for index in range(1, 10001):
        path = requested if index == 1 else requested.with_name(f"{requested.name}-v{index}")
        if not os.path.lexists(path):
            return path
    raise ValueError("同名输出版本过多，请指定新的输出目录。")


def make_report(report, destination):
    lines = ["# 微信表情包质检", "", f"状态：{'可交付' if report['status'] == 'ready' else '待处理'}", ""]
    if report["issues"]:
        lines.append("## 整体检查")
        lines.append("")
        lines.extend(f"- {issue['message']}" for issue in report["issues"])
        lines.append("")
    for row in report["assets"]:
        source = Path(row["source"]).name
        role = row["role"]
        lines.extend([f"### {ROLES[role][2]} · {source}", ""])
        if row["edited_source"]:
            lines.append(f"- 使用确认后的素材 {Path(row['edited_source']).name}")
        if row["output"]:
            out = row["output"]
            alpha = "有透明像素" if out["transparent"] else "不透明"
            kb_divisor = 1000 if role in ARTIST_ROLES else 1024
            lines.append(f"- {out['file']} · {out['width']} × {out['height']} · {out['format']} · {out['bytes'] / kb_divisor:.1f} KB · {alpha}")
            lines.extend(f"- {note}" for note in row["notes"] + row["warnings"])
            if role in REWARD_ROLES:
                lines.append("- 请查看成品，确认风格与专辑表情一致，内容与专辑相关。")
        else:
            lines.append(f"- 待处理。{row['reason']}")
        lines.append("")
    if report["status"] == "ready":
        lines.append("提交前请在实际尺寸看构图、文字、边缘与整套表情的区分度。")
    destination.write_text("\n".join(lines) + "\n", encoding="utf-8")


def build_package(plan_path, requested, want_zip):
    plan = load_plan(plan_path.resolve())
    if not requested.name or requested.name in (".", ".."):
        raise ValueError("请选择一个具名的输出目录。")
    requested = requested.parent.resolve() / requested.name
    requested.parent.mkdir(parents=True, exist_ok=True)
    inputs = dict.fromkeys(
        path for item in plan["assets"] for path in (item["source"], item["edited_source"]) if path
    )
    records = {path: read_source(Path(path)) for path in inputs}
    run_id = fingerprint(plan, records, want_zip)
    for directory in matching_versions(requested):
        existing = read_existing(directory, run_id)
        if existing is not None:
            return {**existing, "directory": str(directory), "reused": True}

    issues, repeated, duplicates, album_type, mixed = package_issues(plan, records)
    with TemporaryDirectory(prefix=".wechat-prep-", dir=requested.parent) as parent:
        staging = Path(parent) / "package"
        staging.mkdir()
        rows = []
        index = 0
        for item in plan["assets"]:
            if item["role"] == "main":
                index += 1
            rows.append(prepare_asset(staging, item, index, records, repeated, duplicates, album_type, mixed))
        if any(read_source_hash(Path(path)) != record["sha256"] for path, record in records.items()):
            raise ValueError("处理期间有源素材发生变化。请重新检查素材后再运行。")
        status = "needs_review" if issues or any(row["state"] != "ready" for row in rows) else "ready"
        report = {"status": status, "mode": plan["mode"], "album_type": album_type, "assets": rows,
                  "issues": issues, "archive": None, "fingerprint": run_id}
        if want_zip and status == "ready":
            archive = staging / "submission.zip"
            with ZipFile(archive, "w", compression=ZIP_DEFLATED) as zipped:
                for row in rows:
                    name = row["output"]["file"]
                    zipped.write(staging / name, arcname=name)
            report["archive"] = {"file": archive.name, "sha256": digest(archive)}
        make_report(report, staging / "report.md")
        report["report_sha256"] = digest(staging / "report.md")
        (staging / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        while True:
            output = next_output(requested)
            try:
                staging.rename(output)
                return {**report, "directory": str(output), "reused": False}
            except OSError:
                if not os.path.lexists(output):
                    raise
                existing = read_existing(output, run_id)
                if existing is not None:
                    return {**existing, "directory": str(output), "reused": True}


def read_source_hash(path):
    try:
        return digest(path)
    except OSError:
        return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    inspect = commands.add_parser("inspect", help="List file traits without writing to the source.")
    inspect.add_argument("path", type=Path)
    build = commands.add_parser("build", help="Build and verify the assets in an approved JSON plan.")
    build.add_argument("plan", type=Path)
    build.add_argument("--out", type=Path, required=True)
    build.add_argument("--zip", action="store_true", help="Write submission.zip for a technically ready result.")
    args = parser.parse_args()
    try:
        result = inspect_path(args.path) if args.command == "inspect" else build_package(args.plan, args.out, args.zip)
    except (OSError, ValueError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
