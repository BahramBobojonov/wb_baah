param(
    [string]$RepoRoot = "C:\Users\vivar\wb_baah",
    [string]$TaskPrefix = "WB Competitor Intel",
    [string]$IntradayStart = "00:00",
    [string]$WeeklyStart = "03:00"
)

$ErrorActionPreference = "Stop"

$ScheduleDir = Join-Path $RepoRoot "scripts\wb_competitor_intel\schedule"
$IntradayScript = Join-Path $ScheduleDir "run_intraday.ps1"
$WeeklyScript = Join-Path $ScheduleDir "run_weekly.ps1"

if (-not (Test-Path $IntradayScript)) {
    throw "Missing intraday script: $IntradayScript"
}
if (-not (Test-Path $WeeklyScript)) {
    throw "Missing weekly script: $WeeklyScript"
}

$IntradayTask = "$TaskPrefix Intraday"
$WeeklyTask = "$TaskPrefix Weekly"

$IntradayCommand = "powershell.exe -NoProfile -ExecutionPolicy Bypass -File `"$IntradayScript`""
$WeeklyCommand = "powershell.exe -NoProfile -ExecutionPolicy Bypass -File `"$WeeklyScript`""

schtasks /Create /F /TN $IntradayTask /SC HOURLY /MO 4 /ST $IntradayStart /TR $IntradayCommand | Out-Host
schtasks /Create /F /TN $WeeklyTask /SC WEEKLY /D MON /ST $WeeklyStart /TR $WeeklyCommand | Out-Host

Write-Host "Created tasks:"
Write-Host "  ${IntradayTask}: every 4 hours from $IntradayStart (public_intraday + orders/sales/prices/ads/promo + Silver/Gold/report)"
Write-Host "  ${WeeklyTask}: every Monday at $WeeklyStart (weekly_cards + finance detailed + region-sale)"
Write-Host ""
Write-Host "Check:"
Write-Host "  schtasks /Query /TN `"$IntradayTask`" /V /FO LIST"
Write-Host "  schtasks /Query /TN `"$WeeklyTask`" /V /FO LIST"
