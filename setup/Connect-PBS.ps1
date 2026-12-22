# Windows PowerShell 5.1+ or PowerShell 7, run as the desktop user.
# Without switches: locate and test an existing installation, with no download.
[CmdletBinding(DefaultParameterSetName='Local')]
param(
    [Parameter(ParameterSetName='Install', Mandatory=$true)][switch]$Install,
    [Parameter(ParameterSetName='Prepare', Mandatory=$true)][switch]$PrepareOnly,
    [Parameter(ParameterSetName='Prepare')][string]$Destination,
    [Parameter(ParameterSetName='Local')][string]$InstallDir,
    [Parameter(ParameterSetName='Local')][switch]$SetupExisting,
    [Parameter(ParameterSetName='Verify',Mandatory=$true)][string]$VerifyArchive,
    [Parameter(ParameterSetName='Install')][Parameter(ParameterSetName='Prepare')][Parameter(ParameterSetName='Verify')]
    [ValidatePattern('^[a-fA-F0-9]{64}$')][string]$ExpectedSHA256
)
$ErrorActionPreference = 'Stop'
$localData = [Environment]::GetFolderPath('LocalApplicationData')
$programs = Join-Path $localData 'Programs\PBS-R27'
$publisher = 'lift-897/PBS-R27'
$package = 'PBS_R27_Beta_x64.zip'
$pinnedTag = 'v0.7.4-beta.1'
$lockFile = Join-Path (Split-Path -Parent $PSScriptRoot) 'release-lock.json'
function Get-PbsLockHash {
    $hash = ''
    if (Test-Path -LiteralPath $lockFile -PathType Leaf) {
        $pin = [IO.File]::ReadAllText($lockFile) | ConvertFrom-Json
        if ($pin.tag -cne $pinnedTag -or $pin.asset -cne $package -or $pin.sha256 -notmatch '^[a-fA-F0-9]{64}$') {
            throw 'STOP: release-lock.json is invalid or does not match the installer version.'
        }
        $hash = $pin.sha256
    }
    if ($ExpectedSHA256) {
        if ($hash -and $hash -ne $ExpectedSHA256) { throw 'STOP: independent SHA-256 disagrees with release-lock.json.' }
        $hash = $ExpectedSHA256
    }
    return $hash
}
$http = @{ UseBasicParsing=$true; Headers=@{'User-Agent'='PBS-R27-agent-setup'} }
$ProgressPreference = 'SilentlyContinue'

function Get-PbsRelease {
    # Do not follow a new tag unless the reviewed pin changes too.
    $pinnedHash = Get-PbsLockHash
    if (!$pinnedHash) { throw 'Get release-lock.json from the same checkout or provide an independently verified -ExpectedSHA256.' }
    $uri = "https://api.github.com/repos/$publisher/releases/tags/$pinnedTag"
    try {
        $releases = Invoke-RestMethod -Uri $uri @http -TimeoutSec 20
    } catch {
        throw 'Cannot verify the GitHub release lock. Retry when metadata is available. Nothing will be installed.'
    }
    return Select-PbsRelease $releases
}

function Select-PbsRelease($Releases) {
    $release = $Releases | Where-Object {
        !$_.draft -and $_.published_at -and $_.tag_name -ceq $pinnedTag
    } | Sort-Object published_at -Descending | Select-Object -First 1
    if (!$release -or $release.immutable -isnot [bool] -or !$release.immutable) {
        throw 'STOP: expected a published, immutable release matching the pinned tag.'
    }
    $asset = @($release.assets | Where-Object { $_.name -ceq $package -and $_.state -eq 'uploaded' })
    if ($asset.Count -ne 1) { throw 'Missing or ambiguous Windows asset.' }
    $hash = [string]$asset[0].digest -replace '^sha256:', ''
    if (!$pinnedHash -or $hash -ne $pinnedHash) { throw 'STOP: release digest disagrees with the repository pin.' }
    if ($hash -notmatch '^[a-f0-9]{64}$') { throw 'Missing release SHA-256.' }
    return @{tag=$release.tag_name; hash=$hash; source='github'; immutable=$true}
}

