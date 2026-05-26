import socket
import threading
import datetime
import time
import traceback
import xml.etree.ElementTree as ET
from pathlib import Path

from nicegui import ui

POWER_SUPPLY_IP = '192.168.1.31'
POWER_SUPPLY_PORT = 8462
POWER_SUPPLY_HTTP_PORT = 80
TIMEOUT_DURATION = 1.0
COMMAND_RETRIES = 1
PORT = 8082

DEFAULT_LOW_V = 9.0
DEFAULT_HIGH_V = 12.5
DEFAULT_RAMP_MINUTES = 45
POLL_INTERVAL = 5   # seconds between automatic measurements
INFLUX_INTERVAL = 15
LOG_DIR = Path(__file__).parent / 'logs'


def _append_local_log(name, message, details=None):
    ts = datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    day = ts[:10]
    try:
        LOG_DIR.mkdir(exist_ok=True)
        log_file = LOG_DIR / f'{name}_{day}.log'
        with open(log_file, 'a', encoding='utf-8') as f:
            f.write(f'[{ts}] {message}\n')
            if details:
                f.write(f'{details.rstrip()}\n')
            f.write('\n')
    except OSError:
        pass


class PowerSupplyState:
    def __init__(self):
        self.lock = threading.Lock()
        self.voltage = None
        self.current = None
        self.power = None
        self.ramp_active = False
        self.ramp_progress = 0.0
        self.ramp_remaining = ''
        self.status = 'Idle'
        self.history = []
        self.event_log = []
        self.scheduled_timer = None

    def log(self, event):
        ts = datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        with self.lock:
            self.event_log.append((ts, event))
        _append_local_log('events', event)

    def snapshot(self):
        with self.lock:
            return {
                'voltage': self.voltage,
                'current': self.current,
                'power': self.power,
                'ramp_active': self.ramp_active,
                'ramp_progress': self.ramp_progress,
                'ramp_remaining': self.ramp_remaining,
                'status': self.status,
                'history': list(self.history),
                'event_log': list(self.event_log),
                'has_scheduled': self.scheduled_timer is not None,
            }


state = PowerSupplyState()


def _http_request(method, path, body=''):
    request_lines = [
        f'{method} {path} HTTP/1.0',
        f'Host: {POWER_SUPPLY_IP}',
        'Connection: close',
    ]
    if body:
        encoded_body = body.encode('iso-8859-1')
        request_lines.extend([
            'Content-Type: application/xml',
            f'Content-Length: {len(encoded_body)}',
        ])
    else:
        encoded_body = b''
    request = '\r\n'.join(request_lines).encode('ascii') + b'\r\n\r\n' + encoded_body

    chunks = []
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(TIMEOUT_DURATION)
        sock.connect((POWER_SUPPLY_IP, POWER_SUPPLY_HTTP_PORT))
        sock.sendall(request)
        while True:
            chunk = sock.recv(4096)
            if not chunk:
                break
            chunks.append(chunk)

    response = b''.join(chunks)
    if b'\r\n\r\n' in response:
        _, response_body = response.split(b'\r\n\r\n', 1)
    elif b'\n\n' in response:
        _, response_body = response.split(b'\n\n', 1)
    else:
        response_body = response
    return response_body.decode('iso-8859-1', errors='replace')


def _query_measurements():
    xml_text = _http_request('GET', '/cgi-bin/getMeasurements.cgi?id=1&language=english')
    root = ET.fromstring(xml_text)
    voltage = root.findtext('./measurements/vmon/value')
    current = root.findtext('./measurements/imon/value')
    vf = _parse_reading(voltage)
    cf = _parse_reading(current)
    if vf is None or cf is None:
        return voltage or 'err:no voltage', current or 'err:no current', 'err:no power'
    return f'{vf:.2f}', f'{cf:.2f}', f'{vf * cf:.2f}'


