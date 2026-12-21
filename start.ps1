$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$benchmarkPython = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $benchmarkPython)) { throw 'Сначала создайте .venv по инструкции README.md' }
& $benchmarkPython -m streamlit run app.py --server.address 127.0.0.1
