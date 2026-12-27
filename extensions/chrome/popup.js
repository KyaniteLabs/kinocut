/**
 * Kinocut Companion popup controller (Photochemical Darkroom Instrument).
 * Renders all host output and SVG LabCrest medallions via DOM APIs only
 * (createElement / createElementNS / textContent — zero HTML injection).
 */
import {
  basenameFromPath, buildNativeRequest, createInitialState, formatBytes,
  formatDuration, formatErrorDisplay, nextBaySystem, planHasUnresolvedQuestion, reduceCompanionState,
} from "./popup_logic.js";

const SVG_NS = "http://www.w3.org/2000/svg";
const STORAGE_KEYS = ["inputPath", "qualityProfile", "filmTheme", "filmModePref", "filmMode", "filmSolid", "filmPresence", "filmHalation"];
const THEME_KEYS = STORAGE_KEYS.slice(2);
const DEFAULT_SYSTEM = "ecn2-bath";
const DEFAULT_POLARITY = "auto";
const DEFAULT_PRESENCE = 0.68;
const DEFAULT_HALATION = 0.55;
const VALID_MODES = new Set(["light", "dark", "auto"]);

const FILM_SYSTEMS = [
  { id: "silver-halide", code: "01", shortLabel: "Calcite", title: "Silver & Calcite", formula: "Ag · CaCO₃ · Optical Calcite", defaultPolarity: "light", swatches: { light: ["#0d5864", "#5fb8c4", "#f2f6f7"], dark: ["#bfeef5", "#4fd6e4", "#06090d"] } },
  { id: "ecn2-bath", code: "02", shortLabel: "Edit Bay", title: "Edit Bay Basalt", formula: "Basalt · Cyan / Amber / Magenta", defaultPolarity: "dark", swatches: { light: ["#0b5966", "#b08218", "#c42858"], dark: ["#4fd6e4", "#e9c960", "#e85682"] } },
  { id: "safelight-fixer", code: "03", shortLabel: "Safelight", title: "650nm Finishing Bay", formula: "650nm · Basalt / Gate Magenta", defaultPolarity: "dark", swatches: { light: ["#8f1537", "#b08218", "#f5f1f3"], dark: ["#ff6188", "#e9c960", "#080407"] } },
];
const SYSTEM_BY_ID = Object.fromEntries(FILM_SYSTEMS.map((s) => [s.id, s]));

const RAIL_CODES = {
  "silver-halide": "BAY 01 · AG · CALCITE ◆ 24FPS",
  "ecn2-bath": "BAY 02 · BASALT ◆ 24FPS",
  "safelight-fixer": "BAY 03 · 650NM · GATE ◆ 24FPS",
};

