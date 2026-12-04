# Tao shortcut co icon cho Sidekick tren Desktop va Start Menu.
# Chay: powershell -ExecutionPolicy Bypass -File scripts\create-shortcuts.ps1
# Shortcut tro qua cmd.exe de Windows cho phep ghim len taskbar.

$root = Split-Path -Parent $PSScriptRoot
$icon = Join-Path $root "assets\sidekick.ico"
$cmd = Join-Path $env:SystemRoot "System32\cmd.exe"
$shell = New-Object -ComObject WScript.Shell

$desktop = [Environment]::GetFolderPath("Desktop")
$startMenu = Join-Path ([Environment]::GetFolderPath("Programs")) "Sidekick"
New-Item -ItemType Directory -Force $startMenu | Out-Null

$shortcuts = @(
    @{ Path = Join-Path $desktop "Sidekick.lnk";                 Bat = "Sidekick.bat";   Desc = "Sidekick - AI agent ca nhan giai thich kien thuc IT" },
    @{ Path = Join-Path $startMenu "Sidekick.lnk";               Bat = "Sidekick.bat";   Desc = "Sidekick - AI agent ca nhan giai thich kien thuc IT" },
    @{ Path = Join-Path $startMenu "Sidekick - Thu cu chi.lnk";  Bat = "Thu-cu-chi.bat"; Desc = "Thu nhan dien cu chi ngon tay qua webcam" }
)

foreach ($s in $shortcuts) {
    $lnk = $shell.CreateShortcut($s.Path)
    $lnk.TargetPath = $cmd
    $lnk.Arguments = "/c `"`"$(Join-Path $root $s.Bat)`"`""
    $lnk.WorkingDirectory = $root
    $lnk.IconLocation = "$icon,0"
    $lnk.Description = $s.Desc
    $lnk.WindowStyle = 1
    $lnk.Save()
    Write-Host "Da tao: $($s.Path)"
}
