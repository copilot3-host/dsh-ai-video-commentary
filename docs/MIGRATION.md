# 迁移、备份与排错指南

[返回首页](../README.md) · [模型与插件配置](SETUP.md)

本文说明把工作台迁移到新电脑、发给他人使用，或从旧版桌面端升级时需要注意的文件范围、路径事项与常见排错方法。

## 哪些内容可以复制，哪些不要转移

默认程序目录是你解压/克隆仓库的位置（如 `D:\VideoStudio`）；默认数据目录是 `%USERPROFILE%\Documents\DSH AI视频解说`（可通过环境变量 `DSH_AI_VIDEO_ROOT` 修改）。

| 目录 / 文件 | 位置 | 换机 / 分享策略 | 说明 |
| --- | --- | --- | --- |
| 单个项目目录（`<项目名>-<id>/`） | 数据目录 | ✅ 可备份/迁移（本人换机） | 包含 `project.json`、生成文案、字幕、EDL 与成片 `output/final.mp4`。 |
| `review/`、`recut/` | 数据目录 | ✅ 可备份/迁移（本人换机） | 六步流水线审阅记录与原片精剪方案、成片。 |
| `tasks.json`、`learning.json` | 数据目录 | ✅ 可备份/迁移（本人换机） | 任务列表与审稿修改偏好。 |
| `.models/` | 数据目录 | ✅ 可复制复用 | 已下载的 faster-whisper 离线模型权重，跨机器通用，可省去重新下载。 |
| 自有音频、片尾、字体、原片 | `assets/bgm/` 或自选目录 | ✅ 仅在有版权/授权时自用迁移 | 仓库不含受版权保护的 BGM 与剧集原片。 |
| `config.local.json` | 程序根目录 | ❌ **切勿发给他人或上传公网** | 含个人 API 接口地址与明文 `gatewayKey`；换机请重新填写或私下单独保管。 |
| `publish/profiles/` | 数据目录 | ❌ **切勿复制给他人** | 抖音、快手、小红书、视频号等浏览器登录态与 Cookie，新机器请重新扫码登录。 |
| `fanqie/browser-profile/` | 数据目录 | ❌ **切勿复制给他人** | 番茄达人中心持久登录态，新机器请重新登录。 |
| `.venv/`、`node_modules/`、`.pipeline-deps/` | 程序根目录 | 🔄 不要搬运，新机器重建 | 与本机 Python / Node 安装路径强绑定，移动后易失效。 |
| `.thumbs/`、`.preview/`、`.tmp/`、`.publish-tmp/` | 数据目录 / 程序目录 | 🔄 不必搬运 | 临时缓存与缩略图，删掉会自动重新生成。 |
| `%LOCALAPPDATA%\DSH-AIVideo\bin` | 系统本地应用目录 | 🔄 新机器重跑 `npm.cmd run fetch:ffmpeg` | 也可直接复制其中的 `ffmpeg.exe` 与 `ffprobe.exe`。 |

## 换机或转移给他人

### 1. 本人换电脑迁移