const KC_MARK_BASE = [
  ["path", { d: "M4 3.5h15.5l2.5 2.5-2.5 2.5H7.5V11L4 7.5z", stroke: "currentColor", "stroke-opacity": 0.88, "stroke-width": 1.15, "stroke-linejoin": "round" }],
  ["path", { d: "M4 20.5L7.5 17v2.5h12l2.5 2.5-2.5 2.5H4z", stroke: "currentColor", "stroke-opacity": 0.88, "stroke-width": 1.15, "stroke-linejoin": "round" }],
  ["rect", { x: 7.5, y: 4.8, width: 2.2, height: 2.4, rx: 0.4, fill: "currentColor", "fill-opacity": 0.55 }],
  ["rect", { x: 11.5, y: 4.8, width: 2.2, height: 2.4, rx: 0.4, fill: "currentColor", "fill-opacity": 0.55 }],
  ["rect", { x: 15.5, y: 4.8, width: 2.2, height: 2.4, rx: 0.4, fill: "currentColor", "fill-opacity": 0.55 }],
  ["rect", { x: 7.5, y: 20.8, width: 2.2, height: 2.4, rx: 0.4, fill: "currentColor", "fill-opacity": 0.55 }],
  ["rect", { x: 11.5, y: 20.8, width: 2.2, height: 2.4, rx: 0.4, fill: "currentColor", "fill-opacity": 0.55 }],
  ["rect", { x: 15.5, y: 20.8, width: 2.2, height: 2.4, rx: 0.4, fill: "currentColor", "fill-opacity": 0.55 }],
  ["path", { d: "M4.5 14L19 9.2v9.6z", stroke: "currentColor", "stroke-width": 1.25, "stroke-linejoin": "round" }],
  ["path", { d: "M4.5 14H19", stroke: "var(--kc-cyan,currentColor)", "stroke-opacity": 0.9, "stroke-width": 1.05 }],
  ["rect", { x: 19, y: 8.2, width: 3, height: 11.6, rx: 1, stroke: "currentColor", "stroke-width": 1.15 }],
  ["ellipse", { cx: 23.4, cy: 14, rx: 2.1, ry: 6.4, stroke: "var(--kc-amber,currentColor)", "stroke-opacity": 0.9, "stroke-width": 1.2 }],
];
const CREST_SHAPES = {
  "silver-halide": [...KC_MARK_BASE, ["path", { d: "M5.9 14L18.4 10.2", stroke: "var(--kc-cyan,currentColor)", "stroke-opacity": 0.55, "stroke-width": 0.9 }]],
  "ecn2-bath": [...KC_MARK_BASE, ["circle", { cx: 23.4, cy: 14, r: 1.2, fill: "var(--kc-cyan,currentColor)" }]],
  "safelight-fixer": [...KC_MARK_BASE, ["path", { d: "M4 3.5h15.5M4 24.5h15.5", stroke: "var(--kc-magenta,currentColor)", "stroke-opacity": 0.82, "stroke-width": 1.2 }]],
};

const $ = (id) => document.getElementById(id);
const mkEl = (tag, cls, text) => {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text !== undefined) n.textContent = text;
  return n;
};
const svgEl = (tag, attrs) => {
  const n = document.createElementNS(SVG_NS, tag);
  for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, String(v));
  return n;
};
const hasStore = () => Boolean(typeof chrome !== "undefined" && chrome?.storage?.local);
const hasRuntime = () => Boolean(typeof chrome !== "undefined" && chrome?.runtime?.sendMessage);
const clamp = (v, min, max, fb) => (Number.isFinite(Number(v)) ? Math.min(max, Math.max(min, Number(v))) : fb);
const readLocal = (k) => { try { return localStorage.getItem(k); } catch { return null; } };
const writeLocal = (k, v) => { try { localStorage.setItem(k, v); } catch {} };

function resolvePolarity(sysId, pref) {
  if (pref === "light" || pref === "dark") return pref;
  try {
    if (typeof window?.matchMedia === "function") {
      return window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
    }
  } catch {}
  return SYSTEM_BY_ID[sysId]?.defaultPolarity || "dark";
}

function createLabCrestSvg(sysId, size) {
  const sid = SYSTEM_BY_ID[sysId] ? sysId : DEFAULT_SYSTEM;
  const svg = svgEl("svg", { class: "kc-lab-crest", viewBox: "0 0 28 28", width: size, height: size, fill: "none", "aria-hidden": "true" });
  for (const [tag, attrs] of CREST_SHAPES[sid]) svg.appendChild(svgEl(tag, attrs));
  return svg;
}

function fillSwatches(target, colors) {
  target.replaceChildren(...colors.map((c) => {
    const dot = mkEl("span", "kc-swatch");
    dot.style.backgroundColor = c;
    return dot;
  }));
  return target;
}

const themeState = { system: DEFAULT_SYSTEM, polarity: DEFAULT_POLARITY, solid: false, presence: DEFAULT_PRESENCE, halation: DEFAULT_HALATION };

