# faster-whisper 模型下载助手（PowerShell 包装）
#
# 用法（在插件目录或任意目录）：
#   powershell -ExecutionPolicy Bypass -File scripts\fetch-whisper-model.ps1 -Model medium
#   powershell -ExecutionPolicy Bypass -File scripts\fetch-whisper-model.ps1 -Check
#   powershell -ExecutionPolicy Bypass -File scripts\fetch-whisper-model.ps1 -Model large-v3 -Verify
#
# 说明：走 hf-mirror REST API + curl 直连，断点续传并校验 sha256，安装到
# DSH_AI_VIDEO_MODEL_DIR（默认 ~/Documents/DSH AI视频解说/.models）；
# 与 hf_hub 的 Xet 后端无关，不会出现 0 字节挂起。

param(
  [string]$Model = '',
  [switch]$Check,
  [switch]$Verify,
  [switch]$List,
  [string]$Root = '',
  [string[]]$Mirror = @()
)

$ErrorActionPreference = 'Stop'
$plugin = Split-Path -Parent $PSScriptRoot
$script = Join-Path $plugin 'pipeline\fetch_model.py'

$candidates = @()
if ($env:DSH_AI_VIDEO_PYTHON) { $candidates += $env:DSH_AI_VIDEO_PYTHON }
$candidates += (Join-Path $plugin '.venv\Scripts\python.exe')
$candidates += 'python'

$python = $null
foreach ($candidate in $candidates) {
  if ($candidate -eq 'python') { $python = 'python'; break }
  if (Test-Path $candidate) { $python = $candidate; break }
}
if (-not $python) { throw '找不到 Python：请设置 DSH_AI_VIDEO_PYTHON' }
if (-not (Test-Path $script)) { throw "找不到 $script" }

$arguments = @($script)
if ($Model) { $arguments += @('--model', $Model) }
if ($Check) { $arguments += '--check' }
if ($Verify) { $arguments += '--verify' }
if ($List) { $arguments = @($script, '--list') }
if ($Root) { $arguments += @('--root', $Root) }
foreach ($m in $Mirror) { $arguments += @('--mirror', $m) }

$env:PYTHONIOENCODING = 'utf-8'
Write-Host "python: $python"
Write-Host "script: $script"
& $python @arguments
exit $LASTEXITCODE