function Assert-PbsManifest([string]$Path, [string]$Hash) {
    $rows = @([IO.File]::ReadAllLines($Path) | Where-Object { $_ -cmatch '^[a-fA-F0-9]{64}\s+\*?PBS_R27_Beta_x64\.zip$' })
    if ($rows.Count -ne 1 -or $rows[0].Substring(0,64) -ne $Hash) {
        throw 'Missing, ambiguous or inconsistent SHA256SUMS entry.'
    }
}

function Assert-PbsArchive([string]$Path, [string]$Hash) {
    if ((Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash -ne $Hash) {
        throw 'Package SHA-256 mismatch. Nothing has been extracted.'
    }
}

function Test-PbsInstallationFiles([string]$Root, $Release) {
    foreach ($name in @('PBS R27.exe','PBS-Setup.exe','probe.py','app\ai_bridge.py','app\engine.py',
                         'runtime\python.exe','runtime\python313._pth','skills\pbs-r27\SKILL.md',
                         'skills\pbs-r27\scripts\pbs.ps1','skills\pbs-r27\scripts\pbs.py','skills\pbs-r27\scripts\mcp_server.py')) {
        if (!(Test-Path -LiteralPath (Join-Path $Root $name) -PathType Leaf)) { throw "Incomplete PBS folder. Missing $name." }
    }
    $version = [version](Get-Item -LiteralPath (Join-Path $Root 'PBS R27.exe')).VersionInfo.FileVersion
    $build = $version.ToString(3)
    if ($Release) {
        # The app's fourth component is 0. Setup records the beta revision.
        $wizard = [version](Get-Item -LiteralPath (Join-Path $Root 'PBS-Setup.exe')).VersionInfo.FileVersion
        if ($wizard.ToString(3) -ne $build -or $Release.tag -cne ('v'+$build+'-beta.'+$wizard.Revision)) {
            throw 'Incompatible PBS version. Check the release and installer.'
        }
    }
    if ($build -notmatch '^0\.7\.\d+$') {
        throw 'Incompatible PBS version. Keep this installation intact and check the matching instructions.'
    }
    return $build
}

function Expand-PbsPackage([string]$Zip, [string]$Destination, $Release, [bool]$Prepared) {
    if ($Destination -notmatch '^[a-zA-Z]:[\\/]') { throw 'Use a new absolute local destination.' }
    $dest = [IO.Path]::GetFullPath($Destination).TrimEnd('\','/')
    $parent = [IO.Path]::GetDirectoryName($dest)
    if (!$parent -or [IO.DriveInfo]::new([IO.Path]::GetPathRoot($dest)).DriveType -notin @('Fixed','Removable')) {
        throw 'Use a new absolute local destination.'
    }
    if (Test-Path -LiteralPath $dest) { throw "Destination already exists: $dest" }
    for ($dir = [IO.DirectoryInfo]::new($parent); $null -ne $dir; $dir = $dir.Parent) {
        if ($dir.Exists -and ($dir.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
            throw 'Use a local directory without junctions or symbolic links.'
        }
    }
    [IO.Directory]::CreateDirectory($parent) | Out-Null
    $stage = [IO.Path]::Combine($parent, ('.pbs-stage-'+[guid]::NewGuid().ToString('N')))
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    New-Item -ItemType Directory -Path $stage -ErrorAction Stop | Out-Null
    try {
        [IO.Compression.ZipFile]::ExtractToDirectory($Zip, $stage)
        Test-PbsInstallationFiles (Join-Path $stage 'PBS R27') $Release | Out-Null
        if ($Prepared) {
            $receipt = @{tag=$Release.tag;sha256=$Release.hash;source='PrepareOnly'} | ConvertTo-Json -Compress
            $marker = [IO.File]::Open((Join-Path $stage '.pbs-prepared.json'),[IO.FileMode]::CreateNew)
            try { $bytes = [Text.Encoding]::UTF8.GetBytes($receipt); $marker.Write($bytes,0,$bytes.Length) }
            finally { $marker.Dispose() }
        }
        [IO.Directory]::Move($stage, $dest)
    } catch {
        throw "Preparation failed. Nothing launched. Inspect staging directory $stage. $($_.Exception.Message)"
    }
}

function Get-PbsPackage([string]$Destination, $Release) {
    if (Test-Path -LiteralPath $Destination) { throw "Destination already exists: $Destination" }
    $url = "https://github.com/$publisher/releases/download/$($Release.tag)"
    $id = [guid]::NewGuid().ToString('N')
    $zip = Join-Path ([IO.Path]::GetTempPath()) ("pbs-$id.zip")
    $sums = Join-Path ([IO.Path]::GetTempPath()) ("pbs-$id.txt")
    try {
        Invoke-WebRequest -Uri "$url/SHA256SUMS.txt" @http -TimeoutSec 45 -OutFile $sums
        Assert-PbsManifest $sums $Release.hash
        Invoke-WebRequest -Uri "$url/$package" @http -TimeoutSec 1200 -OutFile $zip
        Assert-PbsArchive $zip $Release.hash
        Expand-PbsPackage $zip $Destination $Release ([bool]$PrepareOnly)
    } finally {
        foreach ($file in @($zip,$sums)) {
            if (Test-Path -LiteralPath $file -PathType Leaf) { Remove-Item -LiteralPath $file }
        }
    }
}

function Find-PbsInstallation {
    if ($InstallDir) { return $InstallDir }
    if ($env:PBS_R27_HOME) { return $env:PBS_R27_HOME }
    $binding = Join-Path $localData 'SWPrintStudio\pbs-r27-home.txt'
    if (Test-Path -LiteralPath $binding -PathType Leaf) {
        $registered = [IO.File]::ReadAllText($binding).Trim()
        if ($registered -and (Test-Path -LiteralPath $registered -PathType Container)) { return $registered }
    }
    if (Test-Path -LiteralPath $programs -PathType Container) {
        $candidates = @(Get-ChildItem -LiteralPath $programs -Directory | Where-Object {
            $_.Name -cmatch '^v0\.7\.\d+(?:-beta\.\d+)?$' -and
            (Test-Path -LiteralPath (Join-Path $_.FullName 'PBS R27\PBS R27.exe') -PathType Leaf)
        })
        $installed = @($candidates | Where-Object {
            !(Test-Path -LiteralPath (Join-Path $_.FullName '.pbs-prepared.json'))
        })
        if ($installed.Count -gt 1) { throw 'Multiple PBS installations. Select an approved folder with -InstallDir.' }
        if ($installed.Count) { return Join-Path $installed[0].FullName 'PBS R27' }
        if ($candidates.Count) { throw 'Only prepared PBS copies found. Verify the folder and select it explicitly with -InstallDir.' }
    }
}

function Invoke-PbsSetup([string]$Root, [string]$Build) {
    if (![Environment]::UserInteractive) { throw 'Setup needs an interactive Windows desktop.' }
    $report = Join-Path $localData 'SWPrintStudio\Setup\last-result.json'
    $start = [DateTimeOffset]::UtcNow
    # This is a visible consent and installation wizard. Wait for it, not the child GUI.
    $proc = Start-Process -FilePath (Join-Path $Root 'PBS-Setup.exe') -ArgumentList '--setup' -WorkingDirectory $Root -PassThru
    $proc.WaitForExit()
    $proc.Refresh()
    if ($proc.ExitCode -ne 0) { throw "Setup exited $($proc.ExitCode). Review AI-SETUP.md and the current report: $report" }
    return Read-PbsSetupReport $report $start $Build
}

function Read-PbsSetupReport([string]$Report, [DateTimeOffset]$Start, [string]$Build) {
    $r = [IO.File]::ReadAllText($Report) | ConvertFrom-Json
    $a = [DateTimeOffset]$r.started
    $b = [DateTimeOffset]$r.finished
    if ($a -lt $start.AddSeconds(-1) -or $b -lt $a -or $b -gt [DateTimeOffset]::UtcNow.AddSeconds(1) -or
        $r.mode -ne 'setup' -or $r.version -ne $Build -or $r.code -ne 0 -or
        !$r.ok -or !$r.files -or !$r.net -or !$r.vc -or !$r.web -or !$r.desktop -or
        !$r.probe.ok -or !$r.probe.project -or $r.probe.parts -ne 2 -or $r.probe.copies -ne 3 -or
        $r.probe.plates -ne 1 -or $r.launch -notin @('opened','already-running')) {
        throw "Setup did not produce a matching, successful report: $report"
    }
    return @{desktop=$r.desktop; launch=$r.launch; shortcut=$r.shortcut; project=$r.probe.project}
}

# Dot-sourcing loads only the functions for offline validation.
if ($MyInvocation.InvocationName -eq '.') { return }
if ($env:OS -ne 'Windows_NT' -or [Environment]::OSVersion.Version.Major -lt 10 -or
    ![Environment]::Is64BitOperatingSystem -or
    ($env:PROCESSOR_ARCHITEW6432 -ne 'AMD64' -and $env:PROCESSOR_ARCHITECTURE -ne 'AMD64')) {
    throw 'Use Windows 10/11 x64 on the computer that will run PBS.'
}
if ($VerifyArchive) {
    $release = Get-PbsRelease
    Assert-PbsArchive $VerifyArchive $release.hash
    [ordered]@{verified=$true;release=$release;extracted=$false;executed=$false} | ConvertTo-Json -Compress
    return
}
$probe = Join-Path $PSScriptRoot 'agent_probe.py'
if (!$PrepareOnly -and !(Test-Path -LiteralPath $probe -PathType Leaf)) {
    throw 'Keep setup/agent_probe.py beside this script from the same checkout.'
}
$release = $null
$setup = $null
if (!$PrepareOnly) { $InstallDir = Find-PbsInstallation }
if ($InstallDir -and $ExpectedSHA256) {
    throw 'A ZIP hash cannot authenticate a previously extracted folder. Use -VerifyArchive or -PrepareOnly with a fresh directory.'
}
if (!$InstallDir) {
    if (!$Install -and !$PrepareOnly) { throw 'No local PBS found. Provide -InstallDir or use -Install to set up PBS.' }
    $release = Get-PbsRelease
    if (!$Destination) { $Destination = Join-Path $programs $release.tag }
    if ($Destination -notmatch '^[a-zA-Z]:[\\/]') { throw 'Use a new absolute local destination.' }
    $Destination = [IO.Path]::GetFullPath($Destination)
    Get-PbsPackage $Destination $release
    $InstallDir = Join-Path $Destination 'PBS R27'
}
if ($InstallDir -notmatch '^[a-zA-Z]:[\\/]') { throw 'Use an absolute local PBS installation path.' }
$root = (Get-Item -LiteralPath $InstallDir).FullName
$build = Test-PbsInstallationFiles $root $release
if ($PrepareOnly) {
    [ordered]@{prepared=$true; root=$root; version=$build; release=$release} | ConvertTo-Json -Compress
    return
}
if ($release -or $SetupExisting) { $setup = Invoke-PbsSetup $root $build }
$python = Join-Path $root 'runtime\python.exe'
$skill = Join-Path $root 'skills\pbs-r27'
$server = Join-Path $skill 'scripts\mcp_server.py'
$previous = [Console]::OutputEncoding
try {
    [Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
    $response = & $python -I -B -X utf8 $probe
    $code = $LASTEXITCODE
} finally { [Console]::OutputEncoding = $previous }
if (!$response) { throw 'No probe result. Check the bundled runtime and VC++ x64 components.' }
$test = $response | ConvertFrom-Json
$output = [ordered]@{
    ok=($code -eq 0 -and $test.ok); version=$build; root=$root; release=$release; setup=$setup
    archiveVerified=[bool]$release; publisherSignature=$false
    test=$test; skill=$skill; cli=(Join-Path $skill 'scripts\pbs.ps1')
    mcpServers=@{'pbs-r27'=@{command=$python; args=@('-I','-B','-X','utf8',$server)}}
}
$output | ConvertTo-Json -Depth 8 -Compress
if (!$output.ok) { throw 'The PBS sample did not pass. Inspect the probe result above.' }