function buildSystemCards() {
  const host = $("kc-inspector-cards");
  if (!host) return;
  host.replaceChildren(...FILM_SYSTEMS.map((sys) => {
    const btn = mkEl("button", "kc-system-card");
    btn.type = "button";
    btn.dataset.themeId = sys.id;
    btn.setAttribute("aria-pressed", String(sys.id === themeState.system));
    const meta = mkEl("span", "kc-system-meta");
    meta.append(mkEl("span", "kc-system-name", `${sys.code} ${sys.shortLabel}`), mkEl("span", "kc-system-formula", sys.formula));
    const sw = mkEl("span");
    sw.dataset.cardSwatches = sys.id;
    sw.appendChild(fillSwatches(Object.assign(mkEl("span", "kc-swatches"), { ariaHidden: "true" }), sys.swatches.dark));
    sw.firstChild.setAttribute("aria-hidden", "true");
    btn.append(createLabCrestSvg(sys.id, 22), meta, sw);
    btn.addEventListener("click", () => { remoteRequestedSystem = null; applyFilmTheme({ system: sys.id }); persistFilmTheme(); });
    return btn;
  }));
}

function applyFilmTheme(patch = {}) {
  if (patch.system && SYSTEM_BY_ID[patch.system]) themeState.system = patch.system;
  if (patch.polarity && VALID_MODES.has(patch.polarity)) themeState.polarity = patch.polarity;
  if (typeof patch.solid === "boolean") themeState.solid = patch.solid;
  if (patch.presence !== undefined) themeState.presence = clamp(patch.presence, 0.35, 1.0, themeState.presence);
  if (patch.halation !== undefined) themeState.halation = clamp(patch.halation, 0.0, 1.0, themeState.halation);

  const sys = SYSTEM_BY_ID[themeState.system] || SYSTEM_BY_ID[DEFAULT_SYSTEM];
  const mode = resolvePolarity(sys.id, themeState.polarity);
  const root = document.documentElement;
  Object.assign(root.dataset, { kcTheme: sys.id, kcMode: mode, kcSolid: String(themeState.solid) });
  root.style.setProperty("--kc-presence", themeState.presence.toFixed(2));
  root.style.setProperty("--kc-halation", themeState.halation.toFixed(2));

  $("kc-header-crest")?.replaceChildren(createLabCrestSvg(sys.id, 18));
  $("kc-trigger-crest")?.replaceChildren(createLabCrestSvg(sys.id, 16));
  const bIdx = $("kc-brand-index"); if (bIdx) bIdx.textContent = sys.code;
  const rCode = $("kc-popup-rail-code"); if (rCode) rCode.textContent = RAIL_CODES[sys.id] || RAIL_CODES[DEFAULT_SYSTEM];
  const tName = $("kc-trigger-name"); if (tName) tName.textContent = `${sys.code} ${sys.shortLabel}`;
  const modeLabel = mode === "dark" ? "Dark" : "Light";
  const tMode = $("kc-trigger-mode"); if (tMode) tMode.textContent = themeState.polarity === "auto" ? `Auto · ${modeLabel}` : modeLabel;
  const tSw = $("kc-trigger-swatches"); if (tSw) fillSwatches(tSw, sys.swatches[mode]);

  document.querySelectorAll("[data-theme-id]").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.themeId === sys.id)));
  document.querySelectorAll("[data-card-swatches]").forEach((h) => {
    const cs = SYSTEM_BY_ID[h.dataset.cardSwatches];
    if (!cs) return;
    const strip = fillSwatches(mkEl("span", "kc-swatches"), cs.swatches[mode]);
    strip.setAttribute("aria-hidden", "true");
    h.replaceChildren(strip);
  });
  document.querySelectorAll("[data-mode-pref]").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.modePref === themeState.polarity)));

  const pSl = $("kc-presence-slider"); if (pSl) pSl.value = themeState.presence.toFixed(2);
  const pVal = $("kc-presence-val"); if (pVal) pVal.textContent = `${Math.round(themeState.presence * 100)}%`;
  const hSl = $("kc-halation-slider"); if (hSl) hSl.value = themeState.halation.toFixed(2);
  const hVal = $("kc-halation-val"); if (hVal) hVal.textContent = `${Math.round(themeState.halation * 100)}%`;
  $("btn-theme-solid")?.setAttribute("aria-pressed", String(themeState.solid));
  const sState = $("kc-solid-state"); if (sState) sState.textContent = themeState.solid ? "On" : "Off";

  for (const [k, v] of [["system", sys.id], ["pref", themeState.polarity], ["mode", mode], ["solid", String(themeState.solid)], ["presence", themeState.presence.toFixed(2)], ["halation", themeState.halation.toFixed(2)]]) {
    writeLocal(`kinocut.theme.${k}`, v);
  }
}

