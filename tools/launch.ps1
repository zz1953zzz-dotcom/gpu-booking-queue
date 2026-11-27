param([ValidateSet('test','full','start','export')][string]$Mode='test')
$ErrorActionPreference='Stop'
Set-Location -LiteralPath (Split-Path $PSScriptRoot -Parent)
$env:PYTHONUTF8='1'
function Test-GpuPython([string]$Candidate) {
    if(-not $Candidate -or -not (Test-Path -LiteralPath $Candidate)) {return $false}
    try {
        & $Candidate -c 'import sys;sys.exit(0 if sys.version_info[:2]==(3,14) else 1)' *> $null
        return ($LASTEXITCODE -eq 0)
    } catch {return $false}
}
$gpuPython=$null
if($env:GPU_PYTHON) {
    if(-not (Test-GpuPython $env:GPU_PYTHON)) {Write-Host 'GPU_PYTHON must point to Python 3.14.';exit 1}
    $gpuPython=$env:GPU_PYTHON
}
$gpuCandidates=@((Join-Path (Get-Location) 'backend\.venv\Scripts\python.exe'),(Join-Path $env:LOCALAPPDATA 'Programs\Python\Python314\python.exe'),(Join-Path $env:LOCALAPPDATA 'Python\pythoncore-3.14-64\python.exe'),'C:\Python314\python.exe')
if(-not $gpuPython) {
    $gpuPy=Get-Command py.exe -ErrorAction SilentlyContinue
    if($gpuPy) {
        try {$gpuFromLauncher=(& $gpuPy.Source -3.14 -c 'import sys;print(sys.executable)' 2>$null);if($LASTEXITCODE -eq 0) {$gpuCandidates+=@($gpuFromLauncher)}} catch {}
    }
    $gpuCommand=Get-Command python.exe -ErrorAction SilentlyContinue
    if($gpuCommand -and $gpuCommand.Source -notmatch '\\Microsoft\\WindowsApps\\python') {$gpuCandidates+=@($gpuCommand.Source)}
    $gpuTaskTools=Join-Path $env:TEMP 'gpu-reservation-11-tools'
    if(Test-Path -LiteralPath $gpuTaskTools) {
        Get-ChildItem -LiteralPath $gpuTaskTools -Directory -Filter 'python-3.14.*' | Sort-Object Name -Descending | ForEach-Object {$gpuCandidates+=@(Join-Path $_.FullName 'tools\python.exe')}
    }
    # This installed runtime is a fallback on this computer, not a prerequisite for classmates.
    $gpuRuntime=Get-AppxPackage -Name 'OpenAI.CodexPrimaryRuntime*' -ErrorAction SilentlyContinue | Sort-Object Version -Descending | Select-Object -First 1
    if($gpuRuntime) {$gpuCandidates+=@(Join-Path $gpuRuntime.InstallLocation 'dependencies\python\python.exe')}
    foreach($gpuCandidate in $gpuCandidates) {if(Test-GpuPython $gpuCandidate) {$gpuPython=$gpuCandidate;break}}
}
if(-not $gpuPython) {Write-Host 'Please install Python 3.14, Node.js 24 and PostgreSQL 17. See README.md.'; exit 1}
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
