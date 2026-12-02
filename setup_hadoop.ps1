param([string]$Runtime = $env:ML_HADOOP_RUNTIME)

$ErrorActionPreference = 'Stop'
if (-not $Runtime) { $Runtime = 'D:\ml1m-hadoop-runtime' }
New-Item -ItemType Directory -Force -Path "$Runtime\jars","$Runtime\bin" | Out-Null

$base = 'https://repo.maven.apache.org/maven2'
$artifacts = @(
    'org/apache/hadoop/hadoop-client-api/3.3.6/hadoop-client-api-3.3.6.jar',
    'org/apache/hadoop/hadoop-client-runtime/3.3.6/hadoop-client-runtime-3.3.6.jar',
    'org/slf4j/slf4j-api/1.7.36/slf4j-api-1.7.36.jar',
    'org/slf4j/slf4j-simple/1.7.36/slf4j-simple-1.7.36.jar',
    'commons-logging/commons-logging/1.2/commons-logging-1.2.jar',
    'com/google/code/gson/gson/2.10.1/gson-2.10.1.jar'
)

function Get-Dependency([string]$Url, [string]$Path) {
    if (Test-Path -LiteralPath $Path) { return }
    $temporary = "$Path.$([Guid]::NewGuid().ToString('N')).tmp"
    try {
        curl.exe --silent --show-error --fail --location --connect-timeout 15 --retry 2 $Url -o $temporary
        if ($LASTEXITCODE) { throw "Download failed for $Url" }
        Move-Item -LiteralPath $temporary -Destination $Path
    } finally {
        if (Test-Path -LiteralPath $temporary) { Remove-Item -LiteralPath $temporary }
    }
}

foreach ($artifact in $artifacts) {
    Get-Dependency "$base/$artifact" (Join-Path "$Runtime\jars" (Split-Path -Leaf $artifact))
}

$nativeRevision = '7386986d5d8a079b5cd4464f4599766dd27e7d13'
foreach ($binary in @('winutils.exe','hadoop.dll')) {
    Get-Dependency "https://raw.githubusercontent.com/cdarlint/winutils/$nativeRevision/hadoop-3.3.6/bin/$binary" (Join-Path "$Runtime\bin" $binary)
}

Write-Host "Hadoop 3.3.6 local dependencies are ready at $Runtime"
