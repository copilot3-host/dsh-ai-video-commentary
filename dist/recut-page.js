// DUAN-43 原片精剪 · 精简核心版（剧情连贯 + 原子节奏档位 + 干净参数）
// 挂载至 window.__AIV_RECUT_PAGE__ = { RecutPage, RecutPreview }，由 app.js / studio-a.js 传入 props。
(function () {
  "use strict";

  // 精剪节奏：preset / paceMode / speed / trimEdges / allowSteadyBgm / gapCompress 作为同一个原子对象维护
  const RHYTHMS = {
    viral: {
      key: "viral",
      label: "爆款快剪",
      preset: "drama_viral",
      paceMode: "viral",
      speed: 1.22,
      trimEdges: true,
      allowSteadyBgm: true,
      gapCompress: true,
      desc: "1.22× · 0.45s 间隙起剪，收紧片头尾、压平稳背景乐空等，直入冲突",
    },
    balanced: {
      key: "balanced",
      label: "均衡自然",
      preset: "custom",
      paceMode: "balanced",
      speed: 1.15,
      trimEdges: true,
      allowSteadyBgm: true,
      gapCompress: true,
      desc: "1.15× · 0.55s 间隙起剪，保留自然气口，兼顾紧凑与连贯",
    },
    safe: {
      key: "safe",
      label: "保守原声",
      preset: "custom",
      paceMode: "safe",
      speed: 1.05,
      trimEdges: false,
      allowSteadyBgm: false,
      gapCompress: true,
      desc: "1.05× · 0.70s 间隙起剪，不动片头尾、不压背景乐，最大保留原声",
    },
  };
  RHYTHMS.rough = {
    key: "rough", label: "短剧粗剪", preset: "drama_rough", paceMode: "rough", speed: 1,
    trimEdges: false, allowSteadyBgm: false, gapCompress: false,
    desc: "1.00× · 逐集比对片尾和下集开头，保留完整对白和动作",
  };
  const RHYTHM_ORDER = ["viral", "balanced", "safe", "rough"];
  // Restore a rough-cut review only when returning from this session's own preview.
  let pendingReview = null;
  const DEFAULT_COLOR = { hue: 0, temperature: 0, saturation: 1, contrast: 1 };

  // 仅迁移这 4 个素材来源键到 aiv.recut3.，绝不迁移旧预设/调色/特效/BGM/间隙参数
  const SETTINGS_PREFIX = "aiv.recut3.";
  const LEGACY_PREFIX = "aiv.recut2.";
  const MIGRATED_KEYS = ["sourceMode", "projectId", "dir", "importedSrtMap"];
  // 仅记录已生成视频的文件索引（供步骤4共享展示），不含任何剪辑参数
  const LAST_MEDIA_KEY = "aiv.recut2.lastMedia.v1";
  const RECUT_REQUEST_TIMEOUT_MS = 30 * 60 * 1000;

  function fmt(n, digits) {
    const v = Number(n);
    if (!isFinite(v)) return "-";
    return v.toFixed(digits == null ? 1 : digits);
  }
  function fileUrl(path) {
    return "/api/ai-video/recut/file?path=" + encodeURIComponent(String(path || ""));
  }
  function mediaUrl(path) {
    return "/api/ai-video/recut/file?path=" + encodeURIComponent(String(path || ""));
  }
  function fileName(p) {
    return String(p || "").split(/[\\/]/).pop();
  }

  function readStorageJson(key) {
    try {
      const raw = localStorage.getItem(key);
      return raw === null ? undefined : JSON.parse(raw);
    } catch (error) {
      return undefined;
    }
  }
  function loadSetting(key, fallback) {
    const own = readStorageJson(SETTINGS_PREFIX + key);
    if (own !== undefined) return own;
    if (MIGRATED_KEYS.indexOf(key) !== -1) {
      const legacy = readStorageJson(LEGACY_PREFIX + key);
      if (legacy !== undefined) {
        try { localStorage.setItem(SETTINGS_PREFIX + key, JSON.stringify(legacy)); } catch (error) { /* ignore */ }
        return legacy;
      }
    }
    return fallback;
  }
  function saveSetting(key, value) {
    if (MIGRATED_KEYS.indexOf(key) === -1) return;
    try { localStorage.setItem(SETTINGS_PREFIX + key, JSON.stringify(value)); } catch (error) { /* ignore */ }
  }

  const VOICE_SOURCE_LABEL = {
    subtitle: "外挂/复用字幕",
    vad: "本地 VAD 人声边界",
    asr: "本地 ASR 时间码",
    none: "未识别（保守保护）",
    skipped: "未识别（保留原片）",
  };
  function voiceSourcesOf(data) {
    const s = data && data.summary;
    const r = data && data.recognition;
    if (s && Array.isArray(s.voiceSources) && s.voiceSources.length) return s.voiceSources;
    const direct = data && data.voiceSources;
    if (Array.isArray(direct) && direct.length) return direct;
    if (r && Array.isArray(r.voiceSources)) return r.voiceSources;
    return [];
  }
  function voiceSourceText(data) {
    const list = voiceSourcesOf(data);
    if (!list.length) return "-";
    return list.map((x) => `第${x.episode}集 ${x.label || VOICE_SOURCE_LABEL[x.source] || x.source || "-"}${x.cached ? "(缓存)" : ""}`).join("；");
  }
  function clipCountOf(data) {
    if (!data) return 0;
    if (Array.isArray(data.clips)) return data.clips.length;
    if (data.clips != null && isFinite(Number(data.clips))) return Number(data.clips);
    if (Array.isArray(data.timeline)) return data.timeline.length;
    return 0;
  }
  function actualDurationOf(data) {
    const s = (data && data.summary) || {};
    const a = Number(s.actualDuration);
    if (s.actualDuration != null && isFinite(a) && a > 0) return a;
    const d = Number(data && data.duration);
    if (data && data.duration != null && isFinite(d) && d > 0) return d;
    return null;
  }
  function cutRatioOf(data) {
    const s = (data && data.summary) || {};
    const r = Number(s.cutRatioPercent);
    if (s.cutRatioPercent != null && isFinite(r)) return r;
    const orig = Number(s.originalSeconds != null ? s.originalSeconds : data && data.originalDuration);
    const cut = Number(s.contentCutSeconds != null ? s.contentCutSeconds : (Number(s.storyCutSeconds) || 0) + (Number(s.gapCutSeconds) || 0));
    if (isFinite(orig) && orig > 0 && isFinite(cut)) return Math.max(0, Math.min(100, (cut / orig) * 100));
    return null;
  }
  function speedRatioOf(data) {
    const s = (data && data.summary) || {};
    const r = Number(s.actualSpeedRatio);
    if (s.actualSpeedRatio != null && isFinite(r) && r > 0) return r;
    const actual = actualDurationOf(data);
    const retained = Number(s.retainedSourceSeconds != null ? s.retainedSourceSeconds : data && data.selectedSourceSeconds);
    if (actual && isFinite(retained) && retained > 0) return retained / actual;
    return null;
  }
  function keptOriginalOf(data) {
    const s = (data && data.summary) || {};
    return !!(data && (data.keepOriginal || (data.config && data.config.keepOriginal)) || s.keepOriginal);
  }
  function blockerListOf(data) {
    const s = (data && data.summary) || {};
    const list = Array.isArray(s.blockerBreakdown) ? s.blockerBreakdown : (Array.isArray(data && data.blockerBreakdown) ? data.blockerBreakdown : []);
    return list.filter((x) => x && (x.reason || x.seconds != null)).slice(0, 5);
  }

  function renderPacing(React, s) {
    const h = React.createElement;
    const p = s && s.pacing;
    if (!p) return null;
    const rateCls = p.rating === "紧凑流畅" ? "ok" : p.rating === "自然适中" ? "mid" : "slow";
    const before = p.speechDensityBefore != null ? fmt(p.speechDensityBefore, 1) + "%" : "-";
    const after = p.speechDensityAfter != null ? fmt(p.speechDensityAfter, 1) + "%" : "-";
    const lead = p.leadInSeconds != null ? p.leadInSeconds : p.leadInAfterSeconds;
    return h("div", { className: "rc-pacing" },
      h("span", { className: "rc-pacing-badge " + rateCls }, "评级：" + (p.rating || "未评级")),
      h("span", { className: "rc-pacing-item" }, `人声占比 ${before} → ${after}`),
      lead != null ? h("span", { className: "rc-pacing-item" }, `首句入声 ${fmt(lead, 2)}s`) : null,
      p.longGapCountBefore != null || p.longGapCountAfter != null
        ? h("span", { className: "rc-pacing-item" }, `≥0.7s 停顿 ${p.longGapCountBefore != null ? p.longGapCountBefore : "-"} → ${p.longGapCountAfter != null ? p.longGapCountAfter : "-"} 处`)
        : null,
      p.suggestedSpeed ? h("span", { className: "rc-pacing-item" }, `建议倍速 ${p.suggestedSpeed}`) : null,
      Array.isArray(p.tips) && p.tips.length ? h("div", { className: "rc-pacing-tips" }, p.tips.map((t, i) => h("div", { key: i }, "· " + t))) : null
    );
  }

  // 时长与加速核验条 + 零删减/低删减警示 + 节奏体检（方案 / 预览 / 成片共用）
  function renderJoins(React, data, options) {
    const h = React.createElement;
    const rough = data.summary && data.summary.roughCut;
    if (!rough || !Array.isArray(rough.joins)) return null;
    const joins = rough.joins;
    if (!joins.length) return h("div", { className: "rc-cut-note" }, "本组只有一集，无跨集接缝。已保留集内全部镜头和原声。");
    const seek = (ev, time) => {
      const video = ev.currentTarget.closest(".rc-card")?.querySelector("video");
      if (!video) return;
      video.currentTime = Math.max(0, Number(time) - 3);
      video.scrollIntoView({ block: "nearest" });
      video.play().catch(() => {});
    };
    return h("details", { className: "rc-fold rc-joins", open: !!rough.reviewCount },
      h("summary", null, "跨集复核 · " + joins.length + " 处接缝 · 收紧片尾 " + rough.packagingCount +
        " 处 · 去重 " + rough.replayCount + " 处 · 待看 " + rough.reviewCount + " 处"),
      h("div", { className: "thint" }, "每秒 5 帧对照相邻两集，保留集内连续动作。相似台词可能来自不同机位，请结合画面选版。"),
      joins.map((j) => h("div", { key: j.left + "/" + j.right, className: "rc-join" },
        h("div", { className: "rc-row" },
          h("b", null, "第 " + j.left + " → " + j.right + " 集"),
          h("span", { className: "rc-chip " + (j.review ? "protect" : "soft") }, j.review ? "待复核" : (j.changes.join(" · ") || "保留")),
          h("span", { className: "thint" }, "上集出点 " + fmt(j.outPoint, 2) + "s · 下集入点 " + fmt(j.inPoint, 2) + "s"),
          data.file ? h("button", { type: "button", className: "linkbtn", onClick: (e) => seek(e, j.outputTime) },
            "从接缝前 3 秒播放 · " + fmt(j.outputTime, 2) + "s") : null),
        h("div", null, (j.review && j.changes.length ? j.changes.join(" · ") + "已处理。 " : "") + j.note),
        j.dialogue ? h("div", { className: "rc-join-lines" },
          h("div", null, "上集 " + fmt(j.dialogue.leftStart, 2) + "s　" + j.dialogue.leftText),
          h("div", null, "下集 " + fmt(j.dialogue.rightStart, 2) + "s　" + j.dialogue.rightText)) : null,
        j.match ? h("div", { className: "thint" }, "相似声画 " + fmt(j.match.seconds, 1) + "s · 上集 " +
          fmt(j.match.leftStart, 2) + "s / 下集 " + fmt(j.match.rightStart, 2) + "s") : null,
        j.audioNote ? h("div", { className: "rc-warn" }, j.audioNote + (j.levelDeltaDb != null ? "（" + fmt(j.levelDeltaDb, 1) + " dB）" : "")) : null,
        j.choiceId && options.choose ? h("button", {
          type: "button", className: "linkbtn", disabled: options.busy || options.dirty,
          onClick: () => options.choose(j)
        }, options.approved.includes(j.choiceId) ? "撤销选版，保留两版" : "保留上集版本，剪掉下集前 " + fmt(j.choiceEnd, 2) + " 秒") : null
      ))
    );
  }

  function renderBreakdown(React, data, opts) {
    if (!data) return null;
    const h = React.createElement;
    const s = data.summary || {};
    if (s.originalSeconds == null && data.originalDuration == null && s.estimatedDuration == null && data.estimatedDuration == null) return null;
    const options = opts || {};
    const orig = Number(s.originalSeconds != null ? s.originalSeconds : data.originalDuration);
    const storyCut = Number(s.storyCutSeconds) || 0;
    const gapCut = s.gapCutSeconds != null ? Number(s.gapCutSeconds) : (Number(data.cutSeconds) || 0);
    const contentCut = s.contentCutSeconds != null ? Number(s.contentCutSeconds) : storyCut + gapCut;
    const speedSaved = Number(s.speedSavedSeconds) || 0;
    const retained = s.retainedSourceSeconds != null ? Number(s.retainedSourceSeconds) : (data.selectedSourceSeconds != null ? Number(data.selectedSourceSeconds) : null);
    const speed = Number(data.speed) || 1;
    const actual = actualDurationOf(data);
    const est = Number(s.estimatedDuration != null ? s.estimatedDuration : data.estimatedDuration);
    const shown = actual != null ? actual : (isFinite(est) ? est : 0);
    const ratio = speedRatioOf(data);
    const cutRatio = cutRatioOf(data);
    const keepOrig = keptOriginalOf(data);
    const blockers = blockerListOf(data);
    const warnings = Array.isArray(data.warnings) ? data.warnings.filter(Boolean) : [];
    const lowCut = !s.roughCut && !keepOrig && (!!s.zeroContentCut || (cutRatio != null && cutRatio < 3));

    const step = (label, value, sub, highlight) => h("div", { className: "rc-verify-step" + (highlight ? " highlight" : "") },
      h("span", { className: "rc-verify-label" }, label),
      h("strong", null, value),
      sub ? h("em", null, sub) : null);
    const arrow = (i) => h("span", { key: "arr-" + i, className: "rc-verify-arrow", "aria-hidden": "true" }, "→");

    return h(React.Fragment, null,
      h("div", { className: "rc-verify-bar", "data-testid": "rc-verify-bar" },
        step("原片", isFinite(orig) ? `${fmt(orig, 1)}s` : "-", options.episodesLabel || (data.source && data.source.episodes ? `${data.source.episodes.length} 集` : "")),
        arrow(1),
        step(s.roughCut ? "接缝删减" : "剧情去重", `-${fmt(storyCut, 1)}s`, `${s.storyCutCount != null ? s.storyCutCount : (data.storyCuts || []).length} 处`),
        arrow(2),
        step("留白压缩", `-${fmt(gapCut, 1)}s`, `${s.gapCutCount != null ? s.gapCutCount : (data.cuts || []).length} 处`),
        arrow(3),
        step("倍速节省", `-${fmt(speedSaved, 1)}s`, `设定 ${fmt(speed, 2)}×`),
        arrow(4),
        step(actual != null ? "实测成片时长" : "预计成片时长", `${fmt(shown, 2)}s`, actual != null ? `预计 ${fmt(isFinite(est) ? est : shown, 2)}s` : "导出后显示实测")
      ),
      h("div", { className: "rc-verify-meta" },
        h("span", null, ratio != null ? `实测加速 ${fmt(ratio, 2)}×` : `设定倍速 ${fmt(speed, 2)}×（导出后回验实测加速）`),
        h("span", null, `内容删减 ${fmt(contentCut, 2)}s${cutRatio != null ? `（占原片 ${fmt(cutRatio, 1)}%）` : ""}`),
        retained != null && isFinite(retained) ? h("span", null, `保留源片 ${fmt(retained, 2)}s`) : null,
        h("span", { className: "rc-verify-voice" }, "人声来源：" + voiceSourceText(data))
      ),
      s.roughCut ? renderJoins(React, data, options) : lowCut
        ? h("div", { className: "rc-lowcut-alert", "data-testid": "rc-lowcut-alert", role: "alert" },
            h("b", null, s.zeroContentCut ? "醒目提醒：内容删减 0 秒，成片基本为原片拼接" : `醒目提醒：内容删减仅占 ${fmt(cutRatio, 1)}%（低于 3%），精简效果不明显`),
            h("div", { className: "rc-lowcut-sub" }, "主要拦截 / 保留原因："),
            blockers.length
              ? h("ul", { className: "rc-blocker-list" }, blockers.map((it, i) => h("li", { key: i },
                  `${it.reason || "受保护未剪"}：${fmt(it.seconds, 1)}s${it.count != null ? `（${it.count} 处）` : ""}`)))
              : warnings.length
                ? h("ul", { className: "rc-blocker-list" }, warnings.slice(0, 4).map((w, i) => h("li", { key: i }, String(w))))
                : h("div", { className: "rc-lowcut-hint" }, "可能缺少字幕或人声边界识别不全，导致候选空等被镜头/声音保护拦截；可重试识别或切到爆款快剪。"),
            (options.onRetryRecognition || options.onSwitchViral || options.onKeepOriginal || options.onGoSettings)
              ? h("div", { className: "rc-actions-inline" },
                  options.onRetryRecognition ? h("button", { type: "button", className: "fbtn soft", onClick: options.onRetryRecognition, disabled: !!options.busy }, "重试识别") : null,
                  options.onSwitchViral ? h("button", { type: "button", className: "fbtn primary", onClick: options.onSwitchViral, disabled: !!options.busy }, "切到爆款快剪") : null,
                  options.onKeepOriginal ? h("button", { type: "button", className: "fbtn ghost", onClick: options.onKeepOriginal, disabled: !!options.busy }, "继续保留原片") : null,
                  options.onGoSettings ? h("button", { type: "button", className: "fbtn ghost", onClick: options.onGoSettings }, "返回原片精剪设置调整 →") : null)
              : null
          )
        : keepOrig && s.zeroContentCut
          ? h("div", { className: "rc-zero-note" }, h("b", null, "继续保留原片已开启：仅合并/变速，内容删减 0 秒（属预期）"))
          : h("div", { className: "rc-cut-note" }, h("b", null, `已做内容精剪：剧情去重 ${fmt(storyCut, 1)}s + 留白压缩 ${fmt(gapCut, 1)}s`)),
      s.roughCut ? null : renderPacing(React, s)
    );
  }

  function batchSummaryLine(item) {
    const s = item && item.summary;
    if (!s || s.originalSeconds == null) return "";
    const actual = actualDurationOf(item);
    const dur = actual != null ? `实测 ${fmt(actual, 2)}s（预计 ${fmt(s.estimatedDuration, 2)}s）` : `预计 ${fmt(s.estimatedDuration, 2)}s`;
    if (s.zeroContentCut) return `原片 ${fmt(s.originalSeconds, 1)}s → ${dur} ｜ 仅合并/变速，内容删减 0 秒`;
    return `原片 ${fmt(s.originalSeconds, 1)}s → ${dur} ｜ 剧情去重 ${fmt(s.storyCutSeconds, 1)}s · 留白压缩 ${fmt(s.gapCutSeconds, 1)}s · 倍速节省 ${fmt(s.speedSavedSeconds, 1)}s`;
  }

  function readMediaStore() {
    try {
      const raw = localStorage.getItem(LAST_MEDIA_KEY);
      const data = raw ? JSON.parse(raw) : {};
      return data && typeof data === "object" ? data : {};
    } catch (error) {
      return {};
    }
  }
  function writeMediaStore(data) {
    try { localStorage.setItem(LAST_MEDIA_KEY, JSON.stringify(data)); } catch (error) { /* ignore */ }
  }
  function updateMediaEntry(key, patch) {
    if (!key) return null;
    const store = readMediaStore();
    const cur = store[key] || {};
    const next = { ...cur, ...patch, key, updatedAt: new Date().toISOString() };
    store[key] = next;
    const keys = Object.keys(store);
    if (keys.length > 20) {
      keys.sort((a, b) => String((store[a] && store[a].updatedAt) || "").localeCompare(String((store[b] && store[b].updatedAt) || "")));
      for (const old of keys.slice(0, keys.length - 20)) delete store[old];
    }
    writeMediaStore(store);
    return next;
  }
  function mediaSourceKey(projectId, dir, sourceMode) {
    if (sourceMode === "project" && projectId) return "project:" + projectId;
    if (dir) return "dir:" + dir;
    return "";
  }
  function resolveMediaEntry(project) {
    const store = readMediaStore();
    const keys = [];
    if (project && project.id) keys.push("project:" + project.id);
    const savedMode = loadSetting("sourceMode", "");
    const savedDir = loadSetting("dir", "");
    const savedProj = loadSetting("projectId", "");
    if (savedMode === "dir" && savedDir) keys.push("dir:" + savedDir);
    if (!(project && project.id) && savedMode === "project" && savedProj) keys.push("project:" + savedProj);
    for (const k of keys) {
      const entry = store[k];
      if (entry && (entry.preview || entry.result || (entry.batch && entry.batch.files && entry.batch.files.length))) return { ...entry, key: k };
    }
    return null;
  }

  function RecutPage(props) {
    const React = props.React;
    const h = React.createElement;
    const { api, project, projects } = props;
    const notify = typeof props.notify === "function" ? props.notify : () => {};
    const fail = typeof props.fail === "function" ? props.fail : () => {};
    const embedded = !!props.embedded;

    // 唯一的节奏状态对象：preset 与 paceMode 永远由此派生，不会各自读 localStorage 错位
    const [rhythm, setRhythm] = React.useState(() => ({ ...RHYTHMS.viral }));
    const [sourceMode, setSourceMode] = React.useState(() => {
      const saved = loadSetting("sourceMode", embedded || (project && project.id) ? "project" : "dir");
      return saved === "dir" ? "dir" : "project";
    });
    const [projectId, setProjectId] = React.useState(() => embedded && project && project.id ? project.id : loadSetting("projectId", project && project.id ? project.id : ""));
    const [dir, setDir] = React.useState(() => loadSetting("dir", ""));
    const [importedSrtMap, setImportedSrtMap] = React.useState(() => {
      const saved = loadSetting("importedSrtMap", {});
      return saved && typeof saved === "object" ? saved : {};
    });
    const [burnSubs, setBurnSubs] = React.useState(true);
    const [keepOriginal, setKeepOriginal] = React.useState(false);
    const [restoredCuts, setRestoredCuts] = React.useState([]);
    const [restoreBeats, setRestoreBeats] = React.useState([]);
    const [approved, setApproved] = React.useState([]);
    const [roughBurn, setRoughBurn] = React.useState(false);
    const rough = rhythm.key === "rough";
    const [size, setSize] = React.useState(0);
    const [part, setPart] = React.useState(1);
    const album = React.useRef({});

    const [plan, setPlan] = React.useState(null);
    const [preview, setPreview] = React.useState(null);
    const [result, setResult] = React.useState(null);
    const [confirmed, setConfirmed] = React.useState(false);
    const [batch, setBatch] = React.useState({ files: [] });
    const [busy, setBusy] = React.useState("");
    const [elapsed, setElapsed] = React.useState(0);
    const [error, setError] = React.useState("");
    const [dirty, setDirty] = React.useState(false);

    // 仅持久化白名单素材来源键到 aiv.recut3.
    React.useEffect(() => { saveSetting("sourceMode", sourceMode); }, [sourceMode]);
    React.useEffect(() => { saveSetting("projectId", projectId); }, [projectId]);
    React.useEffect(() => { saveSetting("dir", dir); }, [dir]);
    React.useEffect(() => { saveSetting("importedSrtMap", importedSrtMap); }, [importedSrtMap]);

    React.useEffect(() => {
      if (!busy) return undefined;
      const started = Date.now();
      const timer = setInterval(() => setElapsed(Math.round((Date.now() - started) / 1000)), 500);
      return () => clearInterval(timer);
    }, [busy]);

    React.useEffect(() => {
      setBatch({ files: [] });
      setPart(1);
      setPlan(null); setPreview(null); setResult(null); setConfirmed(false);
      setRestoredCuts([]); setRestoreBeats([]); setApproved([]); setDirty(false); setError("");
      const prev = pendingReview;
      if (prev && prev.source === mediaSourceKey(projectId, dir, sourceMode)) {
        if (prev.size !== size) { setSize(prev.size); return; }
        pendingReview = null;
        setPart(prev.part); setRhythm(prev.rhythm); setApproved(prev.approved);
        setRestoreBeats(prev.restoreBeats); setRoughBurn(prev.roughBurn);
        setPlan(prev.plan); setKeepOriginal(prev.keepOriginal);
      } else pendingReview = null;
    }, [size, projectId, dir, sourceMode]);

    // embedded 模式：仅在切换到不同项目时同步项目来源，重挂载（如步骤4返回）时保留用户已选的目录来源；
    // 绝不根据 dramaType(xianxia/guihai) 覆盖节奏档位
    const lastEmbeddedProjRef = React.useRef(embedded && project && project.id ? project.id : "");
    React.useEffect(() => {
      if (!embedded) return;
      const pid = (project && project.id) || "";
      if (pid && pid !== lastEmbeddedProjRef.current) {
        lastEmbeddedProjRef.current = pid;
        setProjectId(pid);
        setSourceMode("project");
      }
    }, [embedded, project && project.id]);

    React.useEffect(() => {
      if (!embedded && project && project.id && !projectId) setProjectId(project.id);
    }, [embedded, project && project.id]);

    const touch = () => { if (plan) setDirty(true); };

    const applyRhythm = (key) => {
      const base = RHYTHMS[key] || RHYTHMS.viral;
      const next = { ...base };
      setRhythm(next);
      if (key === "rough") setKeepOriginal(false);
      touch();
      return next;
    };
    const rhythmOverrides = (r, keep) => ({
      preset: r.preset,
      paceMode: r.paceMode,
      speed: r.speed,
      trimEdges: !!r.trimEdges,
      allowSteadyBgm: !!r.allowSteadyBgm,
      gapCompress: !!r.gapCompress,
      keepOriginal: !!keep,
    });
    const patchRhythm = (patch) => {
      setRhythm((prev) => ({ ...prev, ...patch }));
      touch();
    };

    const pickDir = async () => {
      try {
        const data = await api("/choose-folder", { method: "POST", body: JSON.stringify({ initial: dir || "" }) });
        const picked = (data && (data.path || data.dir)) || (Array.isArray(data && data.paths) ? data.paths[0] : "");
        if (picked) { setDir(picked); setSourceMode("dir"); touch(); }
      } catch (err) {
        fail("选文件夹失败：" + err.message);
      }
    };

    const currentSource = () => {
      if (sourceMode === "project") return projectId ? { projectId } : null;
      return dir ? { dir } : null;
    };
    const currentSourceKey = () => mediaSourceKey(projectId, dir, sourceMode);
    const importedSrt = importedSrtMap[currentSourceKey()] || "";

    const pickSrt = async () => {
      try {
        const data = await api("/choose-file", { method: "POST", timeoutMs: 300000, body: JSON.stringify({ initial: importedSrt || dir || "", title: "选择字幕文件（.srt）" }) });
        const picked = (data && (data.path || data.file)) || (Array.isArray(data && data.paths) ? data.paths[0] : "");
        if (picked) {
          const key = currentSourceKey();
          if (key) setImportedSrtMap((prev) => ({ ...prev, [key]: picked }));
          notify("已导入字幕：" + fileName(picked));
          touch();
        }
      } catch (err) {
        fail("导入字幕失败：" + err.message);
      }
    };
    const clearImportedSrt = () => {
      const key = currentSourceKey();
      if (!key) return;
      setImportedSrtMap((prev) => { const next = { ...prev }; delete next[key]; return next; });
      touch();
    };

    const specBase = (overrides) => {
      const src = currentSource();
      if (!src) throw new Error(sourceMode === "project" ? "请先选择已有项目（或切换到分集目录）" : "请先选择一部剧的分集文件夹");
      const key = currentSourceKey();
      const srtPath = key ? (importedSrtMap[key] || "") : "";
      const albumKey = JSON.stringify([src, size]);
      const base = {
        ...src,
        ...(size ? { groupSize: size, groupIndex: part } : {}),
        ...(size && album.current[albumKey] ? { outDir: album.current[albumKey] } : {}),
        mode: "story",
        autoDuration: true,
        preset: rhythm.preset,
        paceMode: rhythm.paceMode,
        speed: Math.min(1.5, Math.max(1.0, Number(rhythm.speed) || 1)),
        gapCompress: !!rhythm.gapCompress,
        trimEdges: !!rhythm.trimEdges,
        allowSteadyBgm: !!rhythm.allowSteadyBgm,
        keepOriginal: !!keepOriginal,
        approvedReplays: rough ? approved : [],
        subtitles: { burn: rough ? roughBurn : !!burnSubs },
        effects: { pushIn: false },
        color: { ...DEFAULT_COLOR },
        bgm: "",
        restoredCuts: [...restoredCuts],
        restoreBeats: [...restoreBeats],
        ...(srtPath ? { srt: srtPath } : {}),
      };
      return overrides && typeof overrides === "object" ? { ...base, ...overrides } : base;
    };

    const makePlan = async (overrides) => {
      setError("");
      let spec;
      try { spec = specBase(overrides); } catch (err) { notify(err.message); return; }
      setBusy("plan"); setElapsed(0);
      try {
        const data = await api("/recut", { method: "POST", body: JSON.stringify({ ...spec, stage: "plan" }), timeoutMs: RECUT_REQUEST_TIMEOUT_MS });
        if (size && data && data.plannedOutDir) album.current[JSON.stringify([currentSource(), size])] = data.plannedOutDir;
        setPlan(data);
        setPreview(null); setResult(null); setConfirmed(false); setDirty(false);
        const sm = (data && data.summary) || {};
        const cutText = sm.roughCut ? sm.label : sm.zeroContentCut ? "仅合并/变速，内容删减 0 秒" : (sm.label || `内容删减 ${fmt(sm.contentCutSeconds != null ? sm.contentCutSeconds : data.cutSeconds, 2)} 秒`);
        notify(`剪辑方案已生成：预计 ${fmt(data.estimatedDuration != null ? data.estimatedDuration : sm.estimatedDuration, 1)} 秒 · ${cutText} · 间隙剪点 ${(data.cuts || []).length} 处`);
      } catch (err) {
        setError(err.message);
        fail("生成剪辑方案失败：" + err.message);
      } finally {
        setBusy("");
      }
    };

    const renderVideo = async (stage) => {
      setError("");
      let spec;
      try { spec = specBase(); } catch (err) { notify(err.message); return; }
      const body = { ...spec, stage };
      if (plan && plan.plannedOutDir && !dirty) body.outDir = plan.plannedOutDir;
      setBusy(stage); setElapsed(0);
      try {
        const data = await api("/recut", { method: "POST", body: JSON.stringify(body), timeoutMs: RECUT_REQUEST_TIMEOUT_MS });
        const mediaKey = currentSourceKey();
        if (embedded && props.onGoTab && rough) {
          pendingReview = { source: mediaKey, rhythm, approved, restoreBeats, roughBurn, size, part,
            keepOriginal, plan: dirty ? null : plan };
        }
        if (stage === "preview") {
          setPreview(data);
          if (mediaKey) updateMediaEntry(mediaKey, { preview: data, previewAt: new Date().toISOString() });
          notify(`预览已生成：${fmt(data.duration, 2)} 秒`);
          if (embedded && props.onGoTab) props.onGoTab("review");
        } else {
          setResult(data);
          setPreview(null);
          setConfirmed(false);
          if (mediaKey) updateMediaEntry(mediaKey, { result: data, resultAt: new Date().toISOString(), confirmed: false });
          notify(`成片已导出：${fmt(data.duration, 2)} 秒`);
          if (embedded && props.onGoTab) props.onGoTab("review");
        }
      } catch (err) {
        setError(err.message);
        fail((stage === "preview" ? "生成预览失败：" : "导出成片失败：") + err.message);
      } finally {
        setBusy("");
      }
    };

    const exportAlbum = async () => {
      const files = [];
      const items = [];
      setBusy("batch"); setError(""); setBatch({ files: [] }); setElapsed(0);
      try {
        const spec = specBase();
        delete spec.outDir;
        const request = (body) => api("/recut", { method: "POST", body: JSON.stringify(body), timeoutMs: RECUT_REQUEST_TIMEOUT_MS });
        const first = await request({ ...spec, stage: "plan", groupIndex: 1, restoredCuts: [], restoreBeats: [] });
        const count = first.groupCount;
        const outDir = first.plannedOutDir;
        if (!Number.isInteger(count) || count < 1 || !outDir) throw new Error("未获取分组信息，请重试或重启桌面版");
        for (let i = 1; i <= count; i++) {
          setBatch({ files: [...files], count, outDir });
          const edits = i === part ? {} : { restoredCuts: [], restoreBeats: [], approvedReplays: [] };
          const item = await request({ ...spec, ...edits, groupIndex: i, outDir, stage: "export" });
          if (!item.file) throw new Error("未收到成片路径");
          files.push(item.file); items.push(item);
          setBatch({ files: [...files], count, outDir });
        }
        const mediaKey = currentSourceKey();
        if (mediaKey && items.length) {
          updateMediaEntry(mediaKey, {
            result: items[items.length - 1],
            resultAt: new Date().toISOString(),
            confirmed: false,
            batch: { outDir, count, files, items: items.map((x, idx) => ({
              file: x.file, duration: x.duration, episode: x.episode || "", speed: x.speed, groupIndex: idx + 1,
              summary: x.summary || null,
              voiceSources: (x.summary && x.summary.voiceSources) || (x.recognition && x.recognition.voiceSources) || [],
              recognition: x.recognition ? { voiceSources: x.recognition.voiceSources || [] } : null,
              warnings: x.warnings || [],
            })) },
          });
        }
        notify("合集已导出，共 " + count + " 部，可在「原片精剪预览」查看成片");
      } catch (err) {
        const msg = "合集在第 " + (files.length + 1) + " 组停止：" + err.message;
        setError(msg);
        fail(msg);
      } finally {
        setBusy("");
      }
    };

    const confirmResult = async () => {
      if (!result || !result.file) return;
      try {
        const data = await api("/recut/confirm", {
          method: "POST",
          timeoutMs: 60 * 1000,
          body: JSON.stringify({ output: result.file, duration: result.duration, preset: result.preset, mode: result.mode || "story" }),
        });
        if (data && data.ok) {
          setConfirmed(true);
          notify("已确认成片：" + data.confirmedAt);
        } else {
          fail("确认成片失败：" + ((data && data.error) || "未知原因"));
        }
      } catch (err) {
        fail("确认成片失败：" + err.message);
      }
    };

    const toggleRestoreCut = (id) => {
      if (!id) return;
      setRestoredCuts((prev) => prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]);
      setDirty(true);
    };
    const toggleRestoreBeat = (id) => {
      if (!id) return;
      setRestoreBeats((prev) => prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]);
      setDirty(true);
    };

    const retryRecognition = () => { setKeepOriginal(false); makePlan({ retryRecognition: true, keepOriginal: false }); };
    const switchToViral = () => {
      const r = applyRhythm("viral");
      setKeepOriginal(false);
      makePlan(rhythmOverrides(r, false));
    };
    const keepOriginalNow = () => { setKeepOriginal(true); makePlan({ keepOriginal: true }); };
    const chooseTake = (join) => {
      const id = join.choiceId;
      const next = approved.includes(id) ? approved.filter((x) => x !== id) : [...approved, id];
      const cutId = "dedup-e" + join.right + "-0.00-" + fmt(join.choiceEnd, 2);
      const restored = restoreBeats.filter((x) => x !== cutId);
      setApproved(next); setRestoreBeats(restored); setDirty(true);
      makePlan({ approvedReplays: next, restoreBeats: restored });
    };
    const lowCutHandlers = { onRetryRecognition: retryRecognition, onSwitchViral: switchToViral, onKeepOriginal: keepOriginalNow, busy: !!busy };

    const projectOptions = Array.isArray(projects) ? [...projects] : [];
    if (embedded && project && project.id && !projectOptions.some((p) => p.id === project.id)) {
      projectOptions.unshift({ id: project.id, name: project.name || project.id, materials: Array.isArray(project.materials) ? project.materials.length : 0 });
    }

    const currentPlan = plan || null;
    const planSummary = currentPlan && currentPlan.summary;
    const keptOriginalPlan = keptOriginalOf(currentPlan);
    const rhythmDefault = RHYTHMS[rhythm.key] || RHYTHMS.viral;
    const manualTuned = Math.abs(Number(rhythm.speed) - rhythmDefault.speed) > 1e-6
      || rhythm.trimEdges !== rhythmDefault.trimEdges
      || rhythm.allowSteadyBgm !== rhythmDefault.allowSteadyBgm
      || rhythm.gapCompress !== rhythmDefault.gapCompress;

    const row = (label, control, hint) => h("div", { className: "frow rc-frow" },
      h("label", null, label),
      h("div", { className: "rc-control" }, control, hint ? h("span", { className: "thint" }, hint) : null));

    const card = (title, subtitle, children, extraClass) => h("section", { className: "pane-card rc-card " + (extraClass || "") },
      h("div", { className: "vs-title rc-card-title" },
        h("span", null, title),
        subtitle ? h("span", { className: "subtle" }, subtitle) : null),
      children);

    const checkItem = (labelText, checked, onChange, extraClass) => h("label", { className: "rc-check " + (extraClass || "") },
      h("input", { type: "checkbox", checked: !!checked, onChange: (e) => onChange(e.target.checked), disabled: !!busy }),
      h("span", null, labelText));

    const busyLabel = busy === "plan" ? `正在分析剧情与剪点… ${elapsed}s`
      : busy === "preview" ? `正在渲染预览… ${elapsed}s`
      : busy === "export" ? `正在导出成片… ${elapsed}s` : "";

    const settings = card("原片精剪设置", "保留原画原声 · 剧情连贯精简 · 不写稿 / 不解说 / 不配音", h(React.Fragment, null,
      selectSourceBlock(),
      row("分集合并", h("select", {
        className: "pselect rc-select",
        "aria-label": "分集合并",
        value: size,
        disabled: !!busy,
        onChange: (e) => { setSize(Number(e.target.value)); setPart(1); },
      },
        h("option", { value: 0 }, "全部精剪为 1 集"),
        h("option", { value: 2 }, "2 集精简为 1 集"),
        h("option", { value: 3 }, "3 集精简为 1 集")
      )),
      row("合集顺序", h("div", { className: "rc-row" },
        h("button", { type: "button", className: "rc-tab", disabled: !!busy || !size || part <= 1, onClick: () => { setPart((p) => Math.max(1, p - 1)); setPlan(null); setDirty(false); } }, "上一组"),
        h("strong", { className: "rc-group-label" }, size
          ? `第 ${part} 组 · 素材 ${(part - 1) * size + 1}–${(currentPlan && currentPlan.groupEnd) || part * size}${currentPlan && currentPlan.groupCount ? `（共 ${currentPlan.groupCount} 组）` : ""}`
          : "未分组（全部合并为 1 集）"),
        h("button", { type: "button", className: "rc-tab", disabled: !!busy || !size || !currentPlan || !currentPlan.groupCount || part >= currentPlan.groupCount, onClick: () => { setPart((p) => currentPlan && currentPlan.groupCount ? Math.min(currentPlan.groupCount, p + 1) : p + 1); setPlan(null); setDirty(false); } }, "下一组")
      ), size ? "整批导出会新建合集按顺序编号，末组不足也单独成片；恢复片段仅作用于当前组。" : "选择「2 集 / 3 集精简为 1 集」后可切换分组。"),

      h("div", { className: "rc-section-title" }, "精剪节奏"),
      h("div", { className: "rc-presets rc-rhythm-cards", "data-rhythm": rhythm.key, role: "group", "aria-label": "精剪节奏" },
        RHYTHM_ORDER.map((key) => {
          const r = RHYTHMS[key];
          return h("button", {
            key, type: "button",
            className: "rc-preset rc-rhythm-card " + (rhythm.key === key ? "active" : ""),
            "data-rhythm-key": key,
            onClick: () => applyRhythm(key),
            disabled: !!busy,
          },
            h("strong", null, r.label),
            h("span", null, r.desc)
          );
        })
      ),
      manualTuned ? h("div", { className: "thint rc-tuned-hint" }, `当前基于「${rhythmDefault.label}」手动微调中；点击档位卡片可恢复该档默认参数。`) : null,
      rough ? h("div", { className: "thint" }, "按分集顺序粗剪，只处理组内接缝。先生成方案核对重复对白，预览时可跳到每处接缝。")
      : h("div", { className: "rc-switches" },
        checkItem("自动压缩对白停顿与空白", rhythm.gapCompress, (v) => patchRhythm({ gapCompress: v })),
        checkItem("收紧片头/片尾与跨集空白", rhythm.trimEdges, (v) => patchRhythm({ trimEdges: v })),
        checkItem("平稳背景乐下压空等", rhythm.allowSteadyBgm, (v) => patchRhythm({ allowSteadyBgm: v }))
      ),

      row(`整片变速 ${Number(rhythm.speed).toFixed(2)}×`, h("div", { className: "range rc-range" },
        h("input", { type: "range", min: 1, max: 1.5, step: 0.01, value: rhythm.speed, "aria-label": "整片变速", onChange: (e) => patchRhythm({ speed: Math.min(1.5, Math.max(1, Number(e.target.value) || 1)) }), disabled: !!busy }),
        h("span", { className: "rangeval" }, `${Number(rhythm.speed).toFixed(2)}×`),
        h("button", { type: "button", className: "linkbtn", onClick: () => patchRhythm({ speed: 1.0 }), disabled: !!busy }, "恢复原速")),
        "1.00× 原速 · 1.12–1.18× 叙事紧凑 · 1.20–1.28× 爆款快剪（保音高；档位默认倍速，可手动微调）"),

      row("字幕与人声", h("div", { className: "rc-row rc-recog-row" },
        h("span", { className: "rc-chip soft" }, importedSrt ? `已导入：${fileName(importedSrt)}` : "无字幕集自动用本地 VAD 人声边界"),
        h("button", { type: "button", className: "fbtn ghost", onClick: pickSrt, disabled: !!busy }, "导入字幕"),
        h("button", { type: "button", className: "linkbtn", onClick: clearImportedSrt, disabled: !!busy || !importedSrt }, "移除字幕"),
        h("button", { type: "button", className: "fbtn ghost", onClick: retryRecognition, disabled: !!busy }, busy === "plan" ? "正在识别…" : "重试识别")
      ), "支持 .srt（单集或合并字幕）；本地识别不上传。"),
      h("div", { className: "rc-switches" },
        checkItem(rough ? "另烧字幕（原片有硬字幕时请关闭）" : "烧录重映射中文字幕", rough ? roughBurn : burnSubs, rough ? setRoughBurn : setBurnSubs),
        checkItem("继续保留原片（仅合并/变速，内容删减 0 秒）", keepOriginal, (v) => { setKeepOriginal(v); touch(); }, "rc-keep-original")
      ),

      h("div", { className: "rc-actions" },
        h("button", { type: "button", className: "fbtn primary", onClick: () => makePlan(), disabled: !!busy }, busy === "plan" ? busyLabel : "生成剪辑方案"),
        h("button", { type: "button", className: "fbtn soft", onClick: () => renderVideo("preview"), disabled: !!busy }, busy === "preview" ? busyLabel : "生成可播放预览"),
        h("button", { type: "button", className: "fbtn primary", onClick: () => renderVideo("export"), disabled: !!busy }, busy === "export" ? busyLabel : "确认并导出成片"),
        size ? h("button", { type: "button", className: "fbtn primary", disabled: !!busy, onClick: exportAlbum },
          busy === "batch" ? `正在导出合集 ${batch.files.length}/${batch.count || "…"} · ${elapsed}s` : "按顺序导出全部成片") : null,
        dirty ? h("span", { className: "rc-dirty" }, "设置/恢复已变更，重新生成方案或直接预览/导出即按当前设置执行") : null
      ),
      size && batch.outDir ? h("div", { className: "rc-outpath" },
        h("b", null, `合集发布顺序（已导出 ${batch.files.length}/${batch.count} 部）`), " · ", batch.outDir,
        batch.files.map((f, i) => h("div", { key: f }, h("a", { href: mediaUrl(f), target: "_blank", rel: "noreferrer" }, `第 ${i + 1} 部 · ${fileName(f)}`)))) : null,
      error ? h("div", { className: "rc-error" }, error) : null
    ));

    function selectSourceBlock() {
      return h("div", { className: "rc-source" },
        h("div", { className: "rc-tabs" },
          h("button", { type: "button", className: "rc-tab " + (sourceMode === "project" ? "active" : ""), onClick: () => { setSourceMode("project"); touch(); } }, "已有项目"),
          h("button", { type: "button", className: "rc-tab " + (sourceMode === "dir" ? "active" : ""), onClick: () => { setSourceMode("dir"); touch(); } }, "选择分集目录")
        ),
        sourceMode === "project"
          ? h("div", { className: "rc-row" },
              h("select", { className: "pselect rc-select", "aria-label": "已有项目", value: projectId, onChange: (e) => { setProjectId(e.target.value); touch(); } },
                h("option", { value: "" }, "请选择已有项目…"),
                projectOptions.map((p) => h("option", { key: p.id, value: p.id }, `${p.name || p.id}${p.materials ? `（${p.materials} 集素材）` : ""}`))
              ),
              h("span", { className: "thint" }, "自动复用项目工作流的分集字幕（若有）"))
          : h("div", { className: "rc-row" },
              h("input", { className: "ti rc-input", "aria-label": "分集目录", value: dir, readOnly: true, placeholder: "选择一部剧的分集文件夹（1.mp4、2.mp4…）" }),
              h("button", { type: "button", className: "fbtn ghost", onClick: pickDir, disabled: !!busy }, "选择文件夹"),
              dir ? h("button", { type: "button", className: "linkbtn", onClick: () => { setDir(""); touch(); } }, "清空") : null)
      );
    }

    // ── 结果与复核（精简紧凑） ──
    const planEpCount = currentPlan && currentPlan.source && Array.isArray(currentPlan.source.episodes) ? currentPlan.source.episodes.length : 0;
    const summaryCard = currentPlan ? card("时长与加速核验", `${currentPlan.paceLabel || rhythm.label} · 剧情连贯 · 自动时长`, h(React.Fragment, null,
      renderBreakdown(React, currentPlan, { ...lowCutHandlers, choose: rough ? chooseTake : null, approved, dirty, episodesLabel: planEpCount ? `${planEpCount} 集` : "" }),
      currentPlan.plannedOutDir ? h("div", { className: "rc-outpath" }, h("b", null, "输出目录"), "：", currentPlan.plannedOutDir) : null,
      keptOriginalPlan ? h("div", { className: "rc-actions-inline" },
        h("button", { type: "button", className: "fbtn soft", onClick: () => { setKeepOriginal(false); makePlan({ keepOriginal: false }); }, disabled: !!busy }, "恢复自动删减（剧情去重 / 留白压缩）")) : null,
      currentPlan.warnings && currentPlan.warnings.length && (planSummary?.roughCut || !(planSummary && (planSummary.zeroContentCut || (cutRatioOf(currentPlan) != null && cutRatioOf(currentPlan) < 3)))) ? h("div", { className: "rc-warn" },
        currentPlan.warnings.map((w, i) => h("div", { key: i }, "· " + w))) : null,
      h("div", { className: "rc-btnline" },
        h("button", { type: "button", className: "linkbtn", onClick: () => { setPlan(null); setDirty(false); }, disabled: !!busy }, "收起方案"))
    )) : null;

    // 合并「剧情删减」与「停顿/片头尾删减」为一张表
    const buildCutRows = () => {
      if (!currentPlan) return [];
      const storyCuts = currentPlan.storyCuts || [];
      const gapCuts = currentPlan.cuts || [];
      const rows = storyCuts.map((c, i) => ({
        key: "story-" + (c.id || i),
        id: c.id || "",
        episode: Number(c.episode) || 0,
        start: Number(c.start) || 0,
        end: Number(c.end) || 0,
        duration: c.duration != null ? Number(c.duration) : (Number(c.end) || 0) - (Number(c.start) || 0),
        typeLabel: planSummary?.roughCut ? c.title : c.kind === "wait" ? "无新信息等候" : c.kind && c.kind !== "dedup" ? String(c.kind) : "剧情去重",
        reason: c.reason || (c.line ? `“${c.line}”` : ""),
        isBeat: true,
        restored: !!(c.id && restoreBeats.includes(c.id)),
      }));
      gapCuts.forEach((c, i) => {
        const kind = String(c.kind || "");
        rows.push({
          key: "gap-" + (c.id || i),
          id: c.id || "",
          episode: Number(c.episode) || 0,
          start: Number(c.start) || 0,
          end: Number(c.end) || 0,
          duration: c.duration != null ? Number(c.duration) : (Number(c.end) || 0) - (Number(c.start) || 0),
          typeLabel: kind === "edge-head" ? "片头收紧" : kind === "edge-tail" ? "片尾收紧" : "停顿/留白压缩",
          reason: c.reason || "",
          isBeat: false,
          restored: !!(c.id && restoredCuts.includes(c.id)),
        });
      });
      // 兼容旧形态响应：仅在缺少 storyCuts 时用 removed 兜底，避免与 storyCuts 重复
      if (!rows.length && Array.isArray(currentPlan.removed)) {
        currentPlan.removed.forEach((b, i) => {
          if (b.start == null || b.end == null) return;
          rows.push({
            key: "removed-" + (b.id || i),
            id: b.id || "",
            episode: Number(b.episode) || 0,
            start: Number(b.start) || 0,
            end: Number(b.end) || 0,
            duration: b.duration != null ? Number(b.duration) : (Number(b.end) || 0) - (Number(b.start) || 0),
            typeLabel: "剧情删减",
            reason: b.reason || b.title || "",
            isBeat: true,
            restored: !!(b.id && restoreBeats.includes(b.id)),
          });
        });
      }
      return rows.sort((a, b) => (a.episode - b.episode) || (a.start - b.start));
    };
    const cutRows = buildCutRows();
    const allRestored = [
      ...restoredCuts.map((id) => ({ id, isBeat: false })),
      ...restoreBeats.map((id) => ({ id, isBeat: true })),
    ];

    const cutsCard = currentPlan ? card("已删减片段（误删可恢复）", `${cutRows.length} 处删减 · 恢复后重新生成方案或导出即生效`, h(React.Fragment, null,
      cutRows.length ? h("div", { className: "rc-table-wrap" },
        h("table", { className: "rc-table rc-cuts-table" },
          h("thead", null, h("tr", null,
            h("th", null, "集"), h("th", null, "类型"), h("th", null, "删减区间"), h("th", null, "时长"), h("th", null, "原因"), h("th", null, "操作"))),
          h("tbody", null, cutRows.map((r) => h("tr", { key: r.key },
            h("td", null, r.episode ? `第${r.episode}集` : "-"),
            h("td", null, h("span", { className: "rc-chip soft" }, r.typeLabel)),
            h("td", null, `${fmt(r.start, 2)}–${fmt(r.end, 2)}s`),
            h("td", null, `${fmt(r.duration, 2)}s`),
            h("td", { className: "rc-reason" }, r.reason),
            h("td", null,
              h("div", { className: "rc-row rc-op-cell" },
                r.restored ? h("span", { className: "rc-chip restore" }, "已恢复") : null,
                h("button", {
                  type: "button",
                  className: "linkbtn",
                  disabled: !!busy || !r.id,
                  onClick: () => r.isBeat ? toggleRestoreBeat(r.id) : toggleRestoreCut(r.id),
                }, r.restored ? "取消恢复" : "恢复这段")
              ))
          )))
        )
      ) : h("div", { className: "hint" }, keptOriginalPlan ? "已开启「继续保留原片」，未删减任何内容。" : planSummary?.roughCut ? "本组没有确认可剪的接缝，已保留原片。" : "本组没有已删减片段（可展开下方「受保护未剪原因」查看原因）。"),
      h("div", { className: "rc-restored" },
        h("span", { className: "rc-sublabel" }, `已恢复（${allRestored.length}）`),
        allRestored.length
          ? allRestored.map((item) => h("span", { key: (item.isBeat ? "b:" : "c:") + item.id, className: "rc-chip restore" },
              `已恢复 · ${item.id}`,
              h("button", {
                type: "button",
                className: "rc-x",
                title: "取消恢复（重新剪掉）",
                onClick: () => item.isBeat ? toggleRestoreBeat(item.id) : toggleRestoreCut(item.id),
              }, "×")))
          : h("span", { className: "thint" }, "无；点击上方「恢复这段」后重新生成方案即可保留该段。")
      )
    )) : null;

    const clips = (currentPlan && currentPlan.clips) || [];
    const clipsFold = currentPlan ? h("details", { className: "rc-fold rc-clips-fold pane-card" },
      h("summary", null, `保留片段（${clips.length} 段，点击展开）`),
      h("div", { className: "rc-table-wrap" },
        h("table", { className: "rc-table" },
          h("thead", null, h("tr", null,
            h("th", null, "#"), h("th", null, "集"), h("th", null, "源入点"), h("th", null, "源出点"), h("th", null, "源时长"), h("th", null, "选段原因"))),
          h("tbody", null, clips.map((c, i) => h("tr", { key: c.id || i },
            h("td", null, String(i + 1).padStart(2, "0")),
            h("td", null, `第${c.episode}集`),
            h("td", null, `${fmt(c.sourceStart, 2)}s`),
            h("td", null, `${fmt(c.sourceEnd, 2)}s`),
            h("td", null, `${fmt(c.duration != null ? c.duration : (c.sourceEnd - c.sourceStart), 2)}s`),
            h("td", { className: "rc-reason" }, c.reason || "")
          )))
        )
      )
    ) : null;

    const guardGapRows = currentPlan ? (currentPlan.gapDecisions || []).filter((d) => d && d.decision === "keep") : [];
    const guardStoryRows = currentPlan ? (currentPlan.storyDecisions || []).filter((d) => d && d.decision === "keep") : [];
    const blockers = currentPlan ? blockerListOf(currentPlan) : [];
    const guardCount = guardGapRows.length + guardStoryRows.length + blockers.length;
    const guardedFold = currentPlan ? h("details", { className: "rc-fold rc-guard-fold pane-card" },
      h("summary", null, `受保护未剪原因 / 拦截说明（${guardCount} 条，点击展开）`),
      blockers.length ? h("div", { className: "rc-subcard" },
        h("div", { className: "rc-sublabel" }, "拦截原因汇总"),
        h("div", { className: "rc-guard-list" }, blockers.map((it, i) => h("div", { key: i, className: "rc-guard-item" },
          h("span", { className: "rc-chip protect" }, `${fmt(it.seconds, 1)}s`),
          h("span", null, `${it.reason || "未剪拦截"}${it.count != null ? `（${it.count} 处）` : ""}`))))
      ) : null,
      guardCount - blockers.length > 0 ? h("div", { className: "rc-guard-list" },
        guardGapRows.slice(0, 80).map((d, i) => h("div", { key: "g" + i, className: "rc-guard-item" },
          h("span", { className: "rc-chip soft" }, d.episode ? `第${d.episode}集 ${fmt(d.gapStart != null ? d.gapStart : d.start, 2)}–${fmt(d.gapEnd != null ? d.gapEnd : d.end, 2)}s` : "间隙"),
          h("span", null, d.reason || ""))),
        guardStoryRows.slice(0, 60).map((d, i) => h("div", { key: "s" + i, className: "rc-guard-item" },
          h("span", { className: "rc-chip soft" }, d.episode ? `第${d.episode}集 ${fmt(d.start, 2)}–${fmt(d.end, 2)}s` : "剧情"),
          h("span", null, d.reason || "")))
      ) : (blockers.length ? null : h("div", { className: "hint" }, "暂无受保护未剪记录。"))
    ) : null;

    const mediaMeta = (d) => h("div", { className: "rc-meta" },
      h("span", null, `预计 ${fmt(d.estimatedDuration, 2)}s → 实测 ${fmt(actualDurationOf(d) || d.duration, 2)}s`),
      d.avDurationDiff != null ? h("span", null, `音画轨时长差 ${fmt(d.avDurationDiff, 3)}s`) : null,
      d.file ? h("a", { className: "fbtn ghost", href: mediaUrl(d.file), target: "_blank", rel: "noreferrer" }, "新窗口打开") : null);

    const fileLinks = (r) => {
      if (!r) return null;
      const links = [
        ["剪辑表 CSV", r.edlCsv],
        ["剪辑表 JSON", r.edlJson],
        ["重映射字幕 SRT", typeof r.subtitles === "string" ? r.subtitles : ""],
        ["完整方案 JSON", r.planJson],
      ].filter((x) => typeof x[1] === "string" && x[1]);
      return links.length ? h("div", { className: "rc-files" },
        links.map(([label, path]) => h("a", { key: label, className: "fbtn soft", href: fileUrl(path), target: "_blank", rel: "noreferrer" }, label))) : null;
    };

    const previewCard = preview ? card("预览（可播放）", `${fmt(preview.duration, 2)} 秒 · ${clipCountOf(preview)} 段 · ${fmt(preview.speed, 2)}×`, h(React.Fragment, null,
      preview.file ? h("div", { className: "rc-video-wrap" }, h("video", { className: "finalvideo rc-video", controls: true, src: mediaUrl(preview.file) })) : null,
      renderBreakdown(React, preview, lowCutHandlers),
      mediaMeta(preview),
      preview.warnings && preview.warnings.length ? h("div", { className: "rc-warn" }, preview.warnings.map((w, i) => h("div", { key: i }, "· " + w))) : null
    ), "rc-preview-card") : null;

    const resultCard = result ? card("成片已导出（可播放）", `${fmt(result.duration, 2)} 秒 · ${clipCountOf(result)} 段 · ${fmt(result.speed, 2)}×`, h(React.Fragment, null,
      result.file ? h("div", { className: "rc-video-wrap" }, h("video", { className: "finalvideo rc-video", controls: true, src: mediaUrl(result.file) })) : null,
      renderBreakdown(React, result, lowCutHandlers),
      mediaMeta(result),
      result.file ? h("div", { className: "rc-outpath" }, h("b", null, "输出位置"), "：", result.file) : null,
      fileLinks(result),
      h("div", { className: "rc-confirm" },
        h("button", { type: "button", className: "fbtn primary", onClick: confirmResult, disabled: confirmed || !result.file }, confirmed ? "已确认成片" : "确认成片（通过验收）"),
        h("span", { className: "thint" }, confirmed ? "已记录确认回执；历史成片不会被覆盖。" : "确认后记录回执，不覆盖历史结果。")),
      result.warnings && result.warnings.length ? h("div", { className: "rc-warn" }, result.warnings.map((w, i) => h("div", { key: i }, "· " + w))) : null
    ), "rc-result-card") : null;

    const embeddedKey = embedded ? currentSourceKey() : "";
    const embeddedMedia = embeddedKey ? (readMediaStore()[embeddedKey] || null) : null;
    const lastPreview = embeddedMedia && embeddedMedia.preview;
    const lastResult = embeddedMedia && embeddedMedia.result;
    const lastBatch = embeddedMedia && embeddedMedia.batch;
    const movedCard = embedded && (lastPreview || lastResult || (lastBatch && lastBatch.files && lastBatch.files.length))
      ? card("原片精剪预览 / 成片预览", "已转移到「原片精剪预览」界面", h("div", { className: "rc-moved" },
          h("div", { className: "rc-moved-row" }, h("strong", null, "已生成视频，可前往步骤 4 查看与确认")),
          h("div", { className: "rc-moved-actions" },
            h("button", { type: "button", className: "fbtn primary", onClick: () => props.onGoTab && props.onGoTab("review") }, "查看原片精剪预览 →"),
            h("button", { type: "button", className: "fbtn ghost", onClick: () => props.onGoTab && props.onGoTab("confirm") }, "前往成片确认 →")))
        )
      : null;

    return h("div", { className: "rc-page", "data-testid": "rcut-page" },
      settings,
      movedCard,
      summaryCard,
      cutsCard,
      clipsFold,
      guardedFold,
      !embedded ? previewCard : null,
      !embedded ? resultCard : null
    );
  }

  // 步骤4「原片精剪预览」与成片确认页
  function RecutPreview(props) {
    const React = props.React;
    const h = React.createElement;
    const { api, project } = props;
    const notify = typeof props.notify === "function" ? props.notify : () => {};
    const fail = typeof props.fail === "function" ? props.fail : () => {};
    const page = props.page === "confirm" ? "confirm" : "preview";
    const [entry, setEntry] = React.useState(() => resolveMediaEntry(project));
    const [confirmed, setConfirmed] = React.useState(() => !!(entry && entry.confirmed));
    const [confirming, setConfirming] = React.useState(false);

    React.useEffect(() => {
      const next = resolveMediaEntry(project);
      setEntry(next);
      setConfirmed(!!(next && next.confirmed));
    }, [project && project.id, page]);

    const card = (title, subtitle, children, extraClass) => h("section", { className: "pane-card rc-card " + (extraClass || "") },
      h("div", { className: "vs-title rc-card-title" },
        h("span", null, title),
        subtitle ? h("span", { className: "subtle" }, subtitle) : null),
      children);
    const goSettings = () => { if (props.onGoTab) props.onGoTab("pipeline"); };
    const goBasic = () => { if (props.onGoTab) props.onGoTab("basic"); };
    const mediaEntry = entry || null;
    const preview = mediaEntry && mediaEntry.preview;
    const result = mediaEntry && mediaEntry.result;
    const batch = mediaEntry && mediaEntry.batch;

    const confirmResult = async () => {
      if (!result || !result.file) return;
      setConfirming(true);
      try {
        const data = await api("/recut/confirm", {
          method: "POST",
          timeoutMs: 60 * 1000,
          body: JSON.stringify({ output: result.file, duration: result.duration, preset: result.preset, mode: result.mode || "story" }),
        });
        if (data && data.ok) {
          setConfirmed(true);
          if (mediaEntry && mediaEntry.key) updateMediaEntry(mediaEntry.key, { confirmed: true, confirmedAt: data.confirmedAt });
          setEntry((prev) => prev ? { ...prev, confirmed: true, confirmedAt: data.confirmedAt } : prev);
          notify("已确认成片：" + data.confirmedAt);
        } else {
          fail("确认成片失败：" + ((data && data.error) || "未知原因"));
        }
      } catch (err) {
        fail("确认成片失败：" + err.message);
      } finally {
        setConfirming(false);
      }
    };

    const metaRow = (d, label) => h("div", { className: "rc-meta" },
      h("span", null, `预计 ${fmt(d.estimatedDuration, 2)}s → 实测 ${fmt(actualDurationOf(d) || d.duration, 2)}s`),
      d.avDurationDiff != null ? h("span", null, `音画轨时长差 ${fmt(d.avDurationDiff, 3)}s`) : null,
      d.file ? h("a", { className: "fbtn ghost", href: mediaUrl(d.file), target: "_blank", rel: "noreferrer" }, label) : null);

    const fileLinks = (r) => {
      if (!r) return null;
      const links = [
        ["剪辑表 CSV", r.edlCsv],
        ["剪辑表 JSON", r.edlJson],
        ["重映射字幕 SRT", typeof r.subtitles === "string" ? r.subtitles : ""],
        ["完整方案 JSON", r.planJson],
      ].filter((x) => typeof x[1] === "string" && x[1]);
      return links.length ? h("div", { className: "rc-files" },
        links.map(([label, path]) => h("a", { key: label, className: "fbtn soft", href: fileUrl(path), target: "_blank", rel: "noreferrer" }, label))) : null;
    };

    const previewVideoCard = preview ? card("原片精剪预览（可播放）", `${fmt(preview.duration, 2)} 秒 · ${clipCountOf(preview)} 段 · ${fmt(preview.speed, 2)}×`, h(React.Fragment, null,
      preview.file ? h("div", { className: "rc-video-wrap" }, h("video", { className: "finalvideo rc-video rc-preview-video", controls: true, preload: "metadata", src: mediaUrl(preview.file) })) : null,
      renderBreakdown(React, preview, { onGoSettings: goSettings }),
      metaRow(preview, "新窗口打开预览"),
      preview.file ? h("div", { className: "rc-outpath" }, h("b", null, "预览文件"), "：", preview.file) : null,
      preview.warnings && preview.warnings.length ? h("div", { className: "rc-warn" }, preview.warnings.map((w, i) => h("div", { key: i }, "· " + w))) : null
    ), "rc-preview-card") : null;

    const resultVideoCard = result ? card("成片预览 / 成片已导出（可播放）", `${fmt(result.duration, 2)} 秒 · ${clipCountOf(result)} 段 · ${fmt(result.speed, 2)}×`, h(React.Fragment, null,
      result.file ? h("div", { className: "rc-video-wrap" }, h("video", { className: "finalvideo rc-video rc-result-video", controls: true, preload: "metadata", src: mediaUrl(result.file) })) : null,
      renderBreakdown(React, result, { onGoSettings: goSettings }),
      metaRow(result, "新窗口打开成片"),
      result.file ? h("div", { className: "rc-outpath" }, h("b", null, "成片位置"), "：", result.file) : null,
      fileLinks(result),
      h("div", { className: "rc-confirm" },
        h("button", { type: "button", className: "fbtn primary", onClick: confirmResult, disabled: confirmed || confirming || !result.file }, confirmed ? "已确认成片" : (confirming ? "正在确认…" : "确认成片（通过验收）")),
        h("span", { className: "thint" }, confirmed ? "已记录确认回执；历史成片不会被覆盖。" : "确认后记录回执，不覆盖历史结果；未确认前仍可返回原片精剪设置调整剪点重导。")),
      result.warnings && result.warnings.length ? h("div", { className: "rc-warn" }, result.warnings.map((w, i) => h("div", { key: i }, "· " + w))) : null
    ), "rc-result-card") : null;

    const batchCard = batch && batch.files && batch.files.length ? card("合集成片列表（按发布顺序）", `已导出 ${batch.files.length}/${batch.count || batch.files.length} 部`, h(React.Fragment, null,
      batch.outDir ? h("div", { className: "rc-outpath" }, h("b", null, "输出目录"), "：", batch.outDir) : null,
      h("div", { className: "rc-batch-list" }, batch.files.map((file, i) => {
        const item = ((batch.items || []).find((x) => x && x.file === file)) || (batch.items || [])[i] || {};
        const line = batchSummaryLine(item);
        return h("div", { key: file + i, className: "rc-batch-item" },
          h("span", null, `第 ${i + 1} 部`),
          h("a", { href: mediaUrl(file), target: "_blank", rel: "noreferrer" }, fileName(file)),
          line ? h("div", { className: "rc-batch-summary" }, line) : null,
          item.warnings && item.warnings.length ? h("div", { className: "rc-batch-warn" }, item.warnings.join("；")) : null);
      }))
    )) : null;

    const emptyCard = !preview && !result && !batchCard
      ? card(page === "confirm" ? "还没有可确认的成片" : "还没有生成原片精剪预览", "预览/成片生成后会自动显示在这里", h("div", { className: "rc-prev-empty" },
          h("div", { className: "hint" }, "请先在「原片精剪设置」中生成剪辑方案，再点击「生成可播放预览」或「确认并导出成片」。"),
          h("div", { className: "rc-actions-inline" },
            h("button", { type: "button", className: "fbtn primary", onClick: goSettings }, "前往原片精剪设置 →"),
            h("button", { type: "button", className: "fbtn ghost", onClick: goBasic }, "修改制作模式"))))
      : null;

    return h("div", { className: "rc-page rc-preview-page", "data-testid": "recut-preview" },
      h("div", { className: "rc-prev-head pane-card" },
        h("div", { className: "rc-prev-headtext" },
          h("h2", { className: "rc-prev-title" }, page === "confirm" ? "成片确认 · 原片精剪" : "原片精剪预览"),
          h("span", { className: "rc-prev-sub" }, project && project.name ? `当前项目：${project.name} · 预览与成片集中展示` : "预览与成片集中展示")),
        h("div", { className: "rc-prev-actions" },
          h("button", { type: "button", className: "fbtn soft", onClick: goSettings }, "← 返回原片精剪设置"),
          h("button", { type: "button", className: "fbtn ghost", onClick: goBasic }, "修改制作模式"))),
      entry && entry.updatedAt ? h("div", { className: "rc-prev-updated" }, "最近更新：" + String(entry.updatedAt).replace("T", " ").slice(0, 19)) : null,
      emptyCard,
      resultVideoCard,
      previewVideoCard,
      batchCard
    );
  }

  window.__AIV_RECUT_PAGE__ = { RecutPage, RecutPreview };
})();
