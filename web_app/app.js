"use strict";

const roles = {
  main: { name: "表情主图", size: "240 × 240", formats: ["PNG", "JPEG", "GIF"], note: "整套 8–24 张，同一专辑统一动静类型" },
  cover: { name: "表情封面", size: "240 × 240", formats: ["PNG"], note: "真实透明底 · 超 500 KB 提醒" },
  icon: { name: "聊天页图标", size: "50 × 50", formats: ["PNG"], note: "真实透明底 · 超 100 KB 提醒" },
  banner: { name: "详情页横幅", size: "750 × 400", formats: ["PNG", "JPEG"], note: "不透明 · 超 500 KB 提醒" },
  reward_guide: { name: "赞赏引导图", size: "750 × 560", formats: ["PNG", "JPEG", "GIF"], note: "超 500 KB 提醒" },
  reward_thanks: { name: "赞赏致谢图", size: "750 × 750", formats: ["PNG", "JPEG", "GIF"], note: "超 500 KB 提醒" },
  artist_avatar: { name: "艺术家头像", size: "640 × 640", formats: ["PNG", "JPEG"], note: "≤ 500 KB" },
  artist_banner: { name: "艺术家主页横幅", size: "750 × 400", formats: ["PNG", "JPEG"], note: "≤ 80 KB" },
};
const get = (id) => document.getElementById(id);
const entries = Object.fromEntries(Object.keys(roles).map((role) => [role, []]));
const slots = new Map();
const editor = get("editor");
const form = get("edit-form");
let selectedMode = "album";
let exporting = false;
let edit = null;
let dragItem = null;
let nextKey = 0;
let batchPending = false;
let exportMessage = null;

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function button(text, className, callback) {
  const node = element("button", className, text);
  node.type = "button";
  node.addEventListener("click", callback);
  return node;
}

function notice(text, error = false) {
  const node = get("notice");
  node.textContent = text;
  node.dataset.error = String(error);
  node.hidden = !text;
}

async function request(path, params, data) {
  const response = await fetch(path, { method: "POST", ...params });
  if (!response.ok) {
    const problem = await response.json().catch(() => ({}));
    throw new Error(problem.error || `处理失败（${response.status}）`);
  }
  return data === "zip" ? response.blob() : response.json();
}

function jsonRequest(path, payload, type) {
  return request(path, { headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) }, type);
}

function upload(file) {
  return request(`/api/upload?name=${encodeURIComponent(file.name)}`, {
    headers: { "Content-Type": "application/octet-stream" }, body: file,
  });
}

function defaultSettings(entry) {
  return { id: entry.original.id, role: entry.role, fit: "contain", background: "preserve" };
}

function stillPresent(entry) {
  return entries[entry.role].includes(entry);
}

function accepted(entry) {
  return !entry.busy && !entry.error && entry.result?.state === "ready" && (!entry.result.requires_confirmation || entry.confirmed);
}

function stateOf(entry) {
  if (entry.busy) return ["working", entry.original ? "检查中" : "读取中"];
  if (entry.error || entry.result?.state === "pending") return ["error", "待处理"];
  if (entry.result?.requires_confirmation && !entry.confirmed) return ["review", "待确认"];
  if (entry.result?.warnings?.length) return ["warning", "可导出 · 有提醒"];
  return ["ready", "可导出"];
}

function sizeOf(info) {
  const turned = [5, 6, 7, 8].includes(info.orientation);
  return turned ? [info.height, info.width] : [info.width, info.height];
}

function describe(info) {
  if (!info) return "";
  const [width, height] = sizeOf(info);
  return `${width} × ${height} · ${info.format} · ${info.bytes.toLocaleString("zh-CN")} 字节${info.transparent ? " · 透明" : ""}`;
}

function reorder(entry, target) {
  const list = entries.main;
  const from = list.indexOf(entry);
  if (from < 0 || target < 0 || target >= list.length || from === target || exporting) return;
  list.splice(from, 1);
  list.splice(target, 0, entry);
  repaint("main");
}