let themeSyncTimer = null;
let remoteRequestedSystem = null;
let state = createInitialState();

function persistLocalTheme() {
  if (!hasStore()) return;
  chrome.storage.local.set({
    filmTheme: themeState.system,
    filmModePref: themeState.polarity,
    filmMode: resolvePolarity(themeState.system, themeState.polarity),
    filmSolid: themeState.solid,
    filmPresence: themeState.presence,
    filmHalation: themeState.halation,
  }).catch(() => {});
}

async function sendThemeRequest(params) {
  if (!hasRuntime()) return null;
  let payload;
  try { payload = buildNativeRequest("theme", params); } catch { return null; }
  try {
    const response = await chrome.runtime.sendMessage({ type: "native_request", payload });
    if (!response || response.disconnected || response.success === false) return null;
    return response;
  } catch { return null; }
}

function scheduleNativeThemePush() {
  if (!hasRuntime() || !state.hostVersion || state.status === "disconnected") return;
  if (themeSyncTimer !== null) clearTimeout(themeSyncTimer);
  themeSyncTimer = setTimeout(() => {
    themeSyncTimer = null;
    void sendThemeRequest({
      op: "set",
      system: remoteRequestedSystem === "omarchy" ? "omarchy" : themeState.system,
      polarity: themeState.polarity,
      solid: themeState.solid,
      presence: themeState.presence,
      halation: themeState.halation,
    });
  }, 80);
}

function persistFilmTheme() {
  persistLocalTheme();
  scheduleNativeThemePush();
}

async function syncThemeFromHost() {
  const response = await sendThemeRequest({ op: "get" });
  const remote = response?.theme;
  if (!remote || typeof remote !== "object") return;
  remoteRequestedSystem = typeof remote.requested_system === "string" ? remote.requested_system : null;
  const patch = {};
  if (SYSTEM_BY_ID[remote.system]) patch.system = remote.system;
  if (VALID_MODES.has(remote.polarity)) patch.polarity = remote.polarity;
  if (typeof remote.solid === "boolean") patch.solid = remote.solid;
  if (remote.presence !== undefined) patch.presence = remote.presence;
  if (remote.halation !== undefined) patch.halation = remote.halation;
  if (Object.keys(patch).length) {
    applyFilmTheme(patch);
    persistLocalTheme();
  }
  state = reduceCompanionState(state, { type: "ACTION_SUCCESS", action: "theme", payload: response });
}

