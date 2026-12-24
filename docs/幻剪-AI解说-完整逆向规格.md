# 幻剪「AI 智能视频解说」完整逆向规格（1.0.9.6）

> 目标：把幻剪 1.0.9.6 里「AI 智能视频解说」的全部字段、枚举、默认值、前后端契约与可本地化的行为，
> 逐项落到 `dsh-ai-video-commentary` 插件里。本文是这次逆向的唯一事实来源。
> 逆向日期：2026-11-06。

## 0. 证据来源

| 证据 | 位置 | 用途 |
|---|---|---|
| 本地服务 API（运行中） | `http://127.0.0.1:46224/v1/api/video_explain/*` | 全部枚举与文案（实测返回） |
| 已抓取响应 | `AICliper-运行时证据/v1_api_video_explain_*.json` | `get_setting_options` / `get_text_model_options` / 语言表 |
| Wails 前端（`ai_cliper.exe` 内嵌 `frontend/dist/assets/AiNarrate.fa8a65a4.js`） | 解包/解码后 `\.tmp\aicliper-frontend\ai_narrate_utf8.txt` | 表单默认值对象、字段名、交互约束 |
| Go 服务符号 | `hj_service.exe` 字符串（`video_explain_sc.VideoExplainSetting`） | 字段存在性/服务端结构 |
| 安装目录 | `C:\DgxmbSoft\AICliper`（快捷方式解析） | 版本 1.0.9.6 |

> 说明：幻剪的**成稿提示词本身在云端**，本地服务只代理模型请求，二进制/前端里没有原始 system prompt。
> 因此本插件按“字段语义 + 前端约束 + 服务端枚举”重建提示词，不复制云端私有模板。

## 1. 表单默认值（从前端默认对象逐字提取）

```js
{
  timeline_mode: "normal",                  // normal | source_locked
  video_subtitle_source: "auto",            // auto | local | none
  video_language: "zh",
  enable_material_trim_limit: false,
  material_trim_head_sec: "",
  material_trim_tail_sec: "",
  text_model_id: "",
  auto_explain_copy_style: "",
  auto_explain_video_duration: "",
  auto_explain_copy_writing_mode: "",
  auto_add_original_video_fragment: false,
  explain_copy_source: "custom",            // custom | auto
  only_generate_text: false,
  narrate_mode: "full",                     // full | fragment
  narrate_fragment_mode_material_count: 1,
  auto_explain_reference_text: "",
  auto_explain_video_background: "",
  auto_explain_video_serial_info: "",
  writing_mode_extend_data: {},
  video_type: "短剧",
  high_match_mode: false,
  security_review_mode: false,
  high_quality_content_mode: false,
  original_sound_setting: {...},
  index_quality: "normal",
  add_original_density: "auto",             // auto | low | middle | high
  auto_role_rename: false,
  video_burst_start: false,
  title_creation_formula: "自动",
  title_word_count: "20-25"
}
```

固定时长解说（`timeline_mode=source_locked`）前端会强制：
`explain_copy_source=auto`、`only_generate_text=false`、`video_burst_start=false`、
`enable_material_trim_limit=false`、`material_trim_head/tail_sec=0`、`narrate_mode=full`、
`simple_generate_mode=true`、`auto_explain_video_duration=auto`、`high_quality_content_mode=false`；
且单个素材时长 >20 分钟时前端提示改用固定时长（本插件在 probe 阶段直接拒绝 >20 分钟/多素材）。

## 2. 枚举全集（服务端 `/v1/api/video_explain/get_setting_options` 实测）

### 2.1 写作手法 `auto_explain_copy_writing_mode`（8）

| id | 名称 |
|---|---|
| short | 短剧解说式 |
| movie | 影视解说式 |
| narrative | 叙事解说式 |
| creative | 创意解说式 |
| meme_narrative | 梗叙事解说式 |
| topic_introduction | 话题引入式 |
| role_perspective | 角色视角式 |
| time_line_disorder | 时间线打乱式 |

插件另有增强档 `drama_viral`（旧默认，保留给历史项目），UI 中作为第一项「短剧爆款解说(增强)」。

### 2.2 文案风格 `auto_explain_copy_style`（12）

