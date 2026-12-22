param([Parameter(Mandatory=$true)][string]$AppDir)
$ErrorActionPreference='Stop'
$AppDir=(Resolve-Path -LiteralPath $AppDir).Path
$compiler=Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
$dest=Join-Path $AppDir 'PBS-Setup.exe'
$manifest=Join-Path $AppDir 'app\desktop.manifest'
$check=Join-Path $env:TEMP ('pbs-hashes-'+[guid]::NewGuid().ToString('N')+'.txt')
$probe=Join-Path $AppDir 'probe.py'
Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'probe.py') -Destination $probe -Force
$target=@('PBS R27.exe','probe.py','WebView2Loader.dll','Microsoft.Web.WebView2.WinForms.dll','Microsoft.Web.WebView2.Core.dll','runtime\python.exe','runtime\python313.dll','runtime\python313._pth')
$target+=@(Get-ChildItem -LiteralPath (Join-Path $AppDir 'app') -Recurse -File | Where-Object { $_.FullName -notmatch '\\__pycache__\\' -and $_.Extension -in '.py','.zip','.js','.html','.json','.png','.css' } | ForEach-Object {$_.FullName.Substring($AppDir.Length+1)})
$target+=@(Get-ChildItem -LiteralPath (Join-Path $AppDir 'skills') -Recurse -File | Where-Object { $_.Extension -in '.py','.ps1','.md','.yaml','.json' } | ForEach-Object {$_.FullName.Substring($AppDir.Length+1)})
foreach($must in @('app\machines.json','app\preset_index.json','app\ai_bridge.py','app\studio_open.py','app\pbs_update.py','app\guided.py','app\infill.py','app\ui\wizard.css','app\ui\infill.css','app\ui\infill.js','app\ui\wizard.js','app\ui\updates.js','app\guard_limits.py','skills\pbs-r27\SKILL.md','skills\pbs-r27\scripts\mcp_server.py','app\engine.py','app\server.py','app\sample.zip','app\templates\H2D.json','app\templates\H2S.json','app\ui\index.html')){
 if($target -notcontains $must){throw "Missing $must"}
}
try{
 $checks=@(foreach($rel in ($target|Sort-Object -Unique)){
  (Get-FileHash -Algorithm SHA256 -LiteralPath (Join-Path $AppDir $rel)).Hash+[char]9+$rel
 })
 [IO.File]::WriteAllLines($check,[string[]]$checks,[Text.Encoding]::UTF8)
 $argsBuild=@('/nologo','/optimize+','/target:winexe','/platform:x64','/codepage:65001',"/out:$dest","/win32manifest:$manifest","/win32icon:$AppDir\app\brand.ico","/resource:$AppDir\app\ui\brand.png,badge","/resource:$check,checks",
 '/r:System.Windows.Forms.dll','/r:System.Drawing.dll','/r:System.Web.Extensions.dll','/r:Microsoft.CSharp.dll',
 "/r:$AppDir\Microsoft.Web.WebView2.Core.dll","/r:$AppDir\Microsoft.Web.WebView2.WinForms.dll")
 foreach($source in @('Setup.cs','SetupForm.cs','Deps.cs','DesktopCheck.cs')){$argsBuild+=Join-Path $PSScriptRoot $source}
 & $compiler @argsBuild
 if($LASTEXITCODE -ne 0){throw 'Setup build failed'}
 Write-Host "Created $dest"
}finally{
 if(Test-Path -LiteralPath $check){Remove-Item -LiteralPath $check}
}
