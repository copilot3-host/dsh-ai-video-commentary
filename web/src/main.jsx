import React from 'react'
import { createRoot } from 'react-dom/client'

var API = "/api/ai-video";
var VOICES = [
  { id: "zh-CN-XiaoxiaoNeural", name: "晓晓 \xB7 女声自然" },
  { id: "zh-CN-YunxiNeural", name: "云希 \xB7 男声年轻" },
  { id: "zh-CN-YunjianNeural", name: "云健 \xB7 男声浑厚" },
  { id: "zh-CN-XiaoyiNeural", name: "晓伊 \xB7 女声活泼" },
  { id: "zh-CN-YunyangNeural", name: "云扬 \xB7 男声新闻" },
  { id: "zh-CN-YunxiaNeural", name: "云夏 \xB7 男声少年" },
  { id: "zh-CN-XiaoxuanNeural", name: "晓萱 \xB7 女声温柔" },
  { id: "zh-CN-YunfengNeural", name: "云枫 \xB7 男声磁性" },
  { id: "zh-HK-HiuGaaiNeural", name: "曉佳 \xB7 粤语女声" },
  { id: "zh-TW-HsiaoChenNeural", name: "曉臻 \xB7 台湾女声" },
  { id: "zh-CN-XiaochenNeural", name: "晓辰 \xB7 女声知性" },
  { id: "zh-CN-YunzeNeural", name: "云泽 \xB7 男声沉稳" }
];
var SOURCE_LANGS = [
  ["zh", "中文"],
  ["yue", "粤语"],
  ["en", "英语"],
  ["jp", "日语"],
  ["kor", "韩语"],
  ["fra", "法语"],
  ["de", "德语"],
  ["spa", "西班牙语"],
  ["ru", "俄语"],
  ["it", "意大利语"],
  ["th", "泰语"],
  ["vie", "越南语"],
  ["fil", "菲律宾语"],
  ["hi", "印地语"],
  ["nl", "荷兰语"],
  ["uk", "乌克兰语"],
  ["tr", "土耳其语"],
  ["id", "印尼语"],
  ["ar", "阿拉伯语"],
  ["sr", "塞尔维亚语"],
  ["ms", "马来语"],
  ["pt", "葡萄牙语"]
];
var OUTPUT_LANGS = SOURCE_LANGS.slice(0, 12);
var GENRES = [
  ["drama", "都市/情感", "婚姻、财产、亲戚算计；用「房子/存款/协议/离婚」这类都市道具，情绪落在脸面与利益上。"],
  ["period", "年代/家庭", "七八十年代的厂区、供销社、工分、粮票；不要出现手机、微信、外卖这类现代词。"],
  ["ancient", "古装/宅斗", "侯府、嫡庶、退婚、诰命、宗族；措辞半文半白，不用现代口语梗。"],
  ["suspense", "悬疑/犯罪", "线索、证据、动机、误导；每段留一个疑点，别提前点破真凶。"],
  ["action", "动作/冒险", "目标、危险升级、正面对抗、关键抉择；动词密度高，少铺垫心理。"],
  ["comedy", "喜剧/轻松", "误会、身份反差、连续翻车；笑点后面必须接剧情推进。"],
  ["scifi", "科幻/玄幻", "先把设定规则说清（能力/代价/限制），再写规则被打破的后果。"],
  ["rural", "农村/逆袭", "地、房、彩礼、兄弟分家、村里口舌；语气直白，少书面词。"]
];
var WRITING_STYLES = [
  ["drama_viral", "短剧爆款解说（增强）", "在原有「剧情前置·白描递进」基础上升级：背景延迟投放（不前置苦情设定）、节奏强变速（次要极速掠过/爆点放慢细节）与张力卡点收尾；片头由「片头模式」独立控制。"],
  ["highlight_flashback", "高光倒叙", "开头先放全片最抓人的高能片段（看似弱小、实则惊人），再倒叙交代前因，中间层层施压后反击，结尾回扣开头高能瞬间；若片头模式已选「高光原片开头」或「总结式开头」，会自动协同避免两次开头。"],
  ["anomaly_ladder", "阶梯推进", "开局主角穿越或得到金手指直接入戏，再交代原来日子有多难；靠一个个小收获把日子过好、本事变大，结尾刚解决小问题又冒出更大的新难题（适合穿越、年代、种田经营）。"],
  ["info_gap_roast", "吃瓜吐槽", "开头先让观众看到角色不知道的真相（上帝视角），再看对方自作聪明、戏精表演、露馅层层升级，结尾排比收紧卡在翻脸摊牌瞬间（适合都市讽刺、误会、婆媳）。"]
];
var OPENING_MODES = [
  ["highlight_flashback", "高光原片开头（原声高光 + 倒叙补前因）"],
  ["summary_hook", "总结式开头（第三人称爽文开场）"],
  ["off", "关（不加额外片头）"]
];
var normalizeOpeningMode = (cfg) => {
  const raw = String(cfg && (cfg.openingMode ?? cfg.opening_mode) || "").trim().toLowerCase();
  if (raw === "off" || raw === "none" || raw === "close") return "off";
  if (raw === "highlight_flashback" || raw === "highlight" || raw === "original_highlight") return "highlight_flashback";
  if (raw === "summary_hook" || raw === "summary" || raw === "summary_opening") return "summary_hook";
  if (cfg && cfg.hotOpening === false) return "off";
  if (cfg && cfg.hotOpening === undefined && cfg.videoBurstStart === false) return "off";
  return "highlight_flashback";
};
var describeOpeningMode = (cfg) => {
  const mode = normalizeOpeningMode(cfg);
  const tl = String(cfg && cfg.timelineMode || "normal").trim().toLowerCase();
  const nm = String(cfg && cfg.narrationMode || "insert").trim().toLowerCase();
  const ws = String(cfg && cfg.writingStyle || "drama_viral").trim();
  if (tl === "source_locked" && mode !== "off") {
    return { warn: true, text: "片头模式：固定时长（单素材）下自动按「关」处理（保留已选模式，切回普通后恢复）。" };
  }
  if (mode === "highlight_flashback" && nm === "full") {
    return { warn: true, text: "片头模式：当前为「全解说（0% 原声）」，无法插入高光原声片头；切回「原片穿插」即可生效，或改选「总结式开头」（全解说可用）。" };
  }
  if (mode === "highlight_flashback") {
    return { warn: false, text: "片头模式：跨全部已选集选最有槽点/反差的原声高光，播完接 1–2 句倒叙补前因，再顺叙正文（不漏前情、不复播该段）。" + (ws === "highlight_flashback" ? " 已与写作手法协同，避免两次开头。" : "") };
  }
  if (mode === "summary_hook") {
    return { warn: false, text: "片头模式：0 秒直接配音，用第三人称短剧爽文 2–3 句总结开场并留悬念，再顺接正文（无额外原声预告，不改后文口吻、穿插密度与时长）。" };
  }
  return { warn: false, text: "片头模式：已关闭额外片头，直接按所选写作手法与口吻顺叙正文。" };
};
var WRITING_STYLE_NAME_MAP = Object.fromEntries(WRITING_STYLES.map(([id, name]) => [id, name]));
var LEGACY_WRITING_STYLE_LABELS = {
  short: "短剧解说式",
  movie: "影视解说式",
  narrative: "叙事解说式",
  creative: "创意解说式",
  meme_narrative: "梗叙事解说式",
  topic_introduction: "话题引入式",
  role_perspective: "角色视角式",
  time_line_disorder: "时间线打乱式",
  shortdrama_v2: "短剧解说式v2",
  shortdrama_v1: "短剧解说式v1"
};
var STYLE_TAG = {
  drama_viral: "短剧",
  highlight_flashback: "倒叙",
  anomaly_ladder: "穿越",
  info_gap_roast: "吐槽",
  shortdrama_v2: "短剧",
  shortdrama_v1: "短剧",
  movie_fast: "影视",
  movie_deep: "影视",
  doc_nature: "纪录片",
  knowledge: "科普",
  suspense: "悬疑",
  emotion: "情感",
  humor: "幽默",
  commentary: "评论",
  story: "故事",
  ad_short: "带货"
};
var COPY_STYLES = [
  "爆款说书（强钩子）",
  "简洁直接",
  "幽默诙谐",
  "家常共情",
  "冷静纪实",
  "紧张利落",
  "温柔克制",
  "爽快有力",
  "古风白话"
];
var COPY_STYLE_DESCS = {
  "爆款说书（强钩子）": "对标蓝胖子爆款解说：强反差点破潜台词，克制外化直观情绪反应，自然口语转折推进，严禁编造剧情与油腻喊麦。",
  "简洁直接": "一句讲清一个事实和动作，不铺情绪不加点评，时间金额人物关系明确（默认主力）。",
  "幽默诙谐": "抓身份与行动反差找轻巧笑点，笑后立刻推进剧情，不拿苦难开玩笑。",
  "家常共情": "像给熟人讲家里的实在事，亲属称呼自然、用生活物件带出感受，适合 40+ 家庭情感剧。",
  "冷静纪实": "交代准确人物、时间、地点与可核查经过，区分亲见与声称，不感叹不定性。",
  "紧张利落": "动作靠前、短句压紧节奏，三两短句后用完整句落清局势，适合强冲突反转。",
  "温柔克制": "用朴素生活词写细微反应与留白，删去煽情鸡汤和心理独白，适合治愈甜宠。",
  "爽快有力": "用有力度的动词写清反制与局面变化，对照利落落具体得失，不辱骂不夸大。",
  "古风白话": "沿用原片称谓礼数，用现代口语句法讲清关系，少文言虚词不造诗，适合古装宅斗。"
};
var LEGACY_COPY_STYLE_FALLBACK = {
  "第三人称剧情": "简洁直接",
  "轻松口语化": "家常共情",
  "感性抒情": "家常共情",
  "严肃叙事": "冷静纪实",
  "冷静理智": "冷静纪实",
  "夸张戏剧": "紧张利落",
  "故事化叙述": "简洁直接",
  "富有画面感": "简洁直接",
  "讽刺批判": "简洁直接",
  "悬疑神秘": "冷静纪实",
  "专业分析": "冷静纪实",
  speech: "家常共情",
  simple: "简洁直接",
  humor: "幽默诙谐",
  tragedy: "紧张利落",
  serious: "冷静纪实",
  story: "简洁直接",
  emotional: "家常共情",
  rational: "冷静纪实",
  criticism: "简洁直接",
  mystery: "冷静纪实",
  analysis: "冷静纪实",
  visual: "简洁直接"
};
var normalizeWritingStyle = (raw) => {
  const val = String(raw || "").trim();
  if (!val) return { value: "drama_viral", legacyFrom: "" };
  const norm = val.replace(/\(/g, "（").replace(/\)/g, "）");
  for (const [id, name] of WRITING_STYLES) {
    if (val === id || norm === name || val === name.replace(/（/g, "(").replace(/）/g, ")")) {
      return { value: id, legacyFrom: "" };
    }
  }
  return { value: "drama_viral", legacyFrom: LEGACY_WRITING_STYLE_LABELS[val] || val };
};
var normalizeCopyStyle = (raw) => {
  const val = String(raw || "").trim();
  if (!val) return { value: "简洁直接", legacyFrom: "" };
  if (COPY_STYLES.includes(val)) return { value: val, legacyFrom: "" };
  return { value: LEGACY_COPY_STYLE_FALLBACK[val] || "简洁直接", legacyFrom: val };
};
var VIDEO_DURATIONS = [
  ["auto", "自动时长"],
  ["75_90", "15~20秒（62~83字）"],
  ["150_200", "30~40秒（124~166字）"],
  ["300_400", "60~90秒（248~373字）"],
  ["600_800", "120~150秒（497~621字）"],
  ["950_1500", "200~300秒（828~1242字）"],
  ["220_300", "220~300秒（911~1242字）"],
  ["1800_2200", "300~400秒（1242~1656字）"],
  ["4000_5000", "10分钟以上（2484字起）"]
];
var TITLE_FORMULAS = ["自动", "三段式冲突标题", "合集解说式标题", "高概念钩子标题", "灵魂拷问式标题", "身份/动机反转标题", "情感/命运对比标题"];
var TITLE_WORD_COUNTS = ["5-10", "10-15", "15-20", "20-25", "25-30", "30-35"];
var TEXT_MODEL_TIERS = [
  ["fast-model-flash", "性能极速（600字/点）"],
  ["high-model-plus", "全能旗舰（300字/点）"],
  ["high-model-pro", "深度推理（150字/点）"],
  ["high-model-vip", "旗舰推理（100字/点）"]
];
var TEXT_MODEL_UNIT = {
  "fast-model-flash": 600,
  "high-model-plus": 300,
  "high-model-pro": 150,
  "high-model-vip": 100
};
var QUALITY = {
  normal: {
    label: "常规",
    ppm: 3,
    whisper: "small",
    desc: "适合普通素材索引，效果和成本更均衡（每分钟 消耗 3 点）"
  },
  high: {
    label: "精细",
    ppm: 8,
    whisper: "medium",
    desc: "转写更准，长句与口语识别更稳（每分钟 消耗 8 点）"
  },
  ultra: {
    label: "极致",
    ppm: 20,
    whisper: "large-v3",
    desc: "复杂对白/多语种/强噪声场景（每分钟 消耗 20 点，CPU 很慢）"
  }
};
var SUBTITLE_MODES = [["auto", "自动识别字幕"], ["none", "无字幕"], ["existing", "原片字幕"]];
var SUBTITLE_MODE_LABEL = { auto: "自动识别字幕", none: "无字幕", existing: "原片字幕" };
var FONTS = [["Microsoft YaHei", "微软雅黑"], ["Source Han Sans SC", "思源黑体"], ["SimHei", "黑体"], ["SimSun", "宋体"]];
var SUB_SIZES = [["small", "小", 0.056], ["medium", "中", 0.072], ["large", "大", 0.088]];
var SUB_COLORS = [["#FFFFFF", "白"], ["#FFD75E", "黄"], ["#5BE1E6", "青"], ["#FF8FB1", "粉"]];
var OUTLINE_COLORS = [["#000000", "黑"], ["#FFFFFF", "白"], ["#6B7280", "灰"]];
var SUB_POSITIONS = [["bottom", "底部"], ["middle", "中部"], ["top", "顶部"], ["mask", "跟随原字幕区（打码）"]];
var MASK_MODES = [["blur", "模糊"], ["mosaic", "马赛克"]];
var MASK_REGIONS = [["auto", "原字幕区（推荐，自动）"], ["lower", "下方区域"], ["custom", "自定义"]];
var MASK_REGION_PRESETS = {
  auto: { top: 0.655, height: 0.09 },
  lower: { top: 0.72, height: 0.1 }
};
var MASK_TOP_RANGE = [0.3, 0.9];
var MASK_HEIGHT_RANGE = [0.06, 0.35];
var MASK_HINT_STYLE = { fontSize: 11.5, lineHeight: 1.6, color: "var(--muted)" };
var BGM_MODES = [["none", "无"], ["builtin", "内置铺底"], ["file", "本地文件"]];
var BGM_PRESETS = [["tension", "紧张"], ["warm", "温暖"], ["pulse", "律动"]];
var UI_BUILD = __UI_BUILD__;
var copyText = async (text) => {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
  }
  try {
    const area = document.createElement("textarea");
    area.value = text;
    area.setAttribute("readonly", "readonly");
    area.style.position = "fixed";
    area.style.top = "-1000px";
    area.style.opacity = "0";
    document.body.appendChild(area);
    area.select();
    area.setSelectionRange(0, area.value.length);
    const ok2 = document.execCommand("copy");
    document.body.removeChild(area);
    return ok2;
  } catch {
    return false;
  }
};
var hardReload = async () => {
  const stamp = Date.now();
  try {
    await Promise.all([
      fetch(`/api/ai-video/app/edition-panel.js?ts=${stamp}`, { cache: "reload" }),
      fetch(`/api/ai-video/app/publish-page.js?ts=${stamp}`, { cache: "reload" }),
      fetch(`/api/ai-video/app/studio-a.js?ts=${stamp}`, { cache: "reload" }),
      fetch(`/api/ai-video/app/app.js?ts=${stamp}`, { cache: "reload" }),
      fetch(`/api/ai-video/app/styles.css?ts=${stamp}`, { cache: "reload" })
    ]);
  } catch {
  }
  const url = new URL(window.location.href);
  url.searchParams.set("v", String(stamp));
  window.location.replace(url.toString());
};
var BGM_LABEL = { tension: "紧张", warm: "温暖", pulse: "律动" };
var TASK_CONFIG = {
  genre: "drama",
  voice: "zh-CN-YunxiNeural",
  rate: "+10%",
  volume: "+25%",
  writingStyle: "drama_viral",
  videoDuration: "auto",
  aspect: "source",
  resolution: "1080P",
  fps: 25,
  narrationMode: "insert",
  sourceMode: "auto",
  matchSourceLoudness: true,
  bgmMode: "none",
  bgmPreset: "tension",
  editionMode: "starmap"
};
var ASPECTS = [["source", "跟随原片"], ["16:9", "横屏 16:9"], ["9:16", "竖屏 9:16"], ["1:1", "方形 1:1"], ["4:3", "横屏 4:3"]];
var RESOLUTIONS = [["1080P", "1080P"], ["720P", "720P"]];
var FPS = [["25", "25fps"], ["30", "30fps"]];
var RATES = [["-20%", "-20%"], ["-10%", "-10%"], ["+0%", "+0%"], ["+10%", "+10%"], ["+20%", "+20%"], ["+30%", "+30%"]];
var VOLUMES = [["-50%", "-50%"], ["-25%", "-25%"], ["+0%", "+0%"], ["+25%", "+25%"], ["+50%", "+50%"]];
var PITCHES = [["-20Hz", "-20Hz"], ["-10Hz", "-10Hz"], ["+0Hz", "+0Hz"], ["+10Hz", "+10Hz"], ["+20Hz", "+20Hz"]];
var TEMPLATES = [
  {
    id: "none",
    name: "请选择模板",
    desc: "不套用模板",
    subtitle: null,
    bgm: null
  },
  {
    id: "shortdrama",
    name: "短剧爆款",
    desc: "金色大字幕 \xB7 紧张铺底",
    subtitle: { color: "#FFD75E", size: "large", outline: 4, position: "bottom", maxChars: 14, ratio: 0.072 },
    bgm: { bgmMode: "builtin", bgmPreset: "tension", bgmVolume: 1, bgmDuck: true }
  },
  {
    id: "movie",
    name: "影视大片",
    desc: "白色大字幕 \xB7 温暖铺底",
    subtitle: { color: "#FFFFFF", size: "large", outline: 3, position: "bottom", maxChars: 16, ratio: 0.072 },
    bgm: { bgmMode: "builtin", bgmPreset: "warm", bgmVolume: 1, bgmDuck: true }
  },
  {
    id: "doc",
    name: "纪录片",
    desc: "青色字幕 \xB7 安静铺底",
    subtitle: { color: "#5BE1E6", size: "medium", outline: 2, position: "bottom", maxChars: 20 },
    bgm: { bgmMode: "builtin", bgmPreset: "warm", bgmVolume: 1, bgmDuck: true }
  },
  {
    id: "knowledge",
    name: "科普解说",
    desc: "白字黑边 \xB7 律动铺底",
    subtitle: { color: "#FFFFFF", size: "medium", outline: 4, position: "bottom", maxChars: 18 },
    bgm: { bgmMode: "builtin", bgmPreset: "pulse", bgmVolume: 1, bgmDuck: true }
  }
];
var DEFAULT_CONFIG = {
  title: "",
  tags: ["短剧", "简洁直接"],
  sourceMode: "auto",
  customScript: "",
  narrationMode: "insert",
  genre: "drama",
  dramaType: "standard",
  writingStyle: "drama_viral",
  copyStyle: "简洁直接",
  openingMode: "highlight_flashback",
  hotOpening: true,
  autoRoleNames: false,
  preferRelationNames: true,
  titleMode: "auto",
  titleChars: "20-25",
  titleText: "",
  contentGuide: "",
  factOverrides: "",
  timelineMode: "normal",
  videoDuration: "auto",
  videoBackground: "",
  videoSerialInfo: "",
  referenceText: "",
  titleCreationFormula: "自动",
  titleWordCount: "",
  textModelId: "fast-model-flash",
  addOriginalDensity: "auto",
  narrateFragmentMaterialCount: 1,
  highMatchMode: false,
  enableMaterialTrimLimit: false,
  materialTrimHeadSec: 0,
  materialTrimTailSec: 0,
  sourceLang: "zh",
  outputLang: "zh",
  subtitleMode: "auto",
  trimIntroOutro: false,
  indexQuality: "high",
  model: "",
  highQuality: false,
  safetyReview: false,
  projectCount: 1,
  aspect: "source",
  resolution: "1080P",
  fps: 25,
  template: "none",
  exportDir: "",
  outroPath: "",
  outroEnabled: true,
  targetChars: 0,
  whisperModel: "auto",
  voice: "zh-CN-YunxiNeural",
  rate: "+10%",
  pitch: "+0Hz",
  volume: "+25%",
  narrationVolume: 1,
  matchSourceLoudness: true,
  subtitle: {
    burn: true,
    font: "Microsoft YaHei",
    size: "medium",
    color: "#FFD75E",
    outline: 3,
    outlineColor: "#000000",
    position: "mask",
    maxChars: 9,
    bilingual: false,
    maskOriginal: true,
    maskMode: "blur",
    maskRegion: "auto",
    maskTop: 0.655,
    maskHeight: 0.09,
    maskInsetX: 0.06
  },
  bgmMode: "builtin",
  bgmPreset: "tension",
  bgm: "",
  bgmVolume: 1,
  bgmFadeIn: 0.8,
  bgmFadeOut: 1.2,
  bgmDuck: true,
  bgmSkipHook: true,
  openByRelationLines: 0
};
var REVIEW_STATUS = { pending: "等待", running: "执行中", done: "已完成", failed: "失败" };
var PIPE_PHASES = {
  starting: { label: "启动管线", step: 1 },
  probe: { label: "探测素材", step: 1 },
  asr: { label: "语音识别", step: 1 },
  script: { label: "写解说脚本", step: 6 },
  tts: { label: "配音合成", step: 6 },
  match: { label: "匹配画面", step: 4 },
  render: { label: "渲染成片", step: 4 },
  export: { label: "导出", step: 4 },
  done: { label: "完成", step: 6 },
  plan: { label: "脚本已出（待渲）", step: 6 }
};
function HighMixCard({ config, set }) {
var pct = Number(config && config.originalRatioPct);
if (!isFinite(pct) || pct <= 0) pct = 40;
var mk = React.createElement;
var presets = [25, 30, 35, 40, 45, 50, 60].map(function (v) {
  return mk("button", {
    key: v, type: "button",
    className: "fbtn" + (Math.round(pct) === v ? " primary" : " ghost"),
    onClick: function () { set({ originalRatioPct: v }); }
  }, v + "%");
});
return mk("div", { className: "pane-card" },
  mk("div", { className: "vs-title" }, "高原片占比"),
  mk("div", { className: "hint" }, "原片占比越高，解说越少、原片原声越多。改完需新建项目（或重跑脚本）才生效。"),
  mk("div", { style: { display: "flex", gap: 8, flexWrap: "wrap", margin: "12px 0" } }, presets),
  mk("div", { className: "hint" }, "当前：原片 " + Math.round(pct) + "%　解说 " + Math.round(100 - pct) + "%"),
  mk("div", { style: { marginTop: 12, display: "flex", gap: 8, alignItems: "center" } },
    mk("span", { className: "hint" }, "自定义："),
    mk("input", {
      type: "number", min: 10, max: 70, step: 1, value: Math.round(pct),
      style: { width: 80 },
      onChange: function (event) {
        var v = Number(event.target.value);
        if (isFinite(v) && v >= 10 && v <= 70) set({ originalRatioPct: Math.round(v) });
      }
    }),
    mk("span", { className: "hint" }, "%")
  )
);
}

