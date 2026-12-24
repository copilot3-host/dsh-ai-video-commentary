# 一次性安装管线的 Python 依赖（faster-whisper + edge-tts）并预下载 whisper 模型。
# 用法：powershell -ExecutionPolicy Bypass -File scripts/setup-python.ps1 [-Model small]
#
# 依赖安装到插件目录的 .pipeline-deps（--target），不创建 venv：
# DSH Desktop 自带的 Python 缺 ensurepip 时 venv 会失败，而 Host 半会
# 通过 PYTHONPATH 指向该目录，因此这样最稳。
param(
  [string]$Model = "small",
  [string]$Python = ""
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$deps = Join-Path $root ".pipeline-deps"
$dataRoot = Join-Path $env:USERPROFILE "Documents\DSH AI视频解说"
$modelDir = Join-Path $dataRoot ".models"
New-Item -ItemType Directory -Force -Path $deps, $modelDir | Out-Null

if (-not $Python) {
  $candidates = @(
    (Join-Path $env:LOCALAPPDATA "Programs\DSH Desktop\resources\office-runtime\primary-runtime\dependencies\python\python.exe"),
    "python.exe",
    "python"
  )
  foreach ($candidate in $candidates) {
    try {
      & $candidate -V *> $null
      if ($LASTEXITCODE -eq 0) { $Python = $candidate; break }
    } catch { }
  }
}
if (-not $Python) { throw "找不到 Python，请用 -Python 指定" }
Write-Host "使用 Python: $Python"

& $Python -m pip install --disable-pip-version-check --no-warn-script-location --upgrade --target $deps --timeout 60 -r (Join-Path $root "requirements.txt")
if ($LASTEXITCODE -ne 0) { throw "管线依赖安装失败，退出码 $LASTEXITCODE" }

$env:HF_ENDPOINT = "https://hf-mirror.com"
$env:HF_HUB_DISABLE_SYMLINKS_WARNING = "1"
$env:PYTHONPATH = $deps
$download = @"
from faster_whisper import WhisperModel
print('downloading whisper model: $Model')
WhisperModel('$Model', device='cpu', compute_type='int8', download_root=r'$modelDir')
print('model ready')
"@
$download | & $Python -

Write-Host "完成：deps=$deps model=$modelDir"
