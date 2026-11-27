param([ValidateSet('test','full','start','export')][string]$Mode='test')
$ErrorActionPreference='Stop'
Set-Location -LiteralPath (Split-Path $PSScriptRoot -Parent)
$env:PYTHONUTF8='1'
$gpuPython=$env:GPU_PYTHON
if(-not $gpuPython) {
    $gpuPy=Get-Command py.exe -ErrorAction SilentlyContinue
    if($gpuPy) { $gpuPython=(& $gpuPy.Source -3.14 -c 'import sys; print(sys.executable)' 2>$null) }
}
if(-not $gpuPython) {
    $gpuCandidates=@((Join-Path $env:LOCALAPPDATA 'Programs\Python\Python314\python.exe'),(Join-Path $env:LOCALAPPDATA 'Python\pythoncore-3.14-64\python.exe'),'C:\Python314\python.exe')
    $gpuPython=$gpuCandidates | Where-Object {Test-Path -LiteralPath $_} | Select-Object -First 1
}
if(-not $gpuPython) {
    $gpuCommand=Get-Command python.exe -ErrorAction SilentlyContinue
    if($gpuCommand -and $gpuCommand.Source -notmatch 'WindowsApps') {$gpuPython=$gpuCommand.Source}
}
if(-not $gpuPython) {Write-Host 'Please install Python 3.14, Node.js 24 and PostgreSQL 17. See README.md.'; exit 1}
& $gpuPython -c 'import sys; assert sys.version_info[:2] == (3,14), "Python 3.14 is required by this handoff"'
if($LASTEXITCODE -ne 0) {exit $LASTEXITCODE}
if($Mode -in @('test','full')) {
    New-Item -ItemType Directory -Path '.local' -Force | Out-Null
    Start-Transcript -LiteralPath '.local\last-test.log' -Force | Out-Null
}
try {
    if($Mode -eq 'start') {
        & $gpuPython (Join-Path $PSScriptRoot 'course.py') start
    } elseif($Mode -eq 'export') {
        & $gpuPython (Join-Path $PSScriptRoot 'database.py') --verify
    } elseif($Mode -eq 'full') {
        & $gpuPython (Join-Path $PSScriptRoot 'check.py') --full
    } else {
        & $gpuPython (Join-Path $PSScriptRoot 'check.py')
    }
    $gpuResult=$LASTEXITCODE
} finally {if($Mode -in @('test','full')) {Stop-Transcript | Out-Null}}
exit $gpuResult
