"""Stage local uploads, prepare immutable previews, and package approved files."""

from argparse import Namespace
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory
from uuid import uuid4
from zipfile import ZIP_DEFLATED, ZipFile

from PIL import Image, ImageOps

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from sticker_prep import EXTENSIONS, ROLES, make_report, orientation_size, package_issues, prepare_asset, read_source
from sticker_preview import cutout


MEDIA_TYPES = {
    "PNG": ("png", "image/png"),
    "JPEG": ("jpg", "image/jpeg"),
    "GIF": ("gif", "image/gif"),
    "WEBP": ("webp", "image/webp"),
    "BMP": ("bmp", "image/bmp"),
}
ROLE_FOLDERS = {
    "main": "01_表情主图",
    "cover": "02_专辑配图",
    "icon": "02_专辑配图",
    "banner": "02_专辑配图",
    "reward_guide": "03_赞赏图片",
    "reward_thanks": "03_赞赏图片",
    "artist_avatar": "04_艺术家图片",
    "artist_banner": "04_艺术家图片",
}
PREVIEW_FIELDS = {"id", "role", "fit", "background", "color", "format", "allow_lossy", "cutout"}


@dataclass(frozen=True)
class Upload:
    path: Path
    name: str
    record: dict


@dataclass(frozen=True)
class Preview:
    upload: Upload
    item: dict
    records: dict
    row: dict
    path: Path | None
    confirmation: bool