function makeEntry(entry, index) {
  const node = element("li", "entry");
  const summary = element("div", "entry-main");
  const ready = accepted(entry);
  const photo = ready ? entry.result.url || entry.original?.url : entry.original?.url;
  if (photo) {
    const image = element("img", "thumbnail checkerboard");
    image.src = photo;
    image.alt = "";
    image.draggable = false;
    summary.append(image);
  } else {
    summary.append(element("div", "thumbnail checkerboard"));
  }
  const copy = element("div");
  const name = element("span", "entry-name", entry.name);
  name.title = entry.name;
  const meta = element("div", "entry-meta");
  const [kind, label] = stateOf(entry);
  const status = element("span", "entry-status", label);
  status.dataset.state = kind;
  status.title = entry.error || entry.result?.reason || entry.result?.warnings?.join("；") || "";
  meta.append(status);
  if (entry.role === "main") meta.append(element("span", "", `第 ${index + 1} 张`));
  copy.append(name, meta);
  summary.append(copy);
  const remove = button("×", "icon-button remove-entry", () => {
    exportMessage = null;
    entries[entry.role].splice(entries[entry.role].indexOf(entry), 1);
    repaint(entry.role);
  });
  remove.disabled = exporting;
  remove.setAttribute("aria-label", `移除 ${entry.name}`);
  node.append(summary, remove);
  if (entry.error && !entry.original) {
    node.append(element("p", "preview-status", entry.error));
  }

  const actions = element("div", "entry-actions");
  if (entry.original) {
    const adjust = button("预览与调整", "button subtle", () => openEditor(entry));
    adjust.disabled = entry.busy || exporting || (entry.role === "main" && batchPending);
    actions.append(adjust);
  }
  if (entry.role === "main" && entries.main.length > 1) {
    const up = button("↑", "icon-button", () => reorder(entry, index - 1));
    const down = button("↓", "icon-button", () => reorder(entry, index + 1));
    up.setAttribute("aria-label", `将 ${entry.name} 前移`);
    down.setAttribute("aria-label", `将 ${entry.name} 后移`);
    up.disabled = index === 0 || exporting;
    down.disabled = index === entries.main.length - 1 || exporting;
    const handle = element("span", "order-handle", "↕");
    handle.title = "拖动调整主图顺序";
    handle.draggable = !exporting;
    handle.addEventListener("dragstart", (event) => {
      dragItem = entry;
      event.dataTransfer.effectAllowed = "move";
      event.dataTransfer.setData("text/plain", String(entry.key));
    });
    handle.addEventListener("dragend", () => { dragItem = null; });
    node.addEventListener("dragover", (event) => {
      if (!dragItem || dragItem === entry) return;
      event.preventDefault();
      event.stopPropagation();
      node.dataset.reorderOver = "true";
    });
    node.addEventListener("dragleave", () => { node.dataset.reorderOver = "false"; });
    node.addEventListener("drop", (event) => {
      if (!dragItem) return;
      event.preventDefault();
      event.stopPropagation();
      reorder(dragItem, index);
      dragItem = null;
      node.dataset.reorderOver = "false";
    });
    actions.append(handle, up, down);
  }
  if (actions.childElementCount) node.append(actions);
  return node;
}

function buildSlot(role, container) {
  const config = roles[role];
  const node = element("div", "slot");
  node.dataset.role = role;
  const heading = element("div", "slot-head");
  const title = element("div");
  if (role !== "main") title.append(element("h3", "", config.name));
  const spec = [config.size, config.formats.join(" / "), config.note].filter(Boolean).join(" · ");
  title.append(element("span", "slot-spec", spec));
  const count = element("span", "slot-count");
  heading.append(title, count);
  const input = element("input");
  input.type = "file";
  input.accept = "image/*,.png,.jpg,.jpeg,.gif,.webp,.bmp,.tif,.tiff,.apng";
  input.multiple = role === "main";
  input.hidden = true;
  input.setAttribute("aria-label", `选择${config.name}文件`);
  input.addEventListener("change", () => {
    addFiles(role, [...input.files]);
    input.value = "";
  });
  const add = button("", "drop-target", () => input.click());
  add.setAttribute("aria-label", `拖入或点击选择${config.name}`);
  const plus = element("span", "", "+");
  plus.setAttribute("aria-hidden", "true");
  const prompt = element("span");
  add.append(plus, prompt);
  const list = element("ul", "entry-list");
  node.append(heading, list, add, input);
  const isImageDrop = (event) => [...event.dataTransfer.types].includes("Files");
  node.addEventListener("dragover", (event) => {
    if (!isImageDrop(event)) return;
    event.preventDefault();
    event.dataTransfer.dropEffect = exporting ? "none" : "copy";
    if (!exporting) node.classList.add("is-drop");
  });
  node.addEventListener("dragleave", (event) => {
    if (!(event.relatedTarget instanceof Node && node.contains(event.relatedTarget))) node.classList.remove("is-drop");
  });
  node.addEventListener("drop", (event) => {
    if (!isImageDrop(event)) return;
    event.preventDefault();
    event.stopPropagation();
    node.classList.remove("is-drop");
    addFiles(role, [...event.dataTransfer.files]);
  });
  container.append(node);
  slots.set(role, { node, count, add, prompt, list });
}

