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

## 本机网页版

在 Codex 调用 `$wechat-sticker-prep` 就会打开本机工作台。在 Windows 也可以双击 `start-web.cmd`，或在 Skill 根目录运行下面的命令。启动器复用已运行的工作台，输出实际网址并打开默认浏览器。使用内置浏览器时可加 `--no-open` 取得网址。

```bash
python -B scripts/open_workbench.py
```

选「整套专辑」或「按需处理」，把照片拖进对应的框。主图可以一次拖入多张。需要抠图、换底、裁切或降低 JPEG 画质时，在调整面板对照原图和处理预览，确认后即可打包。

点击「下载分类 ZIP」将素材和质检报告保存到本地。图片经本机服务处理，原文件保留。工作台使用临时目录，关闭服务前请下载成品。单张上传上限为 64 MB，矩形框抠图需要 OpenCV。

## 使用

在 Codex 的对话里调用 Skill，网页打开后，将本机图片拖到对应用途。

> 用 $wechat-sticker-prep 打开微信表情工作台。

> 用 $wechat-sticker-prep 打开工作台，我要做赞赏引导图、赞赏致谢图和艺术家主页横幅。

需要在聊天中确认原图、在本地处理字幕或用命令行导出时，可按[工作流与规格](references/workflow.md)使用相应工具。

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
