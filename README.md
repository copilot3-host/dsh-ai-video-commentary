# AI 智能视频解说

把分集视频做成解说成片，或直接精剪原声。工作台在 Windows 本机运行，可在浏览器里导入素材、选择模型、改稿、预览和导出。发布到内容平台是可选的最后一步。

[下载当前源码 ZIP](https://github.com/copilot3-host/dsh-ai-video-commentary/archive/refs/heads/main.zip) · [模型与插件配置](docs/SETUP.md) · [迁移和排错](docs/MIGRATION.md)

**下载包包含已构建的网页、处理管线和本地服务脚本。** 请解压到可写的短路径，例如 `D:\VideoStudio`。仓库不附带 Windows 安装程序、个人 API 密钥、已登录账号、模型权重、音乐或剧集素材。只做原片精剪可以先跳过大模型配置。

## 在 Windows 上启动

准备 64 位 Windows 10/11、[Node.js](https://nodejs.org/)（建议 22 或 24，含 npm）、[Python](https://www.python.org/downloads/windows/) 3.11 x64。安装 Python 时勾选启动器。打开解压后包含 `package.json` 的文件夹，在地址栏输入 `powershell` 回车。

**首次安装**执行下面四条命令。已有 FFmpeg 和 FFprobe 时可按[路径设置](docs/SETUP.md#处理工具)跳过最后一条。

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
npm.cmd run fetch:ffmpeg
```

**需要自动转录**时再下载 Whisper 模型。首次下载需要联网，默认的六步流程使用 `small`。

```powershell
.\.venv\Scripts\python.exe pipeline\fetch_model.py --model small --verify
```

**需要 AI 解说**时，先启动工作台，在「3 六步流水线」点击「＋ 增加 / 管理模型」，填入自己的 API 地址、密钥和模型 ID。画面识别需要支持图片的 API，剧情理解和脚本生成也可以使用已登录的本机 CLI。保存后点「检测模型」。

如果希望手动配置，把 `config.example.json` 复制为 `config.local.json`，用文本编辑器填入自己的接口。保留双引号并保存为 UTF-8。已经有配置文件时直接编辑，避免覆盖原设置。

```json
{
  "gateway": "https://api.example.com/v1",
  "gatewayKey": "",
  "visionModel": "替换为支持图片的模型ID",
  "plotModel": "替换为剧情模型ID",
  "copyModel": "替换为写稿模型ID",
  "allowLocalCli": false,
  "asrUrl": "http://127.0.0.1:7860"
}
```

示例域名仅作占位。`gateway` 填服务商的 OpenAI 兼容基础地址，`gatewayKey` 填自己的密钥原文，不加 `Bearer`。三项模型可以共用一个支持图文的模型。**不要把配置文件提交到 GitHub，也不要向他人发送密钥。** 使用模型和检测接口都可能产生费用。

**每次启动**双击 `start.cmd`，或在 PowerShell 执行以下命令。

```powershell
npm.cmd start
```

打开终端显示的 [本机工作台](http://127.0.0.1:8791/)，使用时保持终端开启，按 `Ctrl+C` 退出。手动编辑配置文件后重启并刷新网页。不要双击 `dist/index.html`，页面需要本机服务。

## 第一次做视频

| 步骤 | 操作与核对 |
| --- | --- |
| 1 导入素材 | 点击「手动新建项目」，填写名称。选择分集文件夹并扫描，或点「添加文件」。按集数命名如 `01.mp4`、`02.mp4`，核对顺序。每批最多 30 个文件，合计不超过 180 分钟。 |
| 2 解说设置 | 选择解说或精剪。解说可选择原片穿插、写作风格、开头、字幕、配音和画幅。想保留片头原声时使用原片穿插。 |
| 3 六步流水线 | 核对画面识别、剧情理解、脚本生成三个模型，点「检测模型」。确认就绪后点「新建流程」和「创建工作流」，再连续运行或分步检查转录、镜头、人物、时间线、剧情和文案。 |
| 4 审阅稿件 | 选用生成稿，对照人物、时间点和台词，修订后点「确认稿件并生成成片」。 |
| 5 确认成片 | 预览画面与声音，检查字幕遮挡、片头片尾和封面。常规解说的主文件为项目下的 `output/final.mp4`，分版和精剪以页面实际路径为准。 |
| 6 多账号发布 | 只需本地成片可在第 5 步结束。需要发布时，先装[发布依赖](docs/SETUP.md#账号与发布)，逐平台登录自己的账号，核对文件、文案、账号和提交模式。 |

**只剪原片**　在「解说设置」选「原片精剪」，进入精剪设置，选择已有项目或分集目录，选择合并方式和节奏。先「生成剪辑方案」，检查删段并按需恢复，再生成预览、确认导出。第一次可勾选「继续保留原片」，关闭字幕烧录，验证合并和变速。输出在数据目录的 `recut` 下。

下图为本机模拟接口的检测结果。`V-test`、`P-test` 和 `W-test` 仅供演示，实际请填写服务商提供的 ID。

![六步流水线里三个模型的选择和检测结果](docs/model-check.png)

## 处理位置与账号

- FFmpeg、精剪和默认语音识别在本机运行。使用远程模型时，剧情文字、字幕、抽取的画面等会发送至你配置的接口。默认 Edge TTS 会联网发送配音文字。只处理你有权使用和传输的内容。
- 番茄、星图、抖音、快手、小红书和视频号等功能使用你在本机登录的账号。账号权限和平台页面变化会影响可用性。先核对预览，实际提交前逐项确认。
- 默认数据目录是 `%USERPROFILE%\Documents\DSH AI视频解说`。更新程序请保留数据目录并备份项目。迁移前阅读[哪些内容可以复制](docs/MIGRATION.md)。

## 开发与检查

发布包已带 `dist`，正常启动无需重建。开发时在项目根目录运行以下命令。

```powershell
npm.cmd ci
npm.cmd run build
npm.cmd run verify:dist
npm.cmd run check
npm.cmd test
```

`web/src/main.jsx` 是主界面入口，`dist` 中单独加载的精剪、任务、发布和设置模块直接随包分发。`dsh/index.js` 是本机 API，`pipeline` 是 Python 管线。`scripts/start.mjs` 可独立启动，不要求安装 DSH。仓库保留了早期开发和补丁脚本，日常使用不需要执行 `patch-*.py`。