function repaint(role) {
  const slot = slots.get(role);
  const list = entries[role];
  slot.node.dataset.filled = String(list.length > 0);
  slot.count.textContent = role === "main" ? `${list.length} / 24` : "";
  slot.prompt.textContent = role === "main"
    ? (list.length ? "添加更多主图" : "拖入多张主图，或点击选择")
    : (list.length ? "拖入或点击更换" : "拖入图片或点击选择");
  slot.list.replaceChildren(...list.map(makeEntry));
  slot.add.disabled = exporting || (role === "main" && list.length >= 24);
  refreshExport();
}

async function prepare(entry, settings) {
  const version = ++entry.version;
  exportMessage = null;
  entry.busy = true;
  entry.error = "";
  repaint(entry.role);
  try {
    const result = await jsonRequest("/api/preview", settings);
    if (!stillPresent(entry) || version !== entry.version) return;
    entry.settings = settings;
    entry.result = result;
    entry.confirmed = false;
  } catch (error) {
    if (!stillPresent(entry) || version !== entry.version) return;
    entry.error = error.message;
  } finally {
    if (stillPresent(entry) && version === entry.version) {
      entry.busy = false;
      repaint(entry.role);
    }
  }
}

async function addFiles(role, files) {
  if (exporting || !files.length) return;
  exportMessage = null;
  const room = role === "main" ? 24 - entries.main.length : 1;
  const selected = files.slice(0, room);
  notice(files.length > room ? (role === "main" ? "主图最多放 24 张，超出的图片暂未添加。" : "这个用途只用一张，已选取本次第一张。") : "", files.length > room);
  const added = selected.map((file) => ({ key: ++nextKey, role, name: file.name, original: null, result: null, settings: null, confirmed: false, busy: true, error: "", version: 0 }));
  if (role === "main") entries.main.push(...added);
  else entries[role] = added;
  repaint(role);
  for (const [index, entry] of added.entries()) {
    try {
      if (!stillPresent(entry)) continue;
      const original = await upload(selected[index]);
      if (!stillPresent(entry)) continue;
      entry.original = original;
      await prepare(entry, defaultSettings(entry));
    } catch (error) {
      if (!stillPresent(entry)) continue;
      entry.error = error.message;
      entry.busy = false;
      repaint(role);
    }
  }
}

function albumProblem() {
  if (selectedMode !== "album") return "";
  const count = entries.main.length;
  if (count < 8) return `整套专辑还缺 ${8 - count} 张主图。`;
  const missing = ["cover", "icon", "banner"].filter((role) => !entries[role].length);
  if (missing.length) return `整套专辑还缺${missing.map((role) => roles[role].name).join("、")}。`;
  const types = new Set(entries.main.filter((entry) => entry.original).map((entry) => entry.original.info.animated));
  return types.size > 1 ? "主图混有静态和动态素材，请保留同一类型。" : "";
}

function filesForExport() {
  return Object.values(entries).flat();
}

