# 微信表情包规范化

`wechat-sticker-prep` 是一个 Codex Skill，用于把自己拍摄的照片、画稿或 GIF 整理成微信表情素材。它处理主图、封面、聊天页图标、详情页横幅，也支持单独准备赞赏引导图、赞赏致谢图、艺术家头像和艺术家主页横幅。可以按用途选原图、预览修改，并导出图片、质检报告与 ZIP。

## 安装

从 GitHub 下载或克隆本仓库，把含有 `SKILL.md` 的整个目录存为 `wechat-sticker-prep`，放进 Codex 的个人技能目录 `~/.codex/skills/`。Windows 下通常是 `%USERPROFILE%\.codex\skills`。

处理图片需要 Python 3.11 或更高版本及 Pillow。矩形选区抠图可使用 OpenCV，灰度蒙版抠图只需要 Pillow。

```bash
python -m pip install "Pillow>=10.1"
# 按需安装矩形选区抠图依赖
python -m pip install opencv-python
```

## 使用

在 Codex 的新对话里提供素材目录或图片，然后发送下面这样一条请求。

> 用 $wechat-sticker-prep 整理这批微信表情。主图先让我选择背景方案，封面、横幅和图标用缩略图逐项选。涉及抠图、裁切或挪字时，先给我看预览。

> 用 $wechat-sticker-prep 只做赞赏引导图、赞赏致谢图和艺术家主页横幅。先让我按缩略图选原图，横幅如果需要换格式或降低画质，先给我看预览。

支持交互可视化的聊天可以点选原图缩略图。其他聊天可用带编号的缩略图总览回复选图。素材、预览和导出文件在本地处理。

## 命令行

在仓库目录下检查原图，或根据已经确认的方案导出。方案字段、选图预览及规格见[工作流](references/workflow.md)。

```bash
python -X utf8 scripts/sticker_prep.py inspect "source"
python -X utf8 scripts/sticker_prep.py build "plan.json" --out "result" --zip
```

## 测试

```bash
python -B -X utf8 -m unittest discover -s tests
```
