# Puts ShackPanel in your user folder with its own private Python, and icons on the Desktop and in the Start menu.
# Nothing else on the PC is changed. To remove it, delete the ShackPanel folder and the icons.
& {
    $ErrorActionPreference = 'Stop'
    $ProgressPreference = 'SilentlyContinue'
    $zip = if ($env:SHACKPANEL_ZIP) { $env:SHACKPANEL_ZIP } else { 'https://github.com/g0fqb/shackpanel/archive/refs/heads/main.zip' }
    $to = if ($env:SHACKPANEL_TO) { $env:SHACKPANEL_TO } else { Join-Path $env:USERPROFILE 'ShackPanel' }
    $desk = if ($env:SHACKPANEL_DESK) { $env:SHACKPANEL_DESK } else { [Environment]::GetFolderPath('Desktop') }
    [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor 3072

    $tmp = Join-Path $env:TEMP ('shackpanel-' + [guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Force $tmp, $to, "$to\tools" | Out-Null
    try {
        Write-Host 'Fetching ShackPanel...'
        Invoke-WebRequest $zip -OutFile "$tmp\s.zip" -UseBasicParsing
        Expand-Archive "$tmp\s.zip" $tmp
        $src = (Get-ChildItem $tmp -Directory | Select-Object -First 1).FullName
        if (Test-Path "$to\shackpanel") { Remove-Item "$to\shackpanel" -Recurse -Force }
        Copy-Item "$src\shackpanel" $to -Recurse
        Copy-Item "$src\requirements.txt", "$src\*.cmd", "$src\LICENSE", "$src\THIRD_PARTY.md" $to -Force

        if (-not (Test-Path "$to\config.json")) { Set-Content "$to\config.json" '{"radios": []}' -Encoding Ascii }
        Remove-Item "$to\AddRadio.cmd", "$desk\ShackPanel add radio.lnk" -ErrorAction SilentlyContinue

        $env:UV_UNMANAGED_INSTALL = "$to\tools"
        $env:UV_PYTHON_INSTALL_DIR = "$to\tools\python"
        $env:UV_CACHE_DIR = "$to\tools\cache"
        if (-not (Test-Path "$to\tools\uv.exe")) {
            Write-Host 'Fetching the Python installer (uv, from astral.sh)...'
            Invoke-WebRequest 'https://astral.sh/uv/install.ps1' -OutFile "$tmp\uv.ps1" -UseBasicParsing
            powershell -NoProfile -ExecutionPolicy Bypass -File "$tmp\uv.ps1" | Out-Null
        }
        Write-Host 'Setting up Python. This takes a minute or two the first time...'
        $py = "$to\.venv\Scripts\python.exe"
        if (-not (Test-Path $py)) { & "$to\tools\uv.exe" venv -q --python 3.12 --python-preference only-managed "$to\.venv" }
        if ($LASTEXITCODE) { throw 'Python could not be set up' }
        & "$to\tools\uv.exe" pip install -q --python $py --only-binary :all: -r "$to\requirements.txt"
        if ($LASTEXITCODE) { throw 'some parts could not be fetched' }
        Push-Location $to
        try { & $py -c "import serial, sounddevice, numpy, aiohttp, shackpanel.server; print('Program check: OK')" } finally { Pop-Location }
        if ($LASTEXITCODE) { throw 'the program check failed' }

        # On the Desktop, and in the Start menu in case the Desktop is hidden or synchronised late
        $menu = if ($env:SHACKPANEL_MENU) { $env:SHACKPANEL_MENU } else { [Environment]::GetFolderPath('Programs') }
        $shell = New-Object -ComObject WScript.Shell
        $made = @{}
        foreach ($place in @(@('the Desktop', $desk), @('the Start menu', $menu))) {
            try {
                if (-not $place[1]) { throw 'Windows did not say where it is' }
                New-Item -ItemType Directory -Force $place[1] | Out-Null
                foreach ($i in @(@('ShackPanel', 'ShackPanel.cmd'), @('ShackPanel password', 'SetPassword.cmd'))) {
                    $link = Join-Path $place[1] "$($i[0]).lnk"
                    $l = $shell.CreateShortcut($link)
                    $l.TargetPath = "$to\$($i[1])"
                    $l.WorkingDirectory = $to
                    if ($l.IconLocation -match '^\s*,') { $l.IconLocation = "$to\shackpanel\web\icon.ico,0" }     # keeps one you chose yourself
                    $l.Save()
                    if (-not (Test-Path -LiteralPath $link)) { throw 'the icon was not saved' }
                }
                $made[$place[0]] = $place[1]
            } catch { Write-Host "No icon could be put on $($place[0]): $_" -ForegroundColor Yellow }
        }
        try {       # asks Windows to show the new icons now
            Add-Type -Namespace ShackPanel -Name Icons -MemberDefinition '[DllImport("shell32.dll")] public static extern void SHChangeNotify(int e, uint f, IntPtr a, IntPtr b);'
            [ShackPanel.Icons]::SHChangeNotify(0x08000000, 0x1000, [IntPtr]::Zero, [IntPtr]::Zero)
        } catch { }
        if ($made['the Desktop']) {
            Write-Host "`nDone. Double-click ShackPanel on the Desktop. Press RADIOS in it to add, change or remove a radio."
            Write-Host "No icon there? Press the Windows key and type ShackPanel. The Desktop folder used was $desk"
        } elseif ($made['the Start menu']) {
            Write-Host "`nDone. Press the Windows key, type ShackPanel and press Enter. Press RADIOS in it to add, change or remove a radio."
        } else {
            Write-Host "`nDone, but without icons. Open the folder $to and double-click ShackPanel.cmd."
        }
    } catch {
        Write-Host "`nIt did not finish: $_" -ForegroundColor Red
    } finally {
        Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue
    }
}