function bindBathInspector() {
  buildSystemCards();
  const sSys = readLocal("kinocut.theme.system");
  const sPref = readLocal("kinocut.theme.pref") || readLocal("kinocut.theme.polarity") || readLocal("kinocut.theme.mode");
  const sPres = readLocal("kinocut.theme.presence");
  const sHala = readLocal("kinocut.theme.halation");
  applyFilmTheme({
    system: SYSTEM_BY_ID[sSys] ? sSys : DEFAULT_SYSTEM,
    polarity: VALID_MODES.has(sPref) ? sPref : DEFAULT_POLARITY,
    solid: readLocal("kinocut.theme.solid") === "true",
    presence: sPres !== null ? clamp(sPres, 0.35, 1.0, DEFAULT_PRESENCE) : DEFAULT_PRESENCE,
    halation: sHala !== null ? clamp(sHala, 0.0, 1.0, DEFAULT_HALATION) : DEFAULT_HALATION,
  });

  const trigger = $("btn-bath-inspector");
  const popover = $("bath-inspector");
  const setOpen = (open) => {
    if (!trigger || !popover) return;
    popover.hidden = !open;
    trigger.setAttribute("aria-expanded", String(open));
  };
  trigger?.addEventListener("click", (ev) => { ev.stopPropagation(); setOpen(popover.hidden); });
  document.querySelectorAll("[data-mode-pref]").forEach((b) => b.addEventListener("click", () => { applyFilmTheme({ polarity: b.dataset.modePref }); persistFilmTheme(); }));
  $("kc-presence-slider")?.addEventListener("input", (ev) => { applyFilmTheme({ presence: ev.target.value }); persistFilmTheme(); });
  $("kc-halation-slider")?.addEventListener("input", (ev) => { applyFilmTheme({ halation: ev.target.value }); persistFilmTheme(); });
  $("btn-theme-solid")?.addEventListener("click", () => { applyFilmTheme({ solid: !themeState.solid }); persistFilmTheme(); });
  document.addEventListener("click", (ev) => {
    if (popover && !popover.hidden && !popover.contains(ev.target) && !trigger?.contains(ev.target)) setOpen(false);
  });
  document.addEventListener("keydown", (ev) => {
    const tag = ev.target?.tagName?.toLowerCase() || "";
    if (ev.key === "Escape" && popover && !popover.hidden) { setOpen(false); trigger?.focus(); }
    else if ((ev.key === "b" || ev.key === "B") && !ev.metaKey && !ev.ctrlKey && !ev.altKey && !["input", "textarea", "select"].includes(tag)) {
      if (ev.shiftKey) { if (popover && trigger) setOpen(true); }
      else { remoteRequestedSystem = null; applyFilmTheme({ system: nextBaySystem(themeState.system) }); persistFilmTheme(); }
    }
  });
  try {
    window?.matchMedia?.("(prefers-color-scheme: dark)")?.addEventListener?.("change", () => {
      if (themeState.polarity === "auto") applyFilmTheme();
    });
  } catch {}
  if (hasStore()) {
    chrome.storage.local.get(THEME_KEYS).then((saved) => {
      if (!saved) return;
      const patch = {};
      if (SYSTEM_BY_ID[saved.filmTheme]) patch.system = saved.filmTheme;
      const pref = VALID_MODES.has(saved.filmModePref) ? saved.filmModePref : VALID_MODES.has(saved.filmMode) ? saved.filmMode : null;
      if (pref) patch.polarity = pref;
      if (typeof saved.filmSolid === "boolean") patch.solid = saved.filmSolid;
      if (saved.filmPresence !== undefined) patch.presence = saved.filmPresence;
      if (saved.filmHalation !== undefined) patch.halation = saved.filmHalation;
      if (Object.keys(patch).length) applyFilmTheme(patch);
    }).catch(() => {});
  }
}

bindBathInspector();

const el = Object.fromEntries([
  ["hostMeta", "host-meta"], ["statusRail", "status-rail"], ["pillHost", "pill-host"], ["pillFfmpeg", "pill-ffmpeg"],
  ["pillOffline", "pill-offline"], ["setupBezel", "setup-bezel"], ["setupBanner", "setup-banner"], ["setupCmd", "setup-cmd"],
  ["btnCopySetup", "btn-copy-setup"], ["btnReconnect", "btn-reconnect"], ["btnRefreshDownloads", "btn-refresh-downloads"],
  ["downloadSelect", "download-select"], ["inputPath", "input-path"], ["darkGradeToggle", "dark-grade-toggle"],
  ["profileSelect", "profile-select"], ["btnInspect", "btn-inspect"], ["btnQuality", "btn-quality"],
  ["btnReviewCard", "btn-review-card"], ["directionInput", "direction-input"], ["btnDirectPlan", "btn-direct-plan"],
  ["btnDoctor", "btn-doctor"], ["planBox", "plan-box"], ["planIdBadge", "plan-id-badge"], ["planQuestion", "plan-question"],
  ["planSteps", "plan-steps"], ["planAssumptions", "plan-assumptions"], ["overwriteToggle", "overwrite-toggle"],
  ["btnDirectApply", "btn-direct-apply"], ["btnCancelPlan", "btn-cancel-plan"], ["btnCopyPath", "btn-copy-path"],
  ["statusLine", "status-line"], ["resultBody", "result-body"], ["copyFeedback", "copy-feedback"],
].map(([k, id]) => [k, $(id)]));

