param([switch]$Rehearsal)
$ErrorActionPreference = 'Stop'
$courseRoot = Split-Path -Parent $PSScriptRoot
$courseStarted = [DateTimeOffset]::Now
$courseLocal = Join-Path $courseRoot '.local'
$courseLog = Join-Path $courseLocal 'service-0.log'
$courseWasClean = -not ((Test-Path -LiteralPath (Join-Path $courseLocal 'runtime.json')) -or (Test-Path -LiteralPath $courseLog))
$courseReport = Join-Path $courseLocal ('handoff-' + $courseStarted.ToString('yyyyMMdd-HHmmss') + '-' + [guid]::NewGuid().ToString('N').Substring(0,8))
$courseSource = Join-Path $courseRoot 'backend/config/course.toml'
[IO.Directory]::CreateDirectory($courseReport) | Out-Null
Copy-Item -LiteralPath $courseSource -Destination (Join-Path $courseReport 'course-start.toml')
$courseManifestPath = Join-Path $courseRoot 'MANIFEST.json'
$courseCommit = $null
$courseVersionSource = 'source snapshot'
if (Test-Path -LiteralPath $courseManifestPath -PathType Leaf) {
    $courseCommit = (Get-Content -Raw -Encoding UTF8 -LiteralPath $courseManifestPath | ConvertFrom-Json).source_commit
    $courseVersionSource = 'course manifest'
} elseif ((Test-Path -LiteralPath (Join-Path $courseRoot '.git')) -and (Get-Command git -ErrorAction SilentlyContinue)) {
    $courseHead = & git -C $courseRoot rev-parse --verify HEAD
    if ($LASTEXITCODE -eq 0) {
        $courseCommit = $courseHead.Trim()
        $courseVersionSource = 'Git HEAD'
    }
} else {
    # git archive substitutes the commit in a source download.
    $archiveHead = '$Format:%H$'
    if ($archiveHead -match '^[a-f0-9]{40,64}$') {
        $courseCommit = $archiveHead
        $courseVersionSource = 'Git archive'
    }
}
$courseMode = 'operator'
if ($Rehearsal -or [Console]::IsInputRedirected) {$courseMode = 'rehearsal'}
$courseStart = [ordered]@{
    status = 'INCOMPLETE'
    started_at = $courseStarted.ToString('o')
    source_commit = $courseCommit
    source_version_origin = $courseVersionSource
    mode = $courseMode
    clean_runtime_at_start = $courseWasClean
    initial_log_bytes = 0
    initial_log_sha256 = ''
}
if (Test-Path -LiteralPath $courseLog) {
    $courseBytes = [IO.File]::ReadAllBytes($courseLog)
    $courseHasher = [Security.Cryptography.SHA256]::Create()
    try {$courseStart.initial_log_sha256 = [BitConverter]::ToString($courseHasher.ComputeHash($courseBytes)).Replace('-','').ToLowerInvariant()}
    finally {$courseHasher.Dispose()}
    $courseStart.initial_log_bytes = $courseBytes.Length
}
$courseStart | ConvertTo-Json | Set-Content -Encoding UTF8 -LiteralPath (Join-Path $courseReport 'start.json')
Write-Host ('已开始计时。本场记录保存在 ' + $courseReport)
Write-Host '打开另一个窗口，双击工程根目录 02-start-demo.cmd。出现 READY 后，以 demo-member 登录，查卡并记下一条 GPU 标识和登记总显存。保留服务窗口，返回这里。'
Read-Host '在浏览器实际查到 GPU 后按回车' | Out-Null
$coursePython = Join-Path $courseRoot 'backend/.venv/Scripts/python.exe'
if (-not (Test-Path -LiteralPath $coursePython -PathType Leaf)) {throw '本次启动尚未生成 Python 环境。请检查 02-start-demo.cmd 的输出。start.json 保留了这次未完成的记录。'}
$env:PYTHONUTF8 = '1'
& $coursePython -X utf8 (Join-Path $PSScriptRoot 'handoff.py') $courseReport
exit $LASTEXITCODE
