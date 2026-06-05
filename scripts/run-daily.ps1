# Daily maintenance: learn from any emails you re-filed by hand, then write a digest.
# Invoked by Task Scheduler once a day.
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$log  = Join-Path $root "classify.log"
$ts   = Get-Date -Format "yyyy-MM-dd HH:mm:ss"
"`n=== daily $ts ===" | Out-File -FilePath $log -Append -Encoding utf8

$py = Join-Path $root ".venv\Scripts\python.exe"
if (-not (Test-Path $py)) { $py = "python" }
$app = Join-Path $root "classify.py"
& $py $app --learn  *>> $log
& $py $app --digest *>> $log