class Workspace:
    def __init__(self, root: Path):
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.uploads: dict[str, Upload] = {}
        self.previews: dict[str, Preview] = {}
        self.files: dict[str, tuple[Path, str]] = {}

    def _add_media(self, label: str, path: Path, image_format: str) -> str:
        extension, mime = MEDIA_TYPES[image_format]
        filename = f"{label}.{extension}"
        self.files[filename] = (path, mime)
        return f"/media/{filename}"

    def media(self, filename: str) -> tuple[Path, str] | None:
        return self.files.get(filename)

    def upload(self, name: str, data: bytes) -> dict:
        if not name or not data:
            raise ValueError("请选择有效的图片文件。")
        # The browser's filename is for display only. All paths are server-generated.
        basename = name.replace("\\", "/").rsplit("/", 1)[-1]
        display_name = re.sub(r"[\x00-\x1f<>]", "_", basename)[:200] or "图片"
        upload_id = uuid4().hex
        path = self.root / f"upload-{upload_id}.image"
        preview_path = path
        try:
            path.write_bytes(data)
            record = read_source(path)
            info = record["info"]
            if info is None:
                raise ValueError("无法读取这张图片。请检查文件，或另存为 PNG、JPEG 或 GIF 后重试。")
            image_format = info["format"]
            if image_format not in MEDIA_TYPES:
                preview_path = self.root / f"upload-{upload_id}.png"
                with Image.open(path) as image:
                    ImageOps.exif_transpose(image).convert("RGBA").save(preview_path, format="PNG")
                image_format = "PNG"
            url = self._add_media(f"upload-{upload_id}", preview_path, image_format)
        except (OSError, ValueError, SyntaxError, EOFError, Image.DecompressionBombError):
            preview_path.unlink(missing_ok=True)
            path.unlink(missing_ok=True)
            raise
        self.uploads[upload_id] = Upload(path, display_name, record)
        width, height = orientation_size(info)
        return {"id": upload_id, "name": display_name, "url": url,
                "info": {**info, "oriented_width": width, "oriented_height": height}}

    def _find_upload(self, upload_id) -> Upload:
        upload = self.uploads.get(upload_id) if isinstance(upload_id, str) else None
        if upload is None:
            raise ValueError("找不到原图，请重新拖入图片。")
        return upload

    def _cutout(self, upload: Upload, selection, destination: Path) -> None:
        if not isinstance(selection, dict) or selection.keys() not in ({"box"}, {"mask"}):
            raise ValueError("抠图请选择矩形选区或灰度蒙版。")
        if upload.record["info"]["animated"]:
            raise ValueError("抠图功能支持静态图片。请选择一张静态原图。")
        box = selection.get("box")
        mask = None
        if "mask" in selection:
            mask_upload = self._find_upload(selection["mask"])
            if mask_upload.record["info"]["animated"]:
                raise ValueError("请使用静态灰度蒙版。")
            mask = mask_upload.path
        elif not isinstance(box, list) or len(box) != 4 or any(type(value) is not int for value in box):
            raise ValueError("请重新框选人物或物体。")
        cutout(Namespace(source=upload.path, output=destination, box=box, mask=mask))

    def preview(self, settings: dict) -> dict:
        if not isinstance(settings, dict) or settings.keys() - PREVIEW_FIELDS:
            raise ValueError("无法识别预览设置。")
        upload = self._find_upload(settings.get("id"))
        role = settings.get("role")
        fit = settings.get("fit", "contain")
        background = settings.get("background", "preserve")
        color = settings.get("color")
        output_format = settings.get("format")
        allow_lossy = settings.get("allow_lossy", False)
        selection = settings.get("cutout")
        if not isinstance(role, str) or role not in ROLES:
            raise ValueError("请选择有效的素材用途。")
        if fit not in ("contain", "crop") or background not in ("preserve", "solid"):
            raise ValueError("请选择有效的背景或构图。")
        if background == "solid" and (not isinstance(color, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", color)):
            raise ValueError("请先选择底色。")
        if output_format not in (None, *EXTENSIONS) or type(allow_lossy) is not bool:
            raise ValueError("请选择有效的格式或画质设置。")

        requires_confirmation = (
            fit == "crop" or background == "solid" or selection is not None or allow_lossy
            or (output_format is not None and output_format != upload.record["info"]["format"])
        )
        preview_id = uuid4().hex
        directory = self.root / f"preview-{preview_id}"
        directory.mkdir()
        source = str(upload.path)
        records = {source: upload.record}
        item = {"role": role, "source": source, "edited_source": None,
                "background": background, "color": color if background == "solid" else None,
                "fit": fit, "format": output_format, "allow_lossy": allow_lossy}
        row = {"state": "pending", "notes": [], "warnings": [], "output": None}
        destination, url = None, None
        try:
            if selection is not None:
                edit = directory / "cutout.png"
                self._cutout(upload, selection, edit)
                item["edited_source"] = str(edit)
                records[str(edit)] = read_source(edit)
            row = prepare_asset(directory, item, 1, records, set(), set(), None, False)
            if row["output"]:
                destination = directory / row["output"]["file"]
                url = self._add_media(f"preview-{preview_id}", destination, row["output"]["format"])
        except (OSError, ValueError, SyntaxError, EOFError, Image.DecompressionBombError) as error:
            row["reason"] = str(error)

        self.previews[preview_id] = Preview(upload, item, records, row, destination, requires_confirmation)
        info = {key: value for key, value in row["output"].items() if key != "file"} if row["output"] else None
        return {"id": preview_id, "state": row["state"], "url": url, "info": info,
                "notes": row["notes"], "warnings": row["warnings"],
                "reason": row.get("reason"), "requires_confirmation": requires_confirmation}

    def _chosen_previews(self, items: list) -> list[Preview]:
        previews, ids = [], set()
        for item in items:
            if not isinstance(item, dict) or not isinstance(item.get("id"), str) or type(item.get("confirmed")) is not bool:
                raise ValueError("预览确认记录无效。")
            preview_id = item["id"]
            preview = self.previews.get(preview_id)
            if preview is None or preview.path is None:
                raise ValueError("有素材尚未通过检查，请先处理再打包。")
            if preview.confirmation and not item["confirmed"]:
                raise ValueError(f"请先确认 {preview.upload.name} 的预览。")
            if preview_id in ids:
                raise ValueError("同一个预览重复出现在下载包里。")
            ids.add(preview_id)
            previews.append(preview)
        return previews

    def export(self, request: dict) -> bytes:
        if not isinstance(request, dict) or request.get("mode") not in ("album", "partial"):
            raise ValueError("请选择整套专辑或按需处理。")
        if not isinstance(request.get("items"), list) or not request["items"]:
            raise ValueError("请至少准备一张合规图片再打包。")
        previews = self._chosen_previews(request["items"])
        plan = {"mode": request["mode"], "album_type": None, "assets": [preview.item for preview in previews]}
        records = {path: record for preview in previews for path, record in preview.records.items()}
        issues, _, _, album_type, _ = package_issues(plan, records)
        if issues:
            raise ValueError(" ".join(issue["message"] for issue in issues))

        target = BytesIO()
        with ZipFile(target, "w", compression=ZIP_DEFLATED) as archive:
            rows = []
            index = 0
            for preview in previews:
                role = preview.item["role"]
                if role == "main":
                    index += 1
                basename = f"{index:02d}" if role == "main" else ROLES[role][2]
                name = f"{ROLE_FOLDERS[role]}/{basename}{preview.path.suffix}"
                archive.write(preview.path, name)
                rows.append({**preview.row, "source": preview.upload.name,
                             "edited_source": "抠图预览.png" if preview.item["edited_source"] else None,
                             "output": {**preview.row["output"], "file": name}})
            report = {"status": "ready", "mode": plan["mode"], "album_type": album_type,
                      "assets": rows, "issues": []}
            with TemporaryDirectory(dir=self.root) as folder:
                report_file = Path(folder) / "质检报告.md"
                make_report(report, report_file)
                archive.write(report_file, report_file.name)
        return target.getvalue()
