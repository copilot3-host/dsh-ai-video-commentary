# 模型与插件配置

[返回首页](../README.md) · [迁移和排错](MIGRATION.md)

## 模型接口

程序启动时读取根目录的 `config.local.json`（桌面版为 `ai-video-config.json`）。你可以直接在工作台「3 六步流水线」点击 **「＋ 增加 / 管理模型」** 在界面内完成接入（立即生效、无需重启），也可以从 [config.example.json](../config.example.json) 复制一份手动编辑。密钥仅供本机服务调用，网页不会回显密钥。配置文件是本机明文文件，勿存入共享网盘或发给他人。

| 配置项 | 对应环境变量 | 填写方法 |
| --- | --- | --- |
| `gateway` | `DSH_AI_VIDEO_GATEWAY` | 基础地址，例如 `https://api.example.com/v1`。允许 HTTPS 和本机 HTTP。去掉结尾的 `/models` 或 `/chat/completions`。禁止 URL 内嵌用户名、密钥或查询参数。 |
| `gatewayKey` | `DSH_AI_VIDEO_GATEWAY_KEY` | 只填服务商签发的密钥。程序自动加 `Authorization: Bearer …`。本机免鉴权服务留空。 |
| `visionModel` | `DSH_AI_VIDEO_VISION_MODEL` | 识别抽帧画面，要能接收 `image_url` 数据 URI。 |
| `plotModel` | `DSH_AI_VIDEO_PLOT_MODEL` | 分析人物、关系和剧情。选择能按要求返回 JSON 的文本模型。 |
| `copyModel` | `DSH_AI_VIDEO_TEXT_MODEL` | 生成解说词。兼容环境变量 `DSH_AI_VIDEO_COPY_MODEL`。 |
| `allowLocalCli` | `DSH_AI_VIDEO_ALLOW_CLI` | 默认 `false`。只有需要自有本机命令行工具时才开启，环境变量用 `1`。 |
| `asrUrl` | `DSH_AI_VIDEO_ASR_URL` | 语音识别服务地址，默认 `http://127.0.0.1:7860`。 |

示例配置中的三个模型共用一个兼容接口和密钥。在「＋ 增加 / 管理模型」中添加的模型可以分别设置接口和密钥。 服务需要接受 `POST /chat/completions`，返回 `choices[0].message.content`，结构化请求会使用 `response_format: {"type":"json_object"}`。服务商提供 `GET /models` 时会读取 `data[].id` 供下拉选择。没有列表接口也可以直接填模型 ID。模型名称区分大小写。若服务商只提供其他协议，请使用自己管理的兼容网关，将不同模型映射为对应 ID。

环境变量优先。用环境变量替换 `gateway` 时要在同一环境中明确指定对应密钥，程序不会把配置文件里的旧密钥带到新地址。需要避免把密钥写到磁盘时，可留空 `gatewayKey`，在启动终端里临时注入。

```powershell
$secret = Read-Host "输入你自己的 API Key" -AsSecureString
$env:DSH_AI_VIDEO_GATEWAY_KEY = [System.Net.NetworkCredential]::new('', $secret).Password
try { npm.cmd start } finally { Remove-Item Env:DSH_AI_VIDEO_GATEWAY_KEY }
```

检测时在「3 六步流水线」看三项结果。检测会发出测试图和短文本，不会上传原片。实际分析会发送抽帧、字幕和剧情等内容。模型列表里的 ID 不保证支持看图或 JSON。重跑已有流程前检查已保存的模型选择，切换服务商后建议新建流程。

可选 CLI 模式仅用于剧情和文案。自行安装、登录对应工具，在「＋ 增加 / 管理模型 → 本机 CLI / WorkBuddy 接入」开启 `allowLocalCli`，即可一键接入 `cli:codex/模型名`、`cli:agy/模型名`、`cli:workbuddy/模型名`（WorkBuddy 内置 CodeBuddy CLI）或 `cli:mcode/模型名`（MiniMax CLI）。检测也可能消耗相应账号额度。不要接受来源不明的配置或项目。

## 处理工具