function refreshExport() {
  const files = filesForExport();
  const ready = files.filter(accepted).length;
  const working = files.filter((entry) => entry.busy).length;
  const review = files.filter((entry) => stateOf(entry)[0] === "review").length;
  const pending = files.length - ready - working - review;
  const album = albumProblem();
  get("export-summary").textContent = files.length
    ? [ready ? `可导出 ${ready} 张` : "暂无可导出图片", review ? `待确认 ${review} 张` : "", pending ? `待处理 ${pending} 张` : "", working ? `检查中 ${working} 张` : ""].filter(Boolean).join(" · ")
    : "尚未添加图片";
  const hint = get("export-hint");
  hint.dataset.error = String(Boolean(exportMessage?.error));
  hint.textContent = exporting ? "正在生成 ZIP…" : exportMessage?.text || (
    !files.length ? "拖图或点击对应框选择文件。" : album || (review || pending ? "打开对应图片，检查提示或确认候选图。" : working ? "正在检查图片规格。" : "所有图片会按用途放入 ZIP。")
  );
  get("export-all").disabled = exporting || batchPending || !ready || ready !== files.length || Boolean(album);
  get("export-ready").hidden = selectedMode !== "partial" || !ready || ready === files.length;
  get("export-ready").disabled = exporting || batchPending;
  const mainAvailable = entries.main.some((entry) => entry.original && !entry.busy);
  get("preserve-all").disabled = exporting || batchPending || !mainAvailable;
  get("preview-all").disabled = exporting || batchPending || !entries.main.some((entry) => entry.original && !entry.busy && !entry.original.info.animated && Math.min(...sizeOf(entry.original.info)) >= 4);
}

async function exportZip(onlyReady) {
  const files = filesForExport();
  const ready = files.filter(accepted);
  if (exporting || batchPending || !ready.length || (onlyReady ? selectedMode !== "partial" : ready.length !== files.length || albumProblem())) return;
  exporting = true;
  exportMessage = null;
  notice("");
  Object.keys(roles).forEach(repaint);
  try {
    const zip = await jsonRequest("/api/export", {
      mode: selectedMode,
      items: ready.map((entry) => ({ id: entry.result.id, confirmed: entry.confirmed })),
    }, "zip");
    const url = URL.createObjectURL(zip);
    const download = element("a");
    download.href = url;
    download.download = "微信表情素材.zip";
    document.body.append(download);
    download.click();
    download.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 30_000);
    exportMessage = { text: `已开始下载 ${ready.length} 张图片的分类 ZIP。` };
  } catch (error) {
    exportMessage = { text: error.message, error: true };
  } finally {
    exporting = false;
    Object.keys(roles).forEach(repaint);
  }
}

function suggestedBox(info) {
  const [width, height] = sizeOf(info);
  const x = Math.max(1, Math.round(width * .08));
  const y = Math.max(1, Math.round(height * .08));
  return [x, y, width - 2 * x, height - 2 * y];
}

async function applyBackgroundBatch(cutout) {
  if (batchPending || exporting) return;
  batchPending = true;
  repaint("main");
  try {
    const targets = entries.main.filter((entry) => entry.original && !entry.busy);
    for (const entry of targets) {
      if (!stillPresent(entry)) continue;
      if (cutout && (entry.original.info.animated || Math.min(...sizeOf(entry.original.info)) < 4)) continue;
      const settings = { ...(entry.settings || defaultSettings(entry)), background: "preserve" };
      delete settings.color;
      if (!cutout) delete settings.cutout;
      if (cutout && !entry.original.info.transparent && !settings.cutout) {
        settings.cutout = { box: suggestedBox(entry.original.info) };
      }
      if (cutout && (settings.cutout || entry.original.info.transparent) && settings.format === "JPEG") {
        delete settings.format;
        delete settings.allow_lossy;
      }
      if (entry.result && JSON.stringify(settings) === JSON.stringify(entry.settings)) continue;
      await prepare(entry, settings);
    }
    notice(cutout ? "批量抠图预览已处理。打开每张待确认主图检查边缘，再采用对应版本。" : "主图已设为保留原背景。");
  } finally {
    batchPending = false;
    repaint("main");
  }
}

function setBox(values) {
  const [x, y, width, height] = values;
  for (const [id, value] of [["box-x", x], ["box-y", y], ["box-w", width], ["box-h", height]]) get(id).value = value;
  refreshBox();
}

function boxValues() {
  return ["box-x", "box-y", "box-w", "box-h"].map((id) => get(id).valueAsNumber);
}

function refreshBox() {
  const selection = get("selection-rect");
  const active = Boolean(edit && get("cutout-mode").value === "box");
  const values = boxValues();
  selection.hidden = !active || !values.every(Number.isFinite);
  get("original-surface").classList.toggle("is-selecting", active && !edit?.busy);
  if (selection.hidden) return;
  const [x, y, w, h] = values;
  const [width, height] = sizeOf(edit.entry.original.info);
  selection.style.left = `${x / width * 100}%`;
  selection.style.top = `${y / height * 100}%`;
  selection.style.width = `${w / width * 100}%`;
  selection.style.height = `${h / height * 100}%`;
}

