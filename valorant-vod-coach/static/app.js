"use strict";
// VALORANT VOD Coach frontend. No API keys ever reach this file: the backend only reports "configured: true/false".

const $ = (id) => document.getElementById(id);
const state = { status: null, project: null, segs: [], markIn: null, markOut: null, plan: null,
                analyses: [], current: null, pollTimer: null, gt: [] };

function el(tag, attrs = {}, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") e.className = v;
    else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else if (k === "dataset") Object.assign(e.dataset, v);
    else e.setAttribute(k, v);
  }
  for (const c of kids.flat()) if (c != null) e.append(c instanceof Node ? c : document.createTextNode(String(c)));
  return e;
}
function fmtT(s) {
  s = Math.max(0, s || 0);
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), sec = (s % 60).toFixed(2).padStart(5, "0");
  return (h ? h + ":" + String(m).padStart(2, "0") : String(m).padStart(2, "0")) + ":" + sec;
}
function toast(msg, isErr = false) {
  const t = $("toast"); t.textContent = msg; t.className = "toast" + (isErr ? " error" : "");
  clearTimeout(toast._t); toast._t = setTimeout(() => t.classList.add("hidden"), 5000);
}
async function api(path, opts = {}) {
  const o = { ...opts };
  if (o.json !== undefined) { o.body = JSON.stringify(o.json); o.headers = { "Content-Type": "application/json" }; delete o.json; }
  const r = await fetch(path, o);
  const ct = r.headers.get("content-type") || "";
  const data = ct.includes("json") ? await r.json() : await r.text();
  if (!r.ok) throw new Error(typeof data === "object" ? (data.detail?.toString?.() || JSON.stringify(data.detail)) : data);
  return data;
}

// ------------------------------------------------------------------ status
async function loadStatus() {
  state.status = await api("/api/status");
  const bar = $("statusBar"); bar.innerHTML = "";
  bar.append(el("span", { class: "pill " + (state.status.ffmpeg.ffmpeg ? "ok" : "no") }, "FFmpeg " + (state.status.ffmpeg.ffmpeg ? "✓" : "未找到")));
  for (const p of state.status.providers) {
    const txt = p.is_mock ? "Mock ✓" : `${p.label} ${p.configured ? "金鑰已設定" : "未設定金鑰"}`;
    bar.append(el("span", { class: "pill " + (p.configured ? "ok" : "no") }, txt));
  }
  const sel = $("selProvider"); sel.innerHTML = "";
  for (const p of state.status.providers) sel.append(el("option", { value: p.name }, p.label + (p.configured ? "" : "（未設定金鑰）")));
  fillModels();
  const list = await api("/api/projects");
  const pl = $("projList"); pl.innerHTML = "";
  if (list.length) {
    const s = el("select", { id: "selProject" }, el("option", { value: "" }, "— 開啟既有專案 —"),
      ...list.map((p) => el("option", { value: p.id }, `${p.name}（${fmtT(p.duration)}）`)));
    s.addEventListener("change", () => s.value && openProject(s.value));
    pl.append(" ", s);
  }
}
function fillModels() {
  const p = state.status.providers.find((x) => x.name === $("selProvider").value);
  const sm = $("selModel"); sm.innerHTML = "";
  for (const m of p.models) sm.append(el("option", { value: m.id }, m.label + (m.price_known ? "" : "（價格未知）")));
  $("mockWrap").classList.toggle("hidden", !p.is_mock);
  invalidatePlan();
}

// ------------------------------------------------------------------ import
$("btnImport").addEventListener("click", async () => {
  const meta = { map: $("inMap").value.trim(), agent: $("inAgent").value.trim(), side: $("inSide").value, rank: $("inRank").value.trim() };
  const short = $("inShort").checked;
  try {
    let p;
    const file = $("inFile").files[0];
    if (file) {
      const fd = new FormData();
      fd.append("file", file); fd.append("short_import", short ? "true" : "false");
      for (const [k, v] of Object.entries(meta)) fd.append(k, v);
      toast("上傳到本機服務中…");
      p = await api("/api/projects/upload", { method: "POST", body: fd });
    } else {
      const path = $("inPath").value.trim();
      if (!path) return toast("請輸入路徑或選擇檔案", true);
      p = await api("/api/projects", { method: "POST", json: { path, meta, short_import: short } });
    }
    toast("已匯入：" + p.name);
    await openProject(p.id);
  } catch (e) { toast(e.message, true); }
});

