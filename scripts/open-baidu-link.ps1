param(
  [Parameter(Mandatory = $true)][string]$Url,
  [string]$Exe = "$env:APPDATA\baidu\BaiduNetdisk\BaiduNetdisk.exe"
)

$ErrorActionPreference = 'Continue'

Add-Type -Namespace Native -Name Win -MemberDefinition @'
[DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);
[DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr hWnd);
[DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr hWnd);
[DllImport("user32.dll")] public static extern int GetWindowTextLength(IntPtr hWnd);
[DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern int GetWindowText(IntPtr hWnd, System.Text.StringBuilder text, int count);
[DllImport("user32.dll")] public static extern bool EnumWindows(EnumWindowsProc callback, IntPtr extra);
[DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint processId);
public delegate bool EnumWindowsProc(IntPtr hWnd, IntPtr extra);
'@

Set-Clipboard -Value $Url
Write-Output "clipboard=url"

$running = Get-Process -Name BaiduNetdisk -ErrorAction SilentlyContinue
if (-not $running) {
  Start-Process -FilePath $Exe -ArgumentList $Url
  Write-Output "started=new-instance"
  Start-Sleep -Seconds 8
} else {
  Start-Process -FilePath $Exe -ArgumentList $Url -ErrorAction SilentlyContinue
  Write-Output "started=existing-instance"
  Start-Sleep -Seconds 3
}

$pids = @(Get-Process -Name BaiduNetdisk, BaiduNetdiskUnite -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Id)
$found = @()
$callback = [Native.Win+EnumWindowsProc]{
  param($hWnd, $extra)
  $procId = 0
  [void][Native.Win]::GetWindowThreadProcessId($hWnd, [ref]$procId)
  if ($pids -contains [int]$procId) {
    $len = [Native.Win]::GetWindowTextLength($hWnd)
    if ($len -gt 0) {
      $sb = New-Object System.Text.StringBuilder ($len + 1)
      [void][Native.Win]::GetWindowText($hWnd, $sb, $sb.Capacity)
      $found += [pscustomobject]@{ Handle = $hWnd; Title = $sb.ToString(); Pid = $procId; Visible = [Native.Win]::IsWindowVisible($hWnd) }
    }
  }
  return $true
}
[void][Native.Win]::EnumWindows($callback, [IntPtr]::Zero)

foreach ($window in $found) {
  if ($window.Visible) {
    [void][Native.Win]::ShowWindow($window.Handle, 9)   # SW_RESTORE
    [void][Native.Win]::SetForegroundWindow($window.Handle)
    Start-Sleep -Milliseconds 400
  } else {
    [void][Native.Win]::ShowWindow($window.Handle, 9)
  }
}
Write-Output ("windows=" + ($found | ForEach-Object { $_.Title } | Where-Object { $_ } | Select-Object -Unique) -join ' | ')