1. **先关闭工作台**：在原机器按 `Ctrl+C` 停止本机服务，避免拷贝中途写盘导致 `project.json` 或 `state.json` 损坏。
2. **在新机器部署程序**：按 [首页安装步骤](../README.md#在-windows-上启动) 安装 64 位 Windows 10/11、Node.js（建议 22/24）和 Python 3.11 x64，解压到**短且可写的路径**（例如 `D:\VideoStudio`），创建 `.venv`、安装 `requirements.txt` 并拉取 FFmpeg。
3. **配置自有接口**：复制 `config.example.json` 为 `config.local.json`，填入接口地址、密钥和模型 ID（详见 [模型与插件配置](SETUP.md)）。
4. **迁入数据目录**：把原机器 `%USERPROFILE%\Documents\DSH AI视频解说` 下需要的项目文件夹、`review/`、`recut/`、`.models/`、`tasks.json`、`learning.json` 复制到新机器对应位置。**不要**把旧机器的 `publish/profiles/` 和 `fanqie/browser-profile/` 跨机直接拷贝，建议在新机器重新登录平台账号。
5. **补齐可选素材与依赖**：如需配乐，把自有音频放回 `assets/bgm/` 或任意本地目录；如需多账号发布或番茄任务，再安装 `requirements-publish.txt` 与 Playwright。

### 2. 分享给他人使用

- 直接提供 GitHub 仓库地址或源码 ZIP，让对方按 [首页](../README.md) 从零配置自己的 `config.local.json`。
- 如果打包本地目录转交，务必先删除 `config.local.json`、`.venv/`、`node_modules/`、`.tmp/`、`bin/`、个人 BGM 与任何项目/登录数据。

### 3. 从旧版 DSH 桌面端切换到独立版

- 旧版桌面端的数据同样默认保存在 `%USERPROFILE%\Documents\DSH AI视频解说`，独立版启动后可直接读取已有项目与六步审阅记录。
- 区别在于独立版不再依赖 DSH 内置的本机网关，请按 [模型与插件配置](SETUP.md) 建立 `config.local.json` 并填入自己的 OpenAI 兼容接口和三个模型 ID。

## 路径、环境与平台注意事项

- **绝对路径依赖**：已创建的 `project.json` 和 `review/<runId>/state.json` 会记录导入素材、封面、片尾和 BGM 时的本机绝对路径。如果换机后 Windows 用户名或盘符改变，原有路径会找不到文件：
  - 尽量保持原片目录结构一致；
  - 若路径已变，可在工作台新建项目重新导入原片，或手动更新对应项目配置中的路径后再导出。
- **自定义数据目录与模型目录**：
  - 设置 `DSH_AI_VIDEO_ROOT` 可把项目、审阅、精剪与发布记录统一放到其他盘（例如大空间数据盘）。
  - 设置 `DSH_AI_VIDEO_MODEL_DIR` 可单独指定 Whisper 模型缓存位置；运行 `pipeline\fetch_model.py` 与启动工作台时须保持同一值。
- **移动程序目录后的旧锚点**：如果直接剪切移动了仓库目录且六步流水线路径异常，请删除程序根目录可能残留的 `.review-root` 文件，并删除旧 `.venv/` 后重新创建虚拟环境。
- **星图任务与百度网盘默认路径**：星图模块默认监测 `%USERPROFILE%\Desktop\短剧解说\原片`，成片默认导出到 `%USERPROFILE%\Desktop\短剧解说\成片`。换机后需在百度网盘客户端里重新将下载路径设到该目录。
- **系统限制**：当前工作台面向 **64 位 Windows 10/11**（原生文件选择框依赖 PowerShell，FFmpeg 脚本拉取 Windows x64 构建，星图网盘联动依赖 Windows 版百度网盘）。

## 更新与升级程序

1. 升级前先备份 `config.local.json` 和数据目录中的重要项目。
2. 用 Git 更新：`git pull`；用 ZIP 覆盖时注意保留自己的 `config.local.json` 与 `assets/bgm/` 中的自有音频。
3. 若依赖清单有更新，在根目录重新执行：

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

4. 如果自行修改了前端源码（`web/src/main.jsx` 或 `web/src/styles.css`），需执行 `npm.cmd run build` 和 `npm.cmd run verify:dist`，然后重启工作台并强制刷新浏览器。

## 常见排错

| 现象 | 常见原因 | 处理方法 |
| --- | --- | --- |
| 启动提示「端口已被占用」 | 已有旧实例占用了 `8791` | 关闭旧终端窗口，或先执行 `$env:DSH_AI_VIDEO_PORT = '8792'` 再运行 `npm.cmd start`。 |
| 启动报 `config.local.json 格式错误` | JSON 语法错误、含注释或编码不是 UTF-8 | 重新从 `config.example.json` 复制一份，保留双引号并保存为 UTF-8。 |
| 点「检测模型」报 401 / 403 / 404 | `gateway` 多写了 `/chat/completions` 或 `/models`；`gatewayKey` 多加了 `Bearer `；模型 ID 拼写或大小写不对 | `gateway` 只填基础地址（如 `https://api.example.com/v1`），`gatewayKey` 只填密钥原文；无 `/models` 接口时可直接手填模型 ID。 |
| 画面识别检测失败，但文本模型正常 | 所选 `visionModel` 不支持图片输入（`image_url`） | 更换支持多模态图片输入的模型 ID。 |
| 剧情/文案步骤解析 JSON 失败 | 模型不支持 `response_format: {"type":"json_object"}` 或输出夹杂额外文本 | 更换稳定支持 JSON 输出的文本模型。 |
| 提示找不到 `ffmpeg` / `ffprobe` | 未下载二进制或路径未生效 | 执行 `npm.cmd run fetch:ffmpeg`，或将两个 `.exe` 放入仓库 `bin/`，或设置 `DSH_AI_VIDEO_FFMPEG` / `DSH_AI_VIDEO_FFPROBE`。 |
| Python 报 `onnxruntime` 崩溃或 `av` 不兼容 | Python 版本不匹配或依赖版本过高 | 使用 **Python 3.11 x64** 重建 `.venv` 并严格按 `requirements.txt` 安装（已锁定 `av<19`、`onnxruntime<1.20`）。 |
| Whisper 模型下载慢或校验失败 | 网络镜像波动 | 运行 `.\.venv\Scripts\python.exe pipeline\fetch_model.py --model small --verify`，必要时追加 `--mirror https://huggingface.co`。 |
| 浏览器打开白屏或提示接口失败 | 直接双击了 `dist/index.html`，或服务未启动 | 通过 `start.cmd` 或 `npm.cmd start` 启动，在浏览器访问终端打印的 `http://127.0.0.1:8791/`。 |
| 音色克隆报错或不可用 | 本地克隆服务未启动，或填写的地址带了 `/tts` / 非本机地址 | 先启动本机兼容 `POST /tts` 的克隆服务并填基础地址（如 `http://127.0.0.1:9880`）；如改用在线配音请先关闭音色克隆开关。 |
| 发布/登录按钮提示缺少依赖 | 未安装可选发布依赖或未安装 Chrome | 按 [账号与发布](SETUP.md#账号与发布) 安装 Chrome、`requirements-publish.txt` 和 Playwright Chromium。 |