| id | 名称 |
|---|---|
| speech | 轻松口语化 |
| simple | 简洁直接 |
| humor | 幽默诙谐 |
| tragedy | 夸张戏剧 |
| serious | 严肃叙事 |
| story | 故事化叙述 |
| emotional | 感性抒情 |
| rational | 冷静理智 |
| criticism | 讽刺批判 |
| mystery | 悬疑神秘 |
| analysis | 专业分析 |
| visual | 富有画面感 |

### 2.3 视频时长 `auto_explain_video_duration`（8）

| id | 名称 | 字数 |
|---|---|---|
| auto | 自动时长 | 按时长推算 |
| 75_90 | 15~20秒 | 75~95 |
| 150_200 | 30~40秒 | 120~150 |
| 300_400 | 60~90秒 | 300~400 |
| 600_800 | 120~150秒 | 600~800 |
| 950_1500 | 200~300秒 | 950~1500 |
| 1800_2200 | 300~400秒 | 1800~2200 |
| 4000_5000 | 10分钟以上 | 4000~5000 |

### 2.4 标题公式 `title_creation_formula`（7）与标题字数 `title_word_count`（6）

公式：`自动`、`三段式冲突标题`、`合集解说式标题`、`高概念钩子标题`、`灵魂拷问式标题`、`身份/动机反转标题`、`情感/命运对比标题`。
字数：`5-10`、`10-15`、`15-20`、`20-25`、`25-30`、`30-35`。

### 2.5 文本模型档位 `text_model_id`（4，含计费口径）

| id | 名称 | 字/点 |
|---|---|---|
| high-model-plus | 全能旗舰 | 300 |
| high-model-pro | 深度推理 | 150 |
| high-model-vip | 旗舰推理 | 100 |
| fast-model-flash | 性能极速 | 600 |

### 2.6 语种 `video_language`（9）

`zh 中文`、`yue 粤语`、`en 英语`、`jp 日语`、`kor 韩语`、`fra 法语`、`de 德语`、`ru 俄语`、`spa 西班牙语`。

### 2.7 其他枚举（前端字段）

| 字段 | 值 |
|---|---|
| `timeline_mode` | `normal`（普通）、`source_locked`（固定时长/单素材） |
| `narrate_mode` | `full`（全解说）、`fragment`（片段/原片穿插） |
| `add_original_density` | `auto`、`low`、`middle`、`high` |
| `video_subtitle_source` | `auto`（自动识别）、`local`（原片字幕）、`none`（无字幕） |
| `explain_copy_source` | `auto`（AI 自动解说）、`custom`（自定义文案） |
| `index_quality` | `normal`（常规 3 点/分）、`high`（精细 8 点/分）、`ultra`（极致 20 点/分） |
| `title_word_count` | 见 2.4 |
| `original_sound_setting` | 原声开关/音量对象（默认 duck） |
| `writing_mode_extend_data` | 自定义写作手法扩展（`{name, desc, directives}`） |

## 3. 计费口径（与幻剪面板显示对齐，仅展示、不扣点）

- 素材索引：`ceil(分钟) × 3/8/20`（常规/精细/极致），同素材复用以一次计。
- 文案生成：`ceil(字数 / 档位字/点) × 1`（高质量内容模式 ×2；自定义文案 0）。
- 视频匹配：`ceil(字数 / 200) × 3`。
- 批量：`创建项目数量 × 单项目点数`。

## 4. 插件实现映射（字段 → 插件 key → 行为）

