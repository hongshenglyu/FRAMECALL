param(
    [string]$RuntimeRoot = "$PSScriptRoot\..",
    [string]$StorageRoot = 'F:\FRAMECALL-v35-03\storage'
)
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path "$PSScriptRoot\..").Path
$runtime = (Resolve-Path -LiteralPath $RuntimeRoot).Path
$private = (Resolve-Path -LiteralPath "$runtime\.codex-work\v29-mysql").Path
$storage = (Resolve-Path -LiteralPath $StorageRoot).Path
$cfg = Get-Content -LiteralPath "$private\env.json" -Raw -Encoding UTF8 | ConvertFrom-Json
$java = (Get-ChildItem "$runtime\tools\jdk-17*\bin\java.exe" -ErrorAction SilentlyContinue | Select-Object -First 1).FullName
if (!$java) { $java = (Get-Command java.exe).Source }
$node = (Get-Command node.exe).Source
$python = "$runtime\ai-service\.venv-yolo\Scripts\python.exe"
$logs = "$root\storage\logs\74aa"
New-Item -ItemType Directory -Force -Path $logs | Out-Null
if ($cfg.FRAMECALL_DATABASE_URL -notlike 'jdbc:mysql://127.0.0.1:13306/framecall_v29_mysql*') {
    throw 'Expected the existing 74AA MySQL database on 127.0.0.1:13306.'
}
foreach ($path in @("$private\db\framecall_v29_mysql", "$storage\uploads\1796824123578_74AA-full-original.mp4",
        $python, "$root\backend\target\assist-0.1.0.jar", "$root\frontend\node_modules\vite\bin\vite.js")) {
    if (!(Test-Path -LiteralPath $path)) { throw "Missing 74AA prerequisite: $path" }
}
function Test-LocalPort([int]$Port) {
    return $Port -in [Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners().Port
}
function Start-LocalService($Name, $File, $Arguments, $Directory, $Port) {
    $process = Start-Process -FilePath $File -ArgumentList $Arguments -WorkingDirectory $Directory -WindowStyle Hidden -PassThru `
        -RedirectStandardOutput "$logs\$Name.log" -RedirectStandardError "$logs\$Name.err"
    for ($i=0; $i -lt 120; $i++) {
        if ($process.HasExited) { break }
        if (Test-LocalPort $Port) { Write-Host "$Name listening on $Port"; return }
        Start-Sleep -Milliseconds 500
    }
    throw "$Name failed to start. Check $logs\$Name.log and $logs\$Name.err"
}
foreach ($port in 5173,8001,8080) {
    if (Test-LocalPort $port) { throw "Port $port is occupied. Check existing services first." }
}
# Reopen the existing database only. Never initialize it or seed an account.
if (!(Test-LocalPort 13306)) {
    # MySQL on this machine truncates non-ASCII paths. Use a free drive for the database.
    $dbRoot = $private
    if ($private -match '[^\x00-\x7F]') {
        $dbRoot = 'Y:', 'X:', 'W:' | Where-Object { !(Test-Path "$_\") } | Select-Object -First 1
        if (!$dbRoot) { throw 'No free drive for the MySQL directory.' }
        subst.exe $dbRoot "$private"
        if ($LASTEXITCODE) { throw 'Could not map the MySQL directory.' }
        Write-Host "MySQL directory mapped to $dbRoot while running."
    }
    $mysql = "$dbRoot\mysql-8.4.13-winx64"
    Start-LocalService mysql "$mysql\bin\mysqld.exe" @('--no-defaults', "--basedir=`"$mysql`"",
        "--datadir=`"$dbRoot\db`"", '--port=13306', '--bind-address=127.0.0.1', '--mysqlx=OFF',
        '--innodb-buffer-pool-size=128M', '--console') "$dbRoot\" 13306
}
$env:NODE_OPTIONS = '--dns-result-order=ipv4first'
Start-LocalService frontend $node 'node_modules/vite/bin/vite.js --host 127.0.0.1 --port 5173 --strictPort' "$root\frontend" 5173
$env:AI_STORAGE_ROOT = $storage
$env:AI_SERVICE_TOKEN = $cfg.FRAMECALL_AI_SERVICE_TOKEN
$env:AI_CALLBACK_BASE_URL = $cfg.FRAMECALL_CALLBACK_BASE_URL
if (!$env:FRAMECALL_D2_WEIGHTS) {
    $env:FRAMECALL_D2_WEIGHTS = "$runtime\storage\experiments\v34-01\weights\yolov8l.pt"
}
$env:YOLO_CONFIG_DIR = "$private\settings"
$env:YOLO_OFFLINE = 'true'
$env:YOLO_AUTOINSTALL = 'false'
Start-LocalService ai $python '-B -m uvicorn app.main:app --host 127.0.0.1 --port 8001' "$root\ai-service" 8001
foreach ($entry in $cfg.PSObject.Properties) {
    if ($entry.Name -notlike 'FRAMECALL_BOOTSTRAP_*') {
        [Environment]::SetEnvironmentVariable($entry.Name, $entry.Value)
    }
}
$env:FRAMECALL_BOOTSTRAP_ADMIN = 'false'
$env:FRAMECALL_STORAGE_ROOT = $storage
$env:SPRING_JPA_HIBERNATE_DDL_AUTO = 'none'
Start-LocalService backend $java '-Xmx1g -jar target/assist-0.1.0.jar' "$root\backend" 8080
Write-Host 'Open http://127.0.0.1:5173 and select task 3.'