def _send_socket_command(command, expect_response=True):
    last_error = 'timeout'
    for attempt in range(COMMAND_RETRIES + 1):
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            sock.settimeout(TIMEOUT_DURATION)
            sock.connect((POWER_SUPPLY_IP, POWER_SUPPLY_PORT))
            sock.sendall((command + '\n').encode('ascii'))
            if not expect_response:
                try:
                    response = sock.recv(1024).decode('ascii').strip()
                    return response or 'ok'
                except socket.timeout:
                    return 'ok:no response'
            return sock.recv(1024).decode('ascii').strip()
        except socket.timeout:
            last_error = 'timeout'
        except socket.error as e:
            last_error = f'err:{e}'
            break
        finally:
            sock.close()
        if attempt < COMMAND_RETRIES:
            time.sleep(0.1)
    return last_error


def send_command(command):
    normalized = command.strip()
    upper = normalized.upper()
    parts = normalized.split()
    if len(parts) == 2:
        value = _parse_reading(parts[1])
        if value is not None and upper.startswith('SOURCE:VOLTAGE '):
            return _send_socket_command(f'SOURce:VOLTage {value:.4f}', expect_response=False)
        if value is not None and upper.startswith('SOURCE:CURRENT '):
            return _send_socket_command(f'SOURce:CURRent {value:.4f}', expect_response=False)

    if upper == 'MEASURE:VOLTAGE?':
        return _query_measurements()[0]
    if upper == 'MEASURE:CURRENT?':
        return _query_measurements()[1]
    if upper == 'MEASURE:POWER?':
        return _query_measurements()[2]

    return _send_socket_command(command)


def _command_failed(response):
    text = str(response).lower()
    return text == 'timeout' or text.startswith('err') or text.startswith('error')


def set_voltage(value, label='Set voltage'):
    try:
        value = float(value)
    except (TypeError, ValueError):
        state.log(f'{label} failed: invalid voltage {value!r}')
        with state.lock:
            state.status = f'{label} failed'
        return False

    response = send_command(f'SOURce:VOLTage {value:.4f}')
    if _command_failed(response):
        state.log(f'{label} failed: {value:.2f} V ({response})')
        with state.lock:
            state.status = f'{label} failed'
        return False

    state.log(f'{label}: {value:.2f} V ({response})')
    time.sleep(0.3)
    measure_all()
    with state.lock:
        state.status = f'{label}: {value:.2f} V'
    return True


def set_current(value):
    try:
        value = float(value)
    except (TypeError, ValueError):
        state.log(f'Set current failed: invalid current {value!r}')
        with state.lock:
            state.status = 'Set current failed'
        return False

    response = send_command(f'SOURce:CURRent {value:.4f}')
    if _command_failed(response):
        state.log(f'Set current failed: {value:.2f} A ({response})')
        with state.lock:
            state.status = 'Set current failed'
        return False

    state.log(f'Set current: {value:.2f} A ({response})')
    time.sleep(0.3)
    measure_all()
    with state.lock:
        state.status = f'Set current: {value:.2f} A'
    return True


