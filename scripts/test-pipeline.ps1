# 直接跑管线（不经过 DSH Host），用于调试与验证。
# 用法：powershell -ExecutionPolicy Bypass -File scripts/test-pipeline.ps1 -Mode plan|full
param(
  [string]$Mode = "plan",
  [string]$ProjectDir = ""
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$dataRoot = Join-Path $env:USERPROFILE "Documents\DSH AI视频解说"
if (-not $ProjectDir) { $ProjectDir = Join-Path $dataRoot "_selftest" }
New-Item -ItemType Directory -Force -Path $ProjectDir | Out-Null

$dshPy = $env:DSH_AI_VIDEO_PYTHON
if (-not $dshPy) { $dshPy = Join-Path $root ".venv\Scripts\python.exe" }

$sample = Join-Path $root "..\.tmp\aiclip-test\test_clip.mp4"
if (-not (Test-Path $sample)) { throw "缺少测试视频：$sample" }
$sample = (Resolve-Path $sample).Path

$project = @{
  id = "selftest"
  name = "自检项目"
  createdAt = (Get-Date).ToString("o")
  updatedAt = (Get-Date).ToString("o")
  config = @{
    sourceMode = "auto"; strategy = "recreate"; narrationMode = "full"
    writingStyle = "shortdrama_v2"; copyStyle = "轻松口语化"; hotOpening = $true
    sourceLang = "zh"; outputLang = "zh"; model = $env:DSH_AI_VIDEO_TEXT_MODEL
    whisperModel = "small"; voice = "zh-CN-XiaoxiaoNeural"; rate = "+0%"
    aspect = "16:9"; resolution = "720P"; fps = 25; targetChars = 200
  }
  materials = @(@{ path = $sample; name = "test_clip.mp4"; duration = 23.5; width = 1280; height = 720; size = 180000 })
  artifacts = @()
}
[System.IO.File]::WriteAllText((Join-Path $ProjectDir "project.json"), ($project | ConvertTo-Json -Depth 8), [System.Text.UTF8Encoding]::new($false))

$env:PYTHONUNBUFFERED = "1"
$env:PYTHONIOENCODING = "utf-8"
$env:PYTHONPATH = (Join-Path $root ".pipeline-deps")
$env:DSH_AI_VIDEO_FFMPEG = (Join-Path $env:LOCALAPPDATA "DSH-AIVideo\bin\ffmpeg.exe")
$env:DSH_AI_VIDEO_FFPROBE = (Join-Path $env:LOCALAPPDATA "DSH-AIVideo\bin\ffprobe.exe")
$env:DSH_AI_VIDEO_MODEL_DIR = (Join-Path $dataRoot ".models")
$env:DSH_AI_VIDEO_MODE = $Mode
$env:HF_ENDPOINT = "https://hf-mirror.com"
$env:HF_HUB_DISABLE_SYMLINKS_WARNING = "1"

& $dshPy (Join-Path $root "pipeline\runner.py") --project $ProjectDir
Write-Host "exit=$LASTEXITCODE"