function openEditor(entry) {
  const settings = entry.settings || defaultSettings(entry);
  edit = { entry, dirty: false, busy: false, mask: settings.cutout?.mask || null, maskName: settings.cutout?.mask ? "已上传的蒙版" : "", message: "", drawing: null };
  get("editor-title").textContent = `${roles[entry.role].name}预览`;
  get("editor-file").textContent = entry.name;
  get("original-view").src = entry.original.url;
  get("original-spec").textContent = describe(entry.original.info);
  get("fit").value = settings.fit;
  get("background").value = settings.background;
  get("color").value = settings.color || "#ffffff";
  get("cutout-mode").value = settings.cutout?.box ? "box" : settings.cutout?.mask ? "mask" : "none";
  get("cutout-mode").disabled = entry.original.info.animated;
  const format = get("format");
  format.replaceChildren(...[["", "自动选择"], ...roles[entry.role].formats.map((value) => [value, value])].map(([value, label]) => {
    const option = element("option", "", label);
    option.value = value;
    return option;
  }));
  format.value = settings.format || "";
  get("allow-lossy").checked = Boolean(settings.allow_lossy);
  get("mask-file").value = "";
  get("mask-name").textContent = edit.maskName;
  get("dark-background").checked = false;
  editor.dataset.dark = "false";
  setBox(settings.cutout?.box || suggestedBox(entry.original.info));
  refreshEditor();
  editor.showModal();
}

function refreshEditor() {
  if (!edit) return;
  const { entry, dirty, busy, message } = edit;
  const result = entry.result;
  const desiredCutout = get("cutout-mode").value;
  get("color-field").hidden = get("background").value !== "solid";
  get("box-controls").hidden = desiredCutout !== "box";
  get("mask-controls").hidden = desiredCutout !== "mask";
  get("lossy-control-label").hidden = get("format").value !== "JPEG";
  get("edit-settings").disabled = busy;
  get("make-preview").disabled = busy;
  get("approve-preview").disabled = busy || dirty || Boolean(entry.error) || result?.state !== "ready";
  const image = get("candidate-view");
  image.hidden = dirty || busy || !result?.url;
  if (!image.hidden && image.getAttribute("src") !== result.url) image.src = result.url;
  get("candidate-empty").hidden = !image.hidden;
  get("candidate-empty").textContent = busy ? "正在生成候选图…" : dirty ? "参数已更改，点击生成预览" : "暂无候选图";
  get("candidate-spec").textContent = image.hidden ? "" : describe(result.info);
  const details = get("preview-status");
  const pendingReason = !dirty && (entry.error || result?.reason);
  const warnings = !dirty && result?.warnings?.length ? result.warnings.join("；") : "";
  details.dataset.kind = message || pendingReason ? "error" : warnings ? "warning" : "";
  details.textContent = message || (busy ? "正在处理…" : pendingReason || warnings || (
    !dirty && result?.requires_confirmation && !entry.confirmed ? "请确认构图、边缘和清晰度，再采用此版本。" : ""
  ));
  refreshBox();
}

function readSettings(active) {
  const settings = {
    id: active.entry.original.id, role: active.entry.role, fit: get("fit").value, background: get("background").value,
  };
  if (settings.background === "solid") settings.color = get("color").value;
  const format = get("format").value;
  if (format) settings.format = format;
  if (format === "JPEG" && get("allow-lossy").checked) settings.allow_lossy = true;
  switch (get("cutout-mode").value) {
    case "box": {
      const [x, y, w, h] = boxValues();
      const [width, height] = sizeOf(active.entry.original.info);
      if (![x, y, w, h].every(Number.isInteger) || x < 0 || y < 0 || w < 2 || h < 2 || x + w > width || y + h > height) {
        throw new Error("请在原图范围内框选主体，选区至少为 2 × 2 像素。");
      }
      settings.cutout = { box: [x, y, w, h] };
      break;
    }
    case "mask":
      if (!active.mask) throw new Error("请先上传灰度蒙版。");
      settings.cutout = { mask: active.mask };
      break;
  }
  return settings;
}