var TABS = [
  ["materials", "导入素材"],
  ["basic", "解说设置"],
  ["pipeline", "六步流水线"],
  ["review", "审阅稿件"],
  ["confirm", "确认成片"],
  ["publish", "多账号发布"],
  ["voice", "配音"],
  ["subtitle", "字幕"],
  ["bgm", "背景音乐"],
  ["recut", "原片精剪"],
  ["tasks", "星图任务"],
  ["fanqie", "番茄达人中心 · 别名推广"],
  ["script", "脚本精编"]
];
var WIZARD_STEPS = [
  ["materials", 1, "导入素材"],
  ["basic", 2, "解说设置"],
  ["pipeline", 3, "六步流水线"],
  ["review", 4, "审阅稿件"],
  ["confirm", 5, "确认成片"],
  ["publish", 6, "多账号发布"]
];
var TOOL_TABS = [
  ["tasks", "星图任务"],
  ["fanqie", "番茄别名推广"]
];
var TAB_MODE_TITLE = {
  materials: "导入素材",
  basic: "解说设置",
  pipeline: "六步流水线",
  review: "审阅稿件",
  confirm: "确认成片与分版",
  publish: "四平台发布",
  voice: "配音设置",
  subtitle: "字幕与打码",
  bgm: "背景音乐",
  recut: "原片精剪",
  tasks: "星图获取素材",
  fanqie: "番茄达人中心 · 别名推广",
  script: "脚本精编"
};
var RUN_PHASES = new Set(["starting", "running", "probe", "asr", "script", "tts", "match", "render", "export"]);
var CUSTOM_TEMPLATES_KEY = "aiv.customTemplates.v1";
async function api(path, options = {}) {
  let response;
  const { timeoutMs = 3e4, ...rest } = options;
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), Math.max(1e3, timeoutMs));
  try {
    response = await fetch(API + path, {
      headers: { "content-type": "application/json" },
      signal: ctrl.signal,
      ...rest
    });
  } catch (error) {
    if (error?.name === "AbortError") {
      throw new Error(`请求超时（${Math.round(timeoutMs / 1e3)}s）；后台可能还在跑，刷新一下看最新状态`);
    }
    throw new Error("无法连接插件 Host（" + (error?.message || "network") + "）");
  } finally {
    clearTimeout(timer);
  }
  const text = await response.text();
  let data = {};
  try {
    data = text ? JSON.parse(text) : {};
  } catch {
    data = { raw: text };
  }
  if (!response.ok) {
    const detail = data && data.error ? data.error : typeof data.raw === "string" && data.raw.length < 160 ? data.raw : "";
    const error = new Error(`HTTP ${response.status}${detail ? " \xB7 " + detail : ""}`);
    error.code = data?.code;
    error.fallbackDir = data?.fallbackDir;
    error.currentFolder = data?.currentFolder;
    throw error;
  }
  return data;
}
async function apiSoft(path, options, fallback) {
  try {
    return await api(path, options);
  } catch {
    return fallback;
  }
}
async function fetchJson(path) {
  const response = await fetch(API + path);
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  const text = await response.text();
  return JSON.parse(text);
}
var clamp = (value, min, max) => Math.min(max, Math.max(min, value));
var countChars = (text) => Array.from(String(text == null ? "" : text)).length;
var fmtDuration = (seconds, padded = false) => {
  const total = Math.max(0, Math.round(Number(seconds) || 0));
  const hours = Math.floor(total / 3600);
  const mins = Math.floor(total % 3600 / 60);
  const secs = total % 60;
  if (padded || hours > 0) {
    return `${String(hours).padStart(2, "0")}:${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
  }
  return `${mins}:${String(secs).padStart(2, "0")}`;
};
var fmtSpoken = (seconds) => {
  const total = Math.max(0, Math.round(Number(seconds) || 0));
  const mins = Math.floor(total / 60);
  const secs = total % 60;
  if (!mins) return `${secs} 秒`;
  return `${mins} 分 ${String(secs).padStart(2, "0")} 秒`;
};
var fmtSize = (bytes) => {
  const value = Number(bytes) || 0;
  if (!value) return "\u2014";
  if (value > 1024 * 1024 * 1024) return `${(value / 1024 / 1024 / 1024).toFixed(2)} GB`;
  return `${(value / 1024 / 1024).toFixed(1)} MB`;
};
var maskBand = (subtitle) => {
  const sub = subtitle || {};
  const requested = sub.maskRegion === "custom" || MASK_REGION_PRESETS[sub.maskRegion] ? sub.maskRegion : "auto";
  const insetX = clamp(Number(sub.maskInsetX) || 0.06, 0, 0.2);
  if (requested === "custom") {
    return {
      region: "custom",
      top: clamp(Number(sub.maskTop) || 0.6, MASK_TOP_RANGE[0], MASK_TOP_RANGE[1]),
      height: clamp(Number(sub.maskHeight) || 0.22, MASK_HEIGHT_RANGE[0], MASK_HEIGHT_RANGE[1]),
      insetX
    };
  }
  return { region: requested, ...MASK_REGION_PRESETS[requested], insetX };
};
var maskRegionHint = (subtitle) => {
  const sub = subtitle || {};
  if (sub.maskRegion === "lower") return "固定模糊下方字幕区域（约 72%\u201382% 高度），左右至少留白 3%";
  if (sub.maskRegion === "custom") return `按手动指定的 ${maskRangeText(sub)} 整片打码，左右至少留白 3%`;
  return "自动定位原字幕文字，只对有字幕的画面精准模糊，不糊整行背景";
};
var thumbUrl = (path, t = 0.5) => `${API}/thumb?path=${encodeURIComponent(path || "")}&t=${t}`;
var mediaUrl = (url) => !url ? "" : url.startsWith("http") || url.startsWith("/") ? url : `${API}/media?path=${encodeURIComponent(url)}`;
var artifactUrl = (id, path) => `${API}/projects/${encodeURIComponent(id)}/artifact/${String(path).split("/").map(encodeURIComponent).join("/")}`;
function BgmLibrary({ value, onPick }) {
  const [items, setItems] = React.useState([]);
  const [dirs, setDirs] = React.useState([]);
  const [loading, setLoading] = React.useState(true);
  const [error, setError] = React.useState("");
  const [keyword, setKeyword] = React.useState("");
  const [playing, setPlaying] = React.useState("");
  React.useEffect(() => {
    let alive = true;
    const apply = (data) => {
      if (!alive) return;
      setItems(Array.isArray(data?.items) ? data.items : []);
      setDirs(Array.isArray(data?.dirs) ? data.dirs : []);
      setError("");
    };
    api("/bgm/library").then(apply).catch(
      () => fetch(`${API}/app/bgm-library.json`).then((response) => response.ok ? response.json() : Promise.reject(new Error("曲库索引不可用"))).then(apply)
    ).catch((err) => {
      if (alive) setError(err?.message || String(err));
    }).finally(() => {
      if (alive) setLoading(false);
    });
    return () => {
      alive = false;
    };
  }, []);
  const list = React.useMemo(() => {
    const text = keyword.trim().toLowerCase();
    if (!text) return items;
    return items.filter((item) => String(item.name || "").toLowerCase().includes(text));
  }, [items, keyword]);
  const toggle = (item) => {
    const url = mediaUrl(item.path);
    setPlaying((current) => current === url ? "" : url);
  };
  return React.createElement("div", { className: "bgmlib" }, React.createElement("div", { className: "inlinerow", style: { marginTop: 12 } }, React.createElement(
    "input",
    {
      className: "ti grow",
      placeholder: "搜索曲名\u2026",
      value: keyword,
      onChange: (event) => setKeyword(event.target.value)
    }
  ), React.createElement("span", { className: "statechip" }, loading ? "加载中" : `${list.length} / ${items.length}`)), error ? React.createElement("div", { className: "inlinewarn" }, "曲库读取失败：", error) : null, React.createElement("div", { className: "bgmlist" }, list.map((item) => {
    const active = value === item.path;
    const isPlaying = playing === mediaUrl(item.path);
    return React.createElement("div", { key: item.path, className: "bgmrow" + (active ? " on" : "") }, React.createElement(
      "button",
      {
        type: "button",
        className: "mini bgmplay",
        title: isPlaying ? "停止试听" : "试听",
        onClick: () => toggle(item)
      },
      isPlaying ? "\u25A0" : "\u25B6"
    ), React.createElement(
      "button",
      {
        type: "button",
        className: "bgmname",
        title: item.path,
        onClick: () => onPick(item.path)
      },
      item.name
    ), React.createElement("span", { className: "bgmsize" }, ((item.size || 0) / 1048576).toFixed(1), " MB"), active ? React.createElement("span", { className: "statechip on" }, "已选") : null);
  }), !loading && !list.length ? React.createElement("div", { className: "bgmempty" }, items.length ? "没有匹配的曲目" : "曲库为空") : null), playing ? React.createElement(
    "audio",
    {
      key: playing,
      className: "audiobar",
      controls: true,
      autoPlay: true,
      src: playing,
      onEnded: () => setPlaying("")
    }
  ) : null, React.createElement("div", { className: "notes" }, React.createElement("p", null, "内置曲库：", React.createElement("code", null, dirs[0] || "")), React.createElement("p", null, "自定义目录：", React.createElement("code", null, dirs[1] || ""), "（放入 mp3 后重新打开本页即刷新）")));
}
var withDefaults = (incoming) => {
  const source = { ...incoming && typeof incoming === "object" ? incoming : {} };
  const legacyDuck = source.ducking;
  delete source.ducking;
  const subtitle = { ...DEFAULT_CONFIG.subtitle, ...source.subtitle || {} };
  subtitle.maskOriginal = !!subtitle.maskOriginal;
  subtitle.maskMode = subtitle.maskMode === "mosaic" ? "mosaic" : "blur";
  subtitle.maskRegion = subtitle.maskRegion === "custom" || MASK_REGION_PRESETS[subtitle.maskRegion] ? subtitle.maskRegion : "auto";
  subtitle.maskTop = clamp(Number(subtitle.maskTop) || DEFAULT_CONFIG.subtitle.maskTop, MASK_TOP_RANGE[0], MASK_TOP_RANGE[1]);
  subtitle.maskHeight = clamp(Number(subtitle.maskHeight) || DEFAULT_CONFIG.subtitle.maskHeight, MASK_HEIGHT_RANGE[0], MASK_HEIGHT_RANGE[1]);
  subtitle.maskInsetX = clamp(Number(subtitle.maskInsetX) || DEFAULT_CONFIG.subtitle.maskInsetX, 0, 0.2);
  const merged = {
    ...DEFAULT_CONFIG,
    ...source,
    subtitle
  };
  const wsNorm = normalizeWritingStyle(merged.writingStyle);
  const csNorm = normalizeCopyStyle(merged.copyStyle);
  merged.writingStyle = wsNorm.value;
  merged.copyStyle = csNorm.value;
  merged._legacyWritingStyle = wsNorm.legacyFrom;
  merged._legacyCopyStyle = csNorm.legacyFrom;
  const resolvedOpening = normalizeOpeningMode(source.openingMode !== undefined ? source : (source.hotOpening !== undefined || source.videoBurstStart !== undefined ? source : merged));
  merged.openingMode = resolvedOpening;
  merged.hotOpening = resolvedOpening === "highlight_flashback";
  if (typeof merged.bgmDuck !== "boolean") merged.bgmDuck = legacyDuck !== false;
  if (typeof merged.bgmSkipHook !== "boolean") merged.bgmSkipHook = true;
  if (!Number.isFinite(Number(merged.openByRelationLines))) merged.openByRelationLines = 0;
  return merged;
};
var normalizeTemplateBgm = (bgm) => {
  if (!bgm || typeof bgm !== "object") return null;
  const patch = {};
  const mode = bgm.mode ?? bgm.bgmMode;
  const preset = bgm.preset ?? bgm.bgmPreset;
  const volume = bgm.volume ?? bgm.bgmVolume;
  if (mode) patch.bgmMode = mode;
  if (preset) patch.bgmPreset = preset;
  if (typeof volume === "number" && Number.isFinite(volume)) patch.bgmVolume = volume;
  return Object.keys(patch).length ? patch : null;
};
var readTab = () => {
  const raw = String(window.location.hash || "").replace(/^#/, "");
  const query = new URLSearchParams(String(window.location.search || ""));
  const candidate = raw || query.get("tab") || "";
  if (["voice", "subtitle", "bgm"].includes(candidate)) return "basic";
  return TABS.some(([id]) => id === candidate) ? candidate : "materials";
};
var readBasicSub = () => {
  const raw = String(window.location.hash || "").replace(/^#/, "");
  const query = new URLSearchParams(String(window.location.search || ""));
  const candidate = raw || query.get("tab") || "";
  return ["voice", "subtitle", "bgm"].includes(candidate) ? candidate : "style";
};
var loadCustomTemplates = () => {
  try {
    const parsed = JSON.parse(window.localStorage.getItem(CUSTOM_TEMPLATES_KEY) || "[]");
    return Array.isArray(parsed) ? parsed.filter((item) => item && item.id && item.name) : [];
  } catch {
    return [];
  }
};
var normalizeMaterials = (list) => (Array.isArray(list) ? list : []).filter((item) => item && item.path).map((item) => ({
  path: String(item.path),
  name: item.name || String(item.path).split(/[\\/]/).pop() || "素材",
  size: Number(item.size) || 0,
  duration: Number(item.duration) || 0,
  width: Number(item.width) || 0,
  height: Number(item.height) || 0,
  codec: item.codec || "",
  hasAudio: item.hasAudio !== false,
  thumb: item.thumb || ""
}));
var Chevron = () => React.createElement("span", { className: "chev", "aria-hidden": "true" }, React.createElement("svg", { width: "9", height: "6", viewBox: "0 0 9 6", fill: "none" }, React.createElement("path", { d: "M1 1l3.5 3.5L8 1", stroke: "currentColor", strokeWidth: "1.2", strokeLinecap: "round", strokeLinejoin: "round" })));
var toOptions = (options) => (options || []).map((item) => {
  if (Array.isArray(item)) return { value: item[0], label: item[1] ?? item[0] };
  if (item && typeof item === "object") return { value: item.value, label: item.label ?? item.value };
  return { value: item, label: item };
});
function Select({ value, options, onChange, ariaLabel, className = "" }) {
  return React.createElement("span", { className: `sel ${className}` }, React.createElement("select", { value, "aria-label": ariaLabel, onChange: (event) => onChange(event.target.value) }, toOptions(options).map((option) => React.createElement("option", { key: String(option.value), value: option.value }, option.label))), React.createElement(Chevron, null));
}
function Switch({ on, onChange, label }) {
  return React.createElement(
    "button",
    {
      type: "button",
      className: `switch ${on ? "on" : ""}`,
      "aria-pressed": on ? "true" : "false",
      "aria-label": label,
      onClick: () => onChange(!on)
    },
    React.createElement("i", null)
  );
}
function Seg({ value, options, onChange, className = "" }) {
  return React.createElement("div", { className: `seg ${className}` }, toOptions(options).map((option) => React.createElement(
    "button",
    {
      type: "button",
      key: String(option.value),
      className: String(value) === String(option.value) ? "on" : "",
      onClick: () => onChange(option.value)
    },
    option.label
  )));
}
function SectionTitle({ children, className = "" }) {
  return React.createElement("div", { className: `sectitle ${className}` }, children);
}
function Range({ value, min, max, step, onChange, suffix = "" }) {
  return React.createElement("div", { className: "range" }, React.createElement(
    "input",
    {
      type: "range",
      min,
      max,
      step,
      value,
      onChange: (event) => onChange(Number(event.target.value))
    }
  ), React.createElement("span", { className: "rangeval" }, typeof value === "number" ? Number(value.toFixed(2)) : value, suffix));
}
function InfoIcon() {
  return React.createElement("span", { className: "infoicon", "aria-hidden": "true" }, "i");
}
function MaterialCard({ item, label, active, onRemove, onSelect }) {
  const [broken, setBroken] = React.useState(false);
  React.useEffect(() => {
    setBroken(false);
  }, [item.path]);
  return React.createElement("div", { className: `mcard ${active ? "sel" : ""}`, onClick: () => onSelect(item.path), title: item.path }, React.createElement("div", { className: "mthumb" }, broken || !item.path ? React.createElement("div", { className: "mph" }) : React.createElement(
    "img",
    {
      src: thumbUrl(item.path),
      alt: item.name,
      loading: "lazy",
      onError: () => setBroken(true)
    }
  ), React.createElement(
    "button",
    {
      type: "button",
      className: "mdel",
      "aria-label": "移除素材",
      onClick: (event) => {
        event.stopPropagation();
        onRemove(item.path);
      }
    },
    "\u2715"
  ), React.createElement("span", { className: "mdur" }, fmtDuration(item.duration, true))), React.createElement("div", { className: "mlabel" }, label));
}
var SKILL_RATE = 4.5;
var SKILL_RATIO = 0.08;
var EPISODE_TIERS = [
  [3, 120],
  [6, 180],
  [10, 300],
  [15, 360],
  [20, 420],
  [25, 420],
  [30, 480],
  [40, 600],
  [55, 660],
  [70, 780],
  [90, 900],
  [110, 960],
  [1e6, 1200]
];
function planForEpisodes(count) {
  const n = Number(count) || 0;
  if (!n) return null;
  const film = (EPISODE_TIERS.find(([limit]) => n <= limit) || EPISODE_TIERS[EPISODE_TIERS.length - 1])[1];
  const narration = film * (1 - SKILL_RATIO);
  const chars = Math.round(narration * SKILL_RATE);
  let template = "结果前置 \u2192 立冲突 \u2192 铺垫(物证) \u2192 反转 \u2192 断供 \u2192 双线对照 \u2192 代价 \u2192 回收物证 \u2192 留白";
  if (film <= 60) template = "结果前置 \u2192 冲突 \u2192 反转（单点爆）";
  else if (film <= 180) template = "结果前置 \u2192 起因 \u2192 冲突升级 \u2192 反转 \u2192 留白";
  else if (film <= 420) template = "结果前置 \u2192 立冲突 \u2192 铺垫(物证) \u2192 反转 \u2192 断供/决裂 \u2192 代价 \u2192 留白";
  return {
    episodes: n,
    seconds: film,
    // 成片秒数
    narration: Math.round(narration),
    chars,
    ratio: SKILL_RATIO,
    clipSeconds: Math.round(film * SKILL_RATIO),
    template,
    parts: Math.max(1, Math.ceil(chars / 4200)),
    label: `${Math.floor(film / 60)} 分 ${String(film % 60).padStart(2, "0")} 秒`
  };
}
function RecutPage(props) {
  const Page = window.__AIV_RECUT_PAGE__ && window.__AIV_RECUT_PAGE__.RecutPage;
  if (Page) return React.createElement(Page, { ...props, React: React, api });
  return React.createElement("div", { className: "pane-card" },
    React.createElement("div", { className: "vs-title" }, "原片混剪"),
    React.createElement("div", { className: "hint" }, "原片混剪模块未加载：请确认 dist/recut-page.js 已存在，然后重载界面。"));
}
function App() {
  const [boot, setBoot] = React.useState(null);
  const [models, setModels] = React.useState([]);
  const [modelCatalog, setModelCatalog] = React.useState(null);
  const [charsPerPoint, setCharsPerPoint] = React.useState(300);
  const [templates, setTemplates] = React.useState(TEMPLATES);
  const [projects, setProjects] = React.useState([]);
  const [project, setProject] = React.useState(null);
  const projectLoadSeq = React.useRef(0);
  const [materials, setMaterials] = React.useState([]);
  const [config, setConfig] = React.useState(DEFAULT_CONFIG);
  const [tab, setTab] = React.useState(readTab);
  const [basicSub, setBasicSub] = React.useState(readBasicSub);
  const [status, setStatus] = React.useState(null);
  const [script, setScript] = React.useState(null);
  const [publish, setPublish] = React.useState(null);
  const [fallbackText, setFallbackText] = React.useState("");
  const [banner, setBanner] = React.useState("");
  const [toast, setToast] = React.useState("");
  const [busy, setBusy] = React.useState("");
  const [collapsed, setCollapsed] = React.useState(false);
  const [dir, setDir] = React.useState("");
  const [selPath, setSelPath] = React.useState("");
  const [ttsUrl, setTtsUrl] = React.useState("");
  const [ttsMsg, setTtsMsg] = React.useState("");
  const [bgmUrl, setBgmUrl] = React.useState("");
  const [bgmMsg, setBgmMsg] = React.useState("");
  const [customTemplates, setCustomTemplates] = React.useState(loadCustomTemplates);
  const [templateHint, setTemplateHint] = React.useState(false);
  const [newProjectOpen, setNewProjectOpen] = React.useState(false);
  const [newProjectName, setNewProjectName] = React.useState("");
  const [newProjectBusy, setNewProjectBusy] = React.useState(false);
  const [newProjectError, setNewProjectError] = React.useState("");
  const touched = React.useRef(false);
  const set = React.useCallback((patch) => setConfig((prev) => ({ ...prev, ...patch })), []);
  const setSub = React.useCallback(
    (patch) => setConfig((prev) => ({ ...prev, subtitle: { ...prev.subtitle, ...patch } })),
    []
  );
  const toggleMaskOriginal = React.useCallback((value) => {
    setConfig((prev) => {
      const subtitle = { ...prev.subtitle, maskOriginal: !!value };
      if (value && subtitle.position === "bottom") subtitle.position = "mask";
      if (!value && subtitle.position === "mask") subtitle.position = "bottom";
      return { ...prev, subtitle };
    });
  }, []);
  const fail = React.useCallback((message) => {
    setBanner(String(message || "请求失败"));
  }, []);
  const notify = React.useCallback((message) => {
    setToast(String(message || ""));
  }, []);
  React.useEffect(() => {
    if (!banner) return void 0;
    const timer = setTimeout(() => setBanner(""), 12e3);
    return () => clearTimeout(timer);
  }, [banner]);
  React.useEffect(() => {
    if (!toast) return void 0;
    const timer = setTimeout(() => setToast(""), 2600);
    return () => clearTimeout(timer);
  }, [toast]);
  React.useEffect(() => {
    const onHash = () => { setTab(readTab()); setBasicSub(readBasicSub()); };
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);
  const reloadModels = React.useCallback(async () => {
    const modelData = await apiSoft("/models", void 0, null);
    if (modelData) {
      const list = Array.isArray(modelData.models) ? modelData.models : Array.isArray(modelData.data) ? modelData.data : [];
      setModels(list.filter((item) => item && (item.id || item.name)));
      if (modelData.catalog) {
        setModelCatalog({
          catalog: modelData.catalog,
          defaults: modelData.defaults || {},
          configured: modelData.configured,
          warning: modelData.gatewayError,
          allowLocalCli: Boolean(modelData.allowLocalCli),
          cliProviders: Array.isArray(modelData.cliProviders) ? modelData.cliProviders : []
        });
      }
      const tiers = Array.isArray(modelData.tiers) ? modelData.tiers : [];
      const tier = tiers.find((item) => item && Number(item.charsPerPoint) > 0);
      if (tier) setCharsPerPoint(Number(tier.charsPerPoint));
    }
    return modelData;
  }, []);
  React.useEffect(() => {
    let alive = true;
    (async () => {
      const state = await api("/state").catch((error) => {
        if (alive) fail("Host 未就绪：" + error.message);
        return null;
      });
      if (!alive) return;
      if (state) setBoot(state);
      await reloadModels();
      if (!alive) return;
      const templateData = await apiSoft("/templates", void 0, null);
      if (alive && templateData && Array.isArray(templateData.templates) && templateData.templates.length) {
        setTemplates(
          TEMPLATES.map((base) => {
            const remote = templateData.templates.find((item) => item && item.id === base.id);
            return remote ? { ...base, ...remote, subtitle: remote.subtitle || base.subtitle, bgm: remote.bgm || base.bgm } : base;
          })
        );
      }
      const projectData = await apiSoft("/projects", void 0, null);
      if (alive && projectData && Array.isArray(projectData.projects)) setProjects(projectData.projects);
    })();
    return () => {
      alive = false;
    };
  }, [fail]);
  const totalDuration = React.useMemo(
    () => materials.reduce((sum, item) => sum + (Number(item.duration) || 0), 0),
    [materials]
  );
  const running = !!status && RUN_PHASES.has(status.phase);
  const selectedMaterial = React.useMemo(() => materials.find((item) => item.path === selPath) || null, [materials, selPath]);
  const tagText = React.useMemo(
    () => `#${STYLE_TAG[config.writingStyle] || "短剧"}#${config.copyStyle}`,
    [config.writingStyle, config.copyStyle]
  );
  const quality = QUALITY[config.indexQuality] || QUALITY.normal;
  const autoChars = clamp(Math.round(totalDuration * 0.75), 600, 15e3);
  const estimate = React.useMemo(() => {
    const minutes = totalDuration / 60;
    const indexPoints = minutes > 0 ? Math.ceil(minutes * quality.ppm) : 0;
    const custom = config.sourceMode === "custom";
    const chars = custom ? countChars(config.customScript) : Number(config.targetChars) > 0 ? Number(config.targetChars) : autoChars;
    const unitChars = TEXT_MODEL_UNIT[config.textModelId] || charsPerPoint || 300;
    const scriptPoints = custom ? 0 : Math.ceil(chars / unitChars) * (config.highQuality ? 2 : 1);
    const matchPoints = chars > 0 ? Math.ceil(chars / 200) * 3 : 0;
    return {
      minutes,
      chars,
      indexPoints,
      scriptPoints,
      matchPoints,
      total: indexPoints + scriptPoints + matchPoints
    };
  }, [totalDuration, quality.ppm, config.sourceMode, config.customScript, config.targetChars, config.highQuality, autoChars]);
  const openArtifacts = React.useMemo(() => {
    const list = Array.isArray(status?.artifacts) ? status.artifacts : Array.isArray(project?.artifacts) ? project.artifacts : [];
    return list.map((item) => typeof item === "string" ? { path: item, name: item.split("/").pop() } : item).filter((item) => item && item.path);
  }, [status, project]);
  const videoArtifact = React.useMemo(
    () => openArtifacts.find((item) => /\.mp4$/i.test(item.path) || item.kind === "video") || null,
    [openArtifacts]
  );
  const loadArtifacts = React.useCallback(async (id) => {
    if (!id) return;
    const detail = await apiSoft(`/projects/${id}`, void 0, null);
    if (detail?.project) setProject((prev) => prev && prev.id === id ? { ...prev, ...detail.project } : prev);
    const reviewScript = await apiSoft(`/projects/${id}/script`, void 0, null);
    const loadedScript = (reviewScript && Array.isArray(reviewScript.lines) && reviewScript.lines.length ? reviewScript : null) || await fetchJson(`/projects/${id}/artifact/output/script.json`).catch(() => null);
    if (loadedScript) setScript(loadedScript);
    const loadedPublish = await fetchJson(`/projects/${id}/artifact/output/publish.json`).catch(() => null) || await fetchJson(`/projects/${id}/publish`).catch(() => null);
    if (loadedPublish && loadedPublish.title) setPublish(loadedPublish);
  }, []);
  React.useEffect(() => {
    const id = project?.id;
    if (!id || !running) return void 0;
    let stopped = false;
    const tick = async () => {
      const data = await apiSoft(`/projects/${id}/status`, void 0, null);
      if (stopped || !data?.state) return;
      setStatus(data.state);
      const phase = data.state.phase;
      if (phase === "done" || phase === "plan" || phase === "failed") {
        if (phase !== "failed") void loadArtifacts(id);
        const list = await apiSoft("/projects", void 0, null);
        if (!stopped && list && Array.isArray(list.projects)) setProjects(list.projects);
      }
    };
    const timer = setInterval(tick, 1500);
    tick();
    return () => {
      stopped = true;
      clearInterval(timer);
    };
  }, [project?.id, running, loadArtifacts]);
  React.useEffect(() => {
    if (!project?.id) return void 0;
    if (!touched.current) {
      touched.current = true;
      return void 0;
    }
    const id = project.id;
    const timer = setTimeout(() => {
      api(`/projects/${id}/update`, {
        method: "POST",
        body: JSON.stringify({ config, materials })
      }).catch(() => {
      });
    }, 700);
    return () => clearTimeout(timer);
  }, [config, materials, project?.id]);
  const goTab = (id) => {
    const isSub = ["voice", "subtitle", "bgm"].includes(id);
    if (isSub) setBasicSub(id);
    else if (id === "basic") setBasicSub("style");
    setTab(isSub ? "basic" : id);
    try {
      window.history.replaceState(null, "", `#${id}`);
    } catch {
    }
  };
  const projectName = () => {
    const title = String(config.title || "").trim();
    if (title) return title;
    if (project?.name && (config.fanqieMeta?.source === "fanqie_kol" || config.episodeSelection != null)) return project.name;
    const stamp = (new Date()).toLocaleString("zh-CN", { hour12: false }).replace(/[^\d]/g, "").slice(4, 12);
    return `AI解说-${stamp}`;
  };
  const materialRoot = () => boot?.sourceDir || taskSource || "";
  const chooseFolderDialog = async (options) => {
    const opts = options || {};
    try {
      const data = await api("/choose-folder", {
        method: "POST",
        body: JSON.stringify({
          initial: opts.initial || "",
          defaultDir: opts.defaultDir || "",
          description: opts.description || "选择文件夹"
        })
      });
      return data && data.path ? String(data.path) : "";
    } catch (error) {
      fail("目录选择不可用：" + error.message + "（Host 未提供 /choose-folder）");
      return "";
    }
  };
  const pickMaterialFolder = async () => {
    const picked = await chooseFolderDialog({
      initial: dir || materialRoot(),
      defaultDir: materialRoot(),
      description: "选择素材文件夹（原片下的某一部短剧）"
    });
    if (!picked) return;
    setDir(picked);
    await scan(picked);
  };
  const scan = async (target) => {
    const folder = String(target == null ? dir : target).trim();
    if (!folder) {
      fail("先填写素材目录，例如 D:\\\u77ED剧素材");
      goTab("materials");
      return;
    }
    setBusy("scan");
    try {
      const data = await api("/scan", {
        method: "POST",
        body: JSON.stringify({ dir: folder, recursive: true })
      });
      const list = normalizeMaterials(data.materials);
      if (!list.length) fail("该目录下没有找到视频文件（mp4/mov/mkv/avi/wmv/flv/webm/m4v/ts）");
      else {
        setMaterials(list);
        const total = Number(data.total || list.length);
        const cap = Number(data.limit || list.length);
        if (data.truncated && total > list.length) {
          notify(`扫描到 ${list.length} 个素材（这一层共 ${total} 集，单批上限 ${cap}）\xB7 请选到具体那一部再扫`);
        } else {
          notify(`扫描到 ${list.length} 个素材 \xB7 ${fmtSpoken(list.reduce((sum, item) => sum + item.duration, 0))}`);
        }
      }
    } catch (error) {
      const message = String(error.message || error);
      if (error.code === "MATERIAL_DIR_MISSING" || message.includes("素材目录不存在")) {
        const picked = await chooseFolderDialog({
          initial: error.fallbackDir || materialRoot(), defaultDir: materialRoot(),
          description: "原目录已失效，请重新选择这部剧的原片文件夹"
        });
        if (!picked) return;
        if (picked === folder || picked === materialRoot()) return fail("请在原片目录中选择这部剧的文件夹");
        setDir(picked);
        return await scan(picked);
      }
      fail("扫描失败：" + message);
    } finally {
      setBusy("");
    }
  };
  const pickFiles = async (initial) => {
    try {
      const data = await api("/choose-files", {
        method: "POST",
        body: JSON.stringify({ initial: initial || dir || "", defaultDir: materialRoot() })
      });
      return Array.isArray(data.paths) ? data.paths : [];
    } catch (error) {
      fail("文件选择不可用：" + error.message + "（Host 未提供 /choose-files）");
      return [];
    }
  };
  const pickOneFile = async (initial, kind) => {
    try {
      const payload = {
        initial: initial || "",
        defaultDir: kind === "audio" ? "" : dir || materialRoot(),
        kind: kind || "video"
      };
      if (kind === "audio") payload.fallback = null;
      const data = await api("/choose-file", {
        method: "POST",
        body: JSON.stringify(payload)
      });
      const picked = data?.path || (Array.isArray(data?.paths) ? data.paths[0] : "");
      return picked || "";
    } catch (error) {
      fail("文件选择不可用：" + error.message + "（Host 未提供 /choose-file）");
      return "";
    }
  };
  const addFiles = async () => {
    setBusy("add");
    try {
      const paths = await pickFiles(dir);
      if (!paths.length) return;
      const added = [];
      for (const path of paths) {
        const data = await apiSoft("/scan", { method: "POST", body: JSON.stringify({ dir: path }) }, null);
        if (data && Array.isArray(data.materials)) added.push(...normalizeMaterials(data.materials));
      }
      if (!added.length) {
        fail("添加失败：无法读取所选文件（可能是 Host /scan 不支持单文件路径）");
        return;
      }
      setMaterials((prev) => {
        const map = new Map(prev.map((item) => [item.path, item]));
        added.forEach((item) => map.set(item.path, item));
        return Array.from(map.values());
      });
      notify(`已添加 ${added.length} 个素材`);
    } finally {
      setBusy("");
    }
  };
  const removeMaterial = (path) => {
    setMaterials((prev) => prev.filter((item) => item.path !== path));
    setSelPath((prev) => prev === path ? "" : prev);
  };
  const chooseExportDir = async () => {
    const picked = await chooseFolderDialog({
      initial: config.exportDir || "",
      defaultDir: boot?.outputDir || "",
      description: "选择成片导出文件夹"
    });
    if (picked) {
      set({ exportDir: picked });
      notify("导出路径已更新");
    } else {
      notify("未选择导出路径");
    }
  };
  const ensureProject = async (nameOverride) => {
    const name = nameOverride || projectName();
    if (project?.id) {
      const data2 = await api(`/projects/${project.id}/update`, {
        method: "POST",
        body: JSON.stringify({ name, config, materials })
      });
      if (data2?.project) setProject((prev) => ({ ...prev, ...data2.project }));
      return { ...project, name };
    }
    const data = await api("/projects", {
      method: "POST",
      body: JSON.stringify({ name, config: { ...config, title: config.title || name }, materials })
    });
    const created = data.project;
    setProject(created);
    setProjects((prev) => [
      { id: created.id, name: created.name, materials: materials.length, status: "created", updatedAt: created.updatedAt },
      ...prev.filter((item) => item.id !== created.id)
    ]);
    return created;
  };
  const openProject = async (id) => {
    if (!id) return;
    const ticket = ++projectLoadSeq.current;
    setBusy("open");
    try {
      const data = await api(`/projects/${id}`);
      if (ticket !== projectLoadSeq.current) return;
      const next = data.project || null;
      setProject(next);
      const firstFile = String(next?.materials?.[0]?.path || "");
      const fallbackFolder = firstFile.slice(0, Math.max(firstFile.lastIndexOf("/"), firstFile.lastIndexOf("\\"), 0));
      setDir(next?.config?.sourceDir || fallbackFolder || materialRoot());
      setMaterials(normalizeMaterials(next?.materials));
      setConfig(withDefaults(next?.config));
      setScript(null);
      setSelPath("");
      touched.current = false;
      const live = data.job && data.job.phase && data.job.phase !== "idle" ? data.job : null;
      const saved = live ? null : await apiSoft(`/projects/${id}/status`, void 0, null);
      const restored = live || (saved && saved.state ? saved.state : data.job || null);
      if (ticket !== projectLoadSeq.current) return;
      setStatus(restored);
      await loadArtifacts(id);
      notify(`已打开项目：${next?.name || id}`);
      return next && { id: next.id, ticket, sourceDir: next.config?.sourceDir || "" };
    } catch (error) {
      fail("打开项目失败：" + error.message);
    } finally {
      if (ticket === projectLoadSeq.current) setBusy("");
    }
  };
  // Tasks may create a project outside the local file importer. Keep the active
  // project and the switcher in sync before sending the user to the next step.
  const onProjectReady = async (id) => {
    if (!id || running) throw new Error("请先等待当前任务完成，再打开新项目");
    const data = await api("/projects");
    if (Array.isArray(data?.projects)) setProjects(data.projects);
    const active = await openProject(id);
    if (!active || active.id !== id || active.ticket !== projectLoadSeq.current) return false;
    goTab("basic");
    return true;
  };
  const newProject = () => {
    ++projectLoadSeq.current;
    setProject(null);
    setStatus(null);
    setScript(null);
    setSelPath("");
    setConfig((prev) => withDefaults({ ...DEFAULT_CONFIG, title: "", model: prev.model }));
    notify("已切换为新建项目");
  };
  const openNewProjectDialog = () => {
    setNewProjectName("");
    setNewProjectError("");
    setNewProjectOpen(true);
  };
  const closeNewProjectDialog = () => {
    if (newProjectBusy) return;
    setNewProjectOpen(false);
    setNewProjectError("");
  };
  const createManualProject = async () => {
    const name = String(newProjectName || "").trim();
    if (!name) {
      setNewProjectError("请输入项目名称");
      return;
    }
    if (newProjectBusy) return;
    setNewProjectBusy(true);
    setNewProjectError("");
    try {
      const sourceDir = String(dir || config.sourceDir || "").trim();
      const nextConfig = { ...config, title: name, sourceDir };
      const data = await api("/projects", {
        method: "POST",
        body: JSON.stringify({ name, config: nextConfig, materials })
      });
      const created = data && data.project;
      if (!created || !created.id) throw new Error("服务端未返回项目");
      ++projectLoadSeq.current;
      touched.current = false;
      setProject(created);
      setConfig(withDefaults({ ...DEFAULT_CONFIG, ...(created.config || nextConfig), title: created.name || name }));
      setMaterials(normalizeMaterials(created.materials && created.materials.length ? created.materials : materials));
      setDir(String((created.config && created.config.sourceDir) || sourceDir || ""));
      setStatus(null);
      setScript(null);
      setSelPath("");
      const list = await apiSoft("/projects", void 0, null);
      if (list && Array.isArray(list.projects)) setProjects(list.projects);
      else {
        setProjects((prev) => [
          { id: created.id, name: created.name || name, materials: (created.materials || materials || []).length, status: "created", updatedAt: created.updatedAt },
          ...prev.filter((item) => item.id !== created.id)
        ]);
      }
      setNewProjectOpen(false);
      setNewProjectName("");
      notify((data.reused ? "已打开已有项目：" : "已新建项目：") + (created.name || name));
    } catch (error) {
      setNewProjectError("新建项目失败：" + String(error.message || error));
    } finally {
      setNewProjectBusy(false);
    }
  };
  const removeProject = async () => {
    if (!project?.id) return;
    if (!window.confirm(`删除项目「${project.name}」及其全部产物？`)) return;
    try {
      await api(`/projects/${project.id}`, { method: "DELETE" });
      setProjects((prev) => prev.filter((item) => item.id !== project.id));
      setProject(null);
      setStatus(null);
      setScript(null);
      notify("项目已删除");
    } catch (error) {
      fail("删除失败：" + error.message);
    }
  };
  const cancelRun = async () => {
    if (!project?.id) return;
    try {
      await api(`/projects/${project.id}/cancel`, { method: "POST" });
      notify("已请求取消任务");
    } catch (error) {
      fail("取消失败：" + error.message);
    }
  };
  const [tasks, setTasks] = React.useState([]);
  const [taskText, setTaskText] = React.useState("");
  const [taskMsg, setTaskMsg] = React.useState("");
  const [creatorTasks, setCreatorTasks] = React.useState([]);
  const [creatorBusy, setCreatorBusy] = React.useState("");
  const [creatorMsg, setCreatorMsg] = React.useState("");
  const [creatorCoverBroken, setCreatorCoverBroken] = React.useState({});
  const [creatorKeyword, setCreatorKeyword] = React.useState("");
  const [creatorBrand, setCreatorBrand] = React.useState("");
  const [creatorKind, setCreatorKind] = React.useState("");
  const [creatorDeadlineRange, setCreatorDeadlineRange] = React.useState("");
  const [creatorSort, setCreatorSort] = React.useState("deadline");
  const [creatorPages, setCreatorPages] = React.useState(6);
  const [creatorMeta, setCreatorMeta] = React.useState(null);
  const [marketTasks, setMarketTasks] = React.useState([]);
  const [marketBusy, setMarketBusy] = React.useState("");
  const [marketMsg, setMarketMsg] = React.useState("");
  const [marketDays, setMarketDays] = React.useState(30);
  const [marketOrderBy, setMarketOrderBy] = React.useState("algorithm");
  const [marketKeyword, setMarketKeyword] = React.useState("");
  const [marketPage, setMarketPage] = React.useState(1);
  const [marketMeta, setMarketMeta] = React.useState(null);
  const [marketCoverBroken, setMarketCoverBroken] = React.useState({});
  const [marketDetail, setMarketDetail] = React.useState(null);
  const [marketNeedLogin, setMarketNeedLogin] = React.useState(false);
  const [myTasks, setMyTasks] = React.useState([]);
  const [myTasksBusy, setMyTasksBusy] = React.useState("");
  const [myTasksMsg, setMyTasksMsg] = React.useState("");
  const [myTasksStatus, setMyTasksStatus] = React.useState("in_progress");
  const [myTasksKeyword, setMyTasksKeyword] = React.useState("");
  const [myTasksCounts, setMyTasksCounts] = React.useState({ all: 0, in_progress: 0, done: 0, cancelled: 0 });
  const [myTasksSelected, setMyTasksSelected] = React.useState({});
  const [myTasksTargetDir, setMyTasksTargetDir] = React.useState("");
  const [myTasksCoverBroken, setMyTasksCoverBroken] = React.useState({});
  const [myTasksNeedLogin, setMyTasksNeedLogin] = React.useState(false);
  const [marketDetailLoading, setMarketDetailLoading] = React.useState(false);
  const [marketDetailError, setMarketDetailError] = React.useState("");
  const [marketAccepting, setMarketAccepting] = React.useState("");
  const [marketAccepted, setMarketAccepted] = React.useState({});
  const [myTaskReqBusy, setMyTaskReqBusy] = React.useState("");
  const [myTaskReqOpen, setMyTaskReqOpen] = React.useState({});
  const [taskSource, setTaskSource] = React.useState("");
  const starRoot = taskSource || boot?.sourceDir || "";
  const copyStarPath = async (path) => {
    if (await copyText(path)) notify("已复制原片目录");
    else fail("未取得剪贴板权限，请选中原片路径后按 Ctrl+C");
  };
  const pickStarMaterial = async () => {
    const picked = await chooseFolderDialog({
      initial: starRoot, defaultDir: starRoot, description: "在星图原片目录中选择一部剧"
    });
    if (!picked) return;
    const key = value => String(value || "").replace(/\\/g,"/").replace(/\/+$/,"").toLowerCase();
    if (key(picked) === key(starRoot)) return fail("请打开原片目录，选择其中一部剧的文件夹");
    if (project?.id && (config.fanqieMeta?.source === "fanqie_kol" || key(picked) !== key(config.sourceDir))) {
      if (!window.confirm("当前项目「" + project.name + "」已打开。要在新项目中使用所选星图原片吗？原项目会保留。")) return;
      newProject();
      setMaterials([]);
      setConfig(prev => ({...prev,sourceDir:picked}));
    }
    setDir(picked);
    goTab("materials");
    notify("已选择原片目录，点击「扫描」查看素材");
  };
  const sh = React.createElement;
  const sourcePath = (label, path, browse) => sh("div", { className: "xt-path" },
    sh("strong", null, label),
    sh("span", { className: "xt-path-text", title: path || "" }, path || "正在读取原片目录…"),
    sh("button", { type:"button", className:"linkbtn", disabled:!path, onClick: () => copyStarPath(path) }, "复制路径"),
    browse ? sh("button", { type:"button", className:"mini", disabled:!path || running,
      onClick: pickStarMaterial, title:"打开原片目录，选择已下载的剧集文件夹" }, "从原片目录选剧") : null);
  const sourceChoice = (id, title, subtitle, glyph) =>
    sh("button", { type:"button", className: "xt-choice xt-" + id, onClick:() => goTab(id), "aria-label":title },
      sh("svg", { viewBox:"0 0 24 24", width:22, height:22, fill:"none", stroke:"currentColor",
        strokeWidth:1.8, strokeLinejoin:"round", strokeLinecap:"round", "aria-hidden":true },
        sh("path", {d:glyph})),
      sh("span", null, sh("strong", null, title), sh("small", null, subtitle)),
      sh("span", { className:"xt-arrow", "aria-hidden":true }, "→"));
  const materialSources = () => sh("section", { className:"pane-card xt-sources", "aria-label":"任务素材" },
    sh("div", {className:"xt-choices"},
      sourceChoice("tasks", "星图获取素材", "打开巨量星图，粘贴接单信息并导入原片", "M12 3l2.7 5.7L21 9.5l-4.5 4.4 1.1 6.3L12 17.3l-5.6 2.9 1.1-6.3L3 9.5l6.3-.8z"),
      sourceChoice("fanqie", "番茄达人中心 · 别名推广", "红果短剧和红果漫剧的选剧与推广", "M4 4h16v16H4z M4 9h16 M9 4L6 9 M15 4l-3 5 M11 12l4 2.5-4 2.5z")),
    sourcePath("星图原片目录", starRoot, true));
  const fanqieDetails = () => {
    const meta = config?.fanqieMeta;
    if (!project?.id || meta?.source !== "fanqie_kol") return null;
    const alias = String(meta.aliasName || "").trim();
    const verified = alias && meta.authorized && meta.aliasStatus === "approved";
    const channels = Array.isArray(meta.channels) ? meta.channels.filter(Boolean).join("、") : "";
    return sh("section", {className:"pane-card xt-summary", "aria-label":"番茄项目来源"},
      sh("div",{className:"xt-heading"},
        sh("strong",null, meta.contentTypeLabel || "番茄达人中心", meta.dramaTitle ? " · " + meta.dramaTitle : ""),
        meta.episodeRange ? sh("span",null,"选集 " + meta.episodeRange) : null,
        sh("button",{type:"button",className:"linkbtn",onClick:() => goTab("fanqie")},"查看番茄任务")),
      sh("div",{className:"xt-actions"},
        sh("span",null,verified ? "核准别名 · " + alias : "别名待核对"),
        sh("span",null,meta.publishTypeConfirmed && meta.publishType ? meta.publishType : "发文类型待核对"),
        channels ? sh("span",null,"推广渠道 · " + channels) : null),
      meta.downloadDir ? sourcePath("番茄素材目录",meta.downloadDir,false) : null);
  };
  const fanqieContent = () => {
    const page = window.__AIV_FANQIE_PAGE__?.FanqiePage;
    if (page) return sh(page, {
      React:React, api, notify, fail, project, projects, running,
      goTab, openProject, onProjectReady, sourceDir:starRoot
    });
    return sh("section", { className: "pane-card" },
      sh("h2", {className:"vs-title"}, "番茄达人中心 · 别名推广"),
      sh("p", {role:"status"}, "番茄取材模块尚未加载。你可以先打开官方内容库，或在模块安装后重载界面。"),
      sh("div", {className:"inlinerow"},
        sh("a", {className:"fbtn primary", href:"https://kol.fanqieopen.com/page/content?tab_type=6&top_tab_genre=-1&key=107&genre=205", target:"_blank", rel:"noopener noreferrer"}, "打开番茄内容库"),
        sh("button", {type:"button", className:"fbtn ghost", onClick:hardReload}, "重载界面"),
        sh("button", {type:"button", className:"linkbtn", onClick:()=>goTab("materials")}, "返回导入素材")));
  };
  (0,React.useEffect)(() => {
    if (["tasks","fanqie","materials"].includes(tab)) {
      const pane = document.querySelector(".tabpane");
      if (pane) pane.scrollTop = 0;
    }
  }, [tab]);
  const loadTasks = async () => {
    try {
      const data = await api("/tasks");
      setTasks(Array.isArray(data.tasks) ? data.tasks : []);
      if (data.sourceDir) {
        setTaskSource(data.sourceDir);
        setDir((prev) => prev || data.sourceDir);
      }
    } catch (error) {
      setTaskMsg("任务列表读取失败：" + error.message);
    }
  };
  React.useEffect(() => {
    if (boot?.sourceDir) setDir((prev) => prev || boot.sourceDir);
  }, [boot]);
  React.useEffect(() => {
    void loadTasks();
  }, []);
  const loadCreatorTasks = async (pagesOverride) => {
    if (creatorBusy) return;
    const pages = Math.max(1, Math.min(15, Number(pagesOverride || creatorPages) || 6));
    setCreatorBusy("loading");
    setCreatorMsg(`正在打开抖音创作者中心读取可接短剧（读取 ${pages} 页，会弹出可见浏览器，约 ${pages <= 3 ? "15–30" : pages <= 6 ? "25–45" : "40–70"} 秒）…`);
    try {
      const data = await api("/tasks/creator-list", { method: "POST", body: JSON.stringify({ maxPages: pages }), timeoutMs: 240000 });
      const list = Array.isArray(data.tasks) ? data.tasks : [];
      setCreatorTasks(list);
      setCreatorMeta({ fetched: data.fetched || list.length, pages: data.pages || pages, totalReported: data.totalReported || 0 });
      setCreatorKeyword("");
      setCreatorBrand("");
      setCreatorKind("");
      setCreatorDeadlineRange("");
      setCreatorSort("deadline");
      setCreatorMsg(`已读取 ${data.fetched || list.length} 个任务，筛出可接短剧 ${list.length} 个` + (data.totalReported ? `；平台可投稿任务总数 ${data.totalReported}` : "") + "。可按剧名搜索、按品牌/类型/截止时间筛选和排序，选好后点「接单」会再次确认授权协议。");
    } catch (error) {
      setCreatorMsg("读取可接短剧失败：" + error.message);
    } finally {
      setCreatorBusy("");
    }
  };
  const acceptCreatorTask = async (item) => {
    if (!item || creatorBusy) return;
    const deadlineText = item.deadlineAt || item.deadline || "以任务页面为准";
    const ok = window.confirm(`确认用抖音主号接取该短剧任务？\n\n任务：${item.title}\n品牌：${item.brand || "—"}\n投稿截止：${deadlineText}\n\n点击「确定」即同意平台《任务内容授权确认函》（授权客户使用你投稿的视频进行广告投放，授权期间不可撤回），并需在截止前上传投稿视频。`);
    if (!ok) return;
    setCreatorBusy("accept:" + item.taskId);
    setCreatorMsg(`正在接单「${item.title}」（会弹出可见浏览器并自动点确认，约 20–40 秒）…`);
    try {
      const data = await api("/tasks/creator-accept", { method: "POST", body: JSON.stringify({ taskId: item.taskId, title: item.title }), timeoutMs: 200000 });
      const task = data.task || {};
      const deadlineValue = task.deadlineAt || task.deadline || item.deadlineAt || item.deadline || "";
      const msg = data.warning || `已接单并加入任务：${task.title || item.title}${task.shareUrl ? "（已自动填入素材网盘链接）" : "（未识别到网盘链接，可手动粘贴）"}${deadlineValue ? " · 投稿截止 " + deadlineValue : ""}`;
      setCreatorMsg(msg);
      notify(msg);
      if (task.title || task.shareUrl) {
        setTaskText([task.title || item.title, deadlineValue ? "投稿截止：" + deadlineValue : "", task.shareUrl || ""].filter(Boolean).join("\n"));
      }
      setCreatorTasks((prev) => prev.filter((x) => x.taskId !== item.taskId));
      await loadTasks();
    } catch (error) {
      setCreatorMsg("接单失败：" + error.message);
      fail("接单失败：" + error.message);
    } finally {
      setCreatorBusy("");
    }
  };
  const creatorKindOf = (item) => /漫剧/.test(String(item?.title || "")) ? "漫剧" : "短剧";
  const creatorBrandOptions = (() => {
    const counts = new Map();
    for (const item of creatorTasks) {
      const brand = String(item?.brand || "未知品牌");
      counts.set(brand, (counts.get(brand) || 0) + 1);
    }
    return Array.from(counts.entries()).sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0], "zh-CN"));
  })();
  const creatorTimeMs = (value, fallbackDate, endOfDay) => {
    const raw = Number(value || 0);
    if (raw > 0) return raw < 1e12 ? raw * 1000 : raw;
    const text = String(fallbackDate || "").slice(0, 10);
    const parsed = Date.parse(text ? `${text}T${endOfDay ? "23:59:59" : "00:00:00"}+08:00` : "");
    return Number.isFinite(parsed) ? parsed : 0;
  };
  const creatorNowMs = Date.now();
  const creatorFiltered = (() => {
    const kw = creatorKeyword.trim().toLowerCase();
    const list = creatorTasks.filter((item) => {
      if (creatorBrand && String(item?.brand || "未知品牌") !== creatorBrand) return false;
      if (creatorKind && creatorKindOf(item) !== creatorKind) return false;
      if (kw && !`${item?.title || ""} ${item?.brand || ""} ${item?.taskId || ""}`.toLowerCase().includes(kw)) return false;
      if (creatorDeadlineRange) {
        const endMs = creatorTimeMs(item?.endTime, item?.deadline, true);
        if (!endMs || endMs - creatorNowMs > Number(creatorDeadlineRange) * 86400000) return false;
      }
      return true;
    });
    const endMsOf = (item) => creatorTimeMs(item?.endTime, item?.deadline, true) || 9e15;
    const startMsOf = (item) => creatorTimeMs(item?.startTime, item?.startAt, false);
    list.sort((a, b) => {
      if (creatorSort === "newest") return startMsOf(b) - startMsOf(a) || endMsOf(a) - endMsOf(b);
      if (creatorSort === "deadlineFar") return endMsOf(b) - endMsOf(a) || startMsOf(b) - startMsOf(a);
      return endMsOf(a) - endMsOf(b) || startMsOf(b) - startMsOf(a);
    });
    return list;
  })();
  const creatorFilterActive = Boolean(creatorKeyword.trim() || creatorBrand || creatorKind || creatorDeadlineRange);
  const resetCreatorFilters = () => {
    setCreatorKeyword("");
    setCreatorBrand("");
    setCreatorKind("");
    setCreatorDeadlineRange("");
    setCreatorSort("deadline");
  };
  const creatorPillRow = (label, group, options, current, onPick) => sh("div", { className: "xt-c-frow", "data-creator-filter": group },
    sh("span", { className: "xt-c-flabel" }, label),
    sh("div", { className: "xt-c-pills" }, options.map((opt) => sh("button", {
      key: group + ":" + opt.value,
      type: "button",
      className: "xt-c-pill" + (current === opt.value ? " active" : ""),
      "data-creator-pill": group + ":" + (opt.value || "all"),
      onClick: () => onPick(opt.value)
    }, opt.label)))
  );
  const renderCreatorCard = (item) => {
    const cover = String(item?.cover || "").trim();
    const showCover = Boolean(cover && !creatorCoverBroken[cover]);
    const kind = creatorKindOf(item);
    const shortTitle = String(item?.title || "短剧").replace(/^[《【\s]+/, "").slice(0, 2) || "短剧";
    const endMs = creatorTimeMs(item?.endTime, item?.deadline, true);
    const daysLeft = endMs ? Math.ceil((endMs - creatorNowMs) / 86400000) : null;
    const startText = String(item?.startAt || "").slice(0, 10);
    return sh("div", { className: "xt-c-card", key: item.taskId, "data-task-id": item.taskId, "data-creator-card": "1" },
      sh("div", { className: "xt-c-cover" + (showCover ? "" : " fallback"), "data-creator-cover": showCover ? "img" : "placeholder" },
        showCover
          ? sh("img", {
              className: "xt-c-cover-img",
              src: cover,
              alt: item.title || "封面",
              referrerPolicy: "no-referrer",
              loading: "lazy",
              onError: () => setCreatorCoverBroken((prev) => ({ ...prev, [cover]: true }))
            })
          : sh("div", { className: "xt-c-cover-ph" },
              sh("span", { className: "xt-c-cover-tag" }, kind),
              sh("span", { className: "xt-c-cover-txt" }, shortTitle)
            )
      ),
      sh("div", { className: "xt-c-body" },
        sh("div", { className: "xt-c-top" },
          sh("span", { className: "xt-c-name", title: item.title }, item.title),
          sh("span", { className: "xt-c-tag brand" }, item.brand || "未知品牌"),
          sh("span", { className: "xt-c-tag kind" }, kind)
        ),
        sh("div", { className: "xt-c-meta" },
          sh("span", null, `投稿截止 ${item.deadline || "—"}`),
          daysLeft !== null ? sh("span", { className: "xt-c-days" + (daysLeft <= 7 ? " urgent" : "") }, daysLeft >= 0 ? `剩 ${daysLeft} 天` : "已截止") : null,
          startText ? sh("span", null, `投稿开始 ${startText}`) : null,
          sh("span", null, `任务ID ${item.taskId}`)
        )
      ),
      sh("div", { className: "xt-c-acts" },
        sh("button", { type: "button", className: "fbtn primary", disabled: !!creatorBusy, onClick: () => acceptCreatorTask(item) }, creatorBusy === "accept:" + item.taskId ? "接单中…" : "接单"),
        sh("button", { type: "button", className: "linkbtn", onClick: () => window.open(item.detailUrl, "_blank", "noopener") }, "打开详情")
      )
    );
  };
  const marketDaysOptions = [
    { value: 3, label: "近3天" },
    { value: 7, label: "近7天" },
    { value: 14, label: "近两周" },
    { value: 15, label: "近半个月" },
    { value: 30, label: "近一个月" },
    { value: 90, label: "近三个月" }
  ];
  const marketOrderOptions = [
    { value: "algorithm", label: "默认排序" },
    { value: "-expiration_time_end", label: "按截止时间降序" },
    { value: "expiration_time_end", label: "按截止时间升序" },
    { value: "-task_publish_time", label: "按开始时间降序" },
    { value: "task_publish_time", label: "按开始时间升序" }
  ];
  const marketDaysLabel = (value) => (marketDaysOptions.find((x) => x.value === Number(value)) || marketDaysOptions[4]).label;
  const marketOrderLabel = (value) => (marketOrderOptions.find((x) => x.value === String(value)) || marketOrderOptions[0]).label;
  const marketReqOf = (item) => {
    const req = item && item.requirements && typeof item.requirements === "object" ? item.requirements : null;
    if (!req) return { topics: [], mentions: [], items: [], summary: "" };
    const topics = Array.isArray(req.topics) ? req.topics.map((t) => String(t || "").replace(/^[#＃]+/, "").trim()).filter(Boolean) : [];
    const mentions = Array.isArray(req.mentions) ? req.mentions.map((m) => String(m || "").replace(/^[@＠]+/, "").trim()).filter(Boolean) : [];
    const items2 = Array.isArray(req.items) ? req.items.filter((x) => x && x.content).map((x) => ({ label: String(x.label || "发布要求"), content: String(x.content), required: !!x.required })) : [];
    const summary = String(req.summary || "").trim() || [
      topics.length ? "话题 " + topics.map((t) => "#" + t).join(" ") : "",
      mentions.length ? "提及 " + mentions.map((m) => "@" + m).join(" ") : ""
    ].filter(Boolean).join("；");
    return { topics, mentions, items: items2, summary };
  };
  const renderReqChips = (item) => {
    const req = marketReqOf(item);
    if (!req.topics.length && !req.mentions.length) return null;
    return sh("div", { className: "xt-m-req", "data-req-chips": "1" },
      sh("span", { className: "xt-m-req-label" }, "发布要求"),
      ...req.topics.map((t) => sh("span", { className: "xt-m-req-chip topic", key: "rt-" + t, title: "发布时自动添加话题" }, "#" + t)),
      ...req.mentions.map((m) => sh("span", { className: "xt-m-req-chip mention", key: "rm-" + m, title: "发布时自动@提及" }, "@" + m))
    );
  };
  const renderReqNotes = (item) => {
    const req = marketReqOf(item);
    if (!req.items.length && !req.topics.length && !req.mentions.length) return null;
    return sh("div", { className: "xt-m-req-notes", "data-req-notes": "1" },
      req.items.length
        ? req.items.map((it, idx) => sh("div", { className: "xt-m-req-note", key: "rn-" + idx }, sh("b", null, it.label + "："), it.content))
        : sh("div", { className: "xt-m-req-note" }, "发布时自动补充：" + req.summary)
    );
  };
  const applyRequirementsToMarketItem = (taskId, req, extra) => {
    const patch = { requirements: req || null, detailLoaded: true, ...(extra || {}) };
    setMarketTasks((prev) => prev.map((x) => x.taskId === taskId ? { ...x, ...patch } : x));
    setMarketDetail((prev) => (prev && prev.taskId === taskId ? { ...prev, ...patch } : prev));
  };
  const openMarketDetail = (item) => {
    if (!item) return;
    setMarketDetail(item);
    setMarketDetailError("");
    const req = marketReqOf(item);
    const hasReq = Boolean(req.topics.length || req.mentions.length || req.items.length);
    if (hasReq && item.detailLoaded) {
      setMarketDetailLoading(false);
      return;
    }
    setMarketDetailLoading(true);
    void api("/tasks/market-detail", { method: "POST", body: JSON.stringify({ taskId: item.taskId }), timeoutMs: 180000 })
      .then((data) => {
        const nextReq = data && data.requirements ? data.requirements : (item.requirements || null);
        const extra = {};
        if (data && data.joined) setMarketAccepted((prev) => ({ ...prev, [item.taskId]: true }));
        if (data && data.detailUrl) extra.detailUrl = data.detailUrl;
        if (data && data.materialUrl) extra.materialUrl = data.materialUrl;
        if (data && data.pwd) extra.pwd = data.pwd;
        applyRequirementsToMarketItem(item.taskId, nextReq, extra);
      })
      .catch((error) => {
        const emsg = String(error?.message || error);
        setMarketDetailError(/登录|login_expired/.test(emsg) ? "星图登录已失效：请先点击「打开星图登录」后再查看发布要求。" : emsg);
      })
      .finally(() => setMarketDetailLoading(false));
  };
  const acceptMarketTask = async (item) => {
    if (!item || marketAccepting) return;
    const ok = window.confirm("确认接受该星图投稿任务？\n\n任务：" + item.title + "\n品牌：" + (item.brand || "—") + "\n投稿截止：" + (item.endAt || "以任务页面为准") + "\n\n点击「确定」即同意平台《任务内容授权确认函》（授权客户将你的投稿视频用于营销投放），并需在截止前上传投稿视频。");
    if (!ok) return;
    setMarketAccepting(item.taskId);
    setMarketMsg("正在后台接受任务「" + item.title + "」（不弹出浏览器，约 15–40 秒）…");
    try {
      const data = await api("/tasks/market-accept", { method: "POST", body: JSON.stringify({ taskId: item.taskId, title: item.title, brand: item.brand, cover: item.cover }), timeoutMs: 240000 });
      const task = data.task || {};
      const req = data.requirements || task.requirements || null;
      const reqInfo = marketReqOf({ requirements: req });
      const acceptedNow = !data.alreadyAccepted;
      const summary = (data.alreadyAccepted ? "该任务此前已接受：" + (task.title || item.title) : "已接受任务并加入「我的任务」与下方任务列表：" + (task.title || item.title))
        + (task.shareUrl ? "（已获取素材网盘链接）" : "")
        + (task.deadlineAt ? " · 投稿截止 " + task.deadlineAt : "")
        + (reqInfo.summary ? " · 发布要求：" + reqInfo.summary : "");
      setMarketMsg(summary);
      notify(summary);
      setMarketAccepted((prev) => ({ ...prev, [item.taskId]: true }));
      applyRequirementsToMarketItem(item.taskId, req || (item.requirements || null), { detailUrl: data.detailUrl || item.detailUrl || "", joined: true });
      if (task.title || task.shareUrl) {
        setTaskText([task.title || item.title, task.deadlineAt ? "投稿截止：" + task.deadlineAt : "", task.shareUrl || ""].filter(Boolean).join("\n"));
      }
      await loadTasks();
      const myItem = {
        taskId: item.taskId,
        title: task.title || item.title || "",
        drama: task.drama || "",
        brand: task.brand || item.brand || "",
        cover: task.cover || item.cover || "",
        industryName: item.industryName || "传媒资讯 / 短剧",
        status: "in_progress",
        statusLabel: "进行中",
        startAt: item.startAt || "",
        endAt: task.deadlineAt || item.endAt || "",
        detailUrl: item.detailUrl || data.detailUrl || "",
        requirements: req || null,
        detailLoaded: true
      };
      if (acceptedNow) {
        setMyTasks((prev) => [myItem, ...prev.filter((x) => x.taskId !== item.taskId)]);
        setMyTasksCounts((prev) => ({ ...prev, in_progress: (Number(prev.in_progress) || 0) + 1, all: Math.max(Number(prev.all) || 0, (Number(prev.in_progress) || 0) + 1) }));
      } else {
        setMyTasks((prev) => prev.some((x) => x.taskId === item.taskId) ? prev : [myItem, ...prev]);
      }
      setMyTasksStatus("in_progress");
      setMyTasksKeyword("");
      setMyTasksMsg(summary);
      setTimeout(() => {
        try {
          const el = document.querySelector(".xt-my-tasks");
          if (el && el.scrollIntoView) el.scrollIntoView({ behavior: "smooth", block: "start" });
        } catch {
        }
      }, 60);
      void (async () => {
        try {
          const listed = await api("/tasks/my-list", { method: "POST", body: JSON.stringify({ statusFilter: "in_progress", limit: 80 }), timeoutMs: 180000 });
          if (Array.isArray(listed && listed.tasks) && listed.tasks.length) {
            setMyTasks((prev) => {
              const merged = listed.tasks.map((t) => t.taskId === item.taskId && !t.requirements ? { ...t, requirements: req || null, detailLoaded: true } : t);
              return merged.some((t) => t.taskId === item.taskId) ? merged : [myItem, ...merged];
            });
            if (listed.counts && typeof listed.counts === "object") setMyTasksCounts(listed.counts);
          }
        } catch {
        }
      })();
    } catch (error) {
      const emsg = String(error?.message || error);
      setMarketMsg("接受任务失败：" + emsg);
      fail("接受任务失败：" + emsg);
    } finally {
      setMarketAccepting("");
    }
  };
  const fetchMyTaskRequirements = async (item) => {
    if (!item || myTaskReqBusy) return;
    const existing = marketReqOf(item);
    if (existing.topics.length || existing.mentions.length || existing.items.length) {
      setMyTaskReqOpen((prev) => ({ ...prev, [item.taskId]: !prev[item.taskId] }));
      return;
    }
    setMyTaskReqBusy(item.taskId);
    setMyTasksMsg("正在识别《" + (item.drama || item.title) + "》的发布要求（话题/@提及）…");
    try {
      const data = await api("/tasks/market-detail", { method: "POST", body: JSON.stringify({ taskId: item.taskId }), timeoutMs: 180000 });
      const req = data && data.requirements ? data.requirements : null;
      setMyTasks((prev) => prev.map((t) => t.taskId === item.taskId ? { ...t, requirements: req, detailLoaded: true } : t));
      setMyTaskReqOpen((prev) => ({ ...prev, [item.taskId]: true }));
      const reqInfo = marketReqOf({ requirements: req });
      setMyTasksMsg(reqInfo.summary || reqInfo.items.length ? "已识别发布要求：" + (reqInfo.summary || reqInfo.items.map((x) => x.label).join("、")) : "该任务详情未提供明确的话题/@提及要求，可点击「打开详情」查看官方说明");
    } catch (error) {
      setMyTasksMsg("识别发布要求失败：" + String(error?.message || error));
    } finally {
      setMyTaskReqBusy("");
    }
  };
  const loadMarketTasks = async (opts = {}) => {
    if (marketBusy && !opts.force) return;
    const nextPage = Math.max(1, Number(opts.page || 1));
    const nextDays = opts.days !== undefined ? Number(opts.days) : marketDays;
    const nextOrder = opts.orderBy !== undefined ? String(opts.orderBy) : marketOrderBy;
    const nextKeyword = opts.keyword !== undefined ? String(opts.keyword) : marketKeyword;
    setMarketBusy(nextPage > 1 ? "more" : "loading");
    setMarketNeedLogin(false);
    setMarketMsg(nextPage > 1
      ? `正在后台读取巨量星图任务第 ${nextPage} 页…`
      : `正在后台读取巨量星图任务大厅（不弹出浏览器 · 行业 传媒资讯/短剧 · 剩余预算不限制 · 开始时间 ${marketDaysLabel(nextDays)} · ${marketOrderLabel(nextOrder)}）…`);
    try {
      const data = await api("/tasks/market-list", {
        method: "POST",
        body: JSON.stringify({ days: nextDays, orderBy: nextOrder, keyword: nextKeyword, page: nextPage, limit: 20 }),
        timeoutMs: 220000
      });
      const list = Array.isArray(data.tasks) ? data.tasks : [];
      setMarketTasks((prev) => (nextPage > 1
        ? [...prev.filter((x) => !list.some((y) => y.taskId === x.taskId)), ...list]
        : list));
      setMarketMeta({
        total: data.total || 0,
        hasMore: !!data.hasMore,
        page: data.page || nextPage,
        fetched: data.fetched || list.length,
        fallbackFiltered: !!data.fallbackFiltered,
        filters: data.filters || null
      });
      setMarketPage(data.page || nextPage);
      setMarketDays(nextDays);
      setMarketOrderBy(nextOrder);
      setMarketKeyword(nextKeyword);
      setMarketMsg(`已${nextPage > 1 ? "加载" : "获取"} ${list.length} 条投稿任务`
        + (data.total ? `（平台匹配共 ${data.total} 条）` : "")
        + (data.hasMore ? "，可继续点击「加载更多」" : "，已全部加载")
        + (data.fallbackFiltered ? "；本次为页面兜底数据（已按行业/开始时间/关键词本地筛选）" : "")
        + "。点击任务卡片可查看任务详情。");
    } catch (error) {
      const emsg = String(error.message || error);
      if (/星图登录|login_expired|登录态/.test(emsg)) {
        setMarketNeedLogin(true);
        setMarketMsg("巨量星图尚未登录或登录已失效：请先点击「打开星图登录」用抖音 App 扫码登录，再点「获取任务」。");
      } else {
        setMarketMsg("读取巨量星图任务大厅失败：" + emsg);
      }
    } finally {
      setMarketBusy("");
    }
  };
  const loginXingtuMarket = async () => {
    if (marketBusy) return;
    setMarketBusy("login");
    setMarketNeedLogin(false);
    setMarketMsg("正在打开巨量星图登录窗口：请在浏览器中用抖音 App 扫码并确认授权（最长等待 4 分钟）…");
    try {
      const data = await api("/tasks/market-login", { method: "POST", body: JSON.stringify({}), timeoutMs: 290000 });
      setMarketMsg((data && data.message ? data.message : "巨量星图登录成功") + "，正在读取任务…");
      await loadMarketTasks({ page: 1, force: true, days: marketDays, orderBy: marketOrderBy, keyword: marketKeyword });
    } catch (error) {
      setMarketNeedLogin(true);
      setMarketMsg("巨量星图登录未完成：" + String(error.message || error));
    } finally {
      setMarketBusy("");
    }
  };
  const loadMyTasks = async (statusOverride) => {
    if (myTasksBusy) return;
    const nextStatus = statusOverride !== undefined ? String(statusOverride) : myTasksStatus;
    setMyTasksStatus(nextStatus);
    setMyTasksBusy("loading");
    setMyTasksNeedLogin(false);
    const labelMap = { in_progress: "进行中", done: "已完成", cancelled: "已取消", all: "全部" };
    setMyTasksMsg(`正在后台读取已接受的星图任务（${labelMap[nextStatus] || "进行中"} · 不弹出浏览器）…`);
    try {
      const data = await api("/tasks/my-list", {
        method: "POST",
        body: JSON.stringify({ statusFilter: nextStatus, limit: 80 }),
        timeoutMs: 180000
      });
      const list = Array.isArray(data.tasks) ? data.tasks : [];
      setMyTasks(list);
      if (data.counts && typeof data.counts === "object") setMyTasksCounts(data.counts);
      setMyTasksSelected({});
      setMyTasksMsg(`已读取 ${list.length} 条${labelMap[nextStatus] || ""}任务。勾选任务或点击「下载素材」即可在后台获取网盘链接并下载到本地文件夹。`);
    } catch (error) {
      const emsg = String(error.message || error);
      if (/登录态|login_expired|星图登录|扫码/.test(emsg)) {
        setMyTasksNeedLogin(true);
        setMyTasksMsg("登录态已失效：请先点击上方「打开星图登录」扫码授权，再刷新我的任务。");
      } else {
        setMyTasksMsg("读取我的任务失败：" + emsg);
      }
    } finally {
      setMyTasksBusy("");
    }
  };
  const chooseMyTasksDir = async () => {
    const current = myTasksTargetDir || starRoot;
    const picked = await chooseFolderDialog({
      initial: current, defaultDir: current, description: "选择星图任务素材下载到的本地文件夹"
    });
    if (picked) {
      setMyTasksTargetDir(picked);
      notify("已选定素材下载目录：" + picked);
    }
  };
  const toggleMyTaskSelect = (taskId) => {
    setMyTasksSelected((prev) => {
      const next = { ...prev };
      if (next[taskId]) delete next[taskId];
      else next[taskId] = true;
      return next;
    });
  };
  const downloadMyTaskItems = async (items) => {
    if (!items.length || myTasksBusy) return;
    const targetDir = myTasksTargetDir || starRoot || "";
    setMyTasksBusy(items.length === 1 ? ("dl:" + items[0].taskId) : "batch");
    let okCount = 0;
    let missCount = 0;
    let failCount = 0;
    const msgs = [];
    try {
      for (let i = 0; i < items.length; i += 1) {
        const item = items[i];
        setMyTasksMsg(`正在后台获取「${item.title}」素材链接并触发下载（${i + 1}/${items.length}）…`);
        try {
          const data = await api("/tasks/my-download", {
            method: "POST",
            body: JSON.stringify({
              taskId: item.taskId,
              title: item.title,
              drama: item.drama,
              brand: item.brand,
              cover: item.cover,
              endAt: item.endAt,
              targetDir
            }),
            timeoutMs: 180000
          });
          if (Array.isArray(data.tasks)) setTasks(data.tasks);
          const dlReq = data.task?.requirements || data.detail?.requirements || null;
          if (dlReq) setMyTasks((prev) => prev.map((t) => t.taskId === item.taskId ? { ...t, requirements: dlReq, detailLoaded: true } : t));
          if (data.downloaded) {
            okCount += 1;
            if (data.task?.shareUrl) {
              setTaskText([data.task.title, data.task.deadlineAt ? "投稿截止：" + data.task.deadlineAt : "", data.task.shareUrl].filter(Boolean).join("\n"));
            }
          } else if (data.missingLink) {
            missCount += 1;
            msgs.push(`《${item.drama || item.title}》暂无网盘链接`);
          } else {
            okCount += 1;
            if (data.warning) msgs.push(data.warning);
          }
        } catch (err) {
          failCount += 1;
          msgs.push(`《${item.drama || item.title}》失败：${String(err?.message || err)}`);
        }
      }
      await loadTasks();
      const summary = `已处理 ${items.length} 个任务：发起下载 ${okCount} 个`
        + (missCount ? `，无网盘链接 ${missCount} 个` : "")
        + (failCount ? `，失败 ${failCount} 个` : "")
        + (targetDir ? ` · 目标目录：${targetDir}` : "")
        + (msgs.length ? `（${msgs.slice(0, 3).join("；")}）` : "");
      setMyTasksMsg(summary);
      if (okCount > 0) notify(summary);
      else if (failCount > 0) fail(summary);
      setMyTasksSelected({});
    } finally {
      setMyTasksBusy("");
    }
  };
  const renderMyTaskCard = (item) => {
    const cover = String(item.cover || "").trim();
    const showCover = Boolean(cover && !myTasksCoverBroken[cover]);
    const shortTitle = String(item.drama || item.title || "任务").replace(/^[《【\s]+/, "").slice(0, 2) || "短剧";
    const checked = !!myTasksSelected[item.taskId];
    const dlBusy = myTasksBusy === ("dl:" + item.taskId);
    const reqBusy = myTaskReqBusy === item.taskId;
    const reqInfo = marketReqOf(item);
    const reqOpen = !!myTaskReqOpen[item.taskId];
    const hasReq = Boolean(reqInfo.topics.length || reqInfo.mentions.length || reqInfo.items.length);
    return sh("div", {
      className: "xt-m-card" + (checked ? " selected" : ""),
      key: "my-" + item.taskId,
      "data-my-task-id": item.taskId
    },
      sh("input", {
        type: "checkbox",
        className: "xt-my-check",
        checked,
        disabled: !!myTasksBusy,
        "aria-label": `选择任务 ${item.title}`,
        onChange: () => toggleMyTaskSelect(item.taskId)
      }),
      sh("div", { className: "xt-m-cover" + (showCover ? "" : " fallback") },
        showCover
          ? sh("img", {
              className: "xt-m-cover-img",
              src: cover,
              alt: item.title || "任务封面",
              referrerPolicy: "no-referrer",
              loading: "lazy",
              onError: () => setMyTasksCoverBroken((prev) => ({ ...prev, [cover]: true }))
            })
          : sh("div", { className: "xt-m-cover-ph" },
              sh("span", { className: "xt-m-cover-tag" }, item.statusLabel || "任务"),
              sh("span", null, shortTitle)
            )
      ),
      sh("div", { className: "xt-m-body" },
        sh("div", { className: "xt-m-top" },
          sh("span", { className: "xt-m-name", title: item.title }, item.title),
          sh("span", { className: `xt-m-tag status-${item.status || "in_progress"}` }, item.statusLabel || "进行中"),
          item.brand ? sh("span", { className: "xt-m-tag brand" }, item.brand) : null,
          item.industryName ? sh("span", { className: "xt-m-tag ind" }, item.industryName) : null
        ),
        sh("div", { className: "xt-m-meta" },
          sh("span", null, `投稿截止 ${item.endAt || "—"}`),
          item.startAt ? sh("span", null, `开始 ${item.startAt}`) : null,
          sh("span", null, `任务ID ${item.taskId}`)
        ),
        renderReqChips(item),
        reqOpen ? renderReqNotes(item) : null
      ),
      sh("div", { className: "xt-m-acts" },
        sh("button", {
          type: "button",
          className: "fbtn",
          disabled: !!myTasksBusy || reqBusy,
          title: hasReq ? "查看/收起已识别的发布要求" : "后台读取任务详情并识别话题/@提及要求",
          onClick: () => void fetchMyTaskRequirements(item)
        }, reqBusy ? "识别中…" : (hasReq ? (reqOpen ? "收起要求" : "发布要求") : "识别发布要求")),
        sh("button", {
          type: "button",
          className: "fbtn primary",
          disabled: !!myTasksBusy,
          onClick: () => void downloadMyTaskItems([item])
        }, dlBusy ? "获取中…" : "下载素材"),
        sh("button", {
          type: "button",
          className: "linkbtn",
          onClick: () => window.open(item.detailUrl, "_blank", "noopener")
        }, "打开详情")
      )
    );
  };
  const myTasksFiltered = (() => {
    const kw = String(myTasksKeyword || "").trim().toLowerCase();
    if (!kw) return myTasks;
    return myTasks.filter((t) => `${t.title || ""} ${t.drama || ""} ${t.brand || ""} ${t.taskId || ""}`.toLowerCase().includes(kw));
  })();
  const selectedMyTaskItems = myTasks.filter((t) => myTasksSelected[t.taskId]);
  const marketRateText = (item) => {
    const parts = [];
    if (item.payCommissionRate !== null && item.payCommissionRate !== undefined) parts.push(`付费分佣比例 ${item.payCommissionRate}%`);
    if (item.adCommissionRate !== null && item.adCommissionRate !== undefined) parts.push(`投放分成比例 ${item.adCommissionRate}%`);
    if (!parts.length && item.commissionRate !== null && item.commissionRate !== undefined) parts.push(`分佣比例 ${item.commissionRate}%`);
    return parts.join(" · ");
  };
  const renderMarketCard = (item) => {
    const cover = String(item.cover || "").trim();
    const showCover = Boolean(cover && !marketCoverBroken[cover]);
    const shortTitle = String(item.title || "投稿任务").replace(/^[《【\s]+/, "").slice(0, 2) || "短剧";
    const rateText = marketRateText(item);
    return sh("div", {
      className: "xt-m-card",
      key: item.taskId,
      "data-market-task-id": item.taskId,
      onClick: () => openMarketDetail(item)
    },
      sh("div", { className: "xt-m-cover" + (showCover ? "" : " fallback"), "data-market-cover": showCover ? "img" : "placeholder" },
        showCover
          ? sh("img", {
              className: "xt-m-cover-img",
              src: cover,
              alt: item.title || "任务预览图",
              referrerPolicy: "no-referrer",
              loading: "lazy",
              onError: () => setMarketCoverBroken((prev) => ({ ...prev, [cover]: true }))
            })
          : sh("div", { className: "xt-m-cover-ph" },
              sh("span", { className: "xt-m-cover-tag" }, "投稿"),
              sh("span", null, shortTitle)
            )
      ),
      sh("div", { className: "xt-m-body" },
        sh("div", { className: "xt-m-top" },
          sh("span", { className: "xt-m-name", title: item.title }, item.title),
          item.brand ? sh("span", { className: "xt-m-tag brand" }, item.brand) : null,
          item.industryName ? sh("span", { className: "xt-m-tag ind" }, item.industryName) : null,
          item.cooperated ? sh("span", { className: "xt-m-tag hot" }, "合作过") : null,
          sh("span", { className: "xt-m-tag" }, "投稿")
        ),
        sh("div", { className: "xt-m-meta" },
          sh("span", null, `任务时间 ${item.startAt || "—"} ~ ${item.endAt || "—"}`),
          item.settlementName ? sh("span", null, item.settlementName) : null,
          sh("span", null, `任务ID ${item.taskId}`)
        ),
        (rateText || (item.costProgress !== null && item.costProgress !== undefined) || item.publishAt)
          ? sh("div", { className: "xt-m-meta" },
              rateText ? sh("span", { className: "xt-m-rate" }, rateText) : null,
              item.costProgress !== null && item.costProgress !== undefined ? sh("span", null, `已瓜分 ${item.costProgress}%`) : null,
              item.publishAt ? sh("span", null, `发布时间 ${item.publishAt}`) : null
            )
          : null,
        renderReqChips(item)
      ),
      sh("div", { className: "xt-m-acts" },
        (() => {
          const accepted = !!marketAccepted[item.taskId] || !!item.joined;
          const accepting = marketAccepting === item.taskId;
          return sh("button", {
            type: "button",
            className: "fbtn primary",
            disabled: !!marketAccepting || !!marketBusy || accepted,
            title: accepted ? "已接受，可在下方「我的任务」查看" : "接受任务并自动加入「我的任务」",
            onClick: (event) => { event.stopPropagation(); void acceptMarketTask(item); }
          }, accepting ? "接受中…" : (accepted ? "已接受" : "接受任务"));
        })(),
        sh("button", { type: "button", className: "fbtn", onClick: (event) => { event.stopPropagation(); openMarketDetail(item); } }, "查看详情"),
        sh("button", { type: "button", className: "linkbtn", onClick: (event) => { event.stopPropagation(); window.open(item.detailUrl, "_blank", "noopener"); } }, "打开星图")
      )
    );
  };
  const renderMarketDetailModal = () => {
    const item = marketDetail;
    if (!item) return null;
    const cover = String(item.cover || "").trim();
    const showCover = Boolean(cover && !marketCoverBroken[cover]);
    const rateText = marketRateText(item);
    const row = (label, value) => value ? sh("div", { className: "xt-m-detail-row" },
      sh("span", { className: "xt-m-detail-k" }, label),
      sh("span", { className: "xt-m-detail-v" }, value)
    ) : null;
    return sh("div", {
      className: "pub-modal-mask",
      role: "dialog",
      "aria-modal": "true",
      "aria-label": "巨量星图任务详情",
      "data-market-detail": "1",
      onClick: (event) => { if (event.target === event.currentTarget) setMarketDetail(null); }
    },
      sh("div", { className: "pub-modal xt-m-detail-modal", style: { width: 620, maxWidth: "92vw" } },
        sh("div", { className: "vs-title" }, "巨量星图 · 投稿任务详情"),
        sh("div", { className: "xt-m-detail-top" },
          sh("div", { className: "xt-m-detail-cover" + (showCover ? "" : " fallback") },
            showCover
              ? sh("img", { src: cover, alt: item.title || "任务预览图", referrerPolicy: "no-referrer" })
              : sh("div", { className: "xt-m-cover-ph" }, sh("span", { className: "xt-m-cover-tag" }, "投稿"), sh("span", null, String(item.title || "任").slice(0, 2)))
          ),
          sh("div", { className: "xt-m-detail-info" },
            sh("div", { className: "xt-m-detail-title" }, item.title),
            sh("div", { className: "xt-m-top", style: { marginTop: 6 } },
              item.brand ? sh("span", { className: "xt-m-tag brand" }, item.brand) : null,
              item.industryName ? sh("span", { className: "xt-m-tag ind" }, item.industryName) : null,
              item.cooperated ? sh("span", { className: "xt-m-tag hot" }, "合作过") : null,
              sh("span", { className: "xt-m-tag" }, "投稿任务")
            )
          )
        ),
        sh("div", { className: "xt-m-detail-grid" },
          row("任务ID", item.taskId),
          row("品牌/产品", [item.brand, item.productName].filter(Boolean).join(" · ")),
          row("行业", item.industryName),
          row("任务时间", `${item.startAt || "—"} ~ ${item.endAt || "—"}`),
          row("发布时间", item.publishAt),
          row("结算方式", item.settlementName),
          row("分佣比例", rateText),
          row("已瓜分进度", item.costProgress !== null && item.costProgress !== undefined ? `${item.costProgress}%` : ""),
          row("总奖金", item.budget ? `¥${item.budget}` : ""),
          row("素材链接", item.materialUrl ? [item.materialUrl, item.pwd ? `提取码 ${item.pwd}` : ""].filter(Boolean).join(" ") : ""),
          row("任务要求", item.description || "请点击「打开星图任务详情」查看完整任务要求、投稿入口与奖励规则")
        ),
        sh("div", { className: "xt-m-req-box", "data-market-req-box": "1" },
          sh("div", { className: "xt-m-detail-k" }, "发布要求（发布时自动应用）"),
          marketDetailLoading
            ? sh("div", { className: "hint", "data-req-loading": "1" }, "正在后台识别任务发布要求（话题标签 / @提及用户 / 其它要求）…")
            : marketDetailError
              ? sh("div", { className: "hint", "data-req-error": "1", style: { color: "#b45309" } }, marketDetailError)
              : (() => {
                  const reqInfo = marketReqOf(item);
                  return sh("div", null,
                    renderReqChips(item),
                    renderReqNotes(item),
                    (!reqInfo.topics.length && !reqInfo.mentions.length && !reqInfo.items.length)
                      ? sh("div", { className: "hint", "data-req-empty": "1" }, "该任务详情未识别到话题/@提及要求，可打开星图查看完整说明")
                      : null
                  );
                })()
        ),
        sh("div", { className: "pub-modal-foot" },
          sh("button", { type: "button", className: "fbtn ghost", onClick: () => setMarketDetail(null) }, "关闭"),
          (() => {
            const accepted = !!marketAccepted[item.taskId] || !!item.joined;
            const accepting = marketAccepting === item.taskId;
            return sh("button", {
              type: "button",
              className: "fbtn primary",
              disabled: !!marketAccepting || accepted,
              onClick: () => void acceptMarketTask(item)
            }, accepting ? "接受中…" : (accepted ? "已接受" : "接受任务"));
          })(),
          sh("button", { type: "button", className: "fbtn", onClick: () => window.open(item.detailUrl, "_blank", "noopener") }, "打开星图任务详情")
        )
      )
    );
  };
  const addTask = async () => {
    if (!taskText.trim()) {
      setTaskMsg("先粘贴星图任务页的内容（标题 + 网盘链接）");
      return;
    }
    try {
      const data = await api("/tasks", { method: "POST", body: JSON.stringify({ text: taskText }) });
      setTaskText("");
      setTaskMsg(`已加入任务：${data.task.title}${data.task.shareUrl ? "" : "（没识别到网盘链接）"}`);
      await loadTasks();
    } catch (error) {
      setTaskMsg("添加失败：" + error.message);
    }
  };
  const taskAction = async (task, action, label) => {
    try {
      const data = await api(`/tasks/${task.id}/${action}`, { method: "POST" });
      setTaskMsg(`${label}：${data.task?.note || "已完成"}`);
      await loadTasks();
    } catch (error) {
      setTaskMsg(`${label}失败：` + error.message);
      fail(`${label}失败：` + error.message);
    }
  };
  const removeTask = async (task) => {
    await api(`/tasks/${task.id}`, { method: "DELETE" }).catch(() => null);
    await loadTasks();
  };
  const [flows, setFlows] = React.useState(() => {
    try {
      return JSON.parse(localStorage.getItem("dsh-task-flows") || "{}");
    } catch {
      return {};
    }
  });
  const setFlow = (id, patch) => setFlows((prev) => {
    const next = { ...prev, [id]: { ...prev[id] || {}, ...patch } };
    try {
      localStorage.setItem("dsh-task-flows", JSON.stringify(next));
    } catch {
    }
    return next;
  });
  const flowsRef = React.useRef(flows);
  React.useEffect(() => {
    flowsRef.current = flows;
  }, [flows]);
  const [autoRun, setAutoRun] = React.useState(false);
  const autoRunRef = React.useRef(autoRun);
  React.useEffect(() => {
    autoRunRef.current = autoRun;
    try {
      localStorage.setItem("dsh-task-autorun", autoRun ? "1" : "0");
    } catch {
    }
  }, [autoRun]);
  const renderProject = async (projectId, preset, cover) => {
    await api(`/projects/${projectId}/update`, {
      method: "POST",
      body: JSON.stringify({
        config: { ...TASK_CONFIG, coverPoster: cover || "", bgmMode: "builtin", bgmPreset: preset }
      })
    });
    await api(`/projects/${projectId}/resume`, { method: "POST" });
  };
  React.useEffect(() => {
    if (tab !== "tasks") return void 0;
    let stopped = false;
    const tick = async () => {
      const entries = Object.entries(flowsRef.current).filter(([, flow]) => flow?.projectId);
      for (const [taskId, flow] of entries) {
        if (stopped) return;
        try {
          const data = await api(`/projects/${flow.projectId}/status`);
          const state = data?.state || {};
          const phase = state.phase;
          if (phase === "review") {
            const scriptData = await api(`/projects/${flow.projectId}/script`).catch(() => null);
            const lines = scriptData?.lines || [];
            const bgm = flow.bgm || autoBgm(lines.join(""));
            if (flow.step !== "review") {
              const task = tasks.find((item) => item.id === taskId) || {};
              setFlow(taskId, {
                step: "review",
                bgm,
                message: `脚本好了（${lines.length} 句）\u2192 看脚本，确认后出视频`
              });
/* patched: 自动出片已移除 */
            }
          } else if (phase === "failed") {
            const reason = String(state.error || state.message || "").trim().split("\n").pop();
            if (flow.step !== "") setFlow(taskId, { step: "", message: "失败：" + reason });
          } else if (phase === "done") {
            if (flow.step !== "done") setFlow(taskId, { step: "done", message: "成片好了，去「素材」页看" });
          } else if (phase === "idle") {
            const detail = await api(`/projects/${flow.projectId}`).catch(() => null);
            const artifacts = detail?.project?.artifacts || [];
            const hasVideo = artifacts.some((item) => /\.mp4$/i.test(item?.path || item?.name || ""));
            if (hasVideo && flow.step !== "done") {
              setFlow(taskId, { step: "done", message: "成片已在，点「看成片」" });
              continue;
            }
            const scriptData = await api(`/projects/${flow.projectId}/script`).catch(() => null);
            const lines = scriptData?.lines || [];
            if (lines.length) {
              if (flow.step !== "review" && flow.step !== "rendering") {
                setFlow(taskId, {
                  step: "review",
                  bgm: flow.bgm || autoBgm(lines.join("")),
                  message: `脚本已在（${lines.length} 句）\u2192 看脚本，确认后出视频`
                });
              }
            } else if (flow.step === "scripting") {
              setFlow(taskId, { step: "", message: "项目没在跑，点「导入素材」重来" });
            }
          }
        } catch {
        }
      }
    };
    void tick();
    const timer = setInterval(tick, 5e3);
    return () => {
      stopped = true;
      clearInterval(timer);
    };
  }, [tab]);
  const flowStateOf = (task, flow, index) => {
    const order = { importing: 0, scripting: 1, review: 2, rendering: 3, done: 4 };
    if (!flow?.projectId) return "";
    const at = order[flow.step] ?? 0;
    if (index < at) return "done";
    if (index === at) return "active";
    return "";
  };
  const autoBgm = (text) => {
    const body = String(text || "");
    if (/复仇|打脸|离婚|背叛|渣|撕|耳光|跪下/.test(body)) return "tension";
    if (/甜|宠|心动|吻|告白|结婚|抱/.test(body)) return "warm";
    if (/悬疑|秘密|线索|真相|凶手|阴谋/.test(body)) return "pulse";
    return "tension";
  };
  const episodeOf = (name) => {
    const stem = String(name || "").replace(/\.[^.]+$/, "");
    const match = stem.match(/第\s*(\d{1,4})\s*集/) || stem.match(/\bEP?\s*(\d{1,4})\b/i) || stem.match(/^(\d{1,4})[_\-\s.]/) || stem.match(/^(\d{1,4})$/);
    return match ? Number(match[1]) : null;
  };
  const parseEpisodeSpec = (spec) => {
    const wanted = new Set();
    for (const part of String(spec || "").split(/[,，、;；\s]+/).filter(Boolean)) {
      const range = part.match(/^(\d{1,4})\s*[-~至]\s*(\d{1,4})$/);
      if (range) {
        const low = Number(range[1]);
        const high = Number(range[2]);
        for (let value = Math.min(low, high); value <= Math.max(low, high); value += 1) wanted.add(value);
      } else if (/^\d{1,4}$/.test(part)) {
        wanted.add(Number(part));
      }
    }
    return wanted;
  };
  const filterBySelection = (items, spec) => {
    const wanted = parseEpisodeSpec(spec);
    if (!wanted.size) return items;
    const picked = items.filter((item) => wanted.has(episodeOf(item.name || item.path)));
    return picked;
  };
  const importingTask = React.useRef(false);
  const startFlow = async (task, chooseAgain = false) => {
    if (importingTask.current) return;
    importingTask.current = true;
    const previous = flows[task.id] || {};
    const selection = String(previous.select || "").trim();
    const rememberStep = previous.step === "importing" ? "" : previous.step || "";
    const choose = async (description, initial) => chooseFolderDialog({
      description, initial: initial || materialRoot(), defaultDir: materialRoot()
    });
    const scanTask = (folder) => api("/scan", {
      method: "POST", body: JSON.stringify({ dir: folder, taskId: task.id, recursive: true, limit: 200 }), timeoutMs: 180000
    });
    const cancel = () => setFlow(task.id, { step: rememberStep, message: "已取消选择，原任务和选集已保留" });
    try {
      if (selection && !parseEpisodeSpec(selection).size) throw new Error("选集格式无法识别，请使用 1-5,8,12 这样的格式");
      setBanner("");
      setFlow(task.id, { step: "importing", message: "正在检查原片目录…" });
      const syncTask = async () => {
        const latest = await api("/tasks", { timeoutMs: 120000 });
        const fresh = (latest.tasks || []).find(item => item.id === task.id);
        if (!fresh) throw new Error("该任务已移除，请返回任务列表");
        setTasks(latest.tasks);
        return fresh;
      };
      task = await syncTask();
      let dir2 = chooseAgain ? "" : String(task.folder || "").trim();
      if (!dir2) {
        dir2 = await choose("选择这部剧的原片文件夹");
        if (!dir2) return cancel();
      }
      let scan2;
      try {
        scan2 = await scanTask(dir2);
      } catch (error) {
        if (error.code !== "MATERIAL_DIR_MISSING" && !String(error.message || error).includes("素材目录不存在")) throw error;
        dir2 = await choose("原目录已失效，请重新选择" + task.title + "的原片文件夹", error.fallbackDir);
        if (!dir2) return cancel();
        scan2 = await scanTask(dir2);
      }
      dir2 = scan2.dir || dir2;
      if (scan2.truncated) throw new Error("目录内视频超过扫描上限，请选择只包含所需剧集的文件夹");
      const all = (scan2.materials || []).filter(item => (item.duration || 0) > 1);
      const materials2 = filterBySelection(all, selection);
      if (!all.length) throw new Error("没有找到可读取的视频，请点「重选目录」选择原片文件夹");
      if (!materials2.length) throw new Error("选集 " + selection + " 未匹配到任何素材，请检查集数");
      const saveFolder = (previousFolder) => api("/tasks/" + encodeURIComponent(task.id) + "/folder", {
        method: "POST", body: JSON.stringify({ dir: dir2, previous: previousFolder || "" }), timeoutMs: 120000
      });
      let saved;
      try {
        saved = await saveFolder(task.folder);
      } catch (error) {
        if (error.code !== "TASK_FOLDER_CHANGED" && !String(error.message || error).includes("任务目录已更新")) throw error;
        task = await syncTask();
        const key = value => String(value || "").trim().replace(/\//g, "\\").replace(/\\+$/, "").toLowerCase();
        if (key(task.folder) !== key(dir2) && !window.confirm(
          task.title + " 的原片目录有变化。\n后台登记的目录为 " + (task.folder || "未设置") +
          "\n本次扫描的目录为 " + dir2 + "\n确定使用本次扫描的目录吗？取消将保留后台记录和选集。"
        )) return cancel();
        saved = await saveFolder(task.folder);
      }
      task = saved.task || { ...task, folder: saved.folder || dir2 };
      setTasks(prev => prev.map(item => item.id === task.id ? task : item));
      const created = await api("/projects", {
        method: "POST",
        body: JSON.stringify({
          name: selection ? task.title + "（" + selection + "）" : task.title,
          config: { ...TASK_CONFIG, coverPoster: task.cover || "", episodeSelection: selection, sourceDir: dir2 },
          materials: materials2
        })
      });
      const project2 = created.project;
      const scope = selection ? "选集 " + selection + "，" + materials2.length + "/" + all.length + " 集" : materials2.length + " 个素材";
      setDir(dir2);
      const opened = await openProject(project2.id);
      if (opened && opened.ticket === projectLoadSeq.current) {
        setProjects((list) => [project2, ...list.filter((p) => p.id !== project2.id)]);
        goTab("materials");
      }
      setFlow(task.id, { step: "imported", projectId: project2.id, materials: materials2.length,
        selectionDirty: false, message: "已导入 " + scope + "。请在工作流中生成或选择文案" });
    } catch (error) {
      setFlow(task.id, { step: rememberStep, message: "失败：" + error.message });
      fail("导入失败：" + error.message);
    } finally {
      importingTask.current = false;
    }
  };
  const cycleBgm = (task) => {
    const flow = flows[task.id] || {};
    const order = ["tension", "warm", "pulse"];
    const next = order[(order.indexOf(flow.bgm || "tension") + 1) % order.length];
    setFlow(task.id, { bgm: next, message: `BGM：${BGM_LABEL[next]}（自动推荐，可换）` });
  };
  const renderFlow = async (task) => {
    const flow = flows[task.id] || {};
    if (!flow.projectId) return;
    const preset = flow.bgm || "tension";
    try {
      const detail = await api(`/projects/${flow.projectId}`).catch(() => null);
      const current = detail?.project?.config || { ...TASK_CONFIG };
      const selection = String(flow.select || "").trim();
      const currentSelection = String(current.episodeSelection || "").trim();
      const wanted = parseEpisodeSpec(selection);
      const actualEpisodes = (detail?.project?.materials || []).map((item) => episodeOf(item.name || item.path)).filter(Boolean);
      const outside = actualEpisodes.filter((episode) => wanted.size && !wanted.has(episode));
      const missing = [...wanted].filter((episode) => !actualEpisodes.includes(episode));
      if (selection && !wanted.size) {
        setFlow(task.id, { selectionDirty: true, message: `选集格式无法识别：${selection}` });
        return;
      }
      if (flow.selectionDirty || selection !== currentSelection || outside.length || missing.length) {
        setFlow(task.id, { selectionDirty: true, message: `选集 ${selection || "全部"} 尚未应用到当前项目：请先点「按选集重建」生成新脚本，本次未出视频` });
        return;
      }
      const next = { ...current, coverPoster: task.cover || current.coverPoster || "" };
      if (!next.editionMode) next.editionMode = "starmap";
      if (flow.bgm) {
        next.bgmMode = "builtin";
        next.bgmPreset = flow.bgm;
      }
      await api(`/projects/${flow.projectId}/update`, { method: "POST", body: JSON.stringify({ config: next }) });
      setFlow(task.id, { step: "rendering", message: flow.bgm ? `按「${BGM_LABEL[preset]}」BGM 出片` : "出视频中\u2026" });
      setProject({ id: flow.projectId, name: task.title });
      setStatus({ phase: "starting", progress: 1, message: "出视频中\u2026", log: [], artifacts: [] });
      setTab("materials");
      await api(`/projects/${flow.projectId}/resume`, { method: "POST" });
    } catch (error) {
      setFlow(task.id, { step: "review", message: "出视频失败：" + error.message });
      fail("出视频失败：" + error.message);
    }
  };
  React.useEffect(() => {
    const phase = status?.phase;
    const projectId = project?.id;
    if (!projectId || !phase) return;
    setFlows((prev) => {
      let changed = false;
      const next = { ...prev };
      for (const [taskId, flow] of Object.entries(prev)) {
        if (flow.projectId !== projectId) continue;
        const ready = phase === "review" || !running && (script?.lines?.length || 0) > 0;
        if (ready && flow.step !== "review" && flow.step !== "done") {
          const bgm = flow.bgm || autoBgm((script?.lines || []).map((line) => line.text || line).join(""));
          next[taskId] = { ...flow, step: "review", bgm, message: `脚本好了（${script?.lines?.length || 0} 句）\u2192 看脚本，确认后出视频` };
          changed = true;
        }
        if (phase === "done" && flow.step !== "done") {
          next[taskId] = { ...flow, step: "done", message: "成片好了，去「素材」页看" };
          changed = true;
        }
        if (phase === "failed" && flow.step !== "") {
          next[taskId] = { ...flow, step: "", message: "失败：" + (status?.message || "") };
          changed = true;
        }
      }
      return changed ? next : prev;
    });
  }, [status?.phase, project?.id, script?.lines, running]);
  React.useEffect(() => {
    if (tab === "tasks") void loadTasks();
  }, [tab]);
  const [scriptTitle, setScriptTitle] = React.useState("");
  const [scriptText, setScriptText] = React.useState("");
  const [scriptInfo, setScriptInfo] = React.useState("");
  const [learned, setLearned] = React.useState([]);
  React.useEffect(() => {
    setScriptText("");
    setScriptTitle("");
    setScriptInfo("");
    setPublish(null);
  }, [project?.id]);
  const loadScript = async () => {
    if (!project?.id) {
      fail("先创建或打开一个项目");
      return;
    }
    try {
      const data = await api(`/projects/${project.id}/script`);
      const lines = Array.isArray(data.lines) ? data.lines : [];
      setScriptTitle(data.title || "");
      setScriptText(lines.join("\n"));
      setScriptInfo(`已载入 ${lines.length} 句 / ${data.chars || 0} 字${data.editedAt ? "（人工改过）" : ""}`);
      notify("脚本已载入");
    } catch (error) {
      fail("读取脚本失败：" + error.message);
    }
  };
  React.useEffect(() => {
    if (tab !== "script" || !project?.id) return;
    if (running) return;
    if (scriptText.trim()) return;
    void loadScript();
  }, [tab, project?.id, running, status?.phase]);
  const saveScript = async (silent = false) => {
    if (!project?.id) {
      fail("先创建或打开一个项目");
      return null;
    }
    const lines = scriptText.split("\n").map((text) => text.trim()).filter(Boolean);
    if (!lines.length) {
      fail("脚本为空");
      return null;
    }
    try {
      const res = await api(`/projects/${project.id}/script`, {
        method: "POST",
        body: JSON.stringify({ title: scriptTitle, lines })
      });
      setLearned(Array.isArray(res.learned) ? res.learned : []);
      setScriptInfo(`已保存 ${lines.length} 句 / ${lines.join("").length} 字 \xB7 本次改动 ${res.changed || 0} 处`);
      if (!silent) notify(`已保存：改动 ${res.changed || 0} 处，沉淀 ${res.learned?.length || 0} 条易错点`);
      return res;
    } catch (error) {
      fail("保存脚本失败：" + error.message);
      return null;
    }
  };
  const confirmRender = async () => {
    const saved = await saveScript(true);
    if (!saved) return;
    try {
      await api(`/projects/${project.id}/resume`, { method: "POST" });
      setStatus((prev) => ({ ...prev || {}, phase: "starting", progress: 1, message: "按人工稿开渲" }));
      goTab("confirm");
      notify("已提交渲染");
    } catch (error) {
      fail("开渲失败：" + error.message);
    }
  };
  const renderConfirmedScript = async () => {
    const id = project?.id;
    if (!id) {
      fail("请先创建或打开一个项目");
      return false;
    }
    setBanner("");
    setBusy("render-from-review");
    try {
      await api(`/projects/${encodeURIComponent(id)}/update`, {
        method: "POST",
        body: JSON.stringify({ config })
      }).catch(() => {});
      const result = await api("/projects/" + encodeURIComponent(id) + "/resume", { method: "POST" });
      if (result.jobId !== id || !result.state) throw new Error("未收到对应项目的成片生成任务");
      setStatus(result.state);
      goTab("confirm");
      notify("已提交成片生成 \u00B7 " + (project.name || id));
      return true;
    } catch (error) {
      fail("生成成片失败：" + String(error?.message || error));
      return false;
    } finally {
      setBusy("");
    }
  };
  const startRun = async (mode) => {
    if (!materials.length) {
      fail("请先添加素材：切到「素材」标签填写目录后扫描，或点「添加文件」");
      goTab("materials");
      return;
    }
    const effective = config.sourceMode === "script_only" ? "plan" : mode;
    const count = clamp(Math.round(Number(config.projectCount) || 1), 1, 10);
    setBusy(effective);
    setStatus({ phase: "starting", progress: 0, message: "正在创建项目\u2026", log: [], artifacts: [] });
    let currentId = project?.id || "";
    try {
      if (count > 1 && effective === "full") {
        await startBatch(count, effective);
      } else {
        const current = await ensureProject();
        currentId = current.id;
        await api(`/projects/${current.id}/run`, {
          method: "POST",
          body: JSON.stringify({ mode: effective, config, materials })
        });
        setStatus((prev) => ({ ...prev || {}, phase: "starting", progress: 1, message: "启动管线" }));
      }
      const list = await apiSoft("/projects", void 0, null);
      if (list && Array.isArray(list.projects)) setProjects(list.projects);
    } catch (error) {
      const raw = String(error?.message || error);
      let live = null;
      if (currentId) {
        const res = await api(`/projects/${currentId}/status`).catch(() => null);
        live = res && res.state ? res.state : null;
      }
      if (live && RUN_PHASES.has(live.phase)) {
        setStatus(live);
        fail(
          `该项目正在生成中（${live.phase} ${Math.round(Number(live.progress) || 0)}%）：${live.message || "处理中"}。请等待进度更新；如需重新生成，先在运行日志里点「取消任务」。`
        );
      } else {
        setStatus(null);
        if (/409|任务正在运行/.test(raw)) {
          fail(
            "启动失败：Host 仍记录该项目有任务在跑，但实际已无进程（陈旧记录）。请完全退出并重启 DSH Desktop 后再试，或直接新建一个项目生成。"
          );
        } else {
          fail("启动失败：" + raw);
        }
      }
    } finally {
      setBusy("");
    }
  };
  const startBatch = async (count, mode) => {
    const name = projectName();
    try {
      const data = await api("/batch", {
        method: "POST",
        body: JSON.stringify({ name, config, materials, count })
      });
      const list = Array.isArray(data.projects) ? data.projects : [];
      setProjects((prev) => [...list.map((item) => ({ ...item, materials: materials.length, status: "running" })), ...prev]);
      if (list[0]) {
        setProject({ ...list[0], config, materials });
        setStatus({ phase: "starting", progress: 0, message: `批量排队 ${list.length} 个项目`, log: [], artifacts: [] });
      }
      notify(`已提交 ${list.length || count} 个项目的批量任务`);
    } catch (error) {
      notify("批量接口不可用，改用逐个创建\u2026");
      let first = null;
      for (let index = 0; index < count; index += 1) {
        const created = await api("/projects", {
          method: "POST",
          body: JSON.stringify({ name: `${name}（${index + 1}）`, config, materials })
        });
        await api(`/projects/${created.project.id}/run`, {
          method: "POST",
          body: JSON.stringify({ mode, config, materials })
        });
        if (!first) first = created.project;
      }
      if (first) {
        setProject(first);
        setStatus({ phase: "starting", progress: 0, message: `已创建 ${count} 个项目（逐条排队）`, log: [], artifacts: [] });
      }
    }
  };
  const previewTts = async () => {
    setTtsMsg("正在合成试听\u2026");
    try {
      const data = await api("/tts/preview", {
        method: "POST",
        body: JSON.stringify({
          text: "这句话用来试听当前配音效果，音色、语速、音量与音调都会生效。",
          voice: config.voice,
          rate: config.rate,
          pitch: config.pitch,
          volume: config.volume
        })
      });
      const url = data?.url || "";
      if (!url) throw new Error("返回中没有 url");
      setTtsUrl(mediaUrl(url));
      setTtsMsg("");
    } catch (error) {
      setTtsUrl("");
      setTtsMsg(`试听不可用：${error.message}（Host 未提供 /tts/preview 时属预期）`);
    }
  };
  const previewBgm = async () => {
    setBgmMsg("正在合成试听\u2026");
    try {
      const data = await api("/bgm/preview", {
        method: "POST",
        body: JSON.stringify({ preset: config.bgmPreset, volume: config.bgmVolume, seconds: 8 })
      });
      const url = data?.url || "";
      if (!url) throw new Error("返回中没有 url");
      setBgmUrl(mediaUrl(url));
      setBgmMsg("");
    } catch (error) {
      setBgmUrl("");
      setBgmMsg(`试听不可用：${error.message}（Host 未提供 /bgm/preview 时属预期）`);
    }
  };
  const templateOptions = React.useMemo(
    () => [
      ...templates.map((item) => [item.id, item.name]),
      ...customTemplates.map((item) => [`custom:${item.id}`, item.name])
    ],
    [templates, customTemplates]
  );
  const applyTemplate = (value) => {
    const applySubPatch = (subtitlePatch) => {
      const patch2 = { ...subtitlePatch || {} };
      if (patch2.position && config.subtitle.maskOriginal) patch2.position = "mask";
      setSub(patch2);
    };
    if (String(value).startsWith("custom:")) {
      const found2 = customTemplates.find((item) => `custom:${item.id}` === value);
      if (found2) {
        set({ template: value });
        if (found2.subtitle) applySubPatch(found2.subtitle);
        const patch2 = normalizeTemplateBgm(found2.bgm);
        if (patch2) set(patch2);
        notify(`已套用自定义模板「${found2.name}」`);
      }
      return;
    }
    const found = templates.find((item) => item.id === value);
    set({ template: value });
    if (found?.subtitle && Object.keys(found.subtitle).length) applySubPatch(found.subtitle);
    const patch = normalizeTemplateBgm(found?.bgm);
    if (patch) set(patch);
    if (value !== "none") notify(`已套用模板「${found?.name || value}」：字幕样式与 BGM 预设已覆盖`);
  };
  const saveCustomTemplate = () => {
    const next = [
      {
        id: `t${Date.now().toString(36)}`,
        name: `自定义模板 ${customTemplates.length + 1}`,
        subtitle: { ...config.subtitle },
        bgm: {
          bgmMode: config.bgmMode,
          bgmPreset: config.bgmPreset,
          bgmVolume: config.bgmVolume,
          bgmFadeIn: config.bgmFadeIn,
          bgmFadeOut: config.bgmFadeOut,
          bgmDuck: config.bgmDuck
        }
      },
      ...customTemplates
    ].slice(0, 8);
    setCustomTemplates(next);
    try {
      window.localStorage.setItem(CUSTOM_TEMPLATES_KEY, JSON.stringify(next));
    } catch {
    }
    notify(`已保存「${next[0].name}」到本地模板`);
  };
  const modelOptions = React.useMemo(() => {
    if (!models.length) return [[config.model, config.model || "请配置模型"]];
    return models.map((item) => [item.id || item.name, item.name || item.id]);
  }, [models, config.model]);
  const subtitleOptions = SUBTITLE_MODES;
  const materialLabel = SUBTITLE_MODE_LABEL[config.subtitleMode] || "自动识别字幕";
  return React.createElement("div", { className: `app ${collapsed ? "collapsed" : ""}` }, true ? null : React.createElement("aside", { className: "sidebar" }, collapsed ? React.createElement("button", { type: "button", className: "expandbtn", "aria-label": "展开设置栏", onClick: () => setCollapsed(false) }, "\u2630") : React.createElement(React.Fragment, null, React.createElement("div", { className: "sb-head" }, React.createElement("button", { type: "button", className: "sb-back", "aria-label": "收起设置栏", onClick: () => setCollapsed(true) }, "\u2039"), React.createElement("h1", { className: "sb-title" }, "AI 智能视频解说"), React.createElement("div", { className: "sb-sub" }, "适合短剧、影视、纪录片、科普视频，一键生成解说成片"), React.createElement(
    "button",
    {
      type: "button",
      className: "sb-tut",
      onClick: () => {
        window.open("https://www.bilibili.com", "_blank", "noreferrer");
        notify("教程待接入");
      }
    },
    React.createElement("svg", { width: "12", height: "12", viewBox: "0 0 16 16", fill: "none", "aria-hidden": "true" }, React.createElement("rect", { x: "1", y: "3", width: "14", height: "10", rx: "2.4", stroke: "currentColor", strokeWidth: "1.4" }), React.createElement("path", { d: "M6.6 6.2l3.2 1.8-3.2 1.8V6.2z", fill: "currentColor" })),
    "视频教程"
  )), React.createElement("div", { className: "titlebar" }, React.createElement(
    "input",
    {
      value: config.title || "",
      placeholder: "请输入项目标题",
      "aria-label": "项目标题",
      onChange: (event) => set({ title: event.target.value })
    }
  ), React.createElement("span", { className: "tags" }, tagText)), React.createElement("section", { className: "card" }, React.createElement("h2", { className: "card-title" }, "文案来源"), React.createElement("div", { className: "srcs" }, [
    ["custom", "自定义", "使用您输入的视频解说文案，AI分析素材内容，一键匹配画面"],
    ["auto", "AI自动解说", "AI自动分析素材内容，撰写合适的解说文案，并匹配画面"],
    ["script_only", "仅生成文案", "AI自动分析素材内容，将仅创建项目，并生成解说文案"]
  ].map(([id, title, desc]) => React.createElement(
    "div",
    {
      key: id,
      className: `srccard ${config.sourceMode === id ? "on" : ""}`,
      role: "button",
      tabIndex: 0,
      onClick: () => set({ sourceMode: id }),
      onKeyDown: (event) => {
        if (event.key === "Enter" || event.key === " ") set({ sourceMode: id });
      }
    },
    React.createElement("b", null, title),
    React.createElement("span", { className: "srcdesc" }, desc),
    config.sourceMode === id ? React.createElement("i", { className: "tick" }, "\u2713") : null
  ))), config.sourceMode === "custom" ? React.createElement(
    "textarea",
    {
      className: "ta",
      style: { marginTop: 10 },
      placeholder: "粘贴/输入解说文案，按句号、问号或换行分句",
      value: config.customScript,
      onChange: (event) => set({ customScript: event.target.value })
    }
  ) : null), false ? null : React.createElement("section", { className: "card" }, React.createElement("span", { className: "lbl" }, "解说模式"), React.createElement(
    Seg,
    {
      value: config.narrationMode,
      onChange: (value) => set({ narrationMode: value }),
      options: [["full", "全解说"], ["insert", "原片穿插"]]
    }
  ), React.createElement("span", { className: "lbl" }, "时间线模式"), React.createElement(
    Seg,
    {
      value: config.timelineMode || "normal",
      onChange: (value) => set({ timelineMode: value }),
      options: [["normal", "普通"], ["source_locked", "固定时长（单素材）"]]
    }
  ), config.narrationMode === "insert" ? React.createElement(React.Fragment, null, React.createElement("span", { className: "lbl" }, "原片穿插密度"), React.createElement(
    Select,
    {
      value: config.addOriginalDensity || "auto",
      onChange: (value) => value === "custom" ? set({ addOriginalDensity: "custom", originalRatioPct: Number(config.originalRatioPct) >= 10 && Number(config.originalRatioPct) <= 70 ? Math.round(Number(config.originalRatioPct)) : 35, originalRatio: null }) : set({ addOriginalDensity: value, originalRatioPct: null, originalRatio: null }),
      options: [["auto", "自动"], ["low", "低"], ["middle", "中"], ["high", "高"], ["custom", "自定义比例"]],
      ariaLabel: "原片穿插密度"
    }
  )) : null, false ? null : React.createElement(SectionTitle, null, "制作风格"), false ? null : React.createElement("span", { className: "lbl" }, "写作手法"), React.createElement(
    Select,
    {
      value: config.writingStyle || "drama_viral",
      onChange: (value) => set({ writingStyle: value, _legacyWritingStyle: "" }),
      options: WRITING_STYLES.map(([id, name]) => [id, name]),
      ariaLabel: "写作手法"
    }
  ), React.createElement("div", { className: "descbox" }, (WRITING_STYLES.find(([id]) => id === config.writingStyle) || WRITING_STYLES[0])[2], config._legacyWritingStyle ? `（旧项目配置「${config._legacyWritingStyle}」已自动回退到「${WRITING_STYLE_NAME_MAP[config.writingStyle] || "短剧爆款解说（增强）"}」，不改历史稿）` : ""), false ? null : React.createElement("span", { className: "lbl" }, "文案风格"), React.createElement(
    Select,
    {
      value: config.copyStyle || "简洁直接",
      onChange: (value) => set({ copyStyle: value, _legacyCopyStyle: "" }),
      options: COPY_STYLES,
      ariaLabel: "文案风格"
    }
  ), React.createElement("div", { className: "descbox" }, COPY_STYLE_DESCS[config.copyStyle || "简洁直接"] || "", config._legacyCopyStyle ? `（旧项目口吻「${config._legacyCopyStyle}」已映射至「${config.copyStyle || "简洁直接"}」，不改历史稿）` : ""), false ? null : React.createElement("span", { className: "lbl" }, "视频时长"), React.createElement(
    Select,
    {
      value: config.videoDuration || "auto",
      onChange: (value) => set({ videoDuration: value }),
      options: VIDEO_DURATIONS,
      ariaLabel: "视频时长"
    }
  ), React.createElement("div", { className: "thint", style: { marginTop: -4, marginBottom: 6 } }, "选「自动」时按素材集数定时长，不用填字数：", (() => {
    const plan = planForEpisodes((materials || []).length);
    if (!plan) return " 先加素材，这里会显示预计时长";
    return ` 现在 ${plan.episodes} 集 \u2192 旁白约 ${plan.label}（${plan.chars} 字），结构「${plan.template}」，${plan.parts > 1 ? `拆 ${plan.parts} 条` : "单条"}`;
  })()), React.createElement("div", { className: "trow" }, React.createElement("div", { className: "trowhead" }, React.createElement("span", { className: "tname" }, "片头模式"), React.createElement(Select, { value: normalizeOpeningMode(config), onChange: (value) => set({ openingMode: value, hotOpening: value === "highlight_flashback" }), options: OPENING_MODES, ariaLabel: "片头模式" })), (() => { const info = describeOpeningMode(config); return React.createElement("div", { className: "thint", style: info.warn ? { color: "#b45309" } : void 0 }, info.text); })()), React.createElement("div", { className: "trow" }, React.createElement("div", { className: "trowhead" }, React.createElement("span", { className: "tname" }, "自动角色名称"), React.createElement(Switch, { on: !!config.autoRoleNames, onChange: (value) => set({ autoRoleNames: !!value }), label: "自动角色名称" })), React.createElement("div", { className: "thint" }, "开启后，按剧情人物表统一同人称谓、不同角色不串名，未知身份不编造；关闭时保留原片称呼。")), React.createElement("div", { className: "trow" }, React.createElement("div", { className: "trowhead" }, React.createElement("span", { className: "tname" }, "关系称谓优先"), React.createElement(Switch, { on: config.preferRelationNames !== false, onChange: (value) => set({ preferRelationNames: !!value }), label: "关系称谓优先" })), React.createElement("div", { className: "thint" }, "默认优先用女孩/哥哥/父亲/婆婆/老头等直观关系词，仅保留核心姓氏或标志性外号，降低记人名负担与串名风险。")), React.createElement(SectionTitle, null, "视频标题设置"), React.createElement("div", { className: "two" }, React.createElement(
    Select,
    {
      value: config.titleMode,
      onChange: (value) => set({ titleMode: value }),
      options: [["auto", "自动"], ["manual", "手动"]],
      ariaLabel: "标题来源"
    }
  ), React.createElement(
    Select,
    {
      value: config.titleWordCount || config.titleChars || "20-25",
      onChange: (value) => set({ titleWordCount: value, titleChars: value }),
      options: TITLE_WORD_COUNTS,
      ariaLabel: "标题字数"
    }
  ), React.createElement(
    Select,
    {
      value: config.titleCreationFormula || "自动",
      onChange: (value) => set({ titleCreationFormula: value }),
      options: TITLE_FORMULAS,
      ariaLabel: "标题公式"
    }
  )), config.titleMode === "manual" ? React.createElement(
    "input",
    {
      className: "ti",
      style: { marginTop: 10 },
      placeholder: "输入视频标题",
      value: config.titleText || "",
      onChange: (event) => set({ titleText: event.target.value })
    }
  ) : null, React.createElement(SectionTitle, null, "内容引导"), React.createElement(
    "textarea",
    {
      className: "ta",
      placeholder: "视频背景简介",
      value: config.contentGuide || "",
      onChange: (event) => set({ contentGuide: event.target.value })
    }
  ), React.createElement("div", { className: "hint" }, "填写剧情背景/人物关系/平台偏好，AI 会据此调整解说角度（可留空）"), React.createElement(SectionTitle, null, "视频背景 / 剧集信息 / 参考文案"), React.createElement(
    "textarea",
    {
      className: "ta",
      placeholder: "写清人物关系与关键事实，例如：丈夫（男人）、妻子；前男友是妻子的前男友；在餐厅等两个小时的是丈夫；丈夫提出假离婚、后来卖房搬走",
      value: config.videoBackground || "",
      onChange: (event) => set({ videoBackground: event.target.value })
    }
  ), React.createElement("div", { className: "hint" }, "建议写清：谁是妻子的前男友、谁等了两个小时、谁提出假离婚/卖房。AI 会把它作为必须遵守的创作依据，避免把动作安到错误的人身上。"), React.createElement(SectionTitle, null, "剧情硬事实（每行一条，优先级最高）"), React.createElement(
    "textarea",
    {
      className: "ta",
      placeholder: "餐厅等两小时=丈夫方承远\n房车存款归=方承远\n谁给谁道歉=方承远给杜鸣安道歉",
      value: config.factOverrides || "",
      onChange: (event) => set({ factOverrides: event.target.value })
    }
  ), React.createElement("div", { className: "hint" }, "用「问题=答案」一行一条。识别错了也按这里改：用于「谁等了两小时」「房产归谁」「谁给谁道歉」这类反复写反的事实。"), React.createElement(
    "textarea",
    {
      className: "ta",
      style: { marginTop: 8 },
      placeholder: "剧集信息：第几集、前后剧情（短剧建议填写，可留空）",
      value: config.videoSerialInfo || "",
      onChange: (event) => set({ videoSerialInfo: event.target.value })
    }
  ), React.createElement(
    "textarea",
    {
      className: "ta",
      style: { marginTop: 8 },
      placeholder: "参考文案：粘贴希望 AI 模仿风格的解说文案（只学风格，不照抄）",
      value: config.referenceText || "",
      onChange: (event) => set({ referenceText: event.target.value })
    }
  )), React.createElement("details", { className: "card fold" }, React.createElement("summary", null, "项目与运行"), React.createElement("div", { className: "foldbody" }, React.createElement("div", { className: "foldrow" }, React.createElement(
    Select,
    {
      value: project?.id || "",
      onChange: (value) => value ? openProject(value) : openNewProjectDialog(),
      options: [["", "\u2014 手动新建项目 \u2014"], ...projects.map((item) => [item.id, item.name])],
      ariaLabel: "历史项目"
    }
  )), React.createElement("div", { className: "foldbtns" }, React.createElement("button", { type: "button", className: "mini", onClick: removeProject, disabled: !project }, "删除当前项目"), React.createElement("button", { type: "button", className: "mini", onClick: openNewProjectDialog }, "手动新建项目"), running ? React.createElement("button", { type: "button", className: "mini danger", onClick: cancelRun }, "取消任务") : null), React.createElement("div", { className: "health" }, React.createElement("span", { className: `dot ${boot?.ffmpegReady ? "ok" : "bad"}` }), " ffmpeg", React.createElement("span", { className: `dot ${boot?.pythonReady ? "ok" : "bad"}`, style: { marginLeft: 10 } }), " python", React.createElement("span", { className: "healthpath", title: boot?.dataRoot || "" }, boot?.dataRoot || "数据目录未知")), React.createElement("div", { className: "loghead" }, "运行日志", React.createElement("span", { className: "logphase" }, status ? `${status.phase} \xB7 ${status.progress || 0}%` : "未运行")), React.createElement("pre", { className: "log" }, (status?.log || []).slice(-20).join("\n") || "（等待任务）"))))), React.createElement("div", { className: "workspace" }, banner ? React.createElement("div", { className: "banner", role: "alert" }, React.createElement("span", { className: "bannertext" }, banner), React.createElement("button", { type: "button", className: "bannerx", "aria-label": "关闭提示", onClick: () => setBanner("") }, "✕")) : null, /* 方案 A 顶栏 */ React.createElement("header", { className: "a-topbar" },
    React.createElement("div", { className: "a-top-left" },
      React.createElement("span", { className: "a-brand" }, "AI 智能视频解说"),
      React.createElement("span", { className: "a-brand-slash" }, "/"),
      React.createElement("div", { className: "a-proj-wrap" },
        React.createElement("select", {
          className: "a-proj-select",
          "aria-label": "切换项目",
          title: project?.name || config.title || "新建项目",
          value: project?.id || "",
          onChange: (event) => event.target.value ? openProject(event.target.value) : openNewProjectDialog()
        },
          React.createElement("option", { value: "" }, "\u2014 手动新建项目 \u2014"),
          projects.map((item) => React.createElement("option", { key: item.id, value: item.id }, item.name || item.id))
        ),
        React.createElement("button", { type: "button", className: "mini soft", onClick: openNewProjectDialog, title: "手动输入项目名称新建项目" }, "手动新建项目")
      )
    ),
    React.createElement("div", { className: "a-top-right" },
      React.createElement("nav", { className: "a-tool-pills", "aria-label": "辅助功能页面" },
        TOOL_TABS.map(([id, label]) => React.createElement("button", {
          key: id,
          type: "button",
          className: `a-tool-pill ${tab === id ? "on" : ""}`,
          onClick: () => goTab(id)
        }, label))
      ),
      React.createElement("span", { className: "a-mode-label" }, (config && (config.dramaType === "recut" || config.dramaType === "xianxia" || config.dramaType === "guihai")) ? (tab === "pipeline" ? "原片精剪设置" : (tab === "review" ? "原片精剪预览" : (tab === "confirm" ? "成片确认" : (TAB_MODE_TITLE[tab] || "制作与审稿")))) : (TAB_MODE_TITLE[tab] || "制作与审稿"))
    )
  ), /* 方案 A 六步导航条 */ (() => {
    const stepIndexMap = { materials: 1, basic: 2, voice: 2, subtitle: 2, bgm: 2, recut: 2, tasks: 1, fanqie: 1, pipeline: 3, review: 4, script: 4, confirm: 5, publish: 6 };
    const curStep = stepIndexMap[tab] || 3;
    const reachedStep = tab === "publish" ? 6 : (videoArtifact ? Math.max(curStep, 5) : curStep);
    return React.createElement("nav", { className: "a-stepper-bar", "aria-label": "六步工作流向导" },
      React.createElement("div", { className: "a-stepper" },
        WIZARD_STEPS.map(([id, num, label], idx) => {
          const recutDramaStep = config && (config.dramaType === "recut" || config.dramaType === "xianxia" || config.dramaType === "guihai");
          const displayLabel = recutDramaStep && id === "pipeline" ? "原片精剪设置" : (recutDramaStep && id === "review" ? "原片精剪预览" : (recutDramaStep && id === "confirm" ? "成片确认" : label));
          const isActive = (tab === id) || (id === "review" && tab === "script") || (id === "materials" && (tab === "tasks" || tab === "fanqie"));
          const isDone = num <= reachedStep;
          return React.createElement(React.Fragment, { key: id },
            React.createElement("button", {
              type: "button",
              className: `a-step-item ${isActive ? "active" : (isDone ? "done" : "")}`,
              "aria-current": isActive ? "step" : undefined,
              onClick: () => goTab(id)
            },
              React.createElement("span", { className: "a-step-num" }, String(num)),
              React.createElement("span", null, displayLabel)
            ),
            idx < WIZARD_STEPS.length - 1 ? React.createElement("span", { className: `a-step-line ${num < reachedStep ? "done" : ""}`, "aria-hidden": "true" }) : null
          );
        })
      )
    );
  })(), React.createElement("div", { className: "tabpane" }, React.createElement("div", { className: "a-page-inner" }, tab === "basic" ? React.createElement("nav", { className: "a-settings-tabs", role: "tablist", "aria-label": "解说设置分区" }, [["style", "解说与制作风格"], ["voice", "配音"], ["subtitle", "字幕"], ["bgm", "背景音乐"]].map(([sid, slabel]) => React.createElement("button", { key: sid, type: "button", role: "tab", "aria-selected": basicSub === sid, className: `a-settings-tab${basicSub === sid ? " on" : ""}`, onClick: () => goTab(sid === "style" ? "basic" : sid) }, slabel))) : null, status && (status.phase === "failed" || (running && tab === "confirm")) ? React.createElement("div", { className: "runpanel" }, React.createElement("div", { className: "runhead" }, React.createElement("span", { className: "runphase" }, status.phase), React.createElement("span", { className: "runmsg" }, status.message || ""), React.createElement("span", { className: "runpct" }, status.progress || 0, "%"), running ? React.createElement("button", { type: "button", className: "mini danger", onClick: cancelRun }, "取消任务") : null), React.createElement("div", { className: "pbar" }, React.createElement("i", { style: { width: `${clamp(Number(status.progress) || 0, 0, 100)}%` } })), status.error ? React.createElement("div", { className: "runerr" }, status.error) : null, React.createElement("pre", { className: "log runlog" }, (status.log || []).slice(-12).join("\n") || "（等待日志）")) : null, tab === "recut" ? React.createElement(RecutPage, { React: React, api, notify, fail, project, projects, dramaType: config.dramaType }) : null, (tab === "voice" || (tab === "basic" && basicSub === "voice")) ? React.createElement("div", { className: "pane-card" }, React.createElement("div", { className: "setgrid voice-setgrid" }, React.createElement("div", { className: "frow" }, React.createElement("label", null, "音色"), React.createElement(
    Select,
    {
      className: "pselect",
      value: config.voice,
      onChange: (value) => set({ voice: value }),
      options: VOICES.map((item) => [item.id, item.name]),
      ariaLabel: "音色"
    }
  )), React.createElement("div", { className: "frow" }, React.createElement("label", null, "语速"), React.createElement(Select, { className: "pselect", value: config.rate, onChange: (value) => set({ rate: value }), options: RATES, ariaLabel: "语速" })), React.createElement("div", { className: "frow" }, React.createElement("label", null, "音调"), React.createElement(Select, { className: "pselect", value: config.pitch, onChange: (value) => set({ pitch: value }), options: PITCHES, ariaLabel: "音调" }))), React.createElement("div", { className: "inlinerow" }, React.createElement("button", { type: "button", className: "mini", onClick: previewTts }, "试听"), React.createElement("span", { className: "thint" }, "调用 edge-tts 在线合成一段 8 秒试听")), ttsMsg ? React.createElement("div", { className: "inlinewarn" }, ttsMsg) : null, ttsUrl ? React.createElement("audio", { className: "audiobar", controls: true, src: ttsUrl }) : null, React.createElement("div", { className: "divider" }), React.createElement("div", { className: "frow wide" }, React.createElement("label", null, "旁白音量"), React.createElement(
    Range,
    {
      value: config.narrationVolume,
      min: 0.2,
      max: 2,
      step: 0.05,
      onChange: (value) => set({ narrationVolume: value }),
      suffix: "x"
    }
  )), React.createElement("div", { className: "tline" }, React.createElement("span", { className: "tname" }, "对齐原片人声"), React.createElement(
    Switch,
    {
      on: config.matchSourceLoudness !== false,
      onChange: (value) => set({ matchSourceLoudness: value }),
      label: "解说音量对齐原片人声"
    }
  ), React.createElement("span", { className: "thint" }, "量原片人声的响度（LUFS），把解说自动拉到同一档（+1.5 dB 压在原声之上）；「旁白音量」滑块会在自动对齐的基础上继续按比例增减。")), React.createElement("div", { className: "tline" }, React.createElement("span", { className: "tname" }, "背景音乐闪避"), React.createElement("span", { className: `statechip ${config.bgmDuck ? "on" : ""}` }, config.bgmDuck ? "已开启" : "已关闭"), React.createElement("span", { className: "thint" }, "与「背景音乐」页的自动闪避是同一个开关（bgmDuck），在那一页统一配置"), React.createElement("button", { type: "button", className: "linkbtn", onClick: () => goTab("bgm") }, "去设置")), React.createElement("div", { className: "notes" }, React.createElement("div", { className: "frow", style: { alignItems: "flex-start", gap: 10 } }, React.createElement("label", null, "音色克隆"), React.createElement("div", { style: { flex: 1, display: "grid", gap: 6 } }, React.createElement("label", { className: "thint", style: { display: "flex", gap: 6, alignItems: "center" } }, React.createElement(
    "input",
    {
      type: "checkbox",
      checked: Boolean(config.voiceClone?.enabled),
      onChange: (event) => set({ voiceClone: { ...config.voiceClone || {}, enabled: event.target.checked } })
    }
  ), "用「主角本人声音」配音（需本机跑克隆服务：GPT-SoVITS / CosyVoice，接口 /tts）"), React.createElement("div", { style: { display: "flex", gap: 6, flexWrap: "wrap" } }, React.createElement(
    "input",
    {
      style: { flex: "1 1 220px" },
      placeholder: "克隆服务地址，例如 http://127.0.0.1:9880",
      value: config.voiceClone?.url || "",
      onChange: (event) => set({ voiceClone: { ...config.voiceClone || {}, url: event.target.value } })
    }
  ), React.createElement(
    "input",
    {
      style: { flex: "1 1 220px" },
      placeholder: "参考音 wav 路径",
      value: config.voiceClone?.refAudio || "",
      onChange: (event) => set({ voiceClone: { ...config.voiceClone || {}, refAudio: event.target.value } })
    }
  )), React.createElement("div", { style: { display: "flex", gap: 6, flexWrap: "wrap" } }, React.createElement(
    "input",
    {
      style: { flex: "1 1 240px" },
      placeholder: "参考音说的那句台词（prompt_text）",
      value: config.voiceClone?.promptText || "",
      onChange: (event) => set({ voiceClone: { ...config.voiceClone || {}, promptText: event.target.value } })
    }
  ), React.createElement("button", { type: "button", className: "fbtn ghost", onClick: async () => {
    try {
      const first = (materials || []).find((item) => item.path);
      if (!first) {
        fail("先在「素材」页选一部剧");
        return;
      }
      const start = Number(window.prompt("从第几秒开始截？（默认 10）", "10") || 10);
      const end = Number(window.prompt("到第几秒？（默认 16，3\u20136 秒最好）", "16") || 16);
      const result = await api("/voice/reference", {
        method: "POST",
        body: JSON.stringify({ video: first.path, start, end })
      });
      set({ voiceClone: { ...config.voiceClone || {}, refAudio: result.path } });
      ok(`已截参考音 ${result.seconds}s \u2192 ${result.path}`);
    } catch (error) {
      fail(String(error.message || error));
    }
  } }, "从原片截一段主角台词"), React.createElement("button", { type: "button", className: "fbtn ghost", onClick: async () => {
    try {
      const result = await api(`/voice/clone?projectId=${encodeURIComponent(project?.id || "")}`);
      if (result.ok) ok("克隆服务在线，可以开始配音");
      else fail(`克隆不可用：${result.why}（如需在线配音，请先关闭音色克隆）`);
    } catch (error) {
      fail(String(error.message || error));
    }
  } }, "测试克隆服务")), React.createElement("span", { className: "thint" }, "开启后逐句走克隆服务；服务不在线自动回落 edge-tts，配音不会失败。"))), React.createElement("p", null, "默认 edge-tts 在线合成；勾选上面的「音色克隆」并填好服务地址 + 参考音，才会用主角声音。"))) : null, (tab === "subtitle" || (tab === "basic" && basicSub === "subtitle")) ? (() => {
const sub = config.subtitle || {};
const previewRatio = Number(sub.ratio ?? 0.072);
const aspectKey = String(config.aspect || "source");
const CANVAS = { "source": [1920, 1080], "16:9": [1920, 1080], "9:16": [1080, 1920], "1:1": [1080, 1080], "4:3": [1440, 1080] };
const sourceMaterial = aspectKey === "source"
  ? (materials || []).find((item) => Number(item && item.width) > 0 && Number(item && item.height) > 0)
  : null;
const dims = sourceMaterial
  ? [Math.round(Number(sourceMaterial.width)), Math.round(Number(sourceMaterial.height))]
  : (CANVAS[aspectKey] || CANVAS["16:9"]);
const outW = dims[0];
const outH = dims[1];
const isPortrait = outH >= outW;
const frameW = Math.round(outW >= outH ? (aspectKey === "16:9" ? 208 : aspectKey === "1:1" ? 196 : 216) : 162);
const frameH = Math.round(frameW * outH / outW);
const fontSize = Math.max(7, frameH * previewRatio);
const outline = Math.max(0.8, frameH * (Number(sub.outline ?? 4) / 1920));
const perLine = Math.max(1, Number(sub.maxChars) || (isPortrait ? 9 : 18));
const sample = "她拿出三千万，姜小姐笑了，满屋子人却没一个敢接话";
const sampleLine = sample.slice(0, perLine);
const pos = String(sub.position || "bottom");
const band = maskBand(sub);
const masking = !!sub.maskOriginal;
const bandInset = `${clamp(band.insetX || 0, 0, 0.2) * 100}%`;
const anchor = pos === "top" ? { top: "8%" } : pos === "middle" ? { top: "46%" } : pos === "mask" && masking ? { top: `${((band.top + band.height / 2) * 100).toFixed(1)}%`, transform: "translateY(-50%)" } : { bottom: "15%" };
const h = React.createElement;
return h("div", { className: "pane-card subtitle-card" },
  h("div", { className: "subtitle-layout" },
    h("div", { className: "subtitle-controls" },
      h("div", { className: "subtitle-section" },
        h("div", { className: "subtitle-row" },
          h("label", null, "烧录字幕"),
          h(Switch, { on: !!sub.burn, onChange: (value) => setSub({ burn: value }), label: "烧录字幕" }),
          h("span", { className: "thint" }, "关闭后仅输出 subtitles.ass")
        ),
        h("div", { className: "subtitle-row" },
          h("label", null, "双语字幕"),
          h(Switch, { on: !!sub.bilingual, onChange: (value) => setSub({ bilingual: value }), label: "双语字幕" }),
          h("span", { className: "thint" }, "第二行为源语种原文")
        )
      ),
      h("div", { className: "subtitle-section" },
        h("div", { className: "subtitle-row" },
          h("label", null, "原片字幕打码"),
          h(Switch, { on: masking, onChange: toggleMaskOriginal, label: "原片字幕打码" }),
          h("span", { className: "thint", style: MASK_HINT_STYLE }, "先糊掉原片硬字幕（左右留白不碰边框），再把新字幕正好叠在模糊码上面（只处理画面，不改原片）")
        ),
        masking ? h(React.Fragment, null,
          h("div", { className: "subtitle-grid2" },
            h("div", { className: "subtitle-row" },
              h("label", null, "打码方式"),
              h(Seg, { value: sub.maskMode, onChange: (value) => setSub({ maskMode: value }), options: MASK_MODES })
            ),
            h("div", { className: "subtitle-row" },
              h("label", null, "打码区域"),
              h(Select, { className: "pselect", value: sub.maskRegion, onChange: (value) => setSub({ maskRegion: value }), options: MASK_REGIONS, ariaLabel: "打码区域" })
            )
          ),
          sub.maskRegion === "custom" ? h("div", { className: "subtitle-row" },
            h("label", null, "打码范围"),
            h("span", { className: "inlinerow", style: { marginTop: 0 } }, "起始",
              h("input", { className: "numinput", type: "number", min: 30, max: 90, step: 1, value: Math.round((Number(sub.maskTop) || 0.6) * 100), onChange: (event) => setSub({ maskTop: clamp(Number(event.target.value) || 60, 30, 90) / 100 }), "aria-label": "打码起始位置（画面高度百分比）" }),
              "% 高度",
              h("input", { className: "numinput", type: "number", min: 6, max: 35, step: 1, value: Math.round((Number(sub.maskHeight) || 0.22) * 100), onChange: (event) => setSub({ maskHeight: clamp(Number(event.target.value) || 22, 6, 35) / 100 }), "aria-label": "打码高度（画面高度百分比）" }),
              "%")
          ) : null,
          h("div", { className: "subtitle-row" },
            h("span", { className: "thint", style: MASK_HINT_STYLE }, maskRegionHint(sub))
          )
        ) : null
      ),
      h("div", { className: "subtitle-section" },
        h("div", { className: "subtitle-grid2" },
          h("div", { className: "subtitle-row" },
            h("label", null, "字体"),
            h(Select, { className: "pselect", value: sub.font, onChange: (value) => setSub({ font: value }), options: FONTS, ariaLabel: "字幕字体" })
          ),
          h("div", { className: "subtitle-row" },
            h("label", null, "位置"),
            h(Select, { className: "pselect", value: sub.position, onChange: (value) => setSub({ position: value }), options: SUB_POSITIONS, ariaLabel: "字幕位置" })
          )
        ),
        h("div", { className: "subtitle-field" },
          h("label", null, "字号"),
          h("div", { className: "subtitle-slider" },
            h("span", { className: "thint", style: { fontSize: 11 } }, "小"),
            h("input", { type: "range", min: "0.03", max: "0.14", step: "0.002", value: previewRatio, onChange: (event) => setSub({ ratio: Number(event.target.value) }), "aria-label": "字幕字号" }),
            h("span", { className: "thint", style: { fontSize: 11 } }, "大"),
            h("span", { className: "thint subtitle-val" }, `${Math.round(outH * previewRatio)}px \u00B7 ${isPortrait ? "竖屏" : "横屏"}`)
          )
        ),
        h("div", { className: "subtitle-field" },
          h("label", null, "每行字数"),
          h(Range, { value: config.subtitle.maxChars, min: 8, max: 20, step: 1, onChange: (value) => setSub({ maxChars: value }) })
        ),
        h("div", { className: "subtitle-field" },
          h("label", null, "字幕颜色"),
          h("div", { className: "swatches" }, SUB_COLORS.map(([value, name]) => h("button", { key: value, type: "button", className: `sw ${sub.color === value ? "on" : ""}`, style: { background: value }, title: name, "aria-label": `字幕颜色 ${name}`, onClick: () => setSub({ color: value }) })))
        ),
        h("div", { className: "subtitle-field" },
          h("label", null, "描边"),
          h("div", { className: "subtitle-outline-row" },
            h(Range, { value: config.subtitle.outline, min: 0, max: 6, step: 1, onChange: (value) => setSub({ outline: value }) }),
            h("div", { className: "swatches" }, OUTLINE_COLORS.map(([value, name]) => h("button", { key: value, type: "button", className: `sw ${sub.outlineColor === value ? "on" : ""}`, style: { background: value }, title: `描边${name}`, "aria-label": `描边颜色 ${name}`, onClick: () => setSub({ outlineColor: value }) })))
          )
        )
      )
    ),
    h("aside", { className: "subtitle-preview-panel", "aria-label": "字幕实时预览" },
      h("div", { className: "subtitle-preview-title" }, "实时预览", h("span", { className: "thint", style: { fontWeight: 500 } }, `${aspectKey} \u00B7 ${outW}\u00D7${outH}`)),
      h("div", { className: "subtitle-preview-frame", style: { width: frameW, height: frameH } },
        h("div", { style: { position: "absolute", left: 6, top: 6, fontSize: 8, color: "rgba(255,255,255,.45)" } }, aspectKey),
        masking ? h("div", { style: { position: "absolute", left: bandInset, right: bandInset, top: `${band.top * 100}%`, height: `${band.height * 100}%`, border: "1px dashed rgba(255,255,255,.4)", borderRadius: 3, background: "repeating-linear-gradient(135deg, rgba(255,255,255,.13) 0 4px, rgba(255,255,255,.03) 4px 8px)" } }, h("span", { style: { position: "absolute", left: 3, top: 2, fontSize: 7, color: "rgba(255,255,255,.62)" } }, sub.maskMode === "mosaic" ? "马赛克" : "模糊")) : null,
        h("div", { style: { position: "absolute", left: 0, right: 0, ...anchor, padding: "0 6%", textAlign: "center", fontWeight: 700, fontSize, lineHeight: 1.25, color: sub.color || "#FFD75E", WebkitTextStroke: `${outline.toFixed(2)}px ${sub.outlineColor || "#000000"}`, paintOrder: "stroke fill" } },
          h("div", null, sampleLine),
          sub.bilingual ? h("div", { style: { fontSize: Math.round(fontSize * 0.7), marginTop: 2 } }, "Preview: he opened the door") : null
        ),
        pos === "bottom" ? h("div", { style: { position: "absolute", left: 0, right: 0, bottom: 0, height: "15%", borderTop: "1px dashed rgba(255,255,255,.18)" } }) : null
      ),
      h("div", { className: "thint", style: { fontSize: 10.5, textAlign: "center" } }, `成片 ${outW}\u00D7${outH} 等比预览 \u00D7${(frameH / outH).toFixed(2)}`),
      h("div", { className: "subtitle-preview-meta" },
        h("div", null, "字号：", h("b", null, `${Math.round(outH * previewRatio)}px`), " \u00B7 描边：", h("b", null, `${Number(sub.outline ?? 4)}px`)),
        h("div", null, "每行：", h("b", null, `${perLine} 字`), "（单行显示）"),
        h("div", null, "位置：", h("b", null, pos === "top" ? "顶部" : pos === "middle" ? "中部" : pos === "mask" && masking ? "跟随原字幕区" : "底部安全区"))
      )
    )
  ),
  h("div", { className: "notes subtitle-notes" },
    h("p", null, "预览仅示意字号/颜色/描边/位置与打码带范围（非真实模糊）；每行 ", config.subtitle.maxChars, " 字、", config.aspect === "9:16" ? "竖屏默认 9 字" : "横屏默认 18 字", " 会直接写入 ASS 样式，长句自动拆分为连续单行字幕。"),
    masking ? h("p", null, "原片字幕打码在成片阶段执行：", maskRegionHint(sub), "；打码方式 ", sub.maskMode === "blur" ? "模糊" : "马赛克", "；「位置」选「跟随原字幕区」时新字幕垂直居中对齐检测到的字幕范围。") : null
  )
);
})() : null, (tab === "bgm" || (tab === "basic" && basicSub === "bgm")) ? React.createElement("div", { className: "pane-card bgm-pane" }, React.createElement("span", { className: "lbl" }, "音乐来源"), React.createElement(Seg, { className: "bgmseg", value: config.bgmMode, onChange: (value) => set({ bgmMode: value }), options: BGM_MODES }), config.bgmMode === "builtin" ? React.createElement("div", { className: "block" }, React.createElement("span", { className: "lbl", style: { marginTop: 14 } }, "内置铺底音色"), React.createElement(
    Select,
    {
      value: config.bgmPreset,
      onChange: (value) => set({ bgmPreset: value }),
      options: BGM_PRESETS,
      ariaLabel: "内置铺底音色"
    }
  ), React.createElement("div", { className: "inlinerow" }, React.createElement("button", { type: "button", className: "mini", onClick: previewBgm }, "试听"), React.createElement("span", { className: "thint" }, "由 ffmpeg 现场合成，非版权曲库")), bgmMsg ? React.createElement("div", { className: "inlinewarn" }, bgmMsg) : null, bgmUrl ? React.createElement("audio", { className: "audiobar", controls: true, src: bgmUrl }) : null) : null, config.bgmMode === "file" ? React.createElement("div", { className: "block" }, React.createElement("span", { className: "lbl", style: { marginTop: 14 } }, "本地音乐文件"), React.createElement("div", { className: "inlinerow" }, React.createElement(
    "input",
    {
      className: "ti",
      placeholder: "D:\\\\music\\\\bgm.mp3",
      value: config.bgm || "",
      onChange: (event) => set({ bgm: event.target.value })
    }
  ), React.createElement(
    "button",
    {
      type: "button",
      className: "mini",
      onClick: async () => {
        const picked = await pickOneFile(config.bgm || "", "audio");
        if (picked) set({ bgm: picked });
      }
    },
    "浏览"
  )), React.createElement(BgmLibrary, { value: config.bgm || "", onPick: (path) => set({ bgm: path }) })) : null, React.createElement("div", { className: "divider" }), React.createElement("div", { className: "frow wide" }, React.createElement("label", null, "音量"), React.createElement(
    Range,
    {
      value: config.bgmVolume ?? 1,
      min: 0,
      max: 1.5,
      step: 0.05,
      onChange: (value) => set({ bgmVolume: value }),
      suffix: (config.bgmVolume ?? 1) <= 0 ? ` \u00B7 静音` : ` \u00B7 ${(20 * Math.log10(Math.max(0.001, config.bgmVolume ?? 1))) >= 0 ? "+" : ""}${(20 * Math.log10(Math.max(0.001, config.bgmVolume ?? 1))).toFixed(1)} dB`
    }
  )), React.createElement("div", { className: "thint", style: { marginTop: 4, lineHeight: 1.6 } }, "调整成片混音里 BGM 的实际音量，0 为静音；改完需重新生成或重新导出成片。"), React.createElement("div", { className: "frow wide" }, React.createElement("label", null, "淡入"), React.createElement(Range, { value: config.bgmFadeIn, min: 0, max: 5, step: 0.1, onChange: (value) => set({ bgmFadeIn: value }), suffix: "s" })), React.createElement("div", { className: "frow wide" }, React.createElement("label", null, "淡出"), React.createElement(Range, { value: config.bgmFadeOut, min: 0, max: 5, step: 0.1, onChange: (value) => set({ bgmFadeOut: value }), suffix: "s" })), React.createElement("div", { className: "tline" }, React.createElement("span", { className: "tname" }, "自动闪避"), React.createElement(Switch, { on: !!config.bgmDuck, onChange: (value) => set({ bgmDuck: value }), label: "背景音乐自动闪避" }), React.createElement("span", { className: "thint" }, "旁白出现时用 sidechain 自动压低背景音乐")), React.createElement("div", { className: "tline" }, React.createElement("span", { className: "tname" }, "跳过爆款开头"), React.createElement(Switch, { on: !!config.bgmSkipHook, onChange: (value) => set({ bgmSkipHook: value }), label: "背景音乐跳过爆款开头" }), React.createElement("span", { className: "thint" }, "开头几秒是原片冲突钩子，只有原声；BGM 从解说正文才开始铺底")), React.createElement("div", { className: "notes" }, React.createElement("p", null, "当前：", BGM_MODES.find(([id]) => id === config.bgmMode)?.[1] || "无", config.bgmMode === "builtin" ? ` \xB7 ${BGM_PRESETS.find(([id]) => id === config.bgmPreset)?.[1] || "紧张"}` : "", config.bgmMode === "file" ? ` \xB7 ${config.bgm || "未选择文件"}` : "", " \xB7 音量 ", config.bgmVolume))) : null, tab === "script" ? React.createElement("div", { className: "pane-card" }, running ? React.createElement("div", { className: "scriptprogress" }, React.createElement("div", { className: "sp-head" }, React.createElement("span", null, "正在出脚本：", status?.stage || status?.phase), React.createElement("span", null, Math.round(Number(status?.progress) || 0), "%")), React.createElement("div", { className: "sp-bar" }, React.createElement("div", { className: "sp-fill", style: { width: `${Math.max(2, Math.min(100, Number(status?.progress) || 0))}%` } })), React.createElement("div", { className: "hint", style: { marginTop: 6 } }, status?.message || "转写 \u2192 剧情识别 \u2192 分章写文案\u2026")) : null, React.createElement(SectionTitle, null, "脚本预览 \xB7 出片前先改稿"), React.createElement("div", { className: "hint" }, "先生成脚本（只出文案，不合成），在这里逐行改；点「保存」时系统会 diff 出你改了什么， 归到「主语/事实/数字/长度/口语」几类沉淀成易错点，下一轮自动避免。确认无误再开渲。"), React.createElement("div", { className: "rowline" }, React.createElement("span", { className: "rlabel" }, "标题"), React.createElement("div", { className: "rctl" }, React.createElement(
    "input",
    {
      className: "ta",
      style: { minHeight: 0, height: 34 },
      placeholder: "脚本标题（可留空）",
      value: scriptTitle,
      onChange: (event) => setScriptTitle(event.target.value)
    }
  ))), React.createElement("div", { className: "rowline" }, React.createElement("span", { className: "rlabel" }, "操作"), React.createElement("div", { className: "rctl", style: { display: "flex", gap: 8, flexWrap: "wrap" } }, React.createElement("button", { type: "button", className: "fbtn ghost", onClick: loadScript }, "读取脚本"), React.createElement("button", { type: "button", className: "fbtn ghost", disabled: !!busy, onClick: () => startRun("review") }, "生成脚本（不渲染）"), React.createElement("button", { type: "button", className: "fbtn ghost", onClick: () => saveScript() }, "保存修改"), React.createElement("button", { type: "button", className: "fbtn primary", disabled: !!busy || running, onClick: confirmRender }, "确认开渲"))), React.createElement(
    "textarea",
    {
      className: "ta",
      style: { minHeight: 360, fontFamily: "ui-monospace, Consolas, monospace", lineHeight: 1.7 },
      placeholder: "一行一句，改完保存",
      value: scriptText,
      onChange: (event) => setScriptText(event.target.value),
      spellCheck: false
    }
  ), React.createElement("div", { className: "hint" }, scriptInfo || "还没有载入脚本"), learned.length ? React.createElement("div", { className: "notes" }, React.createElement("b", null, "本次学到 ", learned.length, " 条易错点"), learned.slice(0, 8).map((item, index) => React.createElement("p", { key: index }, React.createElement("span", { className: "nlabel" }, item.bucket), item.before ? ` ${item.before}` : "（新增）", item.after ? ` \u2192 ${item.after}` : "（删除）"))) : null) : null, ((["basic","pipeline","review"].includes(tab) || (tab === "confirm" && ["recut","xianxia","guihai"].includes(String(config && config.dramaType || "")))) && !(tab === "basic" && basicSub !== "style")) ? (window.__AIV_STUDIO_A__?.StudioAView
    ? React.createElement(window.__AIV_STUDIO_A__.StudioAView, {
        page: tab,
        React: React,
        api,
        artifactUrl,
        project,
        projects,
        materials,
        totalDuration,
        config,
        onConfig: (patch) => set(patch),
        script,
        status,
        running,
        busy,
        videoArtifact,
        WRITING_STYLES,
        COPY_STYLES,
        COPY_STYLE_DESCS,
        GENRES,
        VIDEO_DURATIONS,
        Switch,
        onStartRun: startRun,
        onGoTab: goTab,
        onGoPublish: () => goTab("publish"),
        onReloadArtifacts: loadArtifacts,
        onConfirmRender: renderConfirmedScript,
        notify,
        fail,
        renderSixStepPipeline: () => React.createElement(ReviewBoundary, null, React.createElement(ReviewPage, {
          api, API, artifactUrl, projectId: project?.id || "", projectName: project?.name || "",
          materials, config, models, modelCatalog, onReloadModels: reloadModels, onConfig: (patch) => set(patch), key: project?.id || "new",
          onSelectProject: (id) => id ? openProject(id) : newProject(), onGoPublish: () => goTab("publish"),
          notify, onReloadArtifacts: loadArtifacts, onError: fail, parentBusy: !!busy || running, embeddedInStudio: true
        }))
      })
    : React.createElement(ReviewBoundary, null, React.createElement(
    ReviewPage,
    {
      api,
      API,
      artifactUrl,
      projectId: project?.id || "",
      projectName: project?.name || "",
      materials,
      config,
      models,
      modelCatalog,
      onReloadModels: reloadModels,
      onConfig: (patch) => set(patch),
      key: project?.id || "new",
      onSelectProject: (id) => id ? openProject(id) : newProject(),
      onGoPublish: () => goTab("publish"),
      notify,
      onReloadArtifacts: loadArtifacts, onError: fail, parentBusy: !!busy || running
    }
  ))) : null, tab === "confirm" ? React.createElement(React.Fragment, null,
    window.__AIV_EDITION_PANEL__?.EditionPanel ? React.createElement(window.__AIV_EDITION_PANEL__.EditionPanel, {
      React: React,
      api,
      artifactUrl,
      projectId: project?.id || "",
      projectName: project?.name || "",
      config,
      onConfig: (patch) => set(patch),
      notify,
      fail,
      onGoPublish: () => goTab("publish"),
      publish,
      videoArtifact,
      onCopyPublish: async (pub) => {
        const text = (pub && (pub.text || `${pub.title}\n\n${pub.description} ${(pub.hashtags || []).join(" ")}`)) || "";
        if (!text) return;
        const ok2 = await copyText(text);
        if (ok2) notify("已复制：标题 + 描述 + 话题");
        else setFallbackText(text);
      },
      onExportJianying: async () => {
        if (!project) return;
        try {
          await api(`/projects/${project.id}/export-jianying`, { method: "POST" });
          notify("正在导出剪映包：片段 + 配音 + SRT");
          setStatus((prev) => ({ ...prev || {}, phase: "starting", progress: 1, message: "导出剪映包" }));
        } catch (error) {
          fail("导出剪映包失败：" + error.message);
        }
      }
    }) : null,
    React.createElement("div", { className: "a-studio-bottom" },
      React.createElement("button", { type: "button", className: "fbtn ghost", onClick: () => goTab("review") }, "\u2190 返回审阅稿件"),
      React.createElement("button", { type: "button", className: "fbtn primary", onClick: () => goTab("publish") }, "选择发布账号 \u2192")
    )
  ) : null, tab === "fanqie" ? fanqieContent() : null, tab === "tasks" ? sh("section", { className: "pane-card xt-tasks" },
    sh("div", {className:"vs-title xt-heading"}, sh("span", null, "星图获取素材"),
      sh("div", {className:"xt-actions"},
        sh("button", {type:"button", className:"linkbtn", onClick:() => goTab("materials")}, "返回导入素材"),
        sh("button", {type:"button", className:"mini", onClick:hardReload, title:UI_BUILD}, "重载界面"),
        sh("button", {type:"button", className:"fbtn primary", onClick:async () => {
          try {
            await api("/tasks/open-starmap", {method:"POST"});
            setTaskMsg("打开巨量星图后，复制任务标题和百度网盘链接，粘贴到这里");
          } catch (err) { setTaskMsg("打开巨量星图失败，请重试。" + err.message); }
        }}, "打开巨量星图"))),
    sourcePath("原片保存目录", starRoot, true),
    sh("div", { className: "xt-market", "aria-label": "巨量星图投稿任务" },
      sh("div", { className: "xt-heading" },
        sh("strong", null, "巨量星图 · 投稿任务"),
        sh("div", { className: "xt-actions", style: { marginLeft: "auto" } },
          (marketNeedLogin || myTasksNeedLogin) ? sh("button", { type: "button", className: "fbtn", disabled: !!marketBusy, onClick: loginXingtuMarket }, marketBusy === "login" ? "等待扫码…" : "打开星图登录") : null,
          sh("button", { type: "button", className: "fbtn primary", disabled: !!marketBusy, onClick: () => loadMarketTasks({ page: 1 }) }, marketBusy === "loading" ? "读取中…" : (marketTasks.length ? "重新获取" : "获取任务"))
        )
      ),
      sh("p", { className: "hint", style: { margin: "8px 0" } }, "后台静默读取巨量星图「任务大厅 → 投稿任务」（不弹出浏览器）；固定筛选：行业「传媒资讯 / 短剧」、剩余预算「不限制剩余预算」；开始时间与排序支持下拉切换。仅首次使用或登录失效时点击「打开星图登录」扫码授权。"),
      sh("div", { className: "xt-m-filter", "data-market-filter-panel": "1" },
        sh("div", { className: "xt-m-filter-row" },
          sh("input", {
            className: "ti xt-m-search",
            type: "search",
            placeholder: "请输入任务名称/ID",
            value: marketKeyword,
            "aria-label": "星图任务搜索",
            onChange: (event) => setMarketKeyword(event.target.value),
            onKeyDown: (event) => {
              if (event.key === "Enter") {
                event.preventDefault();
                void loadMarketTasks({ page: 1, keyword: marketKeyword });
              }
            }
          }),
          sh("span", { className: "xt-m-fixed", "data-market-fixed": "industry", title: "固定筛选条件" }, "行业：传媒资讯 / 短剧"),
          sh("span", { className: "xt-m-fixed", "data-market-fixed": "budget", title: "固定筛选条件" }, "剩余预算：不限制剩余预算"),
          sh("label", { className: "xt-m-select-label" }, "开始时间",
            sh("select", {
              className: "pselect",
              "aria-label": "开始时间",
              "data-market-select": "days",
              value: String(marketDays),
              disabled: !!marketBusy,
              onChange: (event) => {
                const value = Number(event.target.value) || 30;
                setMarketDays(value);
                if (marketTasks.length) void loadMarketTasks({ page: 1, days: value });
              }
            }, marketDaysOptions.map((opt) => sh("option", { key: "md-" + opt.value, value: String(opt.value) }, opt.label)))
          ),
          sh("label", { className: "xt-m-select-label" }, "排序",
            sh("select", {
              className: "pselect",
              "aria-label": "排序方式",
              "data-market-select": "orderBy",
              value: marketOrderBy,
              disabled: !!marketBusy,
              onChange: (event) => {
                const value = event.target.value;
                setMarketOrderBy(value);
                if (marketTasks.length) void loadMarketTasks({ page: 1, orderBy: value });
              }
            }, marketOrderOptions.map((opt) => sh("option", { key: "mo-" + opt.value, value: opt.value }, opt.label)))
          ),
          sh("button", {
            type: "button",
            className: "linkbtn",
            disabled: !!marketBusy,
            onClick: () => {
              setMarketKeyword("");
              setMarketDays(30);
              setMarketOrderBy("algorithm");
              if (marketTasks.length) void loadMarketTasks({ page: 1, days: 30, orderBy: "algorithm", keyword: "" });
            }
          }, "重置筛选")
        )
      ),
      marketMsg ? sh("div", { className: "hint", style: { margin: "8px 0", color: marketNeedLogin ? "#b45309" : "var(--text-2)" }, "data-market-msg": "1" }, marketMsg) : null,
      marketTasks.length ? sh("div", { className: "xt-m-list", "data-market-list": "1" }, marketTasks.map((item) => renderMarketCard(item))) : null,
      marketTasks.length ? sh("div", { className: "xt-m-pagination" },
        sh("span", { className: "hint", "data-market-count": String(marketTasks.length) },
          `已加载 ${marketTasks.length} 条` + (marketMeta?.total ? ` · 平台匹配共 ${marketMeta.total} 条` : "")
          + ` · 筛选：行业 传媒资讯/短剧 · 剩余预算不限制 · ${marketDaysLabel(marketDays)} · ${marketOrderLabel(marketOrderBy)}`
          + (marketKeyword.trim() ? ` · 关键词「${marketKeyword.trim()}」` : "")
        ),
        marketMeta?.hasMore ? sh("button", {
          type: "button",
          className: "fbtn",
          disabled: !!marketBusy,
          onClick: () => loadMarketTasks({ page: (marketMeta?.page || marketPage) + 1 })
        }, marketBusy === "more" ? "加载中…" : "加载更多") : null
      ) : null
    ),
    sh("div", { className: "xt-my-tasks", "aria-label": "我的星图任务" },
      sh("div", { className: "xt-heading" },
        sh("strong", null, "我的任务（已接受的星图任务）"),
        sh("div", { className: "xt-actions", style: { marginLeft: "auto" } },
          myTasksNeedLogin ? sh("button", { type: "button", className: "fbtn", disabled: !!marketBusy, onClick: loginXingtuMarket }, marketBusy === "login" ? "等待扫码…" : "打开星图登录") : null,
          sh("button", { type: "button", className: "fbtn primary", disabled: !!myTasksBusy, onClick: () => void loadMyTasks() }, myTasksBusy === "loading" ? "读取中…" : (myTasks.length ? "刷新我的任务" : "获取我的任务"))
        )
      ),
      sh("p", { className: "hint", style: { margin: "8px 0" } }, "后台静默读取当前账号已接受的星图短剧任务（不弹出浏览器）；选择任务并点击「下载素材」或「下载所选素材」，会自动提取网盘链接、写入下方任务列表，并唤起下载到所选本地文件夹。"),
      sh("div", { className: "xt-my-bar", "data-my-tasks-bar": "1" },
        sh("div", { className: "xt-my-folder" },
          sh("span", null, "下载目录"),
          sh("span", { className: "xt-my-folder-path", title: myTasksTargetDir || starRoot || "默认原片目录" }, myTasksTargetDir || starRoot || "默认原片目录"),
          sh("button", { type: "button", className: "mini soft", disabled: !!myTasksBusy, onClick: () => void chooseMyTasksDir() }, "选择文件夹"),
          myTasksTargetDir ? sh("button", { type: "button", className: "linkbtn", disabled: !!myTasksBusy, onClick: () => setMyTasksTargetDir("") }, "恢复默认") : null
        ),
        sh("div", { className: "xt-my-pills", style: { marginLeft: "auto" } },
          [
            ["in_progress", `进行中${myTasksCounts.in_progress ? ` (${myTasksCounts.in_progress})` : ""}`],
            ["done", `已完成${myTasksCounts.done ? ` (${myTasksCounts.done})` : ""}`],
            ["all", `全部${myTasksCounts.all ? ` (${myTasksCounts.all})` : ""}`]
          ].map(([val, lbl]) => sh("button", {
            key: "mst-" + val,
            type: "button",
            className: "mini " + (myTasksStatus === val ? "primary" : "ghost"),
            disabled: !!myTasksBusy,
            onClick: () => void loadMyTasks(val)
          }, lbl))
        )
      ),
      myTasks.length ? sh("div", { className: "xt-my-bar" },
        sh("input", {
          className: "ti xt-m-search",
          type: "search",
          placeholder: "搜索已接受的剧名 / 品牌 / 任务ID",
          value: myTasksKeyword,
          "aria-label": "搜索我的任务",
          onChange: (event) => setMyTasksKeyword(event.target.value)
        }),
        sh("button", {
          type: "button",
          className: "mini ghost",
          disabled: !!myTasksBusy || !myTasksFiltered.length,
          onClick: () => {
            const allChecked = myTasksFiltered.length > 0 && myTasksFiltered.every((t) => myTasksSelected[t.taskId]);
            if (allChecked) setMyTasksSelected({});
            else {
              const map = {};
              myTasksFiltered.forEach((t) => { map[t.taskId] = true; });
              setMyTasksSelected(map);
            }
          }
        }, myTasksFiltered.length > 0 && myTasksFiltered.every((t) => myTasksSelected[t.taskId]) ? "取消全选" : "全选当前"),
        sh("span", { className: "hint" }, `已选 ${selectedMyTaskItems.length} 项`),
        sh("button", {
          type: "button",
          className: "fbtn primary",
          style: { marginLeft: "auto" },
          disabled: !!myTasksBusy || !selectedMyTaskItems.length,
          onClick: () => void downloadMyTaskItems(selectedMyTaskItems)
        }, myTasksBusy === "batch" ? "正在获取并下载…" : `下载所选素材（${selectedMyTaskItems.length}）`)
      ) : null,
      myTasksMsg ? sh("div", { className: "hint", style: { margin: "8px 0", color: myTasksNeedLogin ? "#b45309" : "var(--text-2)" }, "data-my-tasks-msg": "1" }, myTasksMsg) : null,
      myTasks.length
        ? (myTasksFiltered.length
            ? sh("div", { className: "xt-m-list", "data-my-tasks-list": "1" }, myTasksFiltered.map(renderMyTaskCard))
            : sh("div", { className: "xt-c-empty" }, "没有匹配的已接受任务。"))
        : null
    ),
    sh("p", {className:"xt-instructions"}, "接单后粘贴任务标题和网盘链接，点击「添加任务」。在任务中选择「下载到原片」，下载完成后按选集导入。已有文件可直接选目录。"),
    sh(
    "textarea",
    {
      className: "ta",
      style: { minHeight: 96 },
      placeholder: "把星图任务页整段粘进来，例如：\n《离婚见真心》第 1-29 集\nhttps://pan.baidu.com/s/xxxx 提取码: abcd",
      value: taskText,
      "aria-label": "星图任务内容",
      onChange: (event) => setTaskText(event.target.value)
    }
  ), React.createElement("div", { className: "rowline" }, React.createElement("span", { className: "rlabel" }, "加入"), React.createElement("div", { className: "rctl", style: { display: "flex", gap: 8 } }, React.createElement("button", { type: "button", className: "fbtn primary", onClick: addTask }, "添加任务"), React.createElement("button", { type: "button", className: "fbtn ghost", onClick: loadTasks }, "刷新任务"))), taskMsg ? React.createElement("div", { className: "hint" }, taskMsg) : null, tasks.length ? React.createElement("div", { className: "tasklist" }, tasks.map((task) => React.createElement("div", { className: "taskrow", key: task.id }, React.createElement("div", { className: "taskmain" }, React.createElement("div", { className: "tasktitle" }, task.title), React.createElement("div", { className: "hint taskhint" }, task.note || task.drama || ""), task.folder ? sourcePath("本剧原片目录",task.folder,false) : null, task.folder ? sh("div",{className:"hint taskhint"},task.cover ? "封面已归档" : "封面未匹配") : null), React.createElement("div", { className: "taskmeta" }, React.createElement("span", { className: `statechip ${task.status === "review" ? "on" : ""}` }, task.status), React.createElement("span", { className: "hint" }, task.shareUrl ? "网盘已解析" : "无链接")), React.createElement("div", { className: "taskacts" }, React.createElement("button", { type: "button", className: "linkbtn", disabled: !task.shareUrl, title:task.shareUrl ? "调起百度网盘" : "未识别网盘链接，可直接选择本地原片目录", onClick: () => taskAction(task, "download", "调起百度网盘") }, "下载到原片"), React.createElement("button", { type: "button", className: "linkbtn", onClick: () => removeTask(task) }, "删除")), React.createElement("div", { className: "taskflow" }, React.createElement("div", { className: "flowsteps" }, ["素材", "脚本", "BGM", "成片"].map((label, index) => {
    const state = flowStateOf(task, flows[task.id], index);
    return React.createElement("span", { key: label, className: `flowstep ${state}` }, React.createElement("b", null, index + 1), label);
  })), React.createElement("div", { className: "flowacts" }, React.createElement(
    "input",
    {
      className: "ta taskselect",
      placeholder: "选集：1-5,8,12 留空=全部",
      value: flows[task.id]?.select || "",
      onChange: (event) => setFlow(task.id, { select: event.target.value, selectionDirty: true, message: "选集已修改：请点「按选集重建」，将只使用你选择的集数重新生成脚本" })
    }
  ), React.createElement("button", {
    type: "button", className: "fbtn ghost", disabled: running || flows[task.id]?.step === "importing",
    title: "选择原片文件夹，并按当前选集重新导入", onClick: () => startFlow(task, true)
  }, "重选目录"), (() => {
    const flow = flows[task.id] || {};
    if (!flow.projectId) {
      return React.createElement("button", { type: "button", className: "fbtn primary", disabled: running || flow.step === "importing", onClick: () => startFlow(task) }, flow.step === "importing" ? "导入中\u2026" : "导入素材");
    }
    if (flow.step === "scripting") {
      return React.createElement("button", { type: "button", className: "fbtn", disabled: true }, "出脚本中\u2026");
    }
    if (flow.step === "review") {
      return React.createElement(React.Fragment, null, React.createElement("button", { type: "button", className: "fbtn ghost", onClick: async () => {
        await loadArtifacts(flow.projectId);
        setTab("script");
      } }, "看脚本"), React.createElement("button", { type: "button", className: "fbtn ghost", onClick: async () => {
        await loadArtifacts(flow.projectId);
        goTab("voice");
      } }, "配音"), React.createElement("button", { type: "button", className: "fbtn ghost", onClick: () => cycleBgm(task) }, "BGM：", BGM_LABEL[flow.bgm || "tension"]), React.createElement("button", { type: "button", className: "fbtn primary", onClick: () => renderFlow(task) }, "出视频"));
    }
    if (flow.step === "rendering") {
      return React.createElement("button", { type: "button", className: "fbtn", disabled: true }, "出视频中\u2026");
    }
    if (flow.step === "done") {
      return React.createElement(React.Fragment, null, React.createElement("span", { className: "statechip on" }, "已完成"), React.createElement("button", { type: "button", className: "fbtn ghost", onClick: async () => {
        await loadArtifacts(flow.projectId);
        setTab("materials");
      } }, "看成片"), React.createElement("button", { type: "button", className: "fbtn primary", onClick: async () => {
        await openProject(flow.projectId);
        goTab("publish");
      } }, "去发布"));
    }
    if (flow.step === "imported") {
      return React.createElement(React.Fragment, null, React.createElement("button", { type: "button", className: "fbtn primary", onClick: async () => {
        await openProject(flow.projectId);
        setTab("script");
      } }, "去脚本页"), React.createElement("button", { type: "button", className: "fbtn ghost", onClick: async () => {
        await openProject(flow.projectId);
        setTab("materials");
      } }, "看素材"));
    }
    return React.createElement("button", { type: "button", className: "fbtn primary", onClick: () => startFlow(task) }, "继续");
  })(), flows[task.id]?.projectId ? React.createElement(React.Fragment, null, React.createElement("button", { type: "button", className: "fbtn ghost", disabled: running, onClick: () => startFlow(task) }, "按选集重建"), React.createElement(
    "button",
    {
      type: "button",
      className: "linkbtn",
      onClick: () => setFlow(task.id, { projectId: "", step: "", autoStarted: false, message: "已清空，可重新填选集导入" })
    },
    "清空流程"
  )) : null), flows[task.id]?.message ? React.createElement("div", { className: "hint taskhint" }, flows[task.id].message) : null)))) : React.createElement("div", { className: "strip-empty", style: { marginTop: 12 } }, "还没有任务：接单后把任务页内容粘进来")) : null, tab === "materials" ? sh(React.Fragment, null, materialSources(), fanqieDetails(), sh("div", { className: "pane-card" }, React.createElement("div", { className: "vs-title" }, "本地素材"), React.createElement("div", { className: "inlinerow" }, React.createElement(
    "input",
    {
      className: "ti grow",
      placeholder: "素材目录，点「选择文件夹」从原片开始",
      value: dir,
      onChange: (event) => setDir(event.target.value)
    }
  ), React.createElement("button", { type: "button", className: "bluebtn", onClick: pickMaterialFolder, disabled: busy === "scan" }, "选择文件夹"), React.createElement("button", { type: "button", className: "mini", onClick: () => scan(), disabled: busy === "scan" }, busy === "scan" ? "扫描中\u2026" : "扫描"), React.createElement("button", { type: "button", className: "mini", onClick: addFiles, disabled: busy === "add" }, "添加文件")), React.createElement("div", { className: "hint" }, "「选择文件夹」默认打开原片目录（", materialRoot() || "~/Desktop/短剧解说/原片", "）；选到某一部就自动扫描。 支持 mp4/mov/mkv/avi/wmv/flv/webm/m4v/ts；单批最多 30 个素材、总时长 \u2264180 分钟。"), materials.length ? React.createElement(React.Fragment, null, React.createElement("div", { className: "sum" }, "共 ", React.createElement("b", null, materials.length), " 个素材 \xB7 总时长 ", React.createElement("b", null, fmtSpoken(totalDuration)), materials.length > 30 || totalDuration > 180 * 60 ? React.createElement("span", { className: "over" }, " 超出上限：最多 30 个素材 / 180 分钟") : null), React.createElement("table", { className: "mtab" }, React.createElement("thead", null, React.createElement("tr", null, React.createElement("th", { style: { width: 78 } }, "缩略图"), React.createElement("th", null, "文件名"), React.createElement("th", { style: { width: 74 } }, "时长"), React.createElement("th", { style: { width: 92 } }, "分辨率"), React.createElement("th", { style: { width: 72 } }, "编码"), React.createElement("th", { style: { width: 82 } }, "大小"), React.createElement("th", { style: { width: 56 } }))), React.createElement("tbody", null, materials.map((item) => React.createElement("tr", { key: item.path }, React.createElement("td", null, React.createElement(Thumb, { path: item.path })), React.createElement("td", { className: "cellname", title: item.path }, item.name), React.createElement("td", null, fmtDuration(item.duration)), React.createElement("td", null, item.width && item.height ? `${item.width}\xD7${item.height}` : "\u2014"), React.createElement("td", null, item.codec || "\u2014"), React.createElement("td", null, fmtSize(item.size)), React.createElement("td", null, React.createElement("button", { type: "button", className: "linkbtn", onClick: () => removeMaterial(item.path) }, "移除"))))))) : React.createElement("div", { className: "strip-empty", style: { marginTop: 12 } }, "暂无素材：填写目录后点「扫描」，或用「添加文件」选择视频")), openArtifacts.length ? React.createElement(Artifacts, { projectId: project?.id, items: openArtifacts }) : null) : null, tab === "publish" && window.__AIV_PUBLISH_PAGE__?.PublishPage ? React.createElement(window.__AIV_PUBLISH_PAGE__.PublishPage, {
    React: React,
    api,
    artifactUrl,
    project,
    projects,
    onSelectProject: (id) => id ? openProject(id) : newProject(),
    notify,
    fail,
    onLegacyDouyinFill: project ? async () => {
      try {
        const result = await api(`/projects/${project.id}/publish-douyin`, { method: "POST", body: JSON.stringify({ mode: "fill" }) });
        notify(result.stageNote || `已调起原单账号发布器（${result.mode}）`);
      } catch (error) {
        fail("原抖音单号填表失败：" + error.message);
      }
    } : null
  }) : null, tab === "materials" ? React.createElement("div", { className: "a-studio-bottom" },
    React.createElement("div", { className: "a-studio-status" }, materials.length ? `已导入 ${materials.length} 个素材 · 总时长 ${fmtSpoken(totalDuration)}` : "请先扫描原片目录或添加视频文件"),
    React.createElement("div", { style: { display: "flex", gap: 10 } },
      React.createElement("button", { type: "button", className: "fbtn ghost", onClick: () => goTab("basic") }, "下一步：解说设置 →")
    )
  ) : null))), renderMarketDetailModal(), newProjectOpen ? React.createElement("div", { className: "pub-modal-mask", role: "dialog", "aria-modal": "true", "aria-label": "手动新建项目", onClick: (event) => { if (event.target === event.currentTarget) closeNewProjectDialog(); } },
    React.createElement("div", { className: "pub-modal", style: { width: 460 } },
      React.createElement("div", { className: "vs-title" }, "手动新建项目"),
      React.createElement("div", { className: "hint", style: { marginBottom: 10 } }, "输入项目名称后创建项目；当前已选素材（", materials.length, " 个）和设置会一并保存到新项目。"),
      React.createElement("input", {
        className: "ti",
        style: { width: "100%", boxSizing: "border-box" },
        autoFocus: true,
        placeholder: "输入项目名称，例如：龙凤被风波",
        "aria-label": "项目名称",
        value: newProjectName,
        disabled: newProjectBusy,
        onChange: (event) => { setNewProjectName(event.target.value); if (newProjectError) setNewProjectError(""); },
        onKeyDown: (event) => { if (event.key === "Enter") { event.preventDefault(); void createManualProject(); } else if (event.key === "Escape") closeNewProjectDialog(); }
      }),
      newProjectError ? React.createElement("div", { className: "hint", style: { color: "#dc2626", marginTop: 8 } }, newProjectError) : null,
      React.createElement("div", { className: "pub-modal-foot" },
        React.createElement("button", { type: "button", className: "fbtn ghost", disabled: newProjectBusy, onClick: closeNewProjectDialog }, "取消"),
        React.createElement("button", { type: "button", className: "fbtn primary", disabled: newProjectBusy, onClick: () => { void createManualProject(); } }, newProjectBusy ? "正在新建\u2026" : "创建项目")
      )
    )
  ) : null, toast ? React.createElement("div", { className: "toast" }, toast) : null);
}
var artifactIcon = (name) => {
  const lower = String(name || "").toLowerCase();
  if (lower.endsWith(".mp4")) return "\u{1F39E}";
  if (/\.(jpe?g|png|webp)$/.test(lower)) return "\u{1F5BC}";
  return "\u{1F4C4}";
};
function StepBar({ stages, activeKey, onPick, counts, tick }) {
  const total = counts?.total || stages.length || 6;
  const done = counts?.withArtifact || 0;
  const overall = Math.round(done / Math.max(1, total) * 100);
  return React.createElement("div", null, React.createElement("div", { style: { display: "flex", alignItems: "center", gap: 10, marginBottom: 8 } }, React.createElement("span", { className: "thint" }, "总进度"), React.createElement("div", { style: { flex: 1, height: 6, borderRadius: 3, background: "var(--line)", overflow: "hidden" } }, React.createElement("div", { style: { width: `${overall}%`, height: "100%", background: "var(--accent)", transition: "width .3s" } })), React.createElement("span", { className: "thint" }, done, "/", total, " 步完成 \xB7 ", overall, "%")), React.createElement("div", { style: { display: "grid", gridTemplateColumns: `repeat(${Math.max(1, stages.length)}, minmax(0, 1fr))`, gap: 6 } }, stages.map((item) => {
    const active = item.key === activeKey;
    const running = item.status === "running";
    const failed = item.status === "failed";
    const finished = item.status === "done";
    const pct = running ? Math.max(4, Math.min(100, Number(item.progress) || 0)) : finished ? 100 : 0;
    const color = failed ? "var(--danger, #ef4444)" : running ? "#f59e0b" : finished ? item.verdict === "inaccurate" ? "var(--danger, #ef4444)" : "var(--accent)" : "#6b7280";
    const elapsed = running && item.startedAt ? Math.max(0, Math.round((Date.now() - new Date(item.startedAt).getTime()) / 1e3)) : 0;
    const badge = failed ? "失败" : running ? `运行中 ${pct}%${elapsed ? ` \xB7 ${elapsed}s` : ""}` : finished ? item.verdict === "inaccurate" ? "不准确" : item.verdict === "accurate" ? "准确" : "已完成" : "等待";
    const line = running ? item.message || "正在准备\u2026" : failed ? item.error || "失败" : finished ? `${item.seconds ? item.seconds + "s" : ""}${Object.keys(item.summary || {}).length ? " \xB7 " + Object.keys(item.summary).slice(0, 2).join("/") : ""}` : "还没开始";
    return React.createElement(
      "div",
      {
        key: item.key,
        role: "button",
        tabIndex: 0,
        onClick: () => onPick(item.key),
        onKeyDown: (event) => {
          if (event.key === "Enter") onPick(item.key);
        },
        title: line,
        style: {
          cursor: "pointer",
          padding: "8px 8px 7px",
          border: `1px solid ${active ? "var(--accent)" : "var(--line)"}`,
          borderTop: `3px solid ${color}`,
          borderRadius: 8,
          background: active ? "rgba(79,140,255,.10)" : "transparent",
          boxShadow: running ? "0 0 0 2px rgba(245,158,11,.18)" : "none"
        }
      },
      React.createElement("div", { style: { display: "flex", alignItems: "baseline", gap: 6 } }, React.createElement("span", { style: { fontWeight: 700, fontSize: 12.5 } }, item.no, ". ", item.title), React.createElement("span", { className: "thint", style: { marginLeft: "auto", color } }, badge)),
      React.createElement("div", { className: "thint", style: { fontSize: 11, marginTop: 2 } }, item.subtitle),
      React.createElement("div", { style: { height: 5, borderRadius: 3, background: "var(--line)", overflow: "hidden", margin: "6px 0 4px" } }, React.createElement("div", { style: {
        width: `${pct}%`,
        height: "100%",
        background: color,
        transition: "width .4s",
        opacity: running ? 0.95 : 1
      } })),
      React.createElement("div", { className: "thint", style: {
        fontSize: 11,
        minHeight: 28,
        lineHeight: "14px",
        overflow: "hidden",
        display: "-webkit-box",
        WebkitLineClamp: 2,
        WebkitBoxOrient: "vertical"
      } }, line)
    );
  })));
}
var ReviewBoundary = class extends React.Component {
  constructor(props) {
    super(props);
    this.state = { error: null };
  }
  static getDerivedStateFromError(error) {
    return { error };
  }
  componentDidCatch(error, info) {
    console.error("[review] 渲染失败", error, info);
  }
  render() {
    if (this.state.error) {
      return React.createElement("div", { className: "pane-card" }, React.createElement("div", { className: "vs-title" }, "工作流渲染出错"), React.createElement("pre", { style: { whiteSpace: "pre-wrap", fontSize: 12, maxHeight: 320, overflow: "auto" } }, String(this.state.error?.stack || this.state.error?.message || this.state.error)), React.createElement("div", { className: "thint" }, "把上面这段发给我即可定位；其它页签不受影响。"));
    }
    return this.props.children;
  }
};
const REVIEW_MODEL_DEFAULTS = { vision: "", plot: "", copy: "" };
const API_PROVIDER_PRESETS = [
  { name: "DeepSeek 官方", gateway: "https://api.deepseek.com/v1", sample: "deepseek-chat" },
  { name: "硅基流动", gateway: "https://api.siliconflow.cn/v1", sample: "Qwen/Qwen2.5-VL-72B-Instruct" },
  { name: "阿里云百炼", gateway: "https://dashscope.aliyuncs.com/compatible-mode/v1", sample: "qwen-vl-max" },
  { name: "火山方舟", gateway: "https://ark.cn-beijing.volces.com/api/v3", sample: "" },
  { name: "OpenRouter", gateway: "https://openrouter.ai/api/v1", sample: "google/gemini-2.5-flash" },
  { name: "OpenAI", gateway: "https://api.openai.com/v1", sample: "gpt-4o" }
];
const SOURCE_BADGE_MAP = {
  api: "API 密钥",
  codex: "Codex CLI",
  agy: "Antigravity CLI",
  workbuddy: "WorkBuddy CLI",
  mcode: "MiniMax CLI"
};
function ModelManagerModal({ open, onClose, api: api2, onApplied, notify }) {
  const h = React.createElement;
  const [tab, setTab] = React.useState("api");
  const [cfg, setCfg] = React.useState(null);
  const [busy, setBusy] = React.useState(false);
  const [err, setErr] = React.useState("");
  const [okMsg, setOkMsg] = React.useState("");
  const [gw, setGw] = React.useState("");
  const [apiKey, setApiKey] = React.useState("");
  const [modelId, setModelId] = React.useState("");
  const [label, setLabel] = React.useState("");
  const [slots, setSlots] = React.useState({ vision: true, plot: true, copy: true });
  const [applyDefault, setApplyDefault] = React.useState(true);
  const [remoteModels, setRemoteModels] = React.useState([]);
  const [fetchingRemote, setFetchingRemote] = React.useState(false);
  const [cliCustom, setCliCustom] = React.useState({ codex: "", agy: "", workbuddy: "", mcode: "" });
  const loadCfg = React.useCallback(async () => {
    setErr("");
    try {
      const data = await api2("/models/config");
      setCfg(data);
      setGw((prev) => prev || data.gateway || "");
    } catch (e) {
      setErr(String(e.message || e));
    }
  }, [api2]);
  React.useEffect(() => {
    if (!open) return;
    setErr("");
    setOkMsg("");
    setRemoteModels([]);
    void loadCfg();
  }, [open, loadCfg]);
  if (!open) return null;
  const toggleSlot = (key) => setSlots((prev) => ({ ...prev, [key]: !prev[key] }));
  const fetchRemote = async () => {
    setErr("");
    setOkMsg("");
    if (!gw.trim()) { setErr("请先填写 API 接口地址（gateway）"); return; }
    setFetchingRemote(true);
    try {
      const res = await api2("/models/fetch-remote", {
        method: "POST",
        body: JSON.stringify({ gateway: gw.trim(), apiKey: apiKey.trim() })
      });
      if (res.ok && Array.isArray(res.models) && res.models.length) {
        setRemoteModels(res.models);
        setOkMsg(`已拉取 ${res.models.length} 个远端模型，可点选或手动输入模型 ID`);
      } else {
        setRemoteModels([]);
        setErr(res.error || "接口未返回模型列表，可直接手动填写模型 ID");
      }
    } catch (e) {
      setErr(String(e.message || e));
    } finally {
      setFetchingRemote(false);
    }
  };
  const submitApiModel = async () => {
    setErr("");
    setOkMsg("");
    const chosenSlots = Object.keys(slots).filter((k) => slots[k]);
    if (!gw.trim() && !cfg?.gateway) { setErr("请填写 API 接口地址（例如 https://api.deepseek.com/v1）"); return; }
    if (!modelId.trim()) { setErr("请填写或选择一个模型 ID"); return; }
    if (!chosenSlots.length) { setErr("请至少勾选一个适用槽位"); return; }
    setBusy(true);
    try {
      const res = await api2("/models/config", {
        method: "POST",
        body: JSON.stringify({
          action: "add_model",
          applyToSlots: applyDefault,
          entry: {
            source: "api",
            model: modelId.trim(),
            label: label.trim() || modelId.trim(),
            gateway: gw.trim(),
            apiKey: apiKey.trim(),
            slots: chosenSlots
          }
        })
      });
      setCfg(res);
      setApiKey("");
      setModelId("");
      setLabel("");
      setOkMsg("已保存并加入模型下拉列表（立即生效，无需重启）");
      if (onApplied) await onApplied(applyDefault ? { id: modelId.trim(), slots: chosenSlots } : null);
      if (notify) notify("已添加 API 模型");
    } catch (e) {
      setErr(String(e.message || e));
    } finally {
      setBusy(false);
    }
  };
  const addCliModel = async (providerId, rawModel) => {
    const clean = String(rawModel || "").trim();
    if (!clean) { setErr("请输入要接入的 CLI 模型名"); return; }
    setErr("");
    setOkMsg("");
    setBusy(true);
    try {
      const res = await api2("/models/config", {
        method: "POST",
        body: JSON.stringify({
          action: "add_model",
          applyToSlots: true,
          entry: {
            source: providerId,
            model: clean,
            label: clean,
            slots: ["plot", "copy"]
          }
        })
      });
      setCfg(res);
      const fullId = `cli:${providerId}/${clean}`;
      setOkMsg(`已接入 ${fullId}（已加入剧情理解 / 脚本生成列表，立即生效）`);
      if (onApplied) await onApplied({ id: fullId, slots: ["plot", "copy"] });
      if (notify) notify(`已接入 ${fullId}`);
    } catch (e) {
      setErr(String(e.message || e));
    } finally {
      setBusy(false);
    }
  };
  const toggleCli = async (enabled) => {
    setErr("");
    setBusy(true);
    try {
      const res = await api2("/models/config", {
        method: "POST",
        body: JSON.stringify({ action: "toggle_cli", allowLocalCli: enabled })
      });
      setCfg(res);
      if (onApplied) await onApplied(null);
    } catch (e) {
      setErr(String(e.message || e));
    } finally {
      setBusy(false);
    }
  };
  const deleteModel = async (id) => {
    setErr("");
    setOkMsg("");
    setBusy(true);
    try {
      const res = await api2("/models/config", {
        method: "POST",
        body: JSON.stringify({ action: "delete_model", id })
      });
      setCfg(res);
      setOkMsg(`已移除模型 ${id}`);
      if (onApplied) await onApplied(null);
    } catch (e) {
      setErr(String(e.message || e));
    } finally {
      setBusy(false);
    }
  };
  const cliProviders = Array.isArray(cfg?.cliProviders) ? cfg.cliProviders : [];
  const customList = Array.isArray(cfg?.customModels) ? cfg.customModels : [];
  return h("div", {
    role: "dialog",
    "aria-modal": "true",
    "aria-label": "增加与管理模型",
    onClick: (e) => { if (e.target === e.currentTarget) onClose(); },
    style: {
      position: "fixed", inset: 0, zIndex: 9999, background: "rgba(15,23,42,.52)",
      display: "flex", alignItems: "center", justifyContent: "center", padding: 16
    }
  },
    h("div", {
      style: {
        width: "min(760px, 96vw)", maxHeight: "90vh", overflowY: "auto",
        background: "var(--panel, #fff)", color: "var(--text, #111827)",
        border: "1px solid var(--line, #e5e7eb)", borderRadius: 12,
        boxShadow: "0 20px 50px rgba(0,0,0,.22)", padding: "18px 20px",
        display: "flex", flexDirection: "column", gap: 12
      }
    },
      h("div", { style: { display: "flex", justifyContent: "space-between", alignItems: "center", gap: 12 } },
        h("div", null,
          h("div", { style: { fontSize: 16, fontWeight: 700 } }, "增加 / 管理模型"),
          h("div", { className: "thint", style: { marginTop: 2, fontSize: 12 } },
            "支持通过自有 API 密钥（OpenAI 兼容接口）或本机 Codex / Antigravity / WorkBuddy / MiniMax CLI 接入；保存后立即生效，密钥仅存本机配置文件。")
        ),
        h("button", { type: "button", className: "fbtn ghost", onClick: onClose, style: { padding: "4px 10px" } }, "关闭")
      ),
      h("div", { style: { display: "flex", gap: 8, borderBottom: "1px solid var(--line, #e5e7eb)", paddingBottom: 8 } },
        h("button", { type: "button", className: tab === "api" ? "fbtn primary" : "fbtn", onClick: () => setTab("api") }, "API 密钥接入（支持视觉 / 剧情 / 写稿）"),
        h("button", { type: "button", className: tab === "cli" ? "fbtn primary" : "fbtn", onClick: () => setTab("cli") }, "本机 CLI / WorkBuddy 接入（免 API Key）")
      ),
      err ? h("div", { style: { padding: "8px 10px", borderRadius: 8, background: "rgba(220,38,38,.08)", color: "#dc2626", fontSize: 12.5 } }, err) : null,
      okMsg ? h("div", { style: { padding: "8px 10px", borderRadius: 8, background: "rgba(22,163,74,.10)", color: "#15803d", fontSize: 12.5 } }, okMsg) : null,
      tab === "api" ? h("div", { style: { display: "flex", flexDirection: "column", gap: 10 } },
        h("div", { style: { display: "flex", flexWrap: "wrap", gap: 6, alignItems: "center" } },
          h("span", { className: "thint", style: { fontSize: 12 } }, "快捷服务商："),
          API_PROVIDER_PRESETS.map((p) => h("button", {
            key: p.name, type: "button", className: "fbtn ghost",
            style: { padding: "2px 8px", fontSize: 11.5 },
            onClick: () => { setGw(p.gateway); if (p.sample && !modelId) setModelId(p.sample); }
          }, p.name))
        ),
        h("label", { style: { display: "flex", flexDirection: "column", gap: 4, fontSize: 12.5 } },
          h("span", null, "API 基础地址（gateway，OpenAI 兼容，不含 /chat/completions）"),
          h("input", {
            type: "text", value: gw, placeholder: "例如 https://api.deepseek.com/v1 或 https://api.siliconflow.cn/v1",
            onChange: (e) => setGw(e.target.value),
            style: { padding: "6px 10px", borderRadius: 6, border: "1px solid var(--line, #d1d5db)", fontSize: 13 }
          })
        ),
        h("label", { style: { display: "flex", flexDirection: "column", gap: 4, fontSize: 12.5 } },
          h("span", null, "API Key（只填密钥原文，不加 Bearer；仅写本机配置，不回显）"),
          h("input", {
            type: "password", value: apiKey,
            placeholder: cfg?.hasGatewayKey && (!gw.trim() || gw.trim().replace(/\/+$/, "") === cfg.gateway)
              ? `已保存默认密钥（${cfg.gatewayKeyMask}），留空可继续沿用` : "sk-...",
            onChange: (e) => setApiKey(e.target.value),
            style: { padding: "6px 10px", borderRadius: 6, border: "1px solid var(--line, #d1d5db)", fontSize: 13 }
          })
        ),
        h("div", { style: { display: "flex", gap: 8, alignItems: "flex-end", flexWrap: "wrap" } },
          h("label", { style: { display: "flex", flexDirection: "column", gap: 4, fontSize: 12.5, flex: "1 1 260px" } },
            h("span", null, "模型 ID（区分大小写）"),
            h("input", {
              type: "text", value: modelId, placeholder: "例如 deepseek-chat / qwen-vl-max / gpt-4o",
              onChange: (e) => setModelId(e.target.value),
              style: { padding: "6px 10px", borderRadius: 6, border: "1px solid var(--line, #d1d5db)", fontSize: 13 }
            })
          ),
          h("button", { type: "button", className: "fbtn", disabled: fetchingRemote, onClick: fetchRemote, style: { padding: "6px 12px" } },
            fetchingRemote ? "拉取中…" : "拉取接口模型列表")
        ),
        remoteModels.length ? h("div", { style: { maxHeight: 110, overflowY: "auto", display: "flex", flexWrap: "wrap", gap: 6, padding: 8, borderRadius: 8, border: "1px solid var(--line, #e5e7eb)" } },
          remoteModels.slice(0, 80).map((id) => h("button", {
            key: id, type: "button", className: modelId === id ? "fbtn primary" : "fbtn ghost",
            style: { padding: "2px 8px", fontSize: 11.5 },
            onClick: () => setModelId(id)
          }, id))
        ) : null,
        h("label", { style: { display: "flex", flexDirection: "column", gap: 4, fontSize: 12.5 } },
          h("span", null, "显示名称（可选，方便区分不同厂商）"),
          h("input", {
            type: "text", value: label, placeholder: "留空则直接显示模型 ID",
            onChange: (e) => setLabel(e.target.value),
            style: { padding: "6px 10px", borderRadius: 6, border: "1px solid var(--line, #d1d5db)", fontSize: 13 }
          })
        ),
        h("div", { style: { display: "flex", flexWrap: "wrap", gap: 14, alignItems: "center", fontSize: 12.5 } },
          h("span", { className: "thint" }, "适用槽位："),
          h("label", { style: { display: "inline-flex", alignItems: "center", gap: 4 } },
            h("input", { type: "checkbox", checked: slots.vision, onChange: () => toggleSlot("vision") }), "画面识别（需支持看图）"),
          h("label", { style: { display: "inline-flex", alignItems: "center", gap: 4 } },
            h("input", { type: "checkbox", checked: slots.plot, onChange: () => toggleSlot("plot") }), "剧情理解"),
          h("label", { style: { display: "inline-flex", alignItems: "center", gap: 4 } },
            h("input", { type: "checkbox", checked: slots.copy, onChange: () => toggleSlot("copy") }), "脚本生成")
        ),
        h("div", { style: { display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 8 } },
          h("label", { style: { display: "inline-flex", alignItems: "center", gap: 6, fontSize: 12.5 } },
            h("input", { type: "checkbox", checked: applyDefault, onChange: (e) => setApplyDefault(e.target.checked) }),
            "添加后自动选中到已勾选的槽位"),
          h("button", { type: "button", className: "fbtn primary", disabled: busy, onClick: submitApiModel },
            busy ? "保存中…" : "保存并添加到模型列表")
        )
      ) : h("div", { style: { display: "flex", flexDirection: "column", gap: 10 } },
        h("div", { style: { display: "flex", justifyContent: "space-between", alignItems: "center", padding: "8px 10px", borderRadius: 8, background: "rgba(127,127,127,.06)" } },
          h("div", { style: { fontSize: 12.5 } },
            h("strong", null, "本机 CLI 通道开关"),
            h("div", { className: "thint", style: { fontSize: 11.5 } }, "用于剧情理解与脚本生成；画面识别请切回「API 密钥接入」添加支持看图的模型。")
          ),
          h("label", { style: { display: "inline-flex", alignItems: "center", gap: 6, fontSize: 12.5, cursor: "pointer" } },
            h("input", { type: "checkbox", checked: Boolean(cfg?.allowLocalCli), disabled: busy, onChange: (e) => toggleCli(e.target.checked) }),
            cfg?.allowLocalCli ? "已开启" : "已关闭")
        ),
        cliProviders.map((prov) => h("div", {
          key: prov.id,
          style: { border: "1px solid var(--line, #e5e7eb)", borderRadius: 8, padding: "10px 12px", display: "flex", flexDirection: "column", gap: 8 }
        },
          h("div", { style: { display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 } },
            h("div", null,
              h("strong", { style: { fontSize: 13 } }, prov.name),
              h("span", { className: "thint", style: { marginLeft: 8, fontSize: 11.5 } }, prov.desc)
            ),
            h("span", {
              style: {
                fontSize: 11, padding: "2px 8px", borderRadius: 999,
                color: prov.installed ? "#15803d" : "#6b7280",
                border: "1px solid " + (prov.installed ? "#22c55e" : "#d1d5db")
              }
            }, prov.installed ? "本机已检测到" : "未检测到")
          ),
          h("div", { style: { display: "flex", flexWrap: "wrap", gap: 6, alignItems: "center" } },
            (prov.presets || []).map((preset) => {
              const fullId = `cli:${prov.id}/${preset}`;
              const added = customList.some((m) => m.id === fullId);
              return h("button", {
                key: preset, type: "button",
                className: added ? "fbtn primary" : "fbtn ghost",
                disabled: busy,
                style: { padding: "3px 9px", fontSize: 11.5 },
                onClick: () => addCliModel(prov.id, preset)
              }, added ? `✓ ${preset}` : `＋ ${preset}`);
            })
          ),
          h("div", { style: { display: "flex", gap: 6, alignItems: "center" } },
            h("input", {
              type: "text",
              value: cliCustom[prov.id] || "",
              placeholder: `或手填其他 ${prov.name} 模型名`,
              onChange: (e) => setCliCustom((prev) => ({ ...prev, [prov.id]: e.target.value })),
              style: { flex: 1, padding: "4px 8px", borderRadius: 6, border: "1px solid var(--line, #d1d5db)", fontSize: 12 }
            }),
            h("button", {
              type: "button", className: "fbtn", disabled: busy || !(cliCustom[prov.id] || "").trim(),
              style: { padding: "4px 10px", fontSize: 12 },
              onClick: () => { void addCliModel(prov.id, cliCustom[prov.id]); setCliCustom((prev) => ({ ...prev, [prov.id]: "" })); }
            }, "接入")
          )
        ))
      ),
      h("div", { style: { borderTop: "1px solid var(--line, #e5e7eb)", paddingTop: 10, display: "flex", flexDirection: "column", gap: 6 } },
        h("div", { style: { fontWeight: 600, fontSize: 13 } }, `已添加的自定义模型（${customList.length}）`),
        !customList.length
          ? h("div", { className: "thint", style: { fontSize: 12 } }, "暂未添加模型，可在上方输入 API 密钥或点选本机 CLI 模型一键接入。")
          : customList.map((m) => h("div", {
              key: m.id,
              style: {
                display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8,
                padding: "6px 10px", borderRadius: 8, border: "1px solid var(--line, #e5e7eb)", fontSize: 12
              }
            },
            h("div", { style: { minWidth: 0 } },
              h("strong", null, m.label || m.id),
              h("span", { className: "thint", style: { marginLeft: 8 } }, SOURCE_BADGE_MAP[m.source] || m.source),
              m.source === "api" && m.gateway ? h("span", { className: "thint", style: { marginLeft: 8 } }, m.gateway) : null,
              m.source === "api" && m.hasKey ? h("span", { className: "thint", style: { marginLeft: 6, color: "#15803d" } }, `密钥 ${m.keyMask}`) : null,
              h("span", { className: "thint", style: { marginLeft: 8 } }, "槽位：" + (m.slots || []).map((s) => s === "vision" ? "画面" : s === "plot" ? "剧情" : "脚本").join("/"))
            ),
            h("button", { type: "button", className: "fbtn ghost", disabled: busy, style: { padding: "2px 8px", fontSize: 11.5, color: "#dc2626" }, onClick: () => deleteModel(m.id) }, "删除")
          ))
      )
    )
  );
}
function normalizeReviewModelId(raw) {
  return String(raw ?? "").trim();
}
function ReviewPage({ api: api2, API: API2, artifactUrl, projectId, projectName, materials, config, models, modelCatalog, onReloadModels, onConfig, onSelectProject, onGoPublish, notify, onReloadArtifacts, onError, parentBusy, embeddedInStudio }) {
  var h = React.createElement;
  const [runs, setRuns] = React.useState([]);
  const [data, setData] = React.useState(null);
  const [stageKey, setStageKey] = React.useState("asr");
  const [msg, setMsg] = React.useState("");
  const [busy, setBusy] = React.useState("");
  const [showNew, setShowNew] = React.useState(false);
  const [autoPollRunId, setAutoPollRunId] = React.useState("");
  const [form, setForm] = React.useState(() => {
    let styles = ["简洁直接"];
    try {
      const chosen = localStorage.getItem("aiv.style.chosen");
      const saved = JSON.parse(localStorage.getItem("aiv.review.styles") || "null");
      if (chosen) styles = [normalizeCopyStyle(chosen).value];
      else if (Array.isArray(saved) && saved[0]) styles = [normalizeCopyStyle(saved[0]).value];
    } catch {
    }
    const { copy: copyModel, vision: visionModel, plot: plotModel } = REVIEW_MODEL_DEFAULTS;
    return { wordCount: 500, styles, copyModel, visionModel, plotModel, technique: "drama_viral", vlm: true, useFacts: true, sceneThreshold: 0.3 };
  });
  React.useEffect(() => {
    if (!modelCatalog) return;
    setForm(prev => {
      const next = { ...prev };
      for (const slot of ["vision", "plot", "copy"]) {
        const field = slot + "Model";
        const entries = modelCatalog.catalog[slot] || [];
        let saved = "";
        try { saved = localStorage.getItem("aiv.public." + slot + ".model") || ""; } catch {}
        const selected = next[field] || saved;
        next[field] = selected && entries.some(item => item.id === selected)
          ? selected : modelCatalog.defaults[slot] || "";
      }
      return next;
    });
  }, [modelCatalog]);
  const [probeState, setProbeState] = React.useState({ busy: false, results: {}, error: "" });
  const [showModelMgr, setShowModelMgr] = React.useState(false);
  const [variants, setVariants] = React.useState([]);
  const [tick, setTick] = React.useState(0);
  const [pipe, setPipe] = React.useState(null);
  const [projects, setProjects] = React.useState([]);
  const pickedId = projectId || "";
  const activeRun = React.useRef("");
  const loadSeq = React.useRef(0);
  const submitting = React.useRef(false);
  const [loadingRun, setLoadingRun] = React.useState(!!pickedId);
  React.useLayoutEffect(() => () => { activeRun.current = ""; ++loadSeq.current; }, []);
  const [projectMaterials, setProjectMaterials] = React.useState([]);
  const [projectConfig, setProjectConfig] = React.useState(null);
  const [asrOk, setAsrOk] = React.useState(null);
  const copyDone = Boolean((data?.stages || []).find((item) => item.key === "copy")?.status === "done");
  const refreshList = async () => {
    try {
      const payload = await api2("/review");
      const rows = payload.runs || [];
      setRuns(rows);
      return rows;
    } catch (error) {
      setMsg(String(error.message || error));
    }
  };
  const clearCopy = () => { setVariants([]); };
  const openRun = async (runId) => {
    const ticket = ++loadSeq.current;
    if (activeRun.current !== runId) {
      activeRun.current = runId;
      setData(null); clearCopy(); setBusy(""); setLoadingRun(true);
    }
    try {
      const payload = await api2("/review/" + encodeURIComponent(runId));
      if (ticket !== loadSeq.current) return;
      const next = payload.state;
      if (!next || next.runId !== runId || !pickedId || next.projectId !== pickedId) {
        throw new Error("此工作流不属于当前项目，请重新从历史记录打开");
      }
      try { localStorage.setItem("aiv.review.run." + pickedId, runId); } catch {}
      const copyStage = (next.stages || []).find(item => item.key === "copy");
      const manifest = (copyStage?.artifacts || []).find(file => /06-copy\.json$/i.test(String(file)));
      if (copyStage?.status === "done" && manifest) {
        const list = await fetch(API2 + "/review-file?runId=" + encodeURIComponent(runId) +
          "&path=" + encodeURIComponent(manifest)).then(response => response.json()).catch(() => []);
        if (ticket !== loadSeq.current) return;
        setVariants(Array.isArray(list) ? list : []);
      } else clearCopy();
      setData(next); setShowNew(false);
      if (!(next.stages || []).some(item => item.key === stageKey)) setStageKey("asr");
    } catch (error) {
      if (ticket === loadSeq.current) setMsg(String(error.message || error));
    } finally {
      if (ticket === loadSeq.current) setLoadingRun(false);
    }
  };
  const selectHistory = (run) => {
    if (!run.projectId) return onError("历史工作流缺少所属项目，请选择有项目的记录");
    if (run.projectId === pickedId) {
      void openRun(run.runId);
    } else {
      try { localStorage.setItem("aiv.review.run." + run.projectId, run.runId); } catch {}
      void onSelectProject(run.projectId);
    }
  };
  const applyCopy = async (styleHint) => {
    if (submitting.current) return;
    if (loadingRun || parentBusy || busy || pipe) return onError("正在处理当前任务，请稍候");
    if (!data || !copyDone || showNew) return onError("请先选择已完成第 6 步的工作流");
    const owner = data.projectId;
    const runId = data.runId;
    if (!owner || owner !== pickedId || activeRun.current !== runId) return onError("请重新选择稿件所属的工作流");
    if (!styleHint && variants.length > 1) return onError("有多份文案，请在要使用的版本上点「选用这份文案」");
    const style = styleHint || variants[0]?.style || "";
    submitting.current = true;
    setBusy("applying"); setMsg("正在选用文案\u2026");
    try {
      const applied = await api2("/review/" + encodeURIComponent(runId) + "/apply", {
        method: "POST", body: JSON.stringify({ projectId: owner, style, forRender: false }), timeoutMs: 420000
      });
      if (activeRun.current !== runId) return;
      if (applied.projectId !== owner || applied.runId !== runId || !applied.lines ||
          (style && applied.style !== style)) throw new Error("稿件所属项目或版本已改变，请重新选择");
      if (typeof onReloadArtifacts === "function") await onReloadArtifacts(owner).catch(() => {});
      setMsg("已选用文案 \u00B7 " + applied.style + " \u00B7 " + applied.lines + " 句 \u2192 请到「4 审阅稿件」确认稿件并生成成片");
      if (typeof notify === "function") notify("已选用文案：请到「审阅稿件」页确认稿件并生成成片");
    } catch (error) {
      if (activeRun.current === runId) {
        const message = "选用文案失败 \u00B7 " + String(error.message || error);
        onError(message); setMsg(message);
      }
    } finally {
      submitting.current = false;
      if (activeRun.current === runId) setBusy("");
    }
  };
  React.useEffect(() => {
    void api2("/asr/status").then((payload) => setAsrOk(Boolean(payload.ok))).catch(() => setAsrOk(false));
  }, []);
  React.useEffect(() => {
    void api2("/projects").then((payload) => setProjects(payload.projects || [])).catch(() => setProjects([]));
  }, []);
  React.useEffect(() => {
    if (!pickedId) {
      setProjectMaterials([]);
      setProjectConfig(null);
      return;
    }
    void api2(`/projects/${encodeURIComponent(pickedId)}`).then((payload) => {
      const project = payload.project || {};
      setProjectMaterials(project.materials || []);
      setProjectConfig(project.config || null);
    }).catch(() => {
      setProjectMaterials([]);
      setProjectConfig(null);
    });
  }, [pickedId]);
  React.useEffect(() => {
    let alive = true;
    const restore = async () => {
      const rows = await refreshList();
      if (!alive || activeRun.current) return;
      if (!pickedId || !Array.isArray(rows)) { setLoadingRun(false); return; }
      const storeKey = pickedId ? "aiv.review.run." + pickedId : "";
      const remembered = storeKey ? localStorage.getItem(storeKey) : "";
      const matched = rows.filter((run) => run.projectId === pickedId);
      const target = remembered && matched.some((run) => run.runId === remembered) ? remembered : matched[0]?.runId || "";
      if (!target) { setLoadingRun(false); return; }
      void openRun(target);
    };
    void restore();
    return () => {
      alive = false;
    };
  }, [pickedId]);
  React.useEffect(() => {
    if (!pickedId) return void 0;
    let alive = true;
    const pull = async () => {
      try {
        const result = await api2(`/projects/${encodeURIComponent(pickedId)}/status`);
        if (!alive) return;
        const status = result?.state || result;
        const phase = String(status?.phase || "");
        if (PIPE_PHASES[phase] && !["done", "plan", "idle", "failed", "created", "canceled"].includes(phase)) {
          setPipe({
            phase,
            label: PIPE_PHASES[phase].label,
            step: PIPE_PHASES[phase].step,
            progress: Number(status?.progress || 0),
            message: String(status?.message || "")
          });
        } else {
          setPipe(null);
        }
      } catch {
        if (alive) setPipe(null);
      }
    };
    void pull();
    const timer = setInterval(pull, 1500);
    return () => {
      alive = false;
      clearInterval(timer);
    };
  }, [pickedId]);
  React.useEffect(() => {
    const anyRunning = (data?.stages || []).some((item) => item.status === "running");
    if (!anyRunning) return void 0;
    const beat = setInterval(() => setTick((value) => value + 1), 1e3);
    return () => clearInterval(beat);
  }, [data]);
  React.useEffect(() => {
    if (!data) return void 0;
    const stages = data.stages || [];
    const hasRunning = stages.some((item) => item.status === "running");
    const runAllStatus = String(data.runAll?.status || "");
    const runAllActive = runAllStatus === "running" || runAllStatus === "queued";
    const runAllEnded = runAllStatus === "done" || runAllStatus === "failed" || runAllStatus === "stopped";
    const anyPending = stages.some((item) => item.status !== "done" && item.status !== "failed");
    const manualKick = autoPollRunId === data.runId && !runAllEnded;
    if (!(hasRunning || runAllActive || (manualKick && anyPending))) {
      if (autoPollRunId === data.runId) setAutoPollRunId("");
      return void 0;
    }
    const runningKey = stages.find((item) => item.status === "running")?.key;
    if (runningKey && runningKey !== stageKey) setStageKey(runningKey);
    const timer = setTimeout(() => {
      if (activeRun.current === data.runId) void openRun(data.runId);
    }, 1200);
    return () => clearTimeout(timer);
  }, [data, autoPollRunId]);
  const stage = (data?.stages || []).find((item) => item.key === stageKey) || (data?.stages || [])[0];
  const stalledMin = (() => {
    if (stage?.status !== "running") return 0;
    const stamp = stage.updatedAt || stage.startedAt;
    if (!stamp) return 0;
    const at = Date.parse(stamp.endsWith("Z") ? stamp : stamp + "Z");
    if (!Number.isFinite(at)) return 0;
    return Math.max(0, Math.floor((Date.now() - at) / 6e4));
  })();
  const buildPanelReviewOptions = () => {
    const ws = normalizeWritingStyle(config && config.writingStyle).value;
    const cs = normalizeCopyStyle(config && config.copyStyle).value;
    return {
      styles: [cs],
      style: cs,
      copyStyle: cs,
      writingStyle: ws,
      technique: ws,
      genre: (config && config.genre) || "drama",
      narrationMode: (config && config.narrationMode) || "insert",
      addOriginalDensity: (config && config.addOriginalDensity) || "auto",
      originalRatioPct: config && config.originalRatioPct != null ? config.originalRatioPct : null,
      openingMode: normalizeOpeningMode(config),
      hotOpening: normalizeOpeningMode(config) === "highlight_flashback",
      autoRoleNames: Boolean(config && config.autoRoleNames),
      preferRelationNames: config && config.preferRelationNames !== undefined ? !!config.preferRelationNames : true,
      timelineMode: (config && config.timelineMode) || "normal",
      videoDuration: (config && config.videoDuration) || "auto"
    };
  };
  const flushPanelConfig = async () => {
    const id = data?.projectId || pickedId;
    if (!id || !config) return;
    await api2(`/projects/${encodeURIComponent(id)}/update`, {
      method: "POST",
      body: JSON.stringify({ config })
    }).catch(() => {});
  };
  const runAllStages = async () => {
    if (!data) return;
    setMsg("连续运行：1\u21926 依次执行，完成后自动落脚本");
    try {
      await flushPanelConfig();
      await api2(`/review/${encodeURIComponent(data.runId)}/run`, {
        method: "POST",
        body: JSON.stringify({
          force: false, projectId: data.projectId, autoApply: true,
          ...buildPanelReviewOptions(),
          copyModel: form.copyModel || REVIEW_MODEL_DEFAULTS.copy,
          visionModel: form.visionModel || REVIEW_MODEL_DEFAULTS.vision,
          plotModel: form.plotModel || REVIEW_MODEL_DEFAULTS.plot,
          wordCountAuto: true
        })
      });
      setAutoPollRunId(String(data.runId || ""));
      setTimeout(() => {
        if (activeRun.current === data.runId) void openRun(data.runId);
      }, 500);
    } catch (error) {
      setAutoPollRunId("");
      setMsg(String(error.message || error));
    }
  };
  const runStage = async () => {
    if (!data || !stage) return;
    ++loadSeq.current; clearCopy();
    setBusy(stage.key);
    setMsg(`正在跑「${stage.title}」\u2026`);
    try {
      const payload = { stage: stage.key, params: {} };
      const modelParams = {
        copyModel: form.copyModel || REVIEW_MODEL_DEFAULTS.copy,
        visionModel: form.visionModel || REVIEW_MODEL_DEFAULTS.vision,
        plotModel: form.plotModel || REVIEW_MODEL_DEFAULTS.plot
      };
      payload.params = { ...modelParams };
      if (stage.key === "copy") {
        await flushPanelConfig();
        payload.params = {
          ...buildPanelReviewOptions(),
          ...modelParams,
          wordCountAuto: true
        };
      }
      payload.params = Object.assign({}, payload.params || {}, { force: true });
      await api2(`/review/${encodeURIComponent(data.runId)}/stage`, {
        method: "POST",
        body: JSON.stringify(payload),
        timeoutMs: 20 * 60 * 1e3
      });
      setMsg(`正在跑「${stage.title}」（已提交，等待结果）\u2026`);
      const stageKey = stage.key;
      const runIdNow = data.runId;
      const pollStage = async (attempt) => {
        try {
          const payload2 = await api2(`/review/${encodeURIComponent(runIdNow)}`);
          if (activeRun.current !== runIdNow) return;
          if (payload2 && payload2.state) setData(payload2.state);
          const record = ((payload2 && payload2.state && payload2.state.stages) || []).find((item) => item && item.key === stageKey) || {};
          const status = String(record.status || "");
          if (status === "running" || status === "pending" || !status) {
            if (attempt >= 400) {
              setBusy("");
              setMsg(`「${stage.title}」还没结束，可在「任务」页看进度`);
              return;
            }
            setTimeout(() => { void pollStage(attempt + 1); }, 1500);
            return;
          }
          setBusy("");
          setMsg(status === "done"
            ? `「${stage.title}」已完成`
            : `「${stage.title}」失败：${record.error || status}`);
          if (stageKey === "copy" && status === "done") {
            await openRun(runIdNow);
          }
        } catch (error) {
          if (attempt < 6) {
            setTimeout(() => { void pollStage(attempt + 1); }, 2000);
            return;
          }
          setBusy("");
          setMsg(String(error.message || error));
        }
      };
      setTimeout(() => { void pollStage(0); }, 700);
    } catch (error) {
      setMsg(String(error.message || error));
      setBusy("");
    }
  };
  const resetStage = async () => {
    if (!data || !stage) return;
    try {
      const payload = await api2(`/review/${encodeURIComponent(data.runId)}/reset`, {
        method: "POST",
        body: JSON.stringify({ stage: stage.key })
      });
      if (activeRun.current !== data.runId) return;
      setData(payload.state);
      clearCopy();
    } catch (error) {
      setMsg(String(error.message || error));
    }
  };
  const effectiveMaterials = projectMaterials.length ? projectMaterials : materials || [];
  const autoPlan = planForEpisodes(effectiveMaterials.length);
  const autoWordCount = autoPlan ? autoPlan.chars : Number(form.wordCount) || 500;
  const createRun = async () => {
    if (!pickedId) {
      setMsg("先选一个项目");
      return;
    }
    if (!effectiveMaterials.length) {
      setMsg("这个项目还没有素材：去「素材」页扫描目录或添加文件后再回来");
      return;
    }
    try {
      await flushPanelConfig();
      const payload = await api2("/review", {
        method: "POST",
        body: JSON.stringify({ ...form, ...buildPanelReviewOptions(), wordCount: autoWordCount, wordCountAuto: true, projectId: pickedId })
      });
      setMsg(`已创建 ${payload.runId}`);
      await refreshList();
      await openRun(payload.runId);
    } catch (error) {
      setMsg(String(error.message || error));
    }
  };
  const counts = data?.counts || { reviewed: 0, total: 6, withArtifact: 0, inaccurate: 0 };
  const historyTitle = (run) => {
    const raw = String(run?.name || run?.projectName || run?.projectId || run?.runId || "").trim();
    const wrapped = raw.match(/《([^》]+)》/);
    return (wrapped ? wrapped[1] : raw).trim();
  };
  const historyModelLabel = (raw) => {
    const rawText = String(raw || "").trim();
    if (!rawText) return "未记录";
    const id = normalizeReviewModelId(rawText);
    const catalog = modelCatalog && modelCatalog.catalog ? modelCatalog.catalog : null;
    if (catalog) {
      for (const key of Object.keys(catalog)) {
        const list = Array.isArray(catalog[key]) ? catalog[key] : [];
        const found = list.find((item) => item && normalizeReviewModelId(item.id) === id);
        if (found && (found.label || found.id)) return found.label || found.id;
      }
    }
    return rawText;
  };
  const historyOptionLabel = (run) => {
    const title = historyTitle(run) || "未命名剧目";
    const style = String(run?.copyStyle || run?.style || (Array.isArray(run?.styles) ? run.styles[0] : "") || "未记录").trim();
    const model = historyModelLabel(run?.copyModel || "");
    const batch = Number(run?.batch || 0);
    const batchText = batch > 0 ? `第${batch}批次（该部剧生成的第${batch}次）` : "第1批次（该部剧生成的第1次）";
    return `《${title}》 ${style} · ${model} · ${batchText}`;
  };
  const summaryRows = Object.entries(stage?.summary || {}).filter(([key]) => key !== "提示");
  const displayValue = (value) => {
    if (value === null || value === undefined) return "";
    if (typeof value === "object") return JSON.stringify(value);
    return String(value);
  };
  const openNewFlow = () => {
    setShowNew((value) => !value);
    clearCopy();
    if (showNew && data) void openRun(data.runId);
    try {
      if (pickedId) localStorage.removeItem("aiv.review.run." + pickedId);
    } catch {
    }
  };
  const renderStageResult = () => {
    if (!stage) return null;
    const status = String(stage.status || "");
    if (status === "failed") {
      return h("div", { style: { marginTop: 12, padding: "10px 12px", border: "1px solid rgba(239,68,68,.45)", borderRadius: 8, color: "#b91c1c", fontSize: 12.5, lineHeight: 1.6 } }, "运行失败：", stage.error || "未知错误");
    }
    if (status === "running" || status === "pending") {
      return h("div", { className: "thint", style: { marginTop: 12, fontSize: 12.5, lineHeight: 1.6 } },
        status === "running"
          ? (stalledMin >= 3 ? "已 " + stalledMin + " 分钟没有进展，可能卡住了\u2014\u2014可点「重置」后重跑" : "正在运行" + (stage.message ? "：" + stage.message : "\u2026"))
          : "这一步还没开始，点右上「生成这一步」。");
    }
    if (status !== "done") return h("div", { className: "thint", style: { marginTop: 12 } }, "暂无运行结果");
    if (stage.key === "copy") {
      if (!variants.length) return h("div", { className: "thint", style: { marginTop: 12, fontSize: 12.5 } }, "文案结果读取中\u2026（若持续为空可点右上「重新生成」）");
      return h("div", { style: { display: "grid", gap: 8, marginTop: 12 } },
        variants.map((item) => h("div", { key: item.key, style: { border: "1px solid var(--line)", borderRadius: 8, padding: 10 } },
          h("div", { style: { display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 } },
            h("b", { style: { fontSize: 12.5 } }, item.style, " \u00B7 ", item.chars, " 字 \u00B7 ", item.sentences, " 句"),
            h("button", { type: "button", className: "fbtn primary", disabled: !copyDone || !!busy || parentBusy || !!pipe, onClick: () => applyCopy(item.style) }, busy === "applying" ? "正在选用\u2026" : "选用这份文案")
          ),
          h("div", { className: "thint", style: { marginTop: 6 } }, item.opening),
          h("pre", { style: { maxHeight: 160, overflow: "auto", fontSize: 11.5, whiteSpace: "pre-wrap" } }, item.text)
        )),
        h("div", { className: "thint", style: { fontSize: 12 } }, "选用后到「4 审阅稿件」核对或修改稿件，再点「确认稿件并生成成片」开始合成解说视频。")
      );
    }
    if (!summaryRows.length) return h("div", { className: "thint", style: { marginTop: 12 } }, "这一步没有可展示的运行结果");
    return h("div", { style: { marginTop: 12 } },
      h("div", { style: { fontWeight: 600, fontSize: 12.5, marginBottom: 6 } }, "运行结果"),
      h("div", { style: { display: "grid", gridTemplateColumns: "minmax(96px, 160px) minmax(0, 1fr)", gap: "6px 12px", fontSize: 12.5, lineHeight: 1.55, padding: "10px 12px", border: "1px solid var(--line)", borderRadius: 8, background: "rgba(127,127,127,.04)" } },
        summaryRows.flatMap(([key, value]) => [
          h("span", { key: key + "-k", className: "thint" }, key),
          h("span", { key: key + "-v", style: { wordBreak: "break-word" } }, displayValue(value))
        ])
      )
    );
  };
  return h("div", { className: "pane-card" },
    h("div", { className: "vs-title", style: { display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", rowGap: 6, columnGap: 12 } },
      h("div", { style: { display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap" } },
        h("span", { style: { flex: "0 0 auto" } }, "工作流 \u00B7 六步流水线"),
      ),
      h("span", { style: { display: "flex", flexWrap: "wrap", rowGap: 6, columnGap: 8, alignItems: "center", justifyContent: "flex-end", flex: "1 1 420px", minWidth: 0 } },
        h("span", { className: "thint", style: { padding: "2px 8px", borderRadius: 999, fontSize: 11, border: "1px solid " + (asrOk ? "#22c55e" : "#f59e0b"), color: asrOk ? "#22c55e" : "#f59e0b", cursor: asrOk ? "default" : "pointer" }, onClick: async () => {
          if (asrOk) return;
          try {
            const result = await api2("/asr/start", { method: "POST" });
            setAsrOk(Boolean(result.ok));
            setMsg(result.ok ? "ASR 服务已启动" : "ASR 启动失败：" + result.why);
          } catch (error) {
            setMsg(String(error.message || error));
          }
        } }, "ASR ", asrOk === null ? "检测中" : asrOk ? "在线" : "离线 \u00B7 点此启动"),
        h("span", { className: "thint" }, "素材 ", effectiveMaterials.length, " 个"),
        h("span", { className: "thint" }, "完成 ", counts.withArtifact, "/", counts.total)
      )
    ),
    h("div", { style: { display: "flex", flexDirection: "column", alignItems: "stretch", gap: 8, margin: "10px 0 6px", maxWidth: 520 } }, (function () {
const h2 = React.createElement;
const catalogSource = modelCatalog?.catalog || {};
const selectSlots = [
  { slot: "vision", field: "visionModel", storage: "aiv.public.vision.model", label: "画面识别模型", aria: "画面识别模型" },
  { slot: "plot", field: "plotModel", storage: "aiv.public.plot.model", label: "剧情理解模型", aria: "剧情理解模型" },
  { slot: "copy", field: "copyModel", storage: "aiv.public.copy.model", label: "脚本生成模型", aria: "脚本生成模型" }
];
const pickModel = (field, storage, raw) => {
  const value = normalizeReviewModelId(raw);
  setForm({ ...form, [field]: value });
  try { localStorage.setItem(storage, value); } catch {}
};
const probeModelSelection = async () => {
  if (!selectSlots.some(({ field }) => form[field])) {
    setProbeState({ busy: false, results: {}, error: "请先选择或配置模型" });
    return;
  }
  setProbeState({ busy: true, results: {}, error: "" });
  try {
    const payload = await api2("/models/probe", {
      method: "POST",
      body: JSON.stringify({
        visionModel: form.visionModel || REVIEW_MODEL_DEFAULTS.vision,
        plotModel: form.plotModel || REVIEW_MODEL_DEFAULTS.plot,
        copyModel: form.copyModel || REVIEW_MODEL_DEFAULTS.copy
      }),
      timeoutMs: 60000
    });
    setProbeState({ busy: false, results: payload.results || {}, error: payload.ok ? "" : (payload.error || "探活失败") });
  } catch (error) {
    setProbeState({ busy: false, results: {}, error: String(error.message || error) });
  }
};
const renderSelect = (cfg) => {
  const entries = Array.isArray(catalogSource[cfg.slot]) ? catalogSource[cfg.slot] : [];
  const current = normalizeReviewModelId(form[cfg.field]) || REVIEW_MODEL_DEFAULTS[cfg.slot];
  const children = [h2("option", { key: "empty", value: "" }, "请选择模型")];
  for (const item of entries) {
    if (!item?.id || item.available === false) continue;
    children.push(h2("option", { key: item.id, value: item.id }, item.label || item.id));
  }
  if (current && !entries.some(item => item.id === current)) {
    children.push(h2("option", { key: "configured", value: current }, current));
  }
  return h2("label", { className: "thint", style: { display: "grid", gridTemplateColumns: "108px minmax(0, 1fr)", alignItems: "center", gap: 8 } },
    h2("span", { style: { textAlign: "right" } }, cfg.label),
    h2("select", {
      value: current,
      "aria-label": cfg.aria,
      onChange: (event) => pickModel(cfg.field, cfg.storage, event.target.value),
      style: { width: "100%", minWidth: 0, maxWidth: 400, fontSize: 12.5, padding: "4px 8px" }
    }, children));
};
const probeNames = { vision: "画面识别", plot: "剧情理解", copy: "脚本生成" };
const probeStatusText = { ok: "就绪", quota_exhausted: "额度用尽", unsupported: "不支持", offline: "离线/不可用", not_installed: "未安装CLI", error: "失败" };
const probeLines = ["vision", "plot", "copy"].map((slot) => {
  const item = probeState.results && probeState.results[slot];
  if (!item) return null;
  const status = probeStatusText[item.status] || item.status || "未知";
  const detail = [status, item.latencyMs ? item.latencyMs + "ms" : "", item.message || ""].filter(Boolean).join(" · ");
  const color = item.status === "ok" ? "#16a34a" : "#dc2626";
  return h2("span", { key: "probe-" + slot, className: "thint", style: { color, fontSize: 11.5 } }, probeNames[slot] + "：" + detail);
});
return h2(React.Fragment, null,
  h2("div", { className: "thint", role: "status" },
    !modelCatalog ? "正在读取本机模型配置…" :
    !modelCatalog.configured ? "尚未配置模型：点击下方「＋ 增加 / 管理模型」，可直接填入 API 密钥，或一键接入 Codex CLI / Antigravity CLI / WorkBuddy / MiniMax CLI。" :
    modelCatalog.warning && !(catalogSource.vision?.length || catalogSource.plot?.length || catalogSource.copy?.length) ? "模型列表不可用，可点击「＋ 增加 / 管理模型」配置接口或手动添加模型 ID。" :
    "已加载你的模型配置。点击「检测模型」会发送简短测试请求。"),
  h2("div", { style: { display: "flex", flexDirection: "column", gap: 8, alignItems: "stretch" } }, selectSlots.map((cfg) => renderSelect(cfg))),
  h2("div", { style: { display: "flex", flexDirection: "column", gap: 6, alignItems: "flex-start", marginLeft: 116 } },
    h2("div", { style: { display: "flex", flexWrap: "wrap", gap: 8, alignItems: "center" } },
      h2("button", { type: "button", className: "fbtn", disabled: probeState.busy, onClick: () => { void probeModelSelection(); }, style: { padding: "4px 10px", fontSize: 12 } }, probeState.busy ? "检测中…" : "检测模型"),
      h2("button", { type: "button", className: "fbtn", onClick: () => setShowModelMgr(true), style: { padding: "4px 10px", fontSize: 12 } }, "＋ 增加 / 管理模型")
    ),
    h2(ModelManagerModal, {
      open: showModelMgr,
      onClose: () => setShowModelMgr(false),
      api: api2,
      notify,
      onApplied: async (added) => {
        if (onReloadModels) await onReloadModels();
        if (added && added.id && Array.isArray(added.slots)) {
          setForm((prev) => {
            const next = { ...prev };
            for (const s of added.slots) {
              const f = s + "Model";
              next[f] = added.id;
              try { localStorage.setItem("aiv.public." + s + ".model", added.id); } catch {}
            }
            return next;
          });
        }
      }
    }),
    probeState.error ? h2("span", { className: "thint", style: { color: "#dc2626", fontSize: 11.5 } }, "检测失败：" + probeState.error) : null,
    probeLines.length ? h2("div", { style: { display: "flex", flexDirection: "column", gap: 4, alignItems: "flex-start" } }, probeLines) : null,
    h2("div", { style: { display: "flex", flexWrap: "wrap", gap: 8, alignItems: "center", marginTop: 2 } },
      h("button", { type: "button", className: "fbtn primary", "aria-label": showNew ? "返回流程" : "新建流程", onClick: openNewFlow }, showNew ? "返回流程" : "＋ 新建流程"),
      h("button", { type: "button", className: "fbtn", onClick: runAllStages, disabled: !data }, "连续运行")
    ),
    h("span", { className: "thint" }, "六步跑完自动落稿；成片请到「4 审阅稿件」确认稿件后再生成")
  ));
})()), embeddedInStudio ? null : h("div", { className: "card", style: { marginBottom: 10 } },
      h("div", { className: "vs-title", style: { marginBottom: 8 } }, "解说与制作风格"),
      h("div", { style: { display: "flex", flexDirection: "column", gap: 12, alignItems: "stretch", maxWidth: 380 } },
        h("label", { className: "thint", style: { display: "flex", alignItems: "center", gap: 8, justifyContent: "space-between" } }, "解说模式 ",
          h("select", { value: config.narrationMode || "full", style: { marginLeft: 0, minWidth: 200 }, onChange: (e) => onConfig({ narrationMode: e.target.value }) },
            h("option", { value: "full" }, "全解说"), h("option", { value: "insert" }, "原片穿插"))),
        h("label", { className: "thint", style: { display: "flex", alignItems: "center", gap: 8, justifyContent: "space-between" } }, "时间线 ",
          h("select", { value: config.timelineMode || "normal", style: { marginLeft: 0, minWidth: 200 }, onChange: (e) => onConfig({ timelineMode: e.target.value }) },
            h("option", { value: "normal" }, "普通"), h("option", { value: "source_locked" }, "固定时长"))),
        h("label", { className: "thint", style: { display: "flex", alignItems: "center", gap: 8, justifyContent: "space-between", opacity: (config.narrationMode || "full") === "full" ? 0.5 : 1 } }, "原片密度 ",
          h("select", {
            value: (config.addOriginalDensity === "custom" || ((!config.addOriginalDensity || config.addOriginalDensity === "auto") && Number(config.originalRatioPct) >= 10 && Number(config.originalRatioPct) <= 70)) ? "custom" : (config.addOriginalDensity || "auto"),
            disabled: (config.narrationMode || "full") === "full",
            style: { marginLeft: 0, minWidth: 200 },
            onChange: (e) => {
              const v = e.target.value;
              if (v === "custom") {
                const cur = Number(config.originalRatioPct);
                onConfig({ addOriginalDensity: "custom", originalRatioPct: (isFinite(cur) && cur >= 10 && cur <= 70) ? Math.round(cur) : 35, originalRatio: null });
              } else {
                onConfig({ addOriginalDensity: v, originalRatioPct: null, originalRatio: null });
              }
            }
          },
            h("option", { value: "auto" }, "自动（15\u201325%）"), h("option", { value: "low" }, "低（15%）"), h("option", { value: "middle" }, "中（28%）"), h("option", { value: "high" }, "高（42%）"), h("option", { value: "custom" }, "自定义比例（10\u201370%）"))),
        ((config.narrationMode || "full") === "insert" && (config.addOriginalDensity === "custom" || ((!config.addOriginalDensity || config.addOriginalDensity === "auto") && Number(config.originalRatioPct) >= 10 && Number(config.originalRatioPct) <= 70))) ? h("label", { className: "thint", style: { display: "flex", alignItems: "center", gap: 8, justifyContent: "space-between" } }, "自定义原声占比 ",
          h("span", { style: { display: "inline-flex", alignItems: "center", gap: 6, minWidth: 200 } },
            h("input", {
              type: "number", min: 10, max: 70, step: 1,
              value: Number(config.originalRatioPct) >= 10 && Number(config.originalRatioPct) <= 70 ? Math.round(Number(config.originalRatioPct)) : 35,
              style: { width: 76 },
              onChange: (e) => {
                const n = Number(e.target.value);
                if (isFinite(n)) onConfig({ addOriginalDensity: "custom", originalRatioPct: Math.max(10, Math.min(70, Math.round(n))), originalRatio: null });
              }
            }),
            h("span", { className: "thint" }, "%"),
            h("button", { type: "button", className: "fbtn ghost", style: { padding: "2px 8px", fontSize: 11 }, onClick: () => onConfig({ addOriginalDensity: "auto", originalRatioPct: null, originalRatio: null }) }, "清除"))) : null,
        h("div", { className: "thint", style: { marginTop: -6, opacity: 0.78, fontSize: 11.5 } }, (config.narrationMode || "full") === "full" ? "全解说模式：0% 原声（不穿插片头/中段/片尾原片）。" : "按原声时长核算（含片头/中段/片尾）；切回自动/低/中/高会自动清除旧自定义比例。"),
        h("label", { className: "thint", style: { display: "flex", alignItems: "center", gap: 8, justifyContent: "space-between" } }, "写作手法 ",
          h("select", { value: config.writingStyle || "drama_viral", style: { marginLeft: 0, minWidth: 200 }, onChange: (e) => onConfig({ writingStyle: e.target.value, _legacyWritingStyle: "" }) },
            WRITING_STYLES.map(([id, nameText]) => h("option", { key: id, value: id }, nameText)))),
        h("label", { className: "thint", style: { display: "flex", alignItems: "center", gap: 8, justifyContent: "space-between" } }, "文案风格 ",
          h("select", { value: config.copyStyle || "简洁直接", style: { marginLeft: 0, minWidth: 200 }, onChange: (e) => onConfig({ copyStyle: e.target.value, _legacyCopyStyle: "" }) },
            COPY_STYLES.map((s) => h("option", { key: s, value: s }, s)))),
        h("label", { className: "thint", style: { display: "flex", alignItems: "center", gap: 8, justifyContent: "space-between" } }, "视频时长 ",
          h("select", { value: config.videoDuration || "auto", style: { marginLeft: 0, minWidth: 200 }, onChange: (e) => onConfig({ videoDuration: e.target.value }) },
            VIDEO_DURATIONS.map(([id, nameText]) => h("option", { key: id, value: id }, nameText))))),
      h("label", { className: "thint", style: { display: "flex", alignItems: "center", gap: 8, justifyContent: "space-between" } }, "片头模式 ",
          h("select", { value: normalizeOpeningMode(config), style: { marginLeft: 0, minWidth: 200 }, onChange: (e) => onConfig({ openingMode: e.target.value, hotOpening: e.target.value === "highlight_flashback" }) },
            OPENING_MODES.map(([id, nameText]) => h("option", { key: id, value: id }, nameText)))),
      h("label", { className: "thint", style: { display: "flex", alignItems: "center", gap: 8, justifyContent: "space-between" } }, "自动角色名称",
          h(Switch, { on: !!config.autoRoleNames, onChange: (v) => onConfig({ autoRoleNames: !!v }), label: "自动角色名称" })),
      h("label", { className: "thint", style: { display: "flex", alignItems: "center", gap: 8, justifyContent: "space-between" } }, "关系称谓优先",
          h(Switch, { on: config.preferRelationNames !== false, onChange: (v) => onConfig({ preferRelationNames: !!v }), label: "关系称谓优先" })),
      (() => {
        const info = describeOpeningMode(config);
        return h("div", { className: "thint", style: { marginTop: -4, opacity: info.warn ? 1 : .78, color: info.warn ? "#b45309" : void 0 } },
          info.text, " 关系称谓优先：默认用女孩/哥哥/婆婆/老头等直观称呼，减少人名负担与串名。");
      })(),
      h("div", { className: "descbox", style: { marginTop: 8 } },
        (WRITING_STYLES.find(([id]) => id === config.writingStyle) || WRITING_STYLES[0])[2], "　|　",
        "口吻「", config.copyStyle || "简洁直接", "」：", COPY_STYLE_DESCS[config.copyStyle || "简洁直接"] || "",
        (config._legacyWritingStyle || config._legacyCopyStyle)
          ? `　（旧配置回退：${[config._legacyWritingStyle ? `手法 ${config._legacyWritingStyle}→${WRITING_STYLE_NAME_MAP[config.writingStyle] || "短剧爆款解说（增强）"}` : "", config._legacyCopyStyle ? `口吻 ${config._legacyCopyStyle}→${config.copyStyle || "简洁直接"}` : ""].filter(Boolean).join("；")}，不改历史稿）`
          : "")), (!embeddedInStudio && window.__AIV_EDITION_PANEL__?.EditionPanel) ? h(window.__AIV_EDITION_PANEL__.EditionPanel, {
        React: React,
        api: api2,
        artifactUrl,
        projectId: pickedId,
        projectName: projects.find((item) => item.id === pickedId)?.name || projectName || "",
        config,
        onConfig,
        notify: notify || ((m) => setMsg(m)),
        fail: onError || ((m) => setMsg(m)),
        onGoPublish
      }) : null, showNew ? React.createElement("div", { style: { display: "grid", gap: 8, margin: "10px 0", padding: 10, border: "1px solid var(--line)", borderRadius: 8 } }, React.createElement("div", { className: "thint" }, "当前项目：", React.createElement("b", null, projects.find((item) => item.id === pickedId)?.name || projectName || "（未选）"), " \xB7 ", "素材 ", effectiveMaterials.length, " 个", effectiveMaterials.length ? "（第 1 步会逐集转录）" : projectConfig?.sourceDir ? " \xB7 运行时会扫描素材目录" : " \u2192 先去「素材」页扫描/添加文件"), React.createElement("div", null, React.createElement(
    "button",
    {
      type: "button",
      className: "fbtn",
      onClick: createRun,
      disabled: !pickedId || !effectiveMaterials.length && !projectConfig?.sourceDir
    },
    "创建工作流"
  ))) : null, data ? React.createElement("div", { style: { display: "grid", gridTemplateColumns: "1fr", gap: 12, marginTop: 10 } }, pipe ? React.createElement("div", { style: {
    display: "flex",
    alignItems: "center",
    gap: 10,
    marginBottom: 10,
    padding: "8px 10px",
    border: "1px solid #f59e0b",
    borderRadius: 8,
    background: "rgba(245,158,11,.10)"
  } }, React.createElement("span", { style: { fontSize: 12, fontWeight: 700, color: "#f59e0b" } }, "管线运行中"), React.createElement("span", { className: "thint", style: { minWidth: 88 } }, pipe.label), React.createElement("div", { style: { flex: 1, height: 6, borderRadius: 3, background: "var(--line)", overflow: "hidden" } }, React.createElement("div", { style: { width: `${Math.max(2, Math.min(100, pipe.progress))}%`, height: "100%", background: "#f59e0b", transition: "width .4s" } })), React.createElement("span", { className: "thint", style: { minWidth: 42 } }, pipe.progress, "%"), React.createElement(
    "span",
    {
      className: "thint",
      style: { maxWidth: 260, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" },
      title: pipe.message
    },
    pipe.message
  )) : null, React.createElement(
    StepBar,
    {
      stages: data.stages || [],
      activeKey: stageKey,
      counts: data.counts,
      tick,
      onPick: (key) => {
        setStageKey(key);
      }
    }
  ), h("div", null,
    h("div", { style: { display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 } },
      h("div", null,
        h("div", { style: { fontWeight: 700 } }, stage ? stage.no + ". " + stage.title : "\u2014"),
        h("div", { className: "thint" }, stage ? stage.subtitle + " \u00B7 " + (REVIEW_STATUS[stage.status] || stage.status) : "", stage?.error ? " \u00B7 " + stage.error : "")
      ),
      h("span", { style: { display: "flex", gap: 6 } },
        h("button", { type: "button", className: "fbtn ghost", onClick: resetStage }, "重置"),
        h("button", { type: "button", className: "fbtn primary", onClick: runStage, disabled: busy === stage?.key || !!busy }, stage?.status === "done" ? "重新生成" : "生成这一步")
      )
    ),
    renderStageResult()
  )) : h("div", { className: "thint", style: { marginTop: 12 } }, "点击「新建流程」，读取当前项目的素材。"),
  msg ? h("div", { className: "thint", style: { marginTop: 8 } }, msg) : null,
  runs.length > 1 ? h("label", { className: "thint", style: { display: "flex", alignItems: "center", gap: 8, marginTop: 8, flexWrap: "wrap" } }, "历史：",
    h("select", {
      value: data?.runId || "",
      disabled: !!busy || parentBusy,
      onChange: (event) => {
        const run = runs.find((item) => item.runId === event.target.value);
        if (run && run.runId !== data?.runId) selectHistory(run);
      },
      style: { minWidth: 320, maxWidth: "100%", flex: "1 1 420px", fontSize: 12, padding: "4px 8px" }
    }, h("option", { value: "" }, "选择历史工作流\u2026"), runs.map((run) => h("option", { key: run.runId, value: run.runId, style: { background: "#ffffff", color: "#141d2e" } }, historyOptionLabel(run), "（" + run.reviewed + "/" + run.total + "）")))
  ) : null
);
}
function Artifacts({ projectId, items }) {
  const cover = items.find((item) => /cover\.(jpe?g|png)$/i.test(String(item.path)));
  return React.createElement("div", { className: "artifacts-wrap" }, React.createElement("div", { className: "artifacts" }, items.map((item) => {
    const name = item.name || String(item.path).split("/").pop();
    return React.createElement("a", { key: item.path, href: artifactUrl(projectId, item.path), target: "_blank", rel: "noreferrer", title: item.path }, React.createElement("span", { className: "aicon", "aria-hidden": "true" }, artifactIcon(name)), name);
  })), cover ? React.createElement("img", { className: "cover", src: artifactUrl(projectId, cover.path), alt: "成片封面" }) : null);
}
function Thumb({ path }) {
  const [broken, setBroken] = React.useState(false);
  React.useEffect(() => {
    setBroken(false);
  }, [path]);
  return React.createElement("span", { className: "tthumb" }, broken ? React.createElement("span", { className: "mph" }) : React.createElement("img", { src: thumbUrl(path), alt: "", loading: "lazy", onError: () => setBroken(true) }));
}
createRoot(document.getElementById("root")).render(React.createElement(App, null));