| 幻剪字段 | 插件 key | 行为 | 状态 |
|---|---|---|---|
| `timeline_mode` | `timelineMode` | `source_locked` 强制全解说/单素材/≤20min/无爆款开头/无高质量 | ✅ |
| `narrate_mode` | `narrationMode` | `fragment` → `insert`（原片穿插）；`full` → 全解说 | ✅ |
| `narrate_fragment_mode_material_count` | `narrateFragmentMaterialCount` | 片段模式素材数（预留） | ✅ 透传 |
| `explain_copy_source` | `sourceMode` | `custom` → 自定义文案；`auto` → AI 自动解说 | ✅ |
| `only_generate_text` | `sourceMode=script_only` | 只出文案（plan 模式） | ✅ |
| `auto_explain_copy_writing_mode` | `writingStyle` | 8 档写作手法 → 提示词 directive | ✅ |
| `auto_explain_copy_style` | `copyStyle` | 12 档文案风格 → 提示词 | ✅ |
| `auto_explain_video_duration` | `videoDuration` | 8 档 → 目标字数（`resolve_target_chars` 优先） | ✅ |
| `title_creation_formula` | `titleCreationFormula` | 7 档标题公式 → prompt + 字数校验 | ✅ |
| `title_word_count` | `titleWordCount` / `titleChars` | 6 档标题字数 → `compose_title` | ✅ |
| `text_model_id` | `textModelId` | 档位/计费口径（4 档字/点） | ✅ |
| `video_subtitle_source` | `subtitleMode` | auto/local/none → auto/existing/none | ✅ |
| `video_language` | `sourceLang` | 9 语种（插件额外支持更多） | ✅ |
| `enable_material_trim_limit` + head/tail | `enableMaterialTrimLimit`、`materialTrimHeadSec/TailSec` | 显式片头/片尾秒数（优先于 10% 规则） | ✅ |
| `auto_explain_reference_text` | `referenceText` | 参考文案（只学风格、禁止照抄）注入 prompt | ✅ |
| `auto_explain_video_background` | `videoBackground` | 视频背景/人物关系注入 prompt | ✅ |
| `auto_explain_video_serial_info` | `videoSerialInfo` | 剧集信息注入 prompt | ✅ |
| `video_type` | `videoType` | 视频类型（短剧）注入 prompt | ✅ |
| `high_match_mode` | `highMatchMode` | 开启时强制 LLM 语义对齐（不依赖 drama_viral） | ✅ |
| `security_review_mode` | `safetyReview` | 合规约束 + 30 词过滤 | ✅ |
| `high_quality_content_mode` | `highQuality` | 600 字/块 + 二次润色 + 计费 ×2 | ✅ |
| `add_original_density` | `addOriginalDensity` | auto/low/middle/high → 每 5/8/5/3 句插原片 | ✅ |
| `auto_role_rename` | `autoRoleNames` | 人物用身份称呼，不写真实姓名 | ✅ |
| `video_burst_start` | `hotOpening` | 首句压在原片高光上 | ✅ |
| `index_quality` | `indexQuality` | normal/high/ultra → whisper small/medium/large-v3 | ✅ |
| `original_sound_setting` | `originalSoundSetting` | 原声 duck/音量（渲染侧保留，默认 duck） | ⚠️ 部分 |

## 5. 前端交互约束（已实现）

1. `source_locked` 时：只允许 AI 自动文案、全解说、单素材；上传多素材或 >20 分钟在 probe 阶段报错。
2. `explain_copy_source=custom` 时隐藏 AI 风格/时长/标题等参数（沿用截图逻辑）。
3. 文案来源=仅生成文案时，成片参数不参与运行（plan 模式只出 script/transcript/materials）。
4. 标题：先按公式/字数要求让模型写；`compose_title` 再按区间兜底（超长截到最近标点、过短用首句补足）。
5. 时长档优先于 `targetChars`：`videoDuration != auto` 时目标字数取档位中值。

## 6. 本次未能从本地取到的内容（诚实清单）

| 项 | 原因 | 处理 |
|---|---|---|
| 幻剪云端成稿 system prompt 原文 | 在服务端，不在客户端/服务二进制 | 按枚举语义重建 directive（8 档） |
| 云端文本模型具体实现 | 闭源 API | 用 DSH 本地网关模型 + 档位计费 |
| OCR 字幕通道 | 幻剪本机也缺 `rapidocr/default_models.yaml` | 插件用 whisper 转写替代 |
| 音色克隆 | 云端功能 | 用 edge-tts 12 音色 |
| 视频模板/花字/混合模式（23 种） | 属于「视频模板」模块，不在 AI 解说表单 | 未纳入本次 |
| 视频处理/去重 12 项 | 属于「视频处理」模块 | 未纳入本次 |
| 剪映草稿导出 | 幻剪通过 `internel_tool` 落地 | 插件暂未实现 |

## 7. 验证

- `pipeline/selfcheck.py`：**86/86 PASS**（含标题/时长/片段/固定时长/字幕/渲染 fixture）。
- `scripts/test-pipeline.ps1 -Mode plan`：11 句 / 212 字，正常产出 `script.json`。
- UI 截图：新字段（时间线模式、原片穿插密度、视频时长、模型档位、高匹配模式）已渲染。
- 所有 patch 前的原文件备份：`runner.py.bak-*`、`main.jsx.bak-*`。