const dispatch = (event) => { state = reduceCompanionState(state, event); render(); };
const addKv = (key, value, mono = false) => {
  const row = mkEl("div", "kv-row");
  row.append(mkEl("span", "kv-key", key), mkEl("span", mono ? "kv-val mono" : "kv-val", String(value ?? "—")));
  el.resultBody.append(row);
};

function renderPills() {
  let live = false, hostState = "neutral";
  if (state.status === "disconnected") {
    el.pillHost.textContent = "Offline"; el.pillHost.dataset.state = "error"; el.hostMeta.textContent = "Host unreachable"; hostState = "error";
  } else if (state.hostVersion) {
    const shortProto = !state.protocol || state.protocol === "kinocut-native-v1" ? "native v1" : state.protocol;
    el.pillHost.textContent = `v${state.hostVersion}`; el.pillHost.dataset.state = "ok"; el.hostMeta.textContent = `Ready · ${shortProto}`; live = true; hostState = "ok";
  } else {
    el.pillHost.textContent = state.status === "connecting" ? "Linking…" : "Idle"; el.pillHost.dataset.state = "neutral";
  }
  if (el.statusRail) Object.assign(el.statusRail.dataset, { hostLive: String(live), hostState });
  el.pillFfmpeg.textContent = state.ffmpegOk === true ? "FFmpeg OK" : state.ffmpegOk === false ? "No FFmpeg" : "FFmpeg";
  el.pillFfmpeg.dataset.state = state.ffmpegOk === true ? "ok" : state.ffmpegOk === false ? "error" : "neutral";
  el.pillOffline.textContent = state.offline ? "Airgap" : "Local";
  el.pillOffline.dataset.state = state.offline ? "warn" : "ok";
}

function renderDownloads() {
  const cur = el.downloadSelect.value;
  const placeholder = mkEl("option", "", state.recentDownloads.length ? "Select a downloaded clip…" : "No recent local video downloads found");
  placeholder.value = "";
  el.downloadSelect.replaceChildren(placeholder, ...state.recentDownloads.map((item) => {
    const opt = mkEl("option", "", `${item.basename}${item.fileSize !== null ? ` (${formatBytes(item.fileSize)})` : ""}`);
    opt.value = item.filename;
    return opt;
  }));
  if (cur) el.downloadSelect.value = cur;
}

function renderPlanBox() {
  const plan = state.pendingPlan;
  el.planBox.hidden = !plan;
  if (!plan) return;
  el.planIdBadge.textContent = state.planId ? state.planId.slice(0, 12) : "";
  const unresolved = planHasUnresolvedQuestion(plan) || Boolean(state.question);
  el.planQuestion.hidden = !unresolved;
  el.planQuestion.textContent = unresolved ? `Clarification needed before render: ${state.question || "Resolve plan ambiguity."}` : "";
  const steps = Array.isArray(plan.steps) ? plan.steps : [];
  el.planSteps.replaceChildren(...steps.map((s) => mkEl("li", "", `${s.tool || "step"} → ${basenameFromPath(s.args?.output_path || plan.output_path || "")}`)));
  el.planAssumptions.replaceChildren(...state.assumptions.map((n) => mkEl("li", "", String(n))));
  el.btnDirectApply.disabled = state.status === "running" || unresolved;
}

