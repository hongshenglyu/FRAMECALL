import { reviewRows } from "./records.mjs";
const el = id => document.getElementById(id);
const video = el("video");
const roles = { INITIAL: "人工初标", REFEREE: "独立裁判记录", FUNCTION_TEST: "功能验证（与真实标注隔离）" };
const labels = { start: "争抢开始", firstContact: "首次可见接触", end: "争抢结束" };
const seconds = point => point ? `${point.partId.slice(-4)} ${(point.sourcePts * point.secondsPerTick).toFixed(3)} 秒` : "未记录";
let match, part, map, frameIndex, state, form, coverageStart, mediaReady;

function status(message, error = false) {
  el("status").textContent = message;
  el("status").className = error ? "error" : "";
}

async function api(path, options) {
  const response = await fetch(path, options);
  const data = await response.json();
  if (!response.ok) throw Error(data.error);
  return data;
}

function listen(id, type, callback) {
  el(id).addEventListener(type, async () => {
    try { await callback(); } catch (error) { status(error.message, true); }
  });
}

function choices(select, entries) {
  select.replaceChildren(...entries.map(([name, id]) => new Option(name, id)));
}

const config = await api("/matches");
el("profile").textContent = `${config.profile} · ${roles[config.role]}`;
el("reference-row").hidden = config.role !== "REFEREE";
choices(el("match"), config.matches.map(m => [m.matchLabel, m.matchId]));
const requestedMatch = new URLSearchParams(location.search).get("match");
if (config.matches.some(m => m.matchId === requestedMatch)) el("match").value = requestedMatch;

function draw() {
  for (const [field, label] of Object.entries(labels)) {
    el(field + "-time").textContent = `${label} · ${seconds(form[field])}`;
  }
  el("coverage").textContent = `待保存起点 ${seconds(coverageStart)} · 已保存 ${state.coverage.length} 个区间`;
  el("events").replaceChildren(...reviewRows(state.events).map(event => {
    const button = document.createElement("button");
    const disposition = {CONFIRMED_INITIAL:"初标已确认", REVISED_INITIAL:"已修订初标", UNRESOLVED:"存疑", ADDED:"遗漏补录"};
    button.textContent = `${seconds(event.start)} · ${disposition[event.reviewDisposition] || event.visibility} · 修订 ${event.revision}`;
    button.onclick = async () => {
      try {
        const id = event.start.partId;
        if (id === part.partId) seek(map.pts.indexOf(event.start.sourcePts));
        else await openPart(id, event.start);
        const revisesRow = event.originalRows.at(-1);
        setForm({ ...state.events[revisesRow-1], revisesRow });
        status(`正在修订 ${event.id}`);
      } catch (error) { status(error.message, true); }
    };
    return button;
  }));
}

function setForm(event = {}) {
  form = { ...event };
  for (const [id, value] of Object.entries({ visibility: form.visibility, scene: form.sceneType || "CONTEST",
    note: form.note, reference: form.reference })) el(id).value = value ?? "";
  el("observed").checked = false;
  draw();
}

function capture() {
  if (frameIndex == null || video.seeking || !mediaReady) throw Error("请等待当前源帧显示");
  video.pause();
  return { partId: part.partId, segmentId: part.partId, sourcePts: map.pts[frameIndex],
    timeBase: map.timeBase, secondsPerTick: map.secondsPerTick };
}

function seek(index) {
  if (!Number.isInteger(map.pts[index])) throw Error("记录的源帧已不在当前区间");
  video.pause();
  if (index === frameIndex) return;
  frameIndex = null;
  video.currentTime = Math.ceil(map.pts[index] * map.secondsPerTick * 1000) / 1000;
}

function onFrame(_, { mediaTime }) {
  if (map && mediaReady) {
    const target = mediaTime / map.secondsPerTick;
    let a = 0, b = map.pts.length;
    while (a < b) {
      const middle = (a + b) >>> 1;
      if (map.pts[middle] < target) a = middle + 1;
      else b = middle;
    }
    const nearest = a === 0 || a < map.pts.length && map.pts[a] - target < target - map.pts[a - 1] ? a : a - 1;
    frameIndex = Math.abs(map.pts[nearest] * map.secondsPerTick - mediaTime) < .002 ? nearest : null;
    el("position").textContent = frameIndex === null ? "正在定位源帧" : `${mediaTime.toFixed(3)} 秒 · PTS ${map.pts[frameIndex]}`;
    if (target >= map.sourceEndPts) {
      video.pause();
      if (!video.seeking) seek(map.pts.length - 1);
    }
  }
  video.requestVideoFrameCallback(onFrame);
}
video.requestVideoFrameCallback(onFrame);