async function openProject(pid) {
  const p = await api(`/api/projects/${pid}`);
  state.project = p; state.plan = null; state.current = null;
  state.segs = p.segments.map((s) => ({ start: s.start, end: s.end, label: s.label }));
  state.gt = p.ground_truth || [];
  $("inMap").value = p.meta.map; $("inAgent").value = p.meta.agent; $("inSide").value = p.meta.side; $("inRank").value = p.meta.rank;
  const v = $("video"); v.src = `/api/projects/${pid}/video`;
  ["secPlayer", "secPlan", "secResult", "secCompare"].forEach((s) => $(s).classList.remove("hidden"));
  renderSegs(); renderPrepared(); renderGt();
  await loadAnalyses();
}

// ------------------------------------------------------------------ player & segments
const video = $("video");
video.addEventListener("timeupdate", () => { $("nowT").textContent = fmtT(video.currentTime); drawCursor(); });
video.addEventListener("loadedmetadata", drawTimeline);
function seek(t, play = false) {
  video.currentTime = t; $("nowT").textContent = fmtT(t); drawCursor();
  if (play) video.play().catch(() => {});
}
function dur() { return state.project ? state.project.source_duration : (video.duration || 1); }
$("btnIn").addEventListener("click", () => { state.markIn = video.currentTime; $("markIn").textContent = fmtT(state.markIn); });
$("btnOut").addEventListener("click", () => { state.markOut = video.currentTime; $("markOut").textContent = fmtT(state.markOut); });
document.addEventListener("keydown", (e) => {
  if (["INPUT", "SELECT", "TEXTAREA"].includes(document.activeElement.tagName)) return;
  if (e.key === "i" || e.key === "I") $("btnIn").click();
  if (e.key === "o" || e.key === "O") $("btnOut").click();
});
$("btnAddSeg").addEventListener("click", async () => {
  if (state.markIn == null || state.markOut == null || state.markOut <= state.markIn) return toast("請先設定起點與終點（終點要晚於起點）", true);
  state.segs.push({ start: +state.markIn.toFixed(3), end: +state.markOut.toFixed(3), label: "" });
  state.markIn = state.markOut = null; $("markIn").textContent = $("markOut").textContent = "—";
  await saveSegs();
});
async function saveSegs() {
  try {
    const segs = await api(`/api/projects/${state.project.id}/segments`, { method: "PUT", json: { segments: state.segs } });
    state.segs = segs.map((s) => ({ start: s.start, end: s.end, label: s.label }));
    state.project.prepared = [];
  } catch (e) {
    toast(e.message, true);
    state.segs = state.project.segments.map((s) => ({ start: s.start, end: s.end, label: s.label }));
  }
  state.project.segments = state.segs.map((s, i) => ({ ...s, index: i }));
  renderSegs(); renderPrepared(); invalidatePlan();
}
function renderSegs() {
  const ul = $("segList"); ul.innerHTML = "";
  state.segs.forEach((s, i) => {
    ul.append(el("li", {},
      el("b", {}, `片段 #${i}`),
      el("span", { class: "t", onclick: () => seek(s.start) }, `${fmtT(s.start)} – ${fmtT(s.end)}`),
      el("span", { class: "hint" }, `${(s.end - s.start).toFixed(1)} 秒`),
      el("button", { onclick: async () => { state.segs.splice(i, 1); if (state.segs.length) await saveSegs(); else { renderSegs(); } } }, "刪除")));
  });
  if (!state.segs.length) ul.append(el("li", { class: "hint" }, "尚未選擇片段：播放到回合開始按 I、結束按 O，再按「加入片段」。建議 2–4 個回合。"));
  drawTimeline();
}

