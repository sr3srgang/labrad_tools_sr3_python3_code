"""
Lab Script Manager — NiceGUI web GUI for starting/stopping/restarting Python servers.
Access from any machine on the local network at http://<this-pc-ip>:8090
"""
import subprocess
import threading
import time
from datetime import datetime

from nicegui import ui

PORT = 8090
WORKDIR = r'C:\Users\Ye-Lab\labrad_tools'
MAX_LOG_LINES = 500

# ── Script registry ───────────────────────────────────────────────────────────
SCRIPTS = [
    {
        'name': 'MOT Camera Server',
        'cmd': ['python', '-u', r'camera\servers\horizontal_mot_server.py'],
        'description': 'Horizontal MOT LabRAD camera server',
    },
    {
        'name': 'MOT Camera Client',
        'cmd': ['python', '-u', r'camera\client\run_nicegui_camera_client.py'],
        'port': 8081,
        'url': 'http://localhost:8081',
        'description': 'Horizontal MOT camera viewer',
    },
    {
        'name': 'Oven Power Supply',
        'cmd': ['python', '-u', r'oven\nicegui_delta_power_supply.py'],
        'port': 8082,
        'url': 'http://localhost:8082',
        'description': 'Delta power supply control',
    },
]


# ── Process management ────────────────────────────────────────────────────────

def _kill_port(port: int):
    """Kill any process currently listening on the given port (Windows)."""
    try:
        result = subprocess.run(
            ['netstat', '-aon'],
            capture_output=True, text=True
        )
        for line in result.stdout.splitlines():
            if f':{port} ' in line and 'LISTENING' in line:
                pid = int(line.split()[-1])
                subprocess.run(['taskkill', '/PID', str(pid), '/F'],
                               capture_output=True)
                time.sleep(0.5)
                break
    except Exception:
        pass


class ManagedProcess:
    def __init__(self, name, cmd, port=None, description='', url=''):
        self.name = name
        self.cmd = cmd
        self.port = port
        self.description = description
        self.url = url
        self._proc: subprocess.Popen | None = None
        self._lock = threading.Lock()
        self._log: list[str] = []

    def _append_log(self, line: str):
        ts = datetime.now().strftime('%H:%M:%S')
        with self._lock:
            self._log.append(f'[{ts}] {line}')
            if len(self._log) > MAX_LOG_LINES:
                self._log = self._log[-MAX_LOG_LINES:]

    def _stream_output(self, proc: subprocess.Popen):
        try:
            for raw in proc.stdout:
                self._append_log(raw.rstrip())
        except Exception:
            pass
        code = proc.wait()
        self._append_log(f'--- process exited (code {code}) ---')

    def start(self):
        with self._lock:
            if self._proc is not None and self._proc.poll() is None:
                return

        if self.port:
            self._append_log(f'--- freeing port {self.port} ---')
            _kill_port(self.port)

        with self._lock:
            proc = subprocess.Popen(
                self.cmd,
                cwd=WORKDIR,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding='utf-8',
                errors='replace',
                bufsize=1,
            )
            self._proc = proc

        self._append_log(f'--- started (pid {proc.pid}) ---')
        threading.Thread(target=self._stream_output, args=(proc,), daemon=True).start()

    def stop(self):
        with self._lock:
            proc = self._proc
            self._proc = None

        if proc is not None:
            self._append_log('--- stopping ---')
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
            self._append_log('--- stopped ---')

        # Also free the port in case it was started outside the launcher
        if self.port:
            _kill_port(self.port)

    def restart(self):
        self.stop()
        time.sleep(0.3)
        self.start()

    def is_running(self) -> bool:
        with self._lock:
            if self._proc is not None and self._proc.poll() is None:
                return True
        # Also check by port so we detect processes started outside the launcher
        if self.port:
            try:
                result = subprocess.run(
                    ['netstat', '-aon'],
                    capture_output=True, text=True
                )
                for line in result.stdout.splitlines():
                    if f':{self.port} ' in line and 'LISTENING' in line:
                        return True
            except Exception:
                pass
        return False

    def get_log(self) -> list[str]:
        with self._lock:
            return list(self._log)


processes: dict[str, ManagedProcess] = {
    s['name']: ManagedProcess(
        s['name'], s['cmd'],
        port=s.get('port'),
        description=s.get('description', ''),
        url=s.get('url', ''),
    )
    for s in SCRIPTS
}


# ── UI ────────────────────────────────────────────────────────────────────────

@ui.page('/')
def index():
    ui.page_title('Lab Script Manager')

    with ui.header().classes('bg-slate-900 text-white items-center gap-4'):
        ui.label('Lab Script Manager').classes('text-xl font-semibold')
        ui.space()
        ui.label('auto-refresh 0.5s').classes('text-xs opacity-40')

    with ui.column().classes('w-full max-w-4xl mx-auto p-4 gap-4'):

        log_elements: dict[str, ui.log] = {}
        status_badges: dict[str, ui.badge] = {}
        shown: dict[str, int] = {name: 0 for name in processes}

        for name, proc in processes.items():
            with ui.card().classes('w-full'):

                # ── title row ────────────────────────────────────────────────
                with ui.row().classes('w-full items-center gap-3'):
                    status_badges[name] = ui.badge('●').props('rounded')
                    ui.label(name).classes('text-base font-semibold')
                    if proc.url:
                        ui.link(proc.url, proc.url, new_tab=True).classes('text-xs text-blue-500')
                    ui.space()
                    if proc.description:
                        ui.label(proc.description).classes('text-xs text-slate-400')

                # ── buttons ──────────────────────────────────────────────────
                with ui.row().classes('gap-2 mt-1'):
                    ui.button('Start', icon='play_arrow',
                              on_click=lambda p=proc: threading.Thread(target=p.start, daemon=True).start()
                              ).props('color=positive dense')
                    ui.button('Stop', icon='stop',
                              on_click=lambda p=proc: threading.Thread(target=p.stop, daemon=True).start()
                              ).props('color=negative dense')
                    ui.button('Restart', icon='replay',
                              on_click=lambda p=proc: threading.Thread(target=p.restart, daemon=True).start()
                              ).props('color=warning dense')

                # ── log viewer ───────────────────────────────────────────────
                with ui.expansion('Logs', icon='terminal').classes('w-full mt-1'):
                    log_el = ui.log(max_lines=200).classes('w-full h-48 font-mono text-xs')
                    log_elements[name] = log_el
                    ui.button('Clear', icon='delete_sweep',
                              on_click=lambda el=log_el, n=name: _clear_log(el, n, shown)
                              ).props('flat dense size=sm')

        def _clear_log(el: ui.log, name: str, shown: dict):
            with processes[name]._lock:
                processes[name]._log.clear()
            shown[name] = 0
            el.clear()

        # ── refresh timer ────────────────────────────────────────────────────
        def refresh():
            for name, proc in processes.items():
                running = proc.is_running()
                badge = status_badges[name]
                if running:
                    badge.set_text('Running')
                    badge.props('color=positive')
                else:
                    badge.set_text('Stopped')
                    badge.props('color=negative')

                log_snap = proc.get_log()
                new_lines = log_snap[shown[name]:]
                if new_lines:
                    log_el = log_elements[name]
                    for line in new_lines:
                        log_el.push(line)
                    shown[name] += len(new_lines)

        ui.timer(0.5, refresh)


if __name__ == '__main__':
    ui.run(host='0.0.0.0', port=PORT, reload=False, title='Lab Script Manager')