async function openPart(id, resume) {
  video.pause();
  mediaReady = false;
  frameIndex = null;
  coverageStart = null;
  part = match.parts.find(p => p.partId === id);
  el("part").value = id;
  status("读取原片 PTS…");
  map = await api("/frames/" + id);
  const ready = new Promise((resolve, reject) => {
    video.onloadedmetadata = resolve;
    video.onerror = () => reject(Error("原视频无法播放"));
  });
  video.src = "/media/" + id;
  await ready;
  mediaReady = true;
  video.playbackRate = Number(el("rate").value);
  const index = resume?.partId === id ? map.pts.indexOf(resume.sourcePts) : 0;
  seek(Math.max(index, 0));
  draw();
  status("原片已打开");
}

async function openMatch() {
  match = config.matches.find(m => m.matchId === el("match").value);
  state = await api("/state/" + match.matchId);
  choices(el("part"), match.parts.map(p => [p.partId.slice(-4), p.partId]));
  el("export").href = "/export/" + match.matchId;
  const draft = state.draft ?? {};
  const savedRow = state.events.findIndex(event => event.id === draft.id && event.revision === draft.revision);
  setForm(draft.id && !draft.revisesRow && savedRow >= 0 ? { ...draft, revisesRow: savedRow + 1 } : draft);
  await openPart(state.resume?.partId ?? match.parts[0].partId, state.resume);
  if (config.role !== "REFEREE") return;
  el("reviewer-row").hidden = false;
  const { events, revision } = await api("/initial/" + match.matchId);
  el("initial-review").hidden = false;
  el("initial-observed").checked = false;
  el("initial-confirm").onclick = async () => {
    const ids = [...el("initial-events").querySelectorAll("input:checked")].map(item => item.value);
    try {
      const count = ids.length;
      state = await api("/initial/" + match.matchId, {
        method: "POST", headers: {"Content-Type": "application/json"},
        body: JSON.stringify({revision: state.revision, initialRevision: revision, ids,
          observed: el("initial-observed").checked, reviewer: el("reviewer").value.trim()})
      });
      const saved = new Set(ids);
      for (const box of el("initial-events").querySelectorAll("input")) {
        if (saved.has(box.value)) { box.disabled = true; box.checked = false; }
      }
      el("initial-observed").checked = false;
      draw();
      status(`已保存 ${count} 条初标确认`);
    } catch (error) { status(error.message, true); }
  };
  el("initial-events").replaceChildren(...events.map(event => {
    const row = document.createElement("div");
    const button = document.createElement("button");
    const check = document.createElement("input");
    const reference = `${event.originalId} · 原始行 ${event.originalRows.join("/")}`;
    check.type = "checkbox";
    check.value = event.id;
    check.dataset.reference = reference;
    check.setAttribute("aria-label", `确认${reference}`);
    check.disabled = state.events.some(e => e.reference === reference);
    button.textContent = `${seconds(event.start)} · ${event.visibility} · 原始行 ${event.originalRows.join("/")}`;
    button.onclick = async () => {
      try {
        if (event.start.partId === part.partId) seek(map.pts.indexOf(event.start.sourcePts));
        else await openPart(event.start.partId, event.start);
        const { start, firstContact, end, visibility, sceneType, note } = event;
        setForm({start, firstContact, end, visibility, sceneType, note, reference,
          initialSelection: {start, firstContact, end, visibility, sceneType, originalRows: event.originalRows}});
        status("请独立核对初标，可在备注记录分歧及理由");
      } catch (error) { status(error.message, true); }
    };
    row.append(check, button);
    return row;
  }));
}

for (const [field, label] of Object.entries(labels)) {
  const row = document.createElement("div");
  const mark = document.createElement("button");
  const clear = document.createElement("button");
  const time = document.createElement("output");
  mark.id = field + "-mark"; clear.id = field + "-clear"; time.id = field + "-time";
  mark.textContent = "记录" + label; clear.textContent = "清空";
  row.append(mark, clear, time);
  el("marks").append(row);
  listen(mark.id, "click", () => { form[field] = capture(); draw(); });
  listen(clear.id, "click", () => { delete form[field]; draw(); });
}

