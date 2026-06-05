# One classification cycle, with logging. Invoked by Task Scheduler every few minutes.
# Uses the project venv if present, else the system python. ANTHROPIC_API_KEY must be in
# the user environment (Task Scheduler runs as you and inherits it).
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$log  = Join-Path $root "classify.log"
$ts   = Get-Date -Format "yyyy-MM-dd HH:mm:ss"
"`n=== $ts ===" | Out-File -FilePath $log -Append -Encoding utf8

$py = Join-Path $root ".venv\Scripts\python.exe"
if (-not (Test-Path $py)) { $py = "python" }
& $py (Join-Path $root "classify.py") *>> $log