function renderResultBody() {
  el.resultBody.replaceChildren();
  const busy = state.status === "running" || state.status === "connecting";
  const [msg, st] = state.error ? [formatErrorDisplay(state.error), "error"]
    : busy ? [`Running ${state.lastAction || "request"}…`, "neutral"]
    : state.status === "plan_ready" ? ["Plan ready. Review steps above, then click Confirm & Render.", "ok"]
    : state.status === "done" ? [`Completed ${state.lastAction || "action"}.`, "ok"]
    : ["Ready.", "neutral"];
  el.statusLine.textContent = msg;
  el.statusLine.dataset.state = st;

  if (state.lastAction === "info" && state.info) {
    const i = state.info;
    [["File", basenameFromPath(i.path || state.inputPath)], ["Resolution", i.resolution || `${i.width}x${i.height}`], ["Duration", formatDuration(i.duration)], ["FPS", i.fps ? `${i.fps}` : "—"], ["Codec", i.codec || "—"], ["Size", formatBytes(i.size_bytes)]].forEach(([k, v]) => addKv(k, v));
  } else if (state.lastAction === "quality_check" && state.qualityReport) {
    const r = state.qualityReport;
    addKv("Score", r.overall_score !== undefined ? `${r.overall_score}/100` : "—");
    addKv("Passed", r.all_passed ? "Yes" : "No");
    addKv("Profile", r.profile?.name || state.qualityProfile);
  } else if (state.lastAction === "review_card" && state.reviewCard) {
    addKv("Review card", state.reviewCard.output_path, true);
    addKv("SHA-256", (state.inputSha256 || "").slice(0, 16), true);
    addKv("Frames", state.reviewCard.frame_count);
  } else if (state.lastAction === "direct_apply" && state.outputPath) {
    addKv("Output", state.outputPath, true);
    addKv("Steps run", state.receipts.length);
  } else if (state.lastAction === "doctor") {
    addKv("Required OK", state.requiredOk ? "Yes" : "No");
    addKv("FFmpeg", state.ffmpegVersion || (state.ffmpegOk ? "Available" : "Missing"));
    addKv("Offline ready", state.offlineReadinessOk ? "Yes" : "Partial");
  }
}

function render() {
  renderPills();
  renderDownloads();
  renderPlanBox();
  renderResultBody();
  const busy = state.status === "running" || state.status === "connecting";
  const off = state.status === "disconnected";
  el.setupBanner.hidden = !off;
  if (el.setupBezel) el.setupBezel.hidden = !off;
  if (off) {
    const extId = hasRuntime() && chrome.runtime?.id ? chrome.runtime.id : "<32-CHAR-EXTENSION-ID>";
    el.setupCmd.textContent = `python -m kinocut.native_messaging --install --extension-id ${extId}`;
  }
  el.inputPath.value = state.inputPath;
  el.profileSelect.value = state.qualityProfile;
  el.darkGradeToggle.checked = state.qualityProfile === "dark-grade";
  el.overwriteToggle.checked = state.overwrite;
  const hasInput = state.inputPath.trim().length > 0;
  el.btnInspect.disabled = el.btnQuality.disabled = el.btnReviewCard.disabled = busy || off || !hasInput;
  el.btnDirectPlan.disabled = busy || off || !hasInput || !state.direction.trim();
  el.btnDoctor.disabled = busy || off;
  el.btnCopyPath.disabled = !state.outputPath && !hasInput;
}

const persistSettings = () => {
  if (hasStore()) chrome.storage.local.set({ inputPath: state.inputPath, qualityProfile: state.qualityProfile }).catch(() => {});
  else { writeLocal("kinocut.inputPath", state.inputPath); writeLocal("kinocut.qualityProfile", state.qualityProfile); }
};

async function runNativeAction(action, params = {}) {
  let payload;
  try { payload = buildNativeRequest(action, params); } catch (err) {
    dispatch({ type: "ACTION_ERROR", action, error: { code: "validation_error", message: err.message } });
    return null;
  }
  if (!hasRuntime()) {
    dispatch({ type: "DISCONNECTED", error: { code: "host_disconnected", message: "Extension bridge unavailable (standalone preview)." } });
    return null;
  }
  dispatch({ type: "RUNNING", action });
  const response = await chrome.runtime.sendMessage({ type: "native_request", payload });
  if (response?.disconnected) { dispatch({ type: "DISCONNECTED", error: response.error }); return null; }
  dispatch({ type: "ACTION_SUCCESS", action, payload: response });
  return response;
}

