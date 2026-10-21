$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot

if (-not (Test-Path 'iteration2\source\iteration1-report.json') -or
    -not (Test-Path 'iteration2\source\ratings.dat') -or
    -not (Test-Path 'iteration2\source\users.dat') -or
    -not (Test-Path 'iteration2\source\movies.dat')) {
    throw 'Missing Hadoop cleaning output. Run: python iteration2\reclean.py'
}
python -c "import numpy,pandas,sklearn,joblib,fastapi,uvicorn"
if ($LASTEXITCODE -ne 0) {
    python -m pip install -r iteration2\requirements.txt
    if ($LASTEXITCODE -ne 0) { throw 'Python dependency installation failed' }
}
$needsTraining = -not (Test-Path 'iteration2\artifacts\report.json') -or -not (Test-Path 'iteration2\artifacts\models.joblib')
if (-not $needsTraining) {
    $needsTraining = (Get-Item 'iteration2\source\iteration1-report.json').LastWriteTimeUtc -gt (Get-Item 'iteration2\artifacts\report.json').LastWriteTimeUtc
}
if ($needsTraining) {
    python iteration2\train.py
    if ($LASTEXITCODE -ne 0) { throw 'Model training failed' }
}
$storedKey = [Environment]::GetEnvironmentVariable('DEEPSEEK_API_KEY', 'User')
if ($storedKey) { $env:DEEPSEEK_API_KEY = $storedKey }
if (-not $env:DEEPSEEK_API_KEY) {
    Write-Warning 'DEEPSEEK_API_KEY is not configured; natural-language Agent requests will report MODEL_UNAVAILABLE.'
}
Write-Host 'Open http://127.0.0.1:8000/'
python -m uvicorn app:app --app-dir iteration2 --host 127.0.0.1 --port 8000