$("btnPrepare").addEventListener("click", async () => {
  if (!state.segs.length) return toast("請先加入片段", true);
  $("btnPrepare").disabled = true; $("prepOut").textContent = "本機處理中…";
  try {
    const r = await api(`/api/projects/${state.project.id}/prepare`, { method: "POST" });
    state.project.prepared = r.prepared;
    toast(`本機處理完成（${r.seconds} 秒）`);
    renderPrepared(); invalidatePlan();
  } catch (e) { toast(e.message, true); $("prepOut").textContent = ""; }
  $("btnPrepare").disabled = false;
});
function frameUrl(path) { return `/api/projects/${state.project.id}/files/${path}`; }
function renderPrepared() {
  const out = $("prepOut"); out.innerHTML = "";
  for (const p of state.project?.prepared || []) {
    const s = p.segment;
    out.append(el("h4", {}, `片段 #${s.index}（原片 ${fmtT(s.start)}–${fmtT(s.end)}）· 已移除音軌：${p.clip_has_audio ? "否" : "是"} · ${(p.clip_bytes / 1048576).toFixed(2)} MB`));
    if (!p.candidates.length) out.append(el("div", { class: "hint" }, "沒有找到明顯的交火時段"));
    for (const c of p.candidates) {
      out.append(el("div", {}, el("span", { class: "warnc" }, `候選 ${fmtT(c.peak_original)}`), ` · ${c.reason} · 密集複查 ${fmtT(c.start_original)}–${fmtT(c.end_original)}`));
    }
    const th = el("div", { class: "thumbs" });
    for (const f of p.frames.filter((f) => f.candidate_index != null).slice(0, 40)) {
      th.append(el("figure", { onclick: () => seek(f.t_original), title: f.id },
        el("img", { src: frameUrl(f.path), loading: "lazy", alt: f.id }),
        el("figcaption", {}, (f.kind === "full" ? "" : f.kind === "crosshair" ? "準星 " : "小地圖 ") + fmtT(f.t_original))));
    }
    out.append(th);
  }
  drawTimeline();
}

// ------------------------------------------------------------------ timeline
function drawTimeline() {
  const tl = $("timeline"); if (!state.project) return;
  tl.querySelectorAll(".tl-seg,.tl-cand,.tl-find,.tl-gt").forEach((n) => n.remove());
  const D = dur(); const pct = (t) => (100 * t / D) + "%";
  for (const s of state.segs) tl.append(el("div", { class: "tl-seg", style: `left:${pct(s.start)};width:${pct(s.end - s.start)}`, title: `片段 ${fmtT(s.start)}–${fmtT(s.end)}` }));
  for (const p of state.project.prepared || []) for (const c of p.candidates)
    tl.append(el("div", { class: "tl-cand", style: `left:${pct(c.start_original)};width:${pct(c.end_original - c.start_original)}`, title: `候選 ${fmtT(c.peak_original)}` }));
  for (const g of state.gt) tl.append(el("div", { class: "tl-gt", style: `left:${pct(g.t_original)}`, title: "標註 " + fmtT(g.t_original) }));
  for (const f of state.current?.findings || []) {
    tl.append(el("div", { class: "tl-find", style: `left:${pct(f.t_original)}`, title: `${f.id} ${f.category_zh} ${fmtT(f.t_original)}`,
      onclick: (e) => { e.stopPropagation(); selectCard(f.id); } }));
  }
  drawCursor();
}
function drawCursor() { if (state.project) $("tlCursor").style.left = (100 * video.currentTime / dur()) + "%"; }
$("timeline").addEventListener("click", (e) => {
  const r = e.currentTarget.getBoundingClientRect();
  seek(((e.clientX - r.left) / r.width) * dur());
});

// ------------------------------------------------------------------ plan & run
$("selProvider").addEventListener("change", fillModels);
$("selModel").addEventListener("change", invalidatePlan);
$("selMode").addEventListener("change", invalidatePlan);
function invalidatePlan() { state.plan = null; $("btnRun").disabled = true; $("planOut").innerHTML = ""; }

