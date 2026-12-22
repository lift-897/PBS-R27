# Offline tests only. No web access, setup wizard, client settings or PBS installation.
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'Connect-PBS.ps1')

function Assert-PbsRejected([scriptblock]$Check, [string]$Message) {
    try { & $Check | Out-Null }
    catch {
        if ($_.Exception.Message -notmatch $Message) { throw }
        return
    }
    throw "Expected failure: $Message"
}

$pinnedHash = 'a'*64
$feed = @(
    @{published_at='2026-01-04';tag_name='v0.8.1-beta.1'}
    @{published_at='2026-01-03';tag_name='v0.7.3';draft=$true}
    @{published_at='2026-01-01';tag_name=$pinnedTag}
    @{published_at='2026-01-02';tag_name='v0.7.2-beta.3';assets=@(@{name=$package;state='uploaded';digest=('sha256:'+'1'*64)})}
)
Assert-PbsRejected {Select-PbsRelease $feed} 'immutable'
$pin = @{published_at='2026-01-01';immutable=$true;tag_name=$pinnedTag;assets=@(@{name=$package;state='uploaded';digest="sha256:$pinnedHash"})}
if ((Select-PbsRelease $pin).hash -ne $pinnedHash) { throw 'Unexpected pin' }
$pin.immutable = $false
Assert-PbsRejected {Select-PbsRelease $pin} 'immutable'
$pin.immutable = $true
$pin.assets[0].digest = 'sha256:'+'0'*64
Assert-PbsRejected { Select-PbsRelease $pin } 'disagrees'

$fixture = [IO.Path]::GetTempFileName()
try {
    $row = $pinnedHash+'  '+$package
    [IO.File]::WriteAllText($fixture, $row)
    Assert-PbsManifest $fixture $pinnedHash
    Assert-PbsRejected { Assert-PbsArchive $fixture $pinnedHash } 'SHA-256 mismatch'
    Assert-PbsRejected { Assert-PbsManifest $fixture ('0'*64) } 'inconsistent SHA256SUMS'
    [IO.File]::WriteAllLines($fixture, [string[]]@($row,$row))
    Assert-PbsRejected { Assert-PbsManifest $fixture $pinnedHash } 'ambiguous'
    Assert-PbsRejected { Get-PbsPackage $PSScriptRoot $null } 'already exists'

    $now = [DateTimeOffset]::UtcNow
    $when = $now.UtcDateTime.ToString('o')
    $data = @{started=$when;finished=$when;mode='setup';version='0.7.0';code=0;ok=$true;files=$true;
        net=$true;vc=$true;web=$true;desktop=$true;probe=@{ok=$true;project=$true;parts=2;copies=3;plates=1};
        launch='opened';shortcut='created'}
    [IO.File]::WriteAllText($fixture, ($data | ConvertTo-Json -Depth 5))
    if (!(Read-PbsSetupReport $fixture $now '0.7.0').project) { throw 'Valid report rejected' }
    Assert-PbsRejected { Read-PbsSetupReport $fixture ($now.AddMinutes(3)) '0.7.0' } 'matching, successful'
    Assert-PbsRejected { Read-PbsSetupReport $fixture $now '0.7.1' } 'matching, successful'
} finally {
    Remove-Item -LiteralPath $fixture
}

# Work only in a unique, empty directory. No package is executed.
function Test-PbsStaging {
    $localData = Join-Path ([IO.Path]::GetTempPath()) ('pbs-test-'+[guid]::NewGuid().ToString('N'))
    $programs = Join-Path $localData 'Programs'
    $lockFile = Join-Path $localData 'lock.json'
    $zip = Join-Path $localData 'sample.zip'
    $source = Join-Path $localData 'source'
    $sourceApp = Join-Path $source 'PBS R27'
    $dest = Join-Path $programs $pinnedTag
    $old = Join-Path $programs 'v0.7.1-beta.1'
    $release = @{tag=$pinnedTag;hash=$pinnedHash}
    $InstallDir = ''
    $staged = @()
    $savedHome = $env:PBS_R27_HOME
    [IO.Directory]::CreateDirectory($sourceApp) | Out-Null
    try {
        $env:PBS_R27_HOME = $null
        [IO.File]::WriteAllText($lockFile, '{}')
        Assert-PbsRejected { Get-PbsLockHash } 'invalid'
        [IO.File]::WriteAllText((Join-Path $sourceApp 'PBS R27.exe'), 'test')
        Add-Type -AssemblyName System.IO.Compression.FileSystem
        [IO.Compression.ZipFile]::CreateFromDirectory($source,$zip)
        Assert-PbsRejected { Expand-PbsPackage $zip 'relative' $release $true } 'absolute local'
        Assert-PbsRejected { Expand-PbsPackage $zip $dest $release $true } 'Incomplete PBS folder'
        if (Test-Path -LiteralPath $dest) { throw 'Exposed an incomplete installation' }
        $staged = @(Get-ChildItem -LiteralPath $programs -Directory -Force -Filter '.pbs-stage-*')
        if ($staged.Count -ne 1) { throw 'Missing failed staging directory' }
        # Only mock package verification after exercising the real failed check.
        function Test-PbsInstallationFiles { return '0.7.3' }
        Expand-PbsPackage $zip $dest $release $true
        Assert-PbsRejected { Expand-PbsPackage $zip $dest $release $true } 'already exists'
        Assert-PbsRejected { Find-PbsInstallation } 'prepared'
        Expand-PbsPackage $zip $old $release $false
        $oldRoot = Join-Path $old 'PBS R27'
        if ((Find-PbsInstallation) -ne $oldRoot) { throw 'Selected a prepared update' }
        Remove-Item -LiteralPath (Join-Path $dest '.pbs-prepared.json')
        Assert-PbsRejected { Find-PbsInstallation } 'Multiple'
        $env:PBS_R27_HOME = $oldRoot
        if ((Find-PbsInstallation) -ne $oldRoot) { throw 'Ignored configured PBS directory' }
        $InstallDir = Join-Path $dest 'PBS R27'
        if ((Find-PbsInstallation) -ne $InstallDir) { throw 'Ignored explicit selection' }
    } finally {
        $env:PBS_R27_HOME = $savedHome
        foreach ($folder in @($source,$old,$dest)+@($staged.FullName)) {
            if (!$folder -or ![IO.Directory]::Exists($folder)) { continue }
            if ([IO.Path]::GetDirectoryName($folder) -notin @($localData,$programs)) { throw 'Unexpected test path' }
            $child = Join-Path $folder 'PBS R27'
            [IO.File]::Delete((Join-Path $child 'PBS R27.exe'))
            [IO.File]::Delete((Join-Path $folder '.pbs-prepared.json'))
            if ([IO.Directory]::Exists($child)) { [IO.Directory]::Delete($child) }
            [IO.Directory]::Delete($folder)
        }
        [IO.File]::Delete($lockFile)
        [IO.File]::Delete($zip)
        if ([IO.Directory]::Exists($programs)) { [IO.Directory]::Delete($programs) }
        [IO.Directory]::Delete($localData)
    }
}
Test-PbsStaging
Write-Output "Offline checks passed on PowerShell $($PSVersionTable.PSVersion)."