function fields() {
  return { ...form, visibility: el("visibility").value, sceneType: el("scene").value,
    note: el("note").value, reference: el("reference").value };
}

async function save(changes, message) {
  const resume = capture();
  state = await api("/state/" + match.matchId, { method: "PUT", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ...state, ...changes, resume }) });
  draw();
  status(message);
}

listen("coverage-start", "click", () => { coverageStart = capture(); draw(); });
listen("coverage-save", "click", async () => {
  const end = capture();
  if (!coverageStart || end.partId !== coverageStart.partId || end.sourcePts < coverageStart.sourcePts) {
    throw Error("请在同一分段标记已连续检查的起点和终点");
  }
  const range = [coverageStart.sourcePts, map.pts[frameIndex + 1] ?? map.sourceEndPts];
  await save({ coverage: [...state.coverage, { partId: end.partId, timeBase: map.timeBase, range }], draft: fields() }, "已保存检查区间");
  coverageStart = null;
  draw();
});
listen("draft", "click", () => save({ draft: fields() }, "已保存草稿与进度"));
listen("save", "click", async () => {
  const event = fields();
  const { start, end, firstContact, sceneType, visibility } = event;
  const partOrder = point => match.parts.findIndex(p => p.partId === point.partId);
  const before = (a, b) => partOrder(a) < partOrder(b) || a.partId === b.partId && a.sourcePts < b.sourcePts;
  const group = point => match.parts[partOrder(point)].continuityId;
  if (!el("observed").checked || !visibility || !start || !end || !before(start, end) || group(start) !== group(end)) {
    throw Error("请人工确认，并记录同一连续区间内的争抢起止");
  }
  if (visibility === "VISIBLE_CONTACT" ? sceneType !== "CONTEST" || !firstContact ||
    before(firstContact, start) || !before(firstContact, end) : firstContact != null) {
    throw Error("可见接触须在争抢范围内，其余结论请清空首次可见接触");
  }
  const parent = state.events[event.revisesRow - 1];
  const record = { ...event, id: parent?.id || crypto.randomUUID(), revision: (parent?.revision ?? 0) + 1,
    savedAt: new Date().toISOString(), profile: config.profile, role: config.role };
  if (config.role === "REFEREE") {
    record.reviewer = el("reviewer").value.trim();
    if (!record.reviewer) throw Error("请填写裁判姓名或编号");
    const source = event.initialSelection;
    const unchanged = source && ["start","firstContact","end","visibility","sceneType"].every(k =>
      JSON.stringify(event[k] ?? null) === JSON.stringify(source[k] ?? null));
    record.reviewDisposition = visibility === "INSUFFICIENT_VIEW" || sceneType === "UNCLEAR" ? "UNRESOLVED" :
      (unchanged ? "CONFIRMED_INITIAL" : event.reference ? "REVISED_INITIAL" : "ADDED");
  }
  if (!parent) delete record.revisesRow;
  await save({ events: [...state.events, record], draft: null }, "事件已保存");
  if (config.role === "REFEREE" && event.reference) {
    const checkbox = [...el("initial-events").querySelectorAll("input")].find(box => box.dataset.reference === event.reference);
    if (checkbox) { checkbox.checked = false; checkbox.disabled = true; }
  }
  setForm();
});
listen("new", "click", () => setForm());
listen("match", "change", openMatch);
listen("part", "change", () => openPart(el("part").value));
listen("next", "click", () => {
  const next = match.parts[match.parts.indexOf(part) + 1];
  if (!next) throw Error("本场已到最后一段");
  return openPart(next.partId);
});
listen("resume", "click", () => state.resume && openPart(state.resume.partId, state.resume));
listen("rate", "change", () => { video.playbackRate = Number(el("rate").value); });
for (const [button, delta] of [["previous-frame", -1], ["next-frame", 1]]) {
  listen(button, "click", () => {
    capture();
    seek(Math.min(map.pts.length - 1, Math.max(0, frameIndex + delta)));
  });
}
try { await openMatch(); } catch (error) { status(error.message, true); }