$("btnPlan").addEventListener("click", async () => {
  if (!state.project) return;
  try {
    const q = new URLSearchParams({ provider: $("selProvider").value, model: $("selModel").value, mode: $("selMode").value });
    const pl = await api(`/api/projects/${state.project.id}/plan?${q}`);
    state.plan = pl; renderPlan(pl);
    $("btnRun").disabled = !pl.ok;
  } catch (e) { toast(e.message, true); invalidatePlan(); }
});
function renderPlan(pl) {
  const box = el("div", { class: "plan" });
  box.append(el("div", {}, el("b", {}, "將送出："), ` ${pl.provider_label} · ${pl.model_label} · ${pl.mode_zh}`));
  if (pl.is_mock) box.append(el("div", { class: "okc" }, "Mock：不會連網、不會送出任何資料。"));
  else box.append(el("div", { class: "warnc" }, "確認後，下列片段會送到上述供應商。只送這些片段，不送整場；音軌已移除。"));
  const tb = el("table", {}, el("tr", {}, el("th", {}, "片段"), el("th", {}, "原片時間"), el("th", {}, "長度"), el("th", {}, "內容"), el("th", {}, "音軌")));
  for (const it of pl.items) tb.append(el("tr", {},
    el("td", {}, "#" + it.segment_index), el("td", {}, `${fmtT(it.original_start)}–${fmtT(it.original_end)}`),
    el("td", {}, it.duration.toFixed(1) + " 秒"), el("td", {}, it.what + (it.mb != null ? `（${it.mb} MB）` : "")),
    el("td", {}, it.audio_removed ? "已移除" : "⚠ 仍有音軌")));
  box.append(tb);
  const e = pl.estimate;
  box.append(el("div", {}, `總長 ${pl.total_seconds.toFixed(1)} 秒 · 媒體 ${pl.media_mb} MB · 預估請求 ${pl.request_mb} MB（上限 ${pl.limit_mb} MB）`));
  box.append(el("div", {}, `用量估算：輸入約 ${e.input_tokens.toLocaleString()} tokens；輸出約 ${e.output_tokens_range[0].toLocaleString()}–${e.output_tokens_range[1].toLocaleString()} tokens ${e.output_note || ""}`));
  box.append(el("div", { class: "hint" }, "估算依據：" + e.basis));
  box.append(el("div", {}, "費用：" + pl.cost.text));
  box.append(el("div", { class: "hint" }, `逾時 ${pl.timeout_seconds} 秒 · 失敗最多重試 ${pl.max_retries} 次 · 可隨時取消`));
  for (const er of pl.errors) box.append(el("div", { class: "err" }, "✗ " + er));
  $("planOut").innerHTML = ""; $("planOut").append(box);
}

$("btnRun").addEventListener("click", async () => {
  if (!state.plan?.ok) return;
  try {
    const body = { provider: state.plan.provider, model: state.plan.model, mode: state.plan.mode, confirm: true, plan_token: state.plan.token };
    if (state.plan.is_mock && $("selScenario").value) body.mock_scenario = $("selScenario").value;
    const a = await api(`/api/projects/${state.project.id}/analyses`, { method: "POST", json: body });
    $("btnRun").disabled = true; $("btnCancel").classList.remove("hidden");
    $("btnCancel").onclick = async () => { await api(`/api/projects/${state.project.id}/analyses/${a.id}/cancel`, { method: "POST" }); };
    poll(a.id);
  } catch (e) { toast(e.message, true); }
});
const STATUS_ZH = { queued: "排隊中", running: "分析中", done: "完成", failed: "失敗", cancelled: "已取消", timeout: "逾時" };
function poll(aid) {
  clearInterval(state.pollTimer);
  const t0 = Date.now();
  state.pollTimer = setInterval(async () => {
    const a = await api(`/api/projects/${state.project.id}/analyses/${aid}`);
    $("runStatus").textContent = `${STATUS_ZH[a.status]}… ${((Date.now() - t0) / 1000).toFixed(0)} 秒`;
    if (!["queued", "running"].includes(a.status)) {
      clearInterval(state.pollTimer);
      $("btnCancel").classList.add("hidden"); $("btnRun").disabled = !state.plan?.ok;
      $("runStatus").textContent = STATUS_ZH[a.status] + (a.error ? "：" + a.error : "");
      if (a.status !== "done") toast(STATUS_ZH[a.status] + (a.error ? "：" + a.error : ""), true);
      await loadAnalyses(a.id);
    }
  }, 500);
}

