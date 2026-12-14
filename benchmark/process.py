import re
import os
import subprocess
import threading
import time

from .config import environment


class Cancelled(Exception):
    pass


def run_process(command, metric, config, directory, cancel, progress):
    """Drain stdout/stderr continuously; release all model memory by awaiting exit."""
    started = time.monotonic()
    log_path = directory / f'{metric}.log'
    with log_path.open('w', encoding='utf-8') as log:
        process = subprocess.Popen(command, cwd=config[metric]['cwd'], env=environment(config), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, text=True, encoding='utf-8', errors='replace', creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))

        def drain():
            for line in process.stdout:
                log.write(line)
                log.flush()
                pattern = r'Predicting DataLoader 0:.*?\|\s*(\d+)/(\d+)' if metric == 'comet' else r'^\s*\d+%\|.*?\|\s*(\d+)/(\d+)'
                match = re.search(pattern, line)
                if match:
                    progress(int(match[1]), int(match[2]), time.monotonic() - started)

        reader = threading.Thread(target=drain, daemon=True)
        reader.start()
        failure = None
        while process.poll() is None:
            if cancel.wait(0.2):
                failure = Cancelled('Расчёт отменён. Неполные оценки не опубликованы.')
                break
            if time.monotonic() - started > config['execution']['timeout_seconds']:
                failure = TimeoutError('Превышено время ожидания. Проверьте журнал; лимит задаётся в config.toml.')
                break
        if failure:
            if os.name == 'nt':
                # Windows venv launchers can own a separate interpreter process.
                # Kill only this metric's process tree to avoid orphan computations.
                subprocess.run(['taskkill', '/PID', str(process.pid), '/T', '/F'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
            else:
                process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        else:
            process.wait()
        reader.join()
        process.stdout.close()
        if failure:
            raise failure
        if process.returncode:
            tail = log_path.read_text(encoding='utf-8')[-4000:]
            raise RuntimeError(f'{metric}: код завершения {process.returncode}. Журнал: {log_path}\n{tail}')
