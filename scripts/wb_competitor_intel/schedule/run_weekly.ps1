param(
    [string]$RepoRoot = "C:\Users\vivar\wb_baah",
    [string]$CurlFile = "C:\Users\vivar\Downloads\devtools_curl_2026-06-02T08-37-45-698Z.txt",
    [string]$QueriesFile = "",
    [string]$OutputRoot = "",
    [string]$PythonExe = "python",
    [int]$Pages = 3,
    [int]$TopNCards = 100,
    [int]$TailNCards = 50,
    [int]$RandomTailNCards = 50,
    [int]$TailMaxPage = 10,
    [string]$TokenOwner = "friend_tulle",
    [string]$TokenEnv = "WB_FRIEND_TULLE_TOKEN",
    [int]$FinanceLookbackDays = 90,
    [int]$RegionSaleLookbackDays = 30
)

$ErrorActionPreference = "Stop"

if (-not $QueriesFile) {
    $QueriesFile = Join-Path $RepoRoot "scripts\wb_competitor_intel\examples\head_queries.txt"
}
if (-not $OutputRoot) {
    $OutputRoot = Join-Path $RepoRoot "output\scheduled\weekly"
}

$ScriptPath = Join-Path $RepoRoot "scripts\wb_competitor_intel\run_wb_competitor_intel.py"
$SearchQueriesImportPath = Join-Path $RepoRoot "scripts\wb_competitor_intel\import_wb_search_queries_excel.py"
$UnitCostsImportPath = Join-Path $RepoRoot "scripts\wb_competitor_intel\import_unit_costs_excel.py"
$FinancePath = Join-Path $RepoRoot "scripts\wb_competitor_intel\run_wb_finance_sales_reports.py"
$RegionSalePath = Join-Path $RepoRoot "scripts\wb_competitor_intel\run_wb_region_sale_report.py"
$Stamp = Get-Date -Format "yyyyMMdd_HHmmss"
$OutputDir = Join-Path $OutputRoot "run_$Stamp"
$SearchQueriesOutputDir = Join-Path $RepoRoot "output\scheduled\search_queries_excel\run_$Stamp"
$UnitCostsOutputDir = Join-Path $RepoRoot "output\scheduled\unit_costs\run_$Stamp"
$OfficialOutputDir = Join-Path $OutputRoot "official_$Stamp"
$OfficialDateTo = Get-Date -Format "yyyy-MM-dd"
$FinanceDateFrom = (Get-Date).AddDays(-1 * $FinanceLookbackDays).ToString("yyyy-MM-dd")
$RegionSaleDateFrom = (Get-Date).AddDays(-1 * $RegionSaleLookbackDays).ToString("yyyy-MM-dd")

New-Item -ItemType Directory -Force -Path $OutputRoot | Out-Null
$LogFile = Join-Path $OutputRoot "latest_weekly.log"

Start-Transcript -Path $LogFile -Force | Out-Null
try {
    & $PythonExe $ScriptPath `
        --queries-file $QueriesFile `
        --curl-file $CurlFile `
        --dest-preset regions_core `
        --collection-profile weekly_cards `
        --pages $Pages `
        --tail-pages 1 `
        --tail-max-page $TailMaxPage `
        --tail-probe-pages 30 `
        --top-n-cards $TopNCards `
        --tail-n-cards $TailNCards `
        --random-tail-n-cards $RandomTailNCards `
        --output-dir $OutputDir `
        --skip-official

    if ($LASTEXITCODE -ne 0) {
        throw "Weekly competitor parser failed with exit code $LASTEXITCODE"
    }

    & $PythonExe $SearchQueriesImportPath `
        --output-dir $SearchQueriesOutputDir

    if ($LASTEXITCODE -ne 0) {
        throw "WB search queries Excel import failed with exit code $LASTEXITCODE"
    }

    & $PythonExe $UnitCostsImportPath `
        --output-dir $UnitCostsOutputDir

    if ($LASTEXITCODE -ne 0) {
        throw "Unit costs Excel import failed with exit code $LASTEXITCODE"
    }

    & $PythonExe $FinancePath `
        --token-owner $TokenOwner `
        --token-env $TokenEnv `
        --date-from $FinanceDateFrom `
        --date-to $OfficialDateTo `
        --period weekly `
        --sleep-seconds 61 `
        --output-dir (Join-Path $OfficialOutputDir "finance") `
        --save-raw-pages

    if ($LASTEXITCODE -ne 0) {
        throw "Weekly finance official API failed with exit code $LASTEXITCODE"
    }

    & $PythonExe $RegionSalePath `
        --token-owner $TokenOwner `
        --token-env $TokenEnv `
        --date-from $RegionSaleDateFrom `
        --date-to $OfficialDateTo `
        --sleep-seconds 10.5 `
        --output-dir (Join-Path $OfficialOutputDir "region_sales") `
        --save-raw-pages

    if ($LASTEXITCODE -ne 0) {
        throw "Weekly region-sale official API failed with exit code $LASTEXITCODE"
    }
}
finally {
    Stop-Transcript | Out-Null
}