// ------------------------------------------------------------------ results
async function loadAnalyses(selectId) {
  state.analyses = await api(`/api/projects/${state.project.id}/analyses`);
  const sel = $("selAnalysis"); sel.innerHTML = "";
  for (const a of state.analyses.slice().reverse())
    sel.append(el("option", { value: a.id }, `${new Date(a.created_at * 1000).toLocaleTimeString()} · ${a.provider}/${a.model} · ${a.mode} · ${STATUS_ZH[a.status]}`));
  const id = selectId || state.analyses.at(-1)?.id;
  if (id) { sel.value = id; showAnalysis(id); } else { state.current = null; renderResult(); }
}
$("selAnalysis").addEventListener("change", (e) => showAnalysis(e.target.value));
function showAnalysis(id) {
  state.current = state.analyses.find((a) => a.id === id) || null;
  renderResult();
}
function renderResult() {
  const a = state.current;
  ["resultHead", "priorities", "drill", "cards", "rejected", "warnings"].forEach((i) => ($(i).innerHTML = ""));
  if (!a) { drawTimeline(); return; }
  $("lnkMd").href = `/api/projects/${state.project.id}/analyses/${a.id}/export?fmt=md`;
  $("lnkJson").href = `/api/projects/${state.project.id}/analyses/${a.id}/export?fmt=json`;
  const h = $("resultHead");
  if (a.is_mock) h.append(el("div", { class: "mock-banner" }, "Mock 結果：本機規則產生，不是 AI 判斷，只用來驗證流程。"));
  h.append(el("div", {}, `${a.provider} / ${a.model} · ${a.plan.mode_zh || a.mode} · 狀態：${STATUS_ZH[a.status]} · 耗時 ${(a.latency_seconds || 0).toFixed(1)} 秒 · 嘗試 ${a.attempts} 次`));
  const u = a.usage;
  h.append(el("div", { class: "hint" }, `用量：輸入 ${u.input_tokens ?? "未知"} / 輸出 ${u.output_tokens ?? "未知"} tokens${u.thought_tokens ? `（思考 ${u.thought_tokens}）` : ""} · 費用 ${u.cost_usd != null ? "US$" + u.cost_usd.toFixed(4) : "未知"} ${u.cost_note || ""}`));
  if (a.error) h.append(el("div", { class: "err" }, a.error));

  const byId = Object.fromEntries(a.findings.map((f) => [f.id, f]));
  const pr = $("priorities");
  pr.append(el("h3", {}, "優先改進（最多 3 項）"));
  if (!a.priorities.length) pr.append(el("div", { class: "hint" }, a.status === "done" ? "證據不足，暫不列出優先問題。" : "—"));
  a.priorities.forEach((p, i) => pr.append(el("div", { class: "prio" }, el("b", {}, `${i + 1}. ${p.title}`), " — ", p.why, " ",
    ...p.finding_ids.filter((x) => byId[x]).map((fid) => el("a", { href: "#", onclick: (e) => { e.preventDefault(); selectCard(fid); } }, ` [${fid} ${fmtT(byId[fid].t_original)}]`)))));
  if (a.drill) {
    const d = a.drill;
    $("drill").append(el("h3", {}, `練習：${d.focus}（${d.minutes} 分鐘）`),
      el("ol", {}, ...d.steps.map((s) => el("li", {}, s))),
      el("div", {}, el("b", {}, "下一場自查標準：")), el("ul", {}, ...d.self_check.map((s) => el("li", {}, "☐ " + s))));
  }
  const cards = $("cards");
  if (!a.findings.length) cards.append(el("div", { class: "hint" }, "沒有通過驗證的發現。"));
  for (const f of a.findings) cards.append(card(a, f));
  for (const r of a.rejected) $("rejected").append(el("div", {}, el("span", { class: "err" }, r.reason), " ", el("code", {}, JSON.stringify(r.raw).slice(0, 200))));
  $("rejectedBox").querySelector("summary").textContent = `未通過驗證的發現（${a.rejected.length}）— 不視為有效建議`;
  for (const w of a.warnings) $("warnings").append(el("li", {}, w));
  $("warnBox").querySelector("summary").textContent = `驗證警告（${a.warnings.length}）`;
  drawTimeline();
}
function card(a, f) {
  const undet = f.possible_cause.includes("無法判斷");
  const c = el("div", { class: "fcard", id: "card-" + f.id, dataset: { t: f.t_original }, onclick: () => selectCard(f.id) },
    el("div", { class: "top" },
      el("span", { class: "time" }, `▶ ${fmtT(f.t_original)}`),
      el("span", { class: "badge" }, f.category_zh),
      el("span", { class: "badge c-" + f.confidence }, "信心 " + f.confidence_zh),
      undet ? el("span", { class: "badge undet" }, "原因：無法判斷") : null,
      el("span", { class: "hint" }, `${f.id} · 片段 #${f.segment_index} +${f.clip_start.toFixed(1)}s`)),
    el("p", {}, el("span", { class: "k" }, "畫面看到："), f.observation),
    el("p", {}, el("span", { class: "k" }, "可能原因："), f.possible_cause),
    f.cannot_determine.length ? el("p", {}, el("span", { class: "k" }, "無法判斷："), f.cannot_determine.join("、")) : null,
    el("p", {}, el("span", { class: "k" }, "下次要做："), el("b", {}, f.next_action)));
  const prep = (state.project.prepared || []).find((p) => p.segment.index === f.segment_index);
  if (prep && f.evidence_frames.length) {
    const th = el("div", { class: "thumbs" });
    for (const fid of f.evidence_frames.slice(0, 6)) {
      const fr = prep.frames.find((x) => x.id === fid); if (!fr) continue;
      th.append(el("figure", { onclick: (e) => { e.stopPropagation(); seek(fr.t_original); } },
        el("img", { src: frameUrl(fr.path), loading: "lazy", alt: fid }), el("figcaption", {}, fmtT(fr.t_original))));
    }
    c.append(th);
  }
  const fl = el("div", { class: "flags", onclick: (e) => e.stopPropagation() }, el("span", { class: "hint" }, "這條判斷："),
    ...[["correct", "正確"], ["wrong", "錯誤"]].map(([v, t]) => el("button", { class: f.user_flag === v ? "on" : "",
      onclick: async () => {
        const nv = f.user_flag === v ? "" : v;
        await api(`/api/projects/${state.project.id}/analyses/${a.id}/findings/${f.id}/flag`, { method: "POST", json: { flag: nv } });
        f.user_flag = nv; renderResult();
      } }, t)));
  c.append(fl);
  return c;
}
function selectCard(fid) {
  const f = state.current?.findings.find((x) => x.id === fid); if (!f) return;
  document.querySelectorAll(".fcard.active").forEach((n) => n.classList.remove("active"));
  const c = $("card-" + fid); if (c) { c.classList.add("active"); c.scrollIntoView({ block: "nearest", behavior: "smooth" }); }
  seek(f.t_original, true);   // ORIGINAL video time, not clip-relative
}

