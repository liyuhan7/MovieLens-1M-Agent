param(
    [ValidateRange(1,65535)][int]$Port = 8000,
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
Write-Host "MovieLens knowledge graph: http://127.0.0.1:$Port/iteration3"
& $Python -B -m uvicorn iteration3.app:app --host 127.0.0.1 --port $Port
exit $LASTEXITCODE
