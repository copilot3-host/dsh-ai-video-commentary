# 工作流 · 六步流水线（AI 智能视频解说）

面板里的「工作流」标签页 = 一条把原片变成**可确认解说文案**的六阶段流水线，
每一步都落一个可读产物，人可以逐段回看、改片段、重跑单步，最后「确认文案 → 生成视频」。

- 前端：`web/src/main.jsx`（`workflow` / `review` 视图，`工作流 · 六步流水线` 标题在 L4338 附近）
- 后端：`pipeline/review_flow.py`（2996 行，仅标准库 + ffmpeg + 本地 ASR + 本地网关，不 import `runner`，避免把 torch 拉进宿主进程）
- Host 路由：`dsh/index.js`（`/api/ai-video/review*`，`spawnReviewStage` 在 L659、`REVIEW_SCRIPT` 在 L556）
- 客户端半：`lib/script-review.js`

## 六步

| # | key | 标题 | 副标题 | 产物（`<runId>/` 下） | 依赖 |
|---|---|---|---|---|---|
| 1 | `asr` | 转录字幕 | 语音识别 | `01-transcript.srt` | faster-whisper（本地 CPU int8） |
| 2 | `shots` | 判断视觉片段 | 内容决策 | `02-shots.json` | 本地网关 LLM |
| 3 | `assets` | 资产确认 | 人物 / 关系 / 类型 | `03-assets.json` | 本地网关 LLM |
| 4 | `timeline` | 分析时间线 | 视觉理解 | `04-timeline.json` | ffmpeg 抽帧 + 网关 |
| 5 | `plot` | 理解视频剧情 | 内容理解 | `05-plot.md` | 网关 + `plot_card.py` |
| 6 | `copy` | 生成解说文案 | 文案生成 | `06-copy.md` | 网关 + `script_spec.py` |

定义在 `pipeline/review_flow.py:53`（`STAGES`）、实现映射在同文件 `STAGE_IMPL`。

## 剧情接地与逐句取证（2026-12-03 合入 PR #1 / #2）

第 4、5、6 步不再是「按进度摊素材 + 一把写稿」，而是共用 `pipeline/story_evidence.py`：

```
observe()              每个场景留 源文件 + 集内时间 + 全片时间 + 连续三帧观察 + 同期对白
synopsis()             全片材料分批整理 → 合并成梗概（长剧保留首尾节拍）
sentence_map()         最终解说逐句在**所有集**检索候选镜头，每句要引用画面观察或对白
resolve_references()   指代消解；speech_attributions() 说话人/转述归属
review_story_arc()     剧情弧核对（起因 → 转折 → 结局动机）
require_matches()      出片前硬门禁：缺证据的句子直接报「请改稿或指定镜头」
```

- 新增产物 `story_context.json`（第 5 步写出：`{plot, scenes, sources}`），两条流水线共用。
  第 6 步另出 `06-copy.json`、`06-plan.json`；第 7 步 `07-bgm.json`。
- 缺证据的句子在面板上显示「待确认 · 未找到支持这句话的镜头」，来源标注
  画面证据 / 对白证据 / 手选画面；改稿或手动指定镜头后旧匹配失效、重新检索。
- 自动出片（`runner.py`）同样走 `prepare_project_story()`，配音前校验证据，
  不通过就中止并报句号——不再「配错也照出片」。
- 视觉服务明确拒答的镜头走 RapidOCR 本地读画内文字（`rapidocr-onnxruntime`，懒加载）。
- 老 run 没有 `story_context.json`：重跑第 5 步（`plot`）即可接上新链路。

## 后端动作（CLI 等价物）

```powershell
$env:PYTHONPATH = "<repo>\.pipeline-deps"
python pipeline\review_flow.py <action> --json spec.json    # spec 省略则走默认/环境变量
```

| action | 作用 |
|---|---|
| `start` | 建 run（视频 → runId → 目录） |
| `stage` | 跑单个阶段，spec 里给 `{runId, stage}` |
| `run-all` | 六步连跑（`{runId, force, autoApply, style, copyModel, wordCountAuto}`） |
| `state` | 读某个 run 的六步状态与产物存在性 |
| `list` | 列全部 run（含 `withArtifact/total` 统计） |
| `verdict` | 单段人工判定（准确 / 不准确 + 备注） |
| `apply` | 把确认后的文案写回项目（`sourceMode=custom`） |
| `plan` | 只出计划不落盘 |
| `copy-map` | 文案 ↔ 画面「每句 → 哪一帧」映射 |
| `reset` | 重置 run 状态 |

## Host 端点（前缀 `/api/ai-video`）

| 方法 | 路径 | 对应 |
|---|---|---|
| GET | `/review` | `list` |
| POST | `/review` | `start` |
| GET | `/review/<runId>` | `state` |
| POST | `/review/<runId>/stage` | `stage`（异步 spawn，写 `stage-<n>.log`） |
| POST | `/review/<runId>/run` | `run-all`（自动 apply） |
| POST | `/review/<runId>/verdict` | `verdict` |
| POST | `/review/<runId>/apply` | `apply` → 返回 `next: render-from-review` |
| POST | `/review/<runId>/copy-map` | `copy-map` |
| POST | `/review/<runId>/reset` | `reset` |
| POST | `/review/<runId>/highlight` | 纯原片高光片（不经文案） |
| GET | `/review-file` | 读产物（做了路径越界校验） |

