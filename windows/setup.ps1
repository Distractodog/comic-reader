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
$MangaPy   = Join-Path $env:LOCALAPPDATA "MangaDrop\venv\Scripts\python.exe"
$Reading   = Join-Path $env:LOCALAPPDATA "ComicHelper"      # tag list and what was read, from when Comic Helper was a program of its own
$OldLink   = Join-Path ([Environment]::GetFolderPath("Desktop")) "Comic Helper.lnk"
$AppId     = "Dokusha.ComicReader"
$Shortcuts = @(
    (Join-Path ([Environment]::GetFolderPath("Desktop")) "Dokusha.lnk"),
    (Join-Path ([Environment]::GetFolderPath("Programs")) "Dokusha.lnk")
)

function Stop-Dokusha {
    Get-CimInstance Win32_Process -Filter "Name = 'pythonw.exe' OR Name = 'python.exe'" |
        Where-Object { $_.ExecutablePath -like "$Install\*" -or $_.CommandLine -like "*$App*" -or $_.CommandLine -like "*-m comichelper*" } |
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
        if (Test-Path $Reading) {
            Write-Host "Your tag list and what was read from your comics are in:"
            Write-Host "  $Reading"
        }
        exit 0
    }

    Write-Host "Installing Dokusha..."
    foreach ($need in "src\main.py", "helper\comichelper\__main__.py", "tools\library_mcp.py", "requirements.txt") {
        if (-not (Test-Path (Join-Path $PSScriptRoot $need))) { throw "Some files are missing. Right-click the zip, choose Extract All, and run Setup from the new folder" }
    }
    Stop-Dokusha
    New-Item -ItemType Directory -Force -Path $Install | Out-Null
    if (Test-Path $App) { Remove-Item $App -Recurse -Force }
    New-Item -ItemType Directory -Force -Path $App | Out-Null
    foreach ($part in "src", "tools", "helper", "requirements.txt") { Copy-Item (Join-Path $PSScriptRoot $part) $App -Recurse }

    if (-not (Test-Path $Python)) {
        & py -3.12 -m venv $Venv
        if ($LASTEXITCODE -ne 0) { throw "Python 3.12 was not found on this laptop" }
    }
    Write-Host "Getting what it needs. The first time takes a few minutes..."
    # The zip can bring the packages along, for a slow or unsteady connection.
    $Brought = Join-Path $PSScriptRoot "packages"
    $From = @(if (Test-Path $Brought) { "--no-index", "--find-links", $Brought })
    & $Python -m pip install --disable-pip-version-check --quiet --only-binary=:all: @From -r (Join-Path $App "requirements.txt") "mcp==1.27.2"
    if ($LASTEXITCODE -ne 0) { throw "The download did not finish. Check the internet and run Setup again" }

    Push-Location (Join-Path $App "src")
    & $Python -c "import main, py7zr, pymupdf"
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
        $icon = Join-Path $Install "own-icon.ico"      # one of your own, if there is one
        if (-not (Test-Path $icon)) { $icon = Join-Path $App "src\assets\app-window.ico" }
        $link.IconLocation = "$icon,0"
        $link.Save()
        [LinkId]::Set($file, $AppId)
    }

    # How a local AI program connects to the library. Everything stays on this laptop.
    $server = @{ mcpServers = @{ dokusha = @{ command = $Python; args = @((Join-Path $App "tools\library_mcp.py"), "--simple") } } }
    [IO.File]::WriteAllText((Join-Path $Install "mcp.json"), ($server | ConvertTo-Json -Depth 5), (New-Object Text.UTF8Encoding($false)))

    # Asking, reading and tagging use Manga Drop's Python. Dokusha works without them, so nothing here stops the setup.
    $missing = ""
    if (Test-Path $MangaPy) {
        New-Item -ItemType Directory -Force -Path $Reading | Out-Null
        Push-Location (Join-Path $App "helper")
        $env:COMICHELPER_DATA = $Reading
        $ErrorActionPreference = "Continue"
        & $MangaPy -c "import comichelper.__main__"
        $code = $LASTEXITCODE
        if ($code -eq 0) {
            Write-Host "Setting up reading. The first time downloads about 410 MB..."
            & $MangaPy -m comichelper.reader --setup
            if ($LASTEXITCODE -ne 0) { $missing = "it cannot read your comics yet. Check the internet and run Setup again" }
        } else { $missing = "asking and tagging do not start. Take a picture of this window" }
        $ErrorActionPreference = "Stop"
        Pop-Location
        # Comic Helper is part of Dokusha now. Only its program and icon go. The tag list and everything it read stay.
        if ($code -eq 0) {
            if (Test-Path (Join-Path $Reading "comichelper")) { Remove-Item (Join-Path $Reading "comichelper") -Recurse -Force }
            Remove-Item $OldLink -Force -ErrorAction SilentlyContinue
        }
    } else { $missing = "asking, tagging and translating need Manga Drop. Install that first, then run this Setup again" }

    if (-not $NoStart) { Start-Process $Shortcuts[0] }
    Write-Host ""
    Write-Host "All done. Next time, use the Dokusha icon on your Desktop."
    if ($missing) {
        Write-Host ""
        Write-Host "One thing is missing: $missing. Everything else works."
    }
    exit 0
} catch {
    Write-Host ""
    Write-Host ("Something went wrong: " + $_.Exception.Message.Trim().TrimEnd(".") + ".")
    exit 1
}
