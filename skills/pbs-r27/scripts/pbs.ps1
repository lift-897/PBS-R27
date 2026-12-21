# Thin launcher. Use the same isolated Python and CAD dependencies as the desktop app.
$ErrorActionPreference = 'Stop'
$binding = Join-Path $env:LOCALAPPDATA 'SWPrintStudio\pbs-r27-home.txt'
$bundled = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..\..\..'))
$register = $args.Count -gt 0 -and $args[0] -eq 'bind'
try {
    if ($register) {
        if ($args.Count -ne 2) { throw 'Usage: pbs.ps1 bind <trusted PBS R27 folder>' }
        $folder = [string]$args[1]
    } elseif ($env:PBS_R27_HOME) {
        $folder = $env:PBS_R27_HOME
    } elseif (Test-Path -LiteralPath (Join-Path $bundled 'app\ai_bridge.py') -PathType Leaf) {
        $folder = $bundled
    } elseif (Test-Path -LiteralPath $binding -PathType Leaf) {
        $folder = [IO.File]::ReadAllText($binding).Trim()
    } else {
        throw 'Set PBS_R27_HOME or run pbs.ps1 bind <trusted PBS R27 folder>.'
    }
    if (-not [IO.Path]::IsPathRooted($folder)) { throw 'Use an absolute PBS R27 installation path.' }
    $folder = (Get-Item -LiteralPath $folder).FullName
    foreach ($relative in @('PBS R27.exe','runtime\python.exe','runtime\python313._pth','app\engine.py','app\safety.py','app\pathcheck.py','app\trustcheck.py','app\machines.py','app\ai_bridge.py')) {
        if (-not (Test-Path -LiteralPath (Join-Path $folder $relative) -PathType Leaf)) {
            throw 'Expected a complete PBS R27 0.7 installation directory.'
        }
    }
    $version = (Get-Item -LiteralPath (Join-Path $folder 'PBS R27.exe')).VersionInfo.FileVersion
    if ($version -notlike '0.7.*') { throw 'This bridge supports PBS R27 0.7.x.' }
    if ($register) {
        [void][IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($binding))
        [IO.File]::WriteAllText($binding, $folder)
        '{"ok":true,"bound":true}'
        exit 0
    }
    $oldEncoding = [Console]::OutputEncoding
    try {
        [Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
        & (Join-Path $folder 'runtime\python.exe') -I -B -X utf8 (Join-Path $PSScriptRoot 'pbs.py') @args
        $code = $LASTEXITCODE
    } finally {
        [Console]::OutputEncoding = $oldEncoding
    }
    exit $code
} catch {
    @{ok=$false; error=$_.Exception.Message} | ConvertTo-Json -Compress
    exit 2
}