## 环境变量

| 变量 | 默认 | 说明 |
|---|---|---|
| `DSH_AI_VIDEO_ROOT` | `~/Documents/DSH AI视频解说` | 数据根，run 落在 `<ROOT>/review/<runId>/` |
| `DSH_AI_VIDEO_GATEWAY` | 空（由 `config.local.json` 或环境变量配置） | OpenAI 兼容模型接口基础地址（详见 [SETUP.md](SETUP.md)） |
| `DSH_AI_VIDEO_GATEWAY_KEY` | 空 | 网关 key |
| `DSH_AI_VIDEO_ASR_URL` | `http://127.0.0.1:7860` | 常驻 ASR 服务（可选，缺省走进程内 faster-whisper） |
| `DSH_AI_VIDEO_FFMPEG` / `_FFPROBE` | `ffmpeg` / `ffprobe` | 二进制路径（本仓库默认 `bin/`，由脚本下载，不入库） |

## 在仓库里跑通工作流

```powershell
# 1) 依赖（装到 .pipeline-deps，Host 会把它放进 PYTHONPATH）
pip install -r requirements.txt
# 或：powershell -ExecutionPolicy Bypass -File scripts/setup-python.ps1

# 2) ffmpeg（bin/ 不入库，需要时下载）
node scripts/fetch-ffmpeg.mjs

# 3) 面板源码 → dist（Host 实时读 dist/）
node scripts/build.mjs

# 4) 自检：工作流后端能否列出 run 与六步定义
$env:PYTHONPATH = "$PWD\.pipeline-deps"
python pipeline\review_flow.py list
```

第 4 步正常时输出形如：

```json
{"ok": true, "runs": [{"runId": "r1202112048", "total": 6, "withArtifact": 6, "reviewed": 0, "inaccurate": 0}],
 "stages": [{"key": "asr", "no": 1, "title": "转录字幕", ...}, ...],
 "reviewRoot": "C:\\Users\\<you>\\Documents\\DSH AI视频解说\\review"}
```

## 前端与 `dist/` 的同步（重要）

工作流面板的源码是 `web/src/main.jsx`，但 Host 实际读的是构建产物 `dist/app.js`。
历史上出现过**直接手改 `dist/app.js` 而源码没跟上**的情况：构建产物里留着
`/* patched: 自动出片已移除 */`、`/* patched: 导入素材后不再自动出脚本，改为手动 */`
两条注释，即「导入并解说 → 自动出脚本 → 自动出片」这套工作流自动化只在源码里有、
运行时被手改关掉了。仓库现已按源码重新构建，两者一致。

改完前端必须走这一步，否则「工作流」在面板上就是旧行为：

```powershell
node scripts/build.mjs        # 重新生成 dist/app.js + index.html + styles.css + bgm-library.json
node scripts/verify-dist.mjs  # 校验 dist 与源码一致；有漂移会打印差异行并以退出码 1 结束
```

`npm run verify:dist` 是同一件事。判断依据是 `esbuild` 的非压缩产物：除了内嵌的
构建时间戳（`__UI_BUILD__`）之外，`dist/app.js` 必须与 `build(web/src/main.jsx)`
逐行一致。

## 与「一键成片」流水线的关系

仓库里有两条流水线，互不替代：

| | 工作流（本文） | 一键成片 |
|---|---|---|
| 入口 | 面板「工作流」标签 | 面板「基本 → ▶ 任务」/ `/api/ai-video/tasks` |
| 后端 | `pipeline/review_flow.py` | `pipeline/runner.py`（`--project <dir>`，JSON 进度流） |
| 粒度 | 六步人工可审、单步可重跑 | 全自动 `probe→asr→script→tts→match→render→export` |
| 产物 | `01-transcript.srt` … `06-copy.md` | `final.mp4`、`subtitles.ass`、`edl.json` 等 |
| 适合 | 需要逐句对画面、改文案再出片 | 素材已确认、直接量产 |

`apply` 的 `next: render-from-review` 就是断点：工作流确认文案后，把文案与「每句→哪一帧」
写死到项目里，再交给 `runner.py` 渲染。

## 常见故障

| 现象 | 原因 | 处理 |
|---|---|---|
| `/review/<id>/stage` 立刻返回 ok 但无产物 | 子进程在 `logDir/stage-<n>.log` 里报错 | 看该 log；多为缺 `numpy`/`av` 或 ffmpeg 路径不对 |
| `list` 报 `reviewRoot` 不对 | `DSH_AI_VIDEO_ROOT` 被改，或 `.review-root` 残留旧绝对路径 | 清 `.review-root`，或显式设 `DSH_AI_VIDEO_ROOT` |
| 文案阶段一直超时 | 模型接口不可达或未配置 `gateway` | 检查 `config.local.json` 或 `DSH_AI_VIDEO_GATEWAY` / `DSH_AI_VIDEO_GATEWAY_KEY` |
| 视觉片段判不出 | 抽帧失败（缺 `av`） | `pip install av`；确认 `bin/ffmpeg.exe` 存在 |
| 换机器后工作流空白 | `dist/` 未重建 | `node scripts/build.mjs` 后刷新面板 |