function dirtyEditor() {
  if (!edit) return;
  edit.dirty = true;
  edit.message = "";
  refreshEditor();
}

async function generatePreview(event) {
  event.preventDefault();
  const active = edit;
  if (!active || active.busy) return;
  try {
    const settings = readSettings(active);
    active.busy = true;
    active.message = "";
    refreshEditor();
    await prepare(active.entry, settings);
    active.dirty = false;
  } catch (error) {
    active.message = error.message;
  } finally {
    active.busy = false;
    if (edit === active) refreshEditor();
  }
}

const original = get("original-surface");
function imagePosition(event) {
  const bounds = original.getBoundingClientRect();
  const [width, height] = sizeOf(edit.entry.original.info);
  const limit = (value) => Math.min(1, Math.max(0, value));
  return [Math.round(limit((event.clientX - bounds.left) / bounds.width) * width), Math.round(limit((event.clientY - bounds.top) / bounds.height) * height)];
}

original.addEventListener("pointerdown", (event) => {
  if (!edit || edit.busy || get("cutout-mode").value !== "box" || event.button !== 0) return;
  event.preventDefault();
  original.setPointerCapture(event.pointerId);
  edit.drawing = imagePosition(event);
});
original.addEventListener("pointermove", (event) => {
  if (!edit?.drawing || !original.hasPointerCapture(event.pointerId)) return;
  const [startX, startY] = edit.drawing;
  const [endX, endY] = imagePosition(event);
  setBox([Math.min(startX, endX), Math.min(startY, endY), Math.abs(endX - startX), Math.abs(endY - startY)]);
  dirtyEditor();
});
original.addEventListener("lostpointercapture", () => { if (edit) edit.drawing = null; });

form.addEventListener("submit", generatePreview);
form.addEventListener("input", (event) => { if (event.target.id !== "mask-file") dirtyEditor(); });
get("mask-file").addEventListener("change", async (event) => {
  const file = event.target.files[0];
  const active = edit;
  if (!active || !file) return;
  active.busy = true;
  dirtyEditor();
  try {
    const mask = await upload(file);
    active.mask = mask.id;
    active.maskName = mask.name;
  } catch (error) {
    active.mask = null;
    active.maskName = "";
    active.message = error.message;
  } finally {
    active.busy = false;
    if (edit === active) {
      get("mask-name").textContent = active.maskName;
      refreshEditor();
    }
  }
});
get("dark-background").addEventListener("change", (event) => { editor.dataset.dark = String(event.target.checked); });
get("close-editor").addEventListener("click", () => editor.close());
get("approve-preview").addEventListener("click", () => {
  if (get("approve-preview").disabled || !edit) return;
  edit.entry.confirmed = true;
  repaint(edit.entry.role);
  editor.close();
});
editor.addEventListener("close", () => { if (!editor.open) edit = null; });

for (const tab of document.querySelectorAll("[data-mode]")) {
  tab.addEventListener("click", () => {
    if (exporting) return;
    exportMessage = null;
    selectedMode = tab.dataset.mode;
    for (const other of document.querySelectorAll("[data-mode]")) other.setAttribute("aria-pressed", String(other === tab));
    get("mode-help").textContent = selectedMode === "album" ? "需有 8–24 张主图、封面、聊天页图标和详情页横幅。" : "只拖入本次需要处理的图片。";
    refreshExport();
  });
}
get("preserve-all").addEventListener("click", () => applyBackgroundBatch(false));
get("preview-all").addEventListener("click", () => applyBackgroundBatch(true));
get("export-all").addEventListener("click", () => exportZip(false));
get("export-ready").addEventListener("click", () => exportZip(true));
// Keep a file that misses every drop zone from replacing the workbench tab.
for (const eventName of ["dragover", "drop"]) {
  window.addEventListener(eventName, (event) => {
    if ([...event.dataTransfer.types].includes("Files")) event.preventDefault();
  });
}

for (const [id, group] of Object.entries({
  "main-slot": ["main"], "album-slots": ["cover", "icon", "banner"], "reward-slots": ["reward_guide", "reward_thanks"], "artist-slots": ["artist_avatar", "artist_banner"],
})) {
  group.forEach((role) => { buildSlot(role, get(id)); repaint(role); });
}
