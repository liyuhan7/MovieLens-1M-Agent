param(
    [ValidateRange(1, 65535)][int]$Port = 8000,
    [string]$Python = ''
)

$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot

if (-not $Python) {
    $Python = if (Test-Path -LiteralPath '.\.venv\Scripts\python.exe') {
        '.\.venv\Scripts\python.exe'
    } else {
        'python'
    }
}

if (-not $env:DEEPSEEK_API_KEY) {
    $env:DEEPSEEK_API_KEY = [Environment]::GetEnvironmentVariable('DEEPSEEK_API_KEY', 'User')
}

Write-Host "MovieLens 智能分析助手: http://127.0.0.1:$Port/"
& $Python -B -m uvicorn movielens_agent.server:app --host 127.0.0.1 --port $Port
exit $LASTEXITCODE
