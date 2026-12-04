# Tao shortcut co icon cho Sidekick tren Desktop va Start Menu.
# Chay: powershell -ExecutionPolicy Bypass -File scripts\create-shortcuts.ps1
#
# - "Sidekick" mo app cua so chat (sidekick-app.exe, khong co cua so den).
# - Shortcut duoc gan AppUserModelID trung voi app, de khi ghim len taskbar
#   cua so dang chay gop vao dung icon Sidekick.

$root = Split-Path -Parent $PSScriptRoot
$icon = Join-Path $root "assets\sidekick.ico"
$app = Join-Path $root ".venv\Scripts\sidekick-app.exe"
$cmd = Join-Path $env:SystemRoot "System32\cmd.exe"
$appId = "vietnc02.Sidekick"   # phai trung voi APP_ID trong src/sidekick/app.py

if (-not (Test-Path $app)) {
    Write-Host "Chua thay $app - hay chay 'uv sync' truoc." -ForegroundColor Red
    exit 1
}

Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
using System.Runtime.InteropServices.ComTypes;

public static class ShortcutAppId {
    [ComImport, Guid("00021401-0000-0000-C000-000000000046")]
    class CShellLink {}

    [ComImport, InterfaceType(ComInterfaceType.InterfaceIsIUnknown), Guid("886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99")]
    interface IPropertyStore {
        void GetCount(out uint cProps);
        void GetAt(uint iProp, out PropertyKey pkey);
        void GetValue(ref PropertyKey key, out PropVariant pv);
        void SetValue(ref PropertyKey key, ref PropVariant pv);
        void Commit();
    }

    [StructLayout(LayoutKind.Sequential, Pack = 4)]
    struct PropertyKey { public Guid fmtid; public uint pid; }

    [StructLayout(LayoutKind.Explicit, Size = 24)]
    struct PropVariant {
        [FieldOffset(0)] public ushort vt;
        [FieldOffset(8)] public IntPtr p;
    }

    static PropertyKey AppIdKey() {
        return new PropertyKey { fmtid = new Guid("9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3"), pid = 5 };
    }

    public static void Set(string lnkPath, string appId) {
        object link = new CShellLink();
        IPersistFile file = (IPersistFile)link;
        file.Load(lnkPath, 2);
        IPropertyStore store = (IPropertyStore)link;
        PropertyKey key = AppIdKey();
        PropVariant pv = new PropVariant();
        pv.vt = 31;  // VT_LPWSTR
        pv.p = Marshal.StringToCoTaskMemUni(appId);
        store.SetValue(ref key, ref pv);
        store.Commit();
        file.Save(lnkPath, true);
        Marshal.FreeCoTaskMem(pv.p);
        Marshal.ReleaseComObject(link);
    }

    public static string Get(string lnkPath) {
        object link = new CShellLink();
        ((IPersistFile)link).Load(lnkPath, 0);
        PropertyKey key = AppIdKey();
        PropVariant pv;
        ((IPropertyStore)link).GetValue(ref key, out pv);
        string value = pv.vt == 31 ? Marshal.PtrToStringUni(pv.p) : null;
        Marshal.ReleaseComObject(link);
        return value;
    }
}
"@

$shell = New-Object -ComObject WScript.Shell
$desktop = [Environment]::GetFolderPath("Desktop")
$startMenu = Join-Path ([Environment]::GetFolderPath("Programs")) "Sidekick"
New-Item -ItemType Directory -Force $startMenu | Out-Null

$shortcuts = @(
    @{ Path = Join-Path $desktop "Sidekick.lnk";   Target = $app; Args = ""; AppId = $true;
       Desc = "Sidekick - AI agent ca nhan giai thich kien thuc IT" },
    @{ Path = Join-Path $startMenu "Sidekick.lnk"; Target = $app; Args = ""; AppId = $true;
       Desc = "Sidekick - AI agent ca nhan giai thich kien thuc IT" },
    @{ Path = Join-Path $startMenu "Sidekick - Thu cu chi.lnk"; Target = $cmd;
       Args = "/c `"`"$(Join-Path $root 'Thu-cu-chi.bat')`"`""; AppId = $false;
       Desc = "Thu nhan dien cu chi ngon tay qua webcam" }
)

foreach ($s in $shortcuts) {
    $lnk = $shell.CreateShortcut($s.Path)
    $lnk.TargetPath = $s.Target
    $lnk.Arguments = $s.Args
    $lnk.WorkingDirectory = $root
    $lnk.IconLocation = "$icon,0"
    $lnk.Description = $s.Desc
    $lnk.WindowStyle = 1
    $lnk.Save()
    if ($s.AppId) {
        [ShortcutAppId]::Set($s.Path, $appId)
        Write-Host "Da tao: $($s.Path)  (AppID: $([ShortcutAppId]::Get($s.Path)))"
    } else {
        Write-Host "Da tao: $($s.Path)"
    }
}
