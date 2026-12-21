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
Write-Output "Offline checks passed on PowerShell $($PSVersionTable.PSVersion)."