// ------------------------------------------------------------------ ground truth & compare
function renderGt() {
  const ul = $("gtList"); ul.innerHTML = "";
  state.gt.forEach((g, i) => ul.append(el("li", {}, el("span", { class: "t", onclick: () => seek(g.t_original) }, fmtT(g.t_original)), g.note,
    el("button", { onclick: async () => { state.gt.splice(i, 1); await saveGt(); } }, "刪除"))));
  drawTimeline();
}
async function saveGt() {
  state.gt = await api(`/api/projects/${state.project.id}/ground_truth`, { method: "PUT", json: { events: state.gt } });
  renderGt();
}
$("btnAddGt").addEventListener("click", async () => {
  state.gt.push({ t_original: +video.currentTime.toFixed(3), note: $("gtNote").value.trim() }); $("gtNote").value = "";
  await saveGt();
});
$("btnCompare").addEventListener("click", async () => {
  const c = await api(`/api/projects/${state.project.id}/compare`);
  const cols = [["provider", "供應商"], ["model", "模型"], ["mode", "模式"], ["status", "狀態"], ["latency_seconds", "耗時(秒)"],
    ["input_tokens", "輸入tokens"], ["output_tokens", "輸出tokens"], ["cost_usd", "費用US$"], ["valid_findings", "有效發現"],
    ["rejected_findings", "未通過驗證"], ["user_marked_wrong", "標為錯誤"], ["gt_matched", "對到標註"], ["mean_abs_time_error_s", "平均時間誤差(秒)"],
    ["findings_without_gt", "無對應標註的發現"]];
  const t = el("table", { class: "cmp" }, el("tr", {}, ...cols.map(([, h]) => el("th", {}, h))));
  for (const r of c.rows) t.append(el("tr", {}, ...cols.map(([k]) => el("td", {}, r[k] == null ? "—" : (k === "provider" && r.is_mock ? r[k] + "（Mock）" : r[k])))));
  $("compareOut").innerHTML = ""; $("compareOut").append(t, el("div", { class: "hint" }, c.note + `（標註 ${c.ground_truth.length} 個）`));
});

loadStatus().catch((e) => toast("無法連線本機服務：" + e.message, true));