| 功能 | 已随仓库分发 | 使用者须准备 |
| --- | --- | --- |
| 本地工作台 | 网页、独立 Node 服务、DSH 插件入口 | Windows、Node.js 与 Python，按[首页](../README.md)安装 |
| 扫描、预览、剪辑、导出 | FFmpeg 下载脚本，精剪与字幕逻辑 | FFmpeg 和 FFprobe 两个可执行文件，需要 H.264、AAC 和 ASS 字幕支持 |
| 自动转录 | `dsh-narrato-ai/scripts/asr-service.py` | `requirements.txt` 中的 faster-whisper、NumPy、PyAV 和模型权重 |
| 本地文字识别 | 文字识别回退逻辑 | `requirements.txt` 包含 RapidOCR、ONNX Runtime |
| 标准配音 | 在线服务调用逻辑 | 同一清单中的 edge-tts 和网络，文字将发给在线服务 |
| 本机音色克隆 | `pipeline/voice_clone.py` 客户端 | 自行安装并启动兼容 `POST /tts` 的服务，如 GPT-SoVITS，准备有授权的参考音频和对应文字 |
| 配乐、片尾、剪映 | 合成配乐、文件选择和导出逻辑 | 自有音乐、片尾、字体。如需进一步编辑，自行安装剪映并导入分轨素材包 |
| 账号登录、任务和发布 | `lib` 与 `douyin-publisher` 中的浏览器操作脚本 | Chrome、Playwright、Pillow 和自己的平台账号，见下节 |

`npm.cmd run fetch:ffmpeg` 从 BtbN 的 GitHub Releases 获取 Windows x64 工具，放到 `%LOCALAPPDATA%\DSH-AIVideo\bin`。手动安装时把 `ffmpeg.exe` 和 `ffprobe.exe` 放到仓库 `bin` 下，或分别设置 `DSH_AI_VIDEO_FFMPEG`、`DSH_AI_VIDEO_FFPROBE` 为完整路径。需要指定解释器时，设置 `DSH_AI_VIDEO_PYTHON`。以上变量须在运行工作台前设置。

语音识别默认按需启动本机服务，默认离线加载 `small`。模型缓存通常在 `%USERPROFILE%\Documents\DSH AI视频解说\.models`。可设置 `DSH_AI_VIDEO_MODEL_DIR`，下载和启动时须保持一致。下载器默认尝试 hf-mirror.com 和 huggingface.co，可加 `--mirror https://huggingface.co` 指定来源。下载不会使用大模型密钥。

```powershell
.\.venv\Scripts\python.exe pipeline\fetch_model.py --model small --check
```

需要更换模型时，把下载命令的 `small` 换成需要的档位，如 `medium`。启动语音服务前设 `$env:ASR_MODEL = 'medium'`，已有服务需要单独重启。自建 ASR 要支持 `GET /health` 和 `POST /asr`，后者接受 multipart 的 `file` 与 `language`，返回 `srt` 或带 `start/end/text` 的 `segments`。改用外部 ASR 会发送音频，需自行启动服务，该接口不使用大模型密钥。

克隆服务请填写本机基础地址，如 `http://127.0.0.1:9880`，不用附加 `/tts`。服务应能直接读取参考音频路径并返回音频字节。检测在线不代表音色已加载。默认在线试听使用 Edge TTS，避免用敏感文案试听。

## 账号与发布

仅需要导出视频的用户可以跳过本节。安装 Google Chrome 后，在仓库根目录运行以下命令。部分连接方式会调用 Chrome，单装 Chromium 不能覆盖所有登录入口。

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-publish.txt
.\.venv\Scripts\python.exe -m playwright install chromium
```

1. 在发布页添加自己的账号，按提示扫码或完成验证。星图、番茄达人中心也需要各自有权限的账号。无需安装额外 Chrome 扩展。
2. 需要网盘下载时，另装百度网盘客户端，设置下载位置为 `%USERPROFILE%\Desktop\短剧解说\原片`。直接导入本地视频可跳过网盘。
3. 选择成片，核对任务、标题、封面、账号、平台和发布模式。首次先检查预览，准备好再提交。平台审核、发布和链接回收都有可能需要人工复核。
4. 检查 `publish` 中的发布记录，避免网络异常后重复提交。请勿共享浏览器资料目录、登录二维码、Cookie 和验证码。