def _parse_reading(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def measure_all():
    try:
        v, c, p = _query_measurements()
    except Exception as e:
        v = c = p = f'err:{e}'
        _append_local_log('errors', f'Measurement error: {e}', traceback.format_exc())
    vf = _parse_reading(v)
    cf = _parse_reading(c)
    pf = _parse_reading(p)
    now = time.time()
    with state.lock:
        state.voltage = v
        state.current = c
        state.power = p
        if vf is not None and cf is not None and pf is not None:
            state.history.append((now, vf, cf, pf))
            cutoff = now - 24 * 3600
            state.history = [e for e in state.history if e[0] >= cutoff]


def ramp_up_voltage(low_v, high_v, duration_minutes):
    try:
        low_v = float(low_v)
        high_v = float(high_v)
        duration_minutes = int(duration_minutes)
    except (TypeError, ValueError):
        state.log(
            f'Ramp failed: invalid values low={low_v!r}, high={high_v!r}, duration={duration_minutes!r}'
        )
        with state.lock:
            state.status = 'Ramp failed'
        return

    if duration_minutes <= 0:
        state.log(f'Ramp failed: invalid duration {duration_minutes} min')
        with state.lock:
            state.status = 'Ramp failed'
        return
    with state.lock:
        state.ramp_active = True
        state.ramp_progress = 0.0
        state.status = 'Ramping...'
    state.log(f'Ramp started: {low_v:.2f} V → {high_v:.2f} V over {duration_minutes} min')
    completed = False
    failed = False
    try:
        increment = (high_v - low_v) / duration_minutes
        for minute in range(duration_minutes + 1):
            with state.lock:
                active = state.ramp_active
            if not active:
                break
            target_voltage = low_v + minute * increment
            response = send_command(f'SOURce:VOLTage {target_voltage:.4f}')
            if _command_failed(response):
                failed = True
                state.log(f'Ramp step failed at minute {minute}: {target_voltage:.2f} V ({response})')
                with state.lock:
                    state.status = 'Ramp failed'
                    state.ramp_active = False
                break
            measure_all()
            with state.lock:
                state.ramp_progress = (minute / duration_minutes) * 100
                state.ramp_remaining = f'{duration_minutes - minute} min remaining'
            if minute == duration_minutes:
                completed = True
            elif active:
                time.sleep(60)
    finally:
        with state.lock:
            state.ramp_active = False
            state.ramp_remaining = ''
            if state.status == 'Ramping...':
                state.status = 'Idle'
        if completed:
            state.log('Ramp completed')
        elif not failed:
            state.log('Ramp cancelled')


def cancel_ramp():
    with state.lock:
        if state.ramp_active:
            state.ramp_active = False
            state.status = 'Ramp stopped'


def schedule_ramp_up(low_v, high_v, duration_minutes):
    try:
        low_v = float(low_v)
        high_v = float(high_v)
        duration_minutes = int(duration_minutes)
    except (TypeError, ValueError):
        state.log(
            f'Schedule failed: invalid values low={low_v!r}, high={high_v!r}, duration={duration_minutes!r}'
        )
        with state.lock:
            state.status = 'Schedule failed'
        return

    if duration_minutes <= 0:
        state.log(f'Schedule failed: invalid duration {duration_minutes} min')
        with state.lock:
            state.status = 'Schedule failed'
        return

    with state.lock:
        if state.scheduled_timer is not None:
            state.scheduled_timer.cancel()
            state.scheduled_timer = None

    now = datetime.datetime.now()
    target = now.replace(hour=7, minute=0, second=0, microsecond=0)
    if now.hour >= 7:
        target += datetime.timedelta(days=1)
    delay = (target - now).total_seconds()
    label = target.strftime('%H:%M %b %d')

    def _fire():
        with state.lock:
            state.scheduled_timer = None
        ramp_up_voltage(low_v, high_v, duration_minutes)

    timer = threading.Timer(delay, _fire)
    timer.daemon = True
    timer.start()

    with state.lock:
        state.scheduled_timer = timer
        state.status = f'Ramp scheduled for {label}'
    state.log(f'Ramp scheduled for {label} ({low_v:.2f} V → {high_v:.2f} V, {duration_minutes} min)')


def cancel_scheduled_ramp():
    with state.lock:
        if state.scheduled_timer is not None:
            state.scheduled_timer.cancel()
            state.scheduled_timer = None
            state.status = 'Scheduled ramp cancelled'
            was_scheduled = True
        else:
            was_scheduled = False
    if was_scheduled:
        state.log('Scheduled ramp cancelled')


def _background_worker():
    from influxdb.influxdb_write import write_influxdb
    last_influx = 0.0
    while True:
        measure_all()
        now = time.time()
        if now - last_influx >= INFLUX_INTERVAL:
            try:
                snap = state.snapshot()
                v, c, p = snap['voltage'], snap['current'], snap['power']
                vf, cf, pf = _parse_reading(v), _parse_reading(c), _parse_reading(p)
                if vf is not None and cf is not None and pf is not None:
                    write_influxdb('power_supply_voltage', vf)
                    write_influxdb('power_supply_current', cf)
                    write_influxdb('power_supply_power', pf)
                last_influx = now
            except Exception as e:
                message = f'InfluxDB error: {e}'
                print(message)
                _append_local_log('errors', message, traceback.format_exc())
        time.sleep(POLL_INTERVAL)


threading.Thread(target=_background_worker, daemon=True).start()


@ui.page('/')
def build_ui():
    ui.page_title('Delta Power Supply')

    # ── History dialog ────────────────────────────────────────────────────────
    with ui.dialog() as history_dialog, ui.card().classes('w-full max-w-2xl'):
        with ui.row().classes('w-full items-center mb-2'):
            ui.label('Ramp Event Log').classes('text-lg font-semibold')
            ui.space()
            ui.button(icon='close', on_click=history_dialog.close).props('flat round dense')
        log_container = ui.column().classes('w-full gap-0 max-h-96 overflow-y-auto')
        ui.separator()
        ui.button('Close', on_click=history_dialog.close).classes('mt-2')

    def open_history():
        log_container.clear()
        snap = state.snapshot()
        with log_container:
            if not snap['event_log']:
                ui.label('No events yet.').classes('text-sm text-slate-400 italic p-2')
            for ts, event in reversed(snap['event_log']):
                with ui.row().classes('gap-3 text-sm border-b border-slate-100 py-1.5 w-full px-1'):
                    ui.label(ts).classes('text-slate-400 shrink-0 font-mono text-xs pt-0.5')
                    ui.label(event)
        history_dialog.open()

    # ── Header ────────────────────────────────────────────────────────────────
    with ui.header().classes('bg-slate-900 text-white items-center gap-4'):
        ui.label('Delta Power Supply').classes('text-xl font-semibold')
        ui.space()
        scheduled_badge = ui.badge('Scheduled', color='green').classes('hidden')
        status_label = ui.label('Idle').classes('text-sm opacity-80')
        ui.label(f'· auto-poll {POLL_INTERVAL}s').classes('text-xs opacity-40')
        ui.button('Event Log', icon='history', on_click=open_history).props('flat color=white dense')

    # ── Main layout: ramp left, measurements right ────────────────────────────
    with ui.row().classes('w-full gap-4 p-4 items-start'):

        # ── Left: ramp (primary) + set output ────────────────────────────────
        with ui.column().classes('w-96 gap-4 shrink-0'):

            with ui.card().classes('w-full'):
                ui.label('Voltage Ramp').classes('text-base font-semibold mb-3')

                low_v_input  = ui.number('Low voltage (V)',  value=DEFAULT_LOW_V,       format='%.2f').classes('w-full')
                high_v_input = ui.number('High voltage (V)', value=DEFAULT_HIGH_V,      format='%.2f').classes('w-full')
                dur_input    = ui.number('Duration (min)',   value=DEFAULT_RAMP_MINUTES, format='%d').classes('w-full')

                ramp_bar = ui.linear_progress(value=0).classes('w-full mt-3')
                ramp_time_label = ui.label('').classes('text-xs text-slate-500 mt-1')

                def do_set_low():
                    if low_v_input.value is None:
                        return
                    set_voltage(low_v_input.value, label='Set low')

                def do_ramp():
                    threading.Thread(
                        target=ramp_up_voltage,
                        args=(low_v_input.value, high_v_input.value, dur_input.value),
                        daemon=True,
                    ).start()

                def do_schedule():
                    schedule_ramp_up(low_v_input.value, high_v_input.value, dur_input.value)

                with ui.row().classes('gap-2 mt-3 flex-wrap'):
                    ui.button('Set Low', icon='arrow_downward',
                              on_click=lambda: threading.Thread(target=do_set_low, daemon=True).start())
                    ui.button('Ramp Up', icon='trending_up',
                              on_click=do_ramp).props('color=primary')
                    ui.button('Stop', icon='stop',
                              on_click=cancel_ramp).props('color=negative')

                ui.separator().classes('my-3')

                with ui.row().classes('gap-2 flex-wrap'):
                    ui.button('Schedule 7am', icon='schedule',
                              on_click=do_schedule).props('color=teal')
                    ui.button('Cancel Schedule', icon='event_busy',
                              on_click=cancel_scheduled_ramp).props('color=orange outline')
                    ui.button('Log', icon='history',
                              on_click=open_history).props('flat')

            with ui.card().classes('w-full'):
                ui.label('Set Output').classes('text-base font-semibold mb-2')

                v_input = ui.number('Voltage (V)', value=None, format='%.2f',
                                    placeholder=f'e.g. {DEFAULT_LOW_V}').classes('w-full')

                def do_set_voltage():
                    if v_input.value is None:
                        return
                    set_voltage(v_input.value)

                ui.button('Set Voltage', icon='bolt',
                          on_click=lambda: threading.Thread(target=do_set_voltage, daemon=True).start()
                          ).classes('w-full mb-3')

                c_input = ui.number('Current (A)', value=None, format='%.2f',
                                    placeholder='e.g. 5.00').classes('w-full')

                def do_set_current():
                    if c_input.value is None:
                        return
                    set_current(c_input.value)

                ui.button('Set Current', icon='bolt',
                          on_click=lambda: threading.Thread(target=do_set_current, daemon=True).start()
                          ).classes('w-full')

        # ── Right: live readings + chart ──────────────────────────────────────
        with ui.column().classes('flex-1 gap-4'):

            with ui.card().classes('w-full'):
                with ui.row().classes('items-center mb-3'):
                    ui.label('Live Measurements').classes('text-base font-semibold')
                    ui.space()
                    ui.button('Measure Now', icon='refresh',
                              on_click=lambda: threading.Thread(target=measure_all, daemon=True).start()
                              ).props('flat dense')

                with ui.row().classes('gap-10'):
                    with ui.column().classes('items-center gap-0'):
                        ui.label('Voltage').classes('text-xs text-slate-500')
                        voltage_disp = ui.label('--').classes('text-4xl font-bold')
                        ui.label('V').classes('text-xs text-slate-400')
                    with ui.column().classes('items-center gap-0'):
                        ui.label('Current').classes('text-xs text-slate-500')
                        current_disp = ui.label('--').classes('text-4xl font-bold')
                        ui.label('A').classes('text-xs text-slate-400')
                    with ui.column().classes('items-center gap-0'):
                        ui.label('Power').classes('text-xs text-slate-500')
                        power_disp = ui.label('--').classes('text-4xl font-bold')
                        ui.label('W').classes('text-xs text-slate-400')

            chart = ui.echart({
                'animation': False,
                'tooltip': {'trigger': 'axis'},
                'legend': {'data': ['Voltage (V)', 'Current (A)', 'Power (W)'], 'top': 4},
                'xAxis': {'type': 'time'},
                'yAxis': [
                    {'type': 'value', 'name': 'V / A', 'nameLocation': 'middle', 'nameGap': 45},
                    {'type': 'value', 'name': 'W',     'nameLocation': 'middle', 'nameGap': 45},
                ],
                'series': [
                    {'name': 'Voltage (V)', 'type': 'line', 'showSymbol': False, 'data': [], 'yAxisIndex': 0},
                    {'name': 'Current (A)', 'type': 'line', 'showSymbol': False, 'data': [], 'yAxisIndex': 0},
                    {'name': 'Power (W)',   'type': 'line', 'showSymbol': False, 'data': [], 'yAxisIndex': 1},
                ],
                'grid': {'left': 70, 'right': 70, 'top': 50, 'bottom': 45},
            }).classes('w-full h-96')

    def refresh():
        snap = state.snapshot()
        status_label.set_text(snap['status'])
        voltage_disp.set_text(snap['voltage'] or '--')
        current_disp.set_text(snap['current'] or '--')
        power_disp.set_text(snap['power'] or '--')
        ramp_bar.set_value(snap['ramp_progress'] / 100)
        ramp_time_label.set_text(snap['ramp_remaining'])
        if snap['has_scheduled']:
            scheduled_badge.classes(remove='hidden')
        else:
            scheduled_badge.classes(add='hidden')
        h = snap['history']
        chart.options['series'][0]['data'] = [[int(t * 1000), v] for t, v, c, p in h]
        chart.options['series'][1]['data'] = [[int(t * 1000), c] for t, v, c, p in h]
        chart.options['series'][2]['data'] = [[int(t * 1000), p] for t, v, c, p in h]
        chart.update()

    ui.timer(2.0, refresh)


if __name__ in {'__main__', '__mp_main__'}:
    ui.run(host='0.0.0.0', port=PORT, reload=False, title='Delta Power Supply')
