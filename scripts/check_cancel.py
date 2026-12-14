"""Verifies Windows cancellation releases the venv interpreter process tree."""
import json
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from benchmark.config import ROOT
from benchmark.inputs import Dataset
from benchmark.runner import Job

data = Dataset(['Не сохранять документ.', 'Ошибка %1.\\nПовторите попытку.'], {'A': ['Do not save the document.', 'Error %1.\\nTry again.']})
job = Job(data, ['comet']).start()
deadline = time.monotonic()+60
while not any(e['action']=='process_start' for e in job.snapshot()['events']):
    assert not job.snapshot()['finished'] and time.monotonic()<deadline
    time.sleep(0.1)
time.sleep(1)
job.cancel.set()
job.thread.join(30)
state = job.snapshot()
assert state['finished'] and state['status']=='Отменено' and not state['scores'], state
query = "Get-CimInstance Win32_Process -Filter \"Name = 'python.exe'\" | Where-Object { $_.CommandLine -like '*"+str(job.directory)+"*' } | Select-Object -ExpandProperty ProcessId"
check = subprocess.run(['powershell','-NoProfile','-Command',query],capture_output=True,text=True,timeout=30)
assert check.returncode==0, check.stderr
assert not check.stdout.strip(), f'Orphan process IDs: {check.stdout}'
report_path=ROOT/'validation/report.json'
report=json.loads(report_path.read_text(encoding='utf-8'))
report['checks'].append('Windows cancellation: no orphan interpreter processes')
report['cancellation_run_id']=job.id
report_path.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
print('Windows process tree cancellation passed; no orphan interpreters remain.')
