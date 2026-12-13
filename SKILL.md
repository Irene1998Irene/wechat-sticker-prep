---
name: wechat-sticker-prep
description: Open the local WeChat sticker workbench (微信表情包工作台) or prepare and check WeChat Sticker Platform assets, including sticker images, covers, chat icons, banners, reward images, artist avatars, and artist banners.
---

# 微信表情包规范化

## 默认打开本机工作台

用户调用本 Skill 或要求整理微信表情素材时，先运行随附启动器，让用户直接在网页拖图、预览和导出。以本文件所在目录为 Skill 根目录，将下面的占位符替换为实际绝对路径。网页运行在本机，素材和输出在本机处理。

```bash
python -B "<技能目录>/scripts/open_workbench.py"
```

- 启动器会复用已有工作台，或启动本机服务并打开默认浏览器。使用它输出的实际网址，确认已就绪后把网页入口给用户。
- 用户正在用 Codex 内置浏览器或明确指定了其他浏览器时，加 `--no-open` 取得网址，再用该浏览器打开。若工作台已在对应标签页中，直接使用该页，保留已有选图和预览。
- 网页支持「整套专辑」和「按需处理」。将图片拖入用途对应的区域。涉及抠图、换底、裁切或降低画质时，先「生成预览」，确认后「采用此版本」，再「下载分类 ZIP」。详细操作和平台要求见[工作流与规格](references/workflow.md)。

## 聊天或命令行处理

用户明确要求在聊天或命令行完成、仅查询规格，或需要在网页之外制作字幕与复杂选区时，按[工作流与规格](references/workflow.md)执行对应步骤。根据范围扫描素材，优先沿用已明确的用途和设置，只确认剩余的主图背景、用途选图与处理候选。透明 PNG 保留实际 Alpha 通道。交付成品及质检，保留原素材。由用户在微信平台投稿。
