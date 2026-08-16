param(
    [string]$RepoRoot = "C:\Users\vivar\wb_baah",
    [string]$CurlFile = "C:\Users\vivar\Downloads\devtools_curl_2026-06-02T08-37-45-698Z.txt",
    [string]$QueriesFile = "",
    [string]$OutputRoot = "",
    [string]$PythonExe = "python",
    [int]$Pages = 3,
    [string]$TokenOwner = "friend_tulle",
    [string]$TokenEnv = "WB_FRIEND_TULLE_TOKEN"
)

$ErrorActionPreference = "Stop"

if (-not $OutputRoot) {
    $OutputRoot = Join-Path $RepoRoot "output\scheduled\intraday"
}

$ScriptPath = Join-Path $RepoRoot "scripts\wb_competitor_intel\run_intraday_control_pipeline.py"
$Stamp = Get-Date -Format "yyyyMMdd_HHmmss"
$RunName = "intraday_control_$Stamp"

New-Item -ItemType Directory -Force -Path $OutputRoot | Out-Null
$LogFile = Join-Path $OutputRoot "latest_intraday.log"

Start-Transcript -Path $LogFile -Force | Out-Null
try {
    $CommandArgs = @(
        "--repo-root", $RepoRoot,
        "--run-name", $RunName,
        "--curl-file", $CurlFile,
        "--output-root", $OutputRoot,
        "--token-owner", $TokenOwner,
        "--token-env", $TokenEnv,
        "--region", "regions_core",
        "--pages", $Pages,
        "--skip-search-report"
    )
    if ($QueriesFile) {
        $CommandArgs += @("--queries-file", $QueriesFile)
    }

    & $PythonExe $ScriptPath @CommandArgs

    if ($LASTEXITCODE -ne 0) {
        throw "Intraday control pipeline failed with exit code $LASTEXITCODE"
    }
}
finally {
    Stop-Transcript | Out-Null
}