async function refreshDownloads() {
  if (!hasRuntime()) return;
  const res = await chrome.runtime.sendMessage({ type: "list_downloads", limit: 15 });
  if (res?.success && Array.isArray(res.downloads)) dispatch({ type: "SET_RECENT_DOWNLOADS", downloads: res.downloads });
}

async function bootstrap() {
  const saved = hasStore()
    ? await chrome.storage.local.get(STORAGE_KEYS)
    : { inputPath: readLocal("kinocut.inputPath"), qualityProfile: readLocal("kinocut.qualityProfile") };
  if (typeof saved?.inputPath === "string") dispatch({ type: "SET_INPUT_PATH", value: saved.inputPath });
  if (typeof saved?.qualityProfile === "string") dispatch({ type: "SET_QUALITY_PROFILE", value: saved.qualityProfile });
  await refreshDownloads();
  dispatch({ type: "CONNECTING" });
  const ping = await runNativeAction("ping");
  if (ping?.success) {
    await runNativeAction("doctor");
    await syncThemeFromHost();
  }
}

async function copyText(text, label) {
  try {
    await navigator.clipboard.writeText(text);
    el.copyFeedback.textContent = `${label} copied.`;
    setTimeout(() => { el.copyFeedback.textContent = "local-only"; }, 2000);
  } catch { el.copyFeedback.textContent = "Clipboard off"; }
}

el.downloadSelect.addEventListener("change", (ev) => { if (ev.target.value) { dispatch({ type: "SET_INPUT_PATH", value: ev.target.value }); persistSettings(); } });
el.inputPath.addEventListener("input", (ev) => { dispatch({ type: "SET_INPUT_PATH", value: ev.target.value }); persistSettings(); });
el.profileSelect.addEventListener("change", (ev) => { dispatch({ type: "SET_QUALITY_PROFILE", value: ev.target.value }); persistSettings(); });
el.darkGradeToggle.addEventListener("change", (ev) => { dispatch({ type: "SET_QUALITY_PROFILE", value: ev.target.checked ? "dark-grade" : "default" }); persistSettings(); });
el.directionInput.addEventListener("input", (ev) => dispatch({ type: "SET_DIRECTION", value: ev.target.value }));
el.overwriteToggle.addEventListener("change", (ev) => dispatch({ type: "SET_OVERWRITE", value: ev.target.checked }));
el.btnRefreshDownloads.addEventListener("click", refreshDownloads);
el.btnReconnect.addEventListener("click", bootstrap);
el.btnCopySetup.addEventListener("click", () => copyText(el.setupCmd.textContent, "Command"));
el.btnInspect.addEventListener("click", () => runNativeAction("info", { input_path: state.inputPath }));
el.btnQuality.addEventListener("click", () => runNativeAction("quality_check", { input_path: state.inputPath, profile: state.qualityProfile }));
el.btnReviewCard.addEventListener("click", () => runNativeAction("review_card", { input_path: state.inputPath, overwrite: state.overwrite }));
el.btnDoctor.addEventListener("click", () => runNativeAction("doctor"));
el.btnDirectPlan.addEventListener("click", () => runNativeAction("direct_plan", { input_path: state.inputPath, direction: state.direction }));
el.btnDirectApply.addEventListener("click", () => runNativeAction("direct_apply", { plan: state.pendingPlan, confirm: true, overwrite: state.overwrite }));
el.btnCancelPlan.addEventListener("click", () => dispatch({ type: "CLEAR_PLAN" }));
el.btnCopyPath.addEventListener("click", () => copyText(state.outputPath || state.inputPath, "Path"));

bootstrap();
