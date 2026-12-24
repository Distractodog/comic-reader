# Dokusha setup for Windows. Everything goes in one folder of its own. Safe to run again.
# Plain ASCII only, so Windows PowerShell 5.1 reads it correctly.
param([switch]$Remove, [switch]$NoStart)
$ErrorActionPreference = "Stop"

$Install   = Join-Path $env:LOCALAPPDATA "Dokusha"
$App       = Join-Path $Install "app"
$Venv      = Join-Path $Install "venv"
$Python    = Join-Path $Venv "Scripts\python.exe"
$PythonW   = Join-Path $Venv "Scripts\pythonw.exe"
$Library   = Join-Path $env:APPDATA "ComicReader"
$AppId     = "Dokusha.ComicReader"
$Shortcuts = @(
    (Join-Path ([Environment]::GetFolderPath("Desktop")) "Dokusha.lnk"),
    (Join-Path ([Environment]::GetFolderPath("Programs")) "Dokusha.lnk")
)

function Stop-Dokusha {
    Get-CimInstance Win32_Process -Filter "Name = 'pythonw.exe' OR Name = 'python.exe'" |
        Where-Object { $_.ExecutablePath -like "$Install\*" -or $_.CommandLine -like "*$App*" } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    Start-Sleep -Seconds 1      # let Windows release the files
}

# Ties the shortcut to the running window, so pinning it to the taskbar works.
$Source = @"
using System; using System.Runtime.InteropServices; using System.Runtime.InteropServices.ComTypes;
public static class LinkId {
  [StructLayout(LayoutKind.Sequential, Pack = 4)] struct Key { public Guid f; public uint id; }
  [StructLayout(LayoutKind.Sequential)] struct Var { public ushort vt; public ushort a, b, c; public IntPtr p; public IntPtr q; }
  [ComImport, Guid("886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
  interface IStore { void GetCount(out uint n); void GetAt(uint i, out Key k); void GetValue(ref Key k, out Var v); void SetValue(ref Key k, ref Var v); void Commit(); }
  [ComImport, Guid("00021401-0000-0000-C000-000000000046")] class Link { }
  public static void Set(string file, string id) {
    object link = new Link(); ((IPersistFile)link).Load(file, 2);
    Key k; k.f = new Guid("9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3"); k.id = 5;
    Var v = new Var(); v.vt = 31; v.p = Marshal.StringToCoTaskMemUni(id);
    ((IStore)link).SetValue(ref k, ref v); ((IStore)link).Commit(); ((IPersistFile)link).Save(file, true);
    Marshal.FreeCoTaskMem(v.p); Marshal.ReleaseComObject(link);
  }
}
"@

try {
    if ($Remove) {
        Stop-Dokusha
        $Shortcuts | ForEach-Object { Remove-Item $_ -Force -ErrorAction SilentlyContinue }
        if (Test-Path $Install) { Remove-Item $Install -Recurse -Force }
        Write-Host "Dokusha is removed. Your comics were left as they are."
        if (Test-Path $Library) {
            Write-Host "Your library, tags and reading progress were kept, in case you install it again. They are in:"
            Write-Host "  $Library"
        }
        exit 0
    }

    Write-Host "Installing Dokusha..."
    foreach ($need in "src\main.py", "tools\library_mcp.py", "requirements.txt") {
        if (-not (Test-Path (Join-Path $PSScriptRoot $need))) { throw "Some files are missing. Right-click the zip, choose Extract All, and run Setup from the new folder" }
    }
    Stop-Dokusha
    New-Item -ItemType Directory -Force -Path $Install | Out-Null
    if (Test-Path $App) { Remove-Item $App -Recurse -Force }
    New-Item -ItemType Directory -Force -Path $App | Out-Null
    foreach ($part in "src", "tools", "requirements.txt") { Copy-Item (Join-Path $PSScriptRoot $part) $App -Recurse }

    if (-not (Test-Path $Python)) {
        & py -3.12 -m venv $Venv
        if ($LASTEXITCODE -ne 0) { throw "Python 3.12 was not found on this laptop" }
    }
    Write-Host "Downloading what it needs. The first time takes a few minutes..."
    & $Python -m pip install --disable-pip-version-check --quiet --only-binary=:all: -r (Join-Path $App "requirements.txt") "mcp==1.27.2"
    if ($LASTEXITCODE -ne 0) { throw "The download did not finish. Check the internet and run Setup again" }

    Push-Location (Join-Path $App "src")
    & $Python -c "import main"
    $code = $LASTEXITCODE
    Pop-Location
    if ($code -ne 0) { throw "The program did not start. Take a picture of this window" }

    Add-Type -TypeDefinition $Source
    foreach ($file in $Shortcuts) {
        $link = (New-Object -ComObject WScript.Shell).CreateShortcut($file)
        $link.TargetPath = $PythonW
        $link.Arguments = '"' + (Join-Path $App "src\main.py") + '"'
        $link.WorkingDirectory = $Install
        $link.Description = "Read your comics"
        $link.IconLocation = (Join-Path $App "src\assets\app-window.ico") + ",0"
        $link.Save()
        [LinkId]::Set($file, $AppId)
    }

    # How a local AI program connects to the library. Everything stays on this laptop.
    $server = @{ mcpServers = @{ dokusha = @{ command = $Python; args = @((Join-Path $App "tools\library_mcp.py"), "--simple") } } }
    [IO.File]::WriteAllText((Join-Path $Install "mcp.json"), ($server | ConvertTo-Json -Depth 5), (New-Object Text.UTF8Encoding($false)))

    if (-not $NoStart) { Start-Process $Shortcuts[0] }
    Write-Host ""
    Write-Host "All done. Next time, use the Dokusha icon on your Desktop."
    exit 0
} catch {
    Write-Host ""
    Write-Host ("Something went wrong: " + $_.Exception.Message.Trim().TrimEnd(".") + ".")
    exit 1
}
