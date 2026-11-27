# 从仓库根目录执行：. .\config.example.ps1
# 仅设置当前 PowerShell 进程，不创建数据库，不把密码写入磁盘。
$gpuPython = Join-Path $PSScriptRoot 'backend\.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $gpuPython)) {
    throw '先按 README 创建 backend/.venv 并安装锁定依赖。'
}
if (-not $env:DJANGO_SECRET_KEY) {
    $env:DJANGO_SECRET_KEY = & $gpuPython -c 'from secrets import token_urlsafe; print(token_urlsafe(48))'
    if ($LASTEXITCODE -ne 0) { throw '生成本机密钥失败。' }
}
$env:POSTGRES_HOST = '127.0.0.1'
$env:POSTGRES_PORT = '5432'
$env:POSTGRES_DB = Read-Host '已创建的开发数据库名'
$env:POSTGRES_USER = Read-Host '开发数据库账号'
$env:POSTGRES_PASSWORD = [System.Net.NetworkCredential]::new('', (Read-Host '数据库密码（仅本机输入）' -AsSecureString)).Password
$env:APPLICATION_RECOVERY_AUTOSTART = '1'
# 测试时另外指定独占 POSTGRES_TEST_DB。不要指向他人的库。
