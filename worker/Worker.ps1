param([ValidateSet('setup','key','check','backup-on','backup-off','verify','diagnose','pair','run','stop','revoke','autostart','disable')][string]$Mode='run')
$ErrorActionPreference='Stop'
$dir=Join-Path $env:LOCALAPPDATA 'KevinQuantV23'
$file=Join-Path $dir 'worker.json'
$stop=Join-Path $dir 'stop.flag'
if ($Mode -eq 'stop') {
    New-Item -ItemType Directory -Path $dir -Force | Out-Null
    Set-Content -LiteralPath $stop 'stop'
    return
}
$startup=Join-Path ([Environment]::GetFolderPath('Startup')) 'KevinQuantV23.lnk'
$script=Join-Path $PSScriptRoot 'local_worker.py'
if ($Mode -in @('check','backup-on','backup-off')) { python -I $script $Mode; exit $LASTEXITCODE }
if ($Mode -eq 'key') { python -I -c "import secrets; print(secrets.token_hex(32))"; exit $LASTEXITCODE }
if ($Mode -eq 'disable') {
    if(Test-Path -LiteralPath $startup){Remove-Item -LiteralPath $startup}
    return
}
if ($Mode -eq 'setup') {
    $base=(Read-Host 'Production URL, e.g. https://your-project.vercel.app').Trim().TrimEnd('/')
    if($base -cnotmatch '^https://[a-z0-9-]+\.vercel\.app$'){throw 'Use the fixed production URL, without /mcp'}
    $secure=Read-Host 'WORKER_SECRET (64 lower-case hex characters)' -AsSecureString
    if($secure.Length -ne 64){throw 'Expected 64 characters'}
    New-Item -ItemType Directory -Path $dir -Force | Out-Null
    @{url=$base; encrypted=($secure | ConvertFrom-SecureString)} | ConvertTo-Json | Set-Content -LiteralPath $file -Encoding UTF8
    Write-Output 'Saved using Windows DPAPI for the current Windows user.'
    return
}
$cfg=Get-Content -LiteralPath $file -Raw | ConvertFrom-Json
if ($Mode -eq 'autostart') {
    $shortcut=(New-Object -ComObject WScript.Shell).CreateShortcut($startup)
    $shortcut.TargetPath=Join-Path $PSHOME 'powershell.exe'
    if(!(Test-Path $shortcut.TargetPath)){$shortcut.TargetPath=Join-Path $PSHOME 'pwsh.exe'}
    $shortcut.Arguments='-NoProfile -WindowStyle Hidden -File "' + $PSCommandPath + '" run'
    $shortcut.WorkingDirectory=$PSScriptRoot
    $shortcut.Save()
    return
}
$env:KEVIN_URL=$cfg.url
$credential=New-Object System.Management.Automation.PSCredential('worker',($cfg.encrypted | ConvertTo-SecureString))
$env:KEVIN_SECRET=$credential.GetNetworkCredential().Password
try {
    if($Mode -eq 'run'){
        $created=$false
        $mutex=[System.Threading.Mutex]::new($true,'Local\KevinQuantV23Worker',[ref]$created)
        if(!$created){throw 'Worker already running'}
        if(Test-Path -LiteralPath $stop){Remove-Item -LiteralPath $stop}
        $env:KEVIN_STOP=$stop
    }
    python -I $script $Mode
    if($LASTEXITCODE -ne 0){throw 'Worker command failed'}
} finally {
    Remove-Item Env:KEVIN_SECRET -ErrorAction SilentlyContinue
    if($created){$mutex.ReleaseMutex();$mutex.Dispose()}
}
