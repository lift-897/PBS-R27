#requires -Version 5.1
[CmdletBinding()]
param(
    [ValidateSet('Dev','App','Portable')][string]$Mode = 'App',
    [string]$Python
)
$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$src = Join-Path $root 'src'
$build = Join-Path $root 'build'
$outputs = Join-Path $root 'outputs'
$savedData = $env:SWPRINT_DATA
$savedBuild = $env:PBS_BUILD_DIR
$savedProtocol = [Net.ServicePointManager]::SecurityProtocol

function Invoke-PbsPython([string]$ExePath, [string[]]$Params) {
    & $ExePath -E -s -B -X utf8 @Params
    if ($LASTEXITCODE -ne 0) { throw "Python failed ($LASTEXITCODE): $Params" }
}

function Install-PbsPackages([string]$VenvDir) {
    $script:venvPy = Join-Path $VenvDir 'Scripts\python.exe'
    if (-not (Test-Path -LiteralPath $script:venvPy -PathType Leaf)) {
        Invoke-PbsPython $Python @('-m','venv',$VenvDir)
    }
    Invoke-PbsPython $script:venvPy @('-m','pip','--isolated','--require-virtualenv','install','--only-binary=:all:','-r',(Join-Path $root 'requirements.txt'))
    Invoke-PbsPython $script:venvPy @('-m','pip','--isolated','check')
    Invoke-PbsPython $script:venvPy @('-c','import cadquery, OCP, trimesh, numpy, scipy, networkx, PIL, pythoncom, win32com.client')
}

function Get-PbsWebViewSdk([string]$Stage) {
    $package = 'microsoft.web.webview2.1.0.3537.50.nupkg'
    $hash = '5EA526BBD728ADDA0DA4D31219267E96460494A427E4894C4E09D9F320F4B9AA'
    $cache = Join-Path $build $package
    if (-not (Test-Path -LiteralPath $cache -PathType Leaf)) {
        if ([int]$savedProtocol -ne 0) {
            [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
        }
        $url = "https://api.nuget.org/v3-flatcontainer/microsoft.web.webview2/1.0.3537.50/$package"
        Invoke-WebRequest -UseBasicParsing -Uri $url -OutFile $cache -TimeoutSec 180
    }
    if ((Get-FileHash -Algorithm SHA256 -LiteralPath $cache).Hash -ne $hash) {
        throw "WebView2 SDK checksum mismatch. Check the download and move the damaged cache file aside: $cache"
    }
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $archive = [IO.Compression.ZipFile]::OpenRead($cache)
    try {
        foreach ($part in @('lib/net462/Microsoft.Web.WebView2.Core.dll','lib/net462/Microsoft.Web.WebView2.WinForms.dll',
                'runtimes/win-x64/native/WebView2Loader.dll','LICENSE.txt','NOTICE.txt')) {
            $dest = Join-Path (Join-Path $Stage 'wv') $part
            [void][IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($dest))
            [IO.Compression.ZipFileExtensions]::ExtractToFile($archive.GetEntry($part), $dest)
        }
    } finally { $archive.Dispose() }
}

try {
    if ($env:OS -ne 'Windows_NT' -or -not [Environment]::Is64BitOperatingSystem) {
        throw 'Use Windows x64.'
    }
    if (-not $Python) {
        if (Get-Command py.exe -ErrorAction SilentlyContinue) {
            $Python = & py.exe -3.13 -I -B -c 'import sys; print(sys.executable)'
        } else { $Python = (Get-Command python.exe).Source }
    }
    if (-not $Python) { throw 'Specify -Python with the full path to CPython 3.13 x64.' }
    $Python = (Resolve-Path -LiteralPath $Python).Path
    Invoke-PbsPython $Python @('-c',"import sys,sysconfig; assert sys.version_info[:2]==(3,13) and sysconfig.get_platform()=='win-amd64' and not sysconfig.get_config_var('Py_GIL_DISABLED'), 'Use standard CPython 3.13 x64'")
    if ($Mode -eq 'Dev') {
        Install-PbsPackages (Join-Path $build 'dev-env')
        $env:SWPRINT_DATA = Join-Path $build 'dev-data'
        Write-Host 'Open the local URL below. Press Ctrl+C to stop the server.'
        Invoke-PbsPython $venvPy @((Join-Path $src 'server.py'))
        return
    }

    # A fresh stage prevents files from an old run entering the release.
    $env:PBS_BUILD_DIR = Join-Path $build ($Mode + '-' + [Guid]::NewGuid().ToString('N'))
    [void][IO.Directory]::CreateDirectory($env:PBS_BUILD_DIR)
    $appDir = Join-Path $env:PBS_BUILD_DIR 'PBS R27'
    $bundle = Join-Path $src 'bundle.py'
    Get-PbsWebViewSdk $env:PBS_BUILD_DIR
    Invoke-PbsPython $Python @($bundle,'app')
    Copy-Item -LiteralPath (Join-Path $env:PBS_BUILD_DIR 'wv\NOTICE.txt') -Destination (Join-Path $appDir 'WebView2-NOTICE.txt')
    if ($Mode -eq 'App') {
        Write-Host "Desktop shell and app files: $appDir (no Python runtime)."
        return
    }

    Install-PbsPackages (Join-Path $env:PBS_BUILD_DIR 'package-env')
    Invoke-PbsPython $venvPy @($bundle,'runtime')
    & (Join-Path $root 'setup\Build.ps1') -AppDir $appDir
    & (Join-Path $appDir 'runtime\python.exe') -I -B (Join-Path $appDir 'probe.py')
    if ($LASTEXITCODE -ne 0) { throw 'Portable sample test failed.' }
    [void][IO.Directory]::CreateDirectory($outputs)
    Invoke-PbsPython $venvPy @($bundle,'zip')
    Write-Host "Ready: $appDir"
    Write-Host "Archive directory: $outputs"
} finally {
    $env:SWPRINT_DATA = $savedData
    $env:PBS_BUILD_DIR = $savedBuild
    [Net.ServicePointManager]::SecurityProtocol = $savedProtocol
}
