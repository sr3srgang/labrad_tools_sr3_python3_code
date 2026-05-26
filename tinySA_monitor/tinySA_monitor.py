print("DEBUG: tinySA_peak_influx_multi_by_deviceid.py")  # fmt: off

import time
from datetime import datetime

import serial
from serial.tools import list_ports

from influxdb_write import write_influxdb


def ts() -> str:
    return datetime.now().strftime("%Y-%m-%dT%H:%M:%S")


def log(msg: str) -> None:
    print(f"[{ts()}] {msg}", flush=True)


def sanitize_name(name: str) -> str:
    return name.replace(" ", "_").replace("/", "_")


VID = 0x0483
PID = 0x5740

BAUDRATE = 115200
SER_TIMEOUT_S = 0.3
PERIOD_S = 5.0


# Fill these after you assign IDs (example IDs 101/102/103):
DEVICEID_TO_NAME: dict[int, str] = {
    25043060: "tinySA_CombBeat",
    25043100: "tinySA_Heterodyne",
    # 103: "tinySA_Spare",
}


class tinySA:
    def __init__(self, dev: str):
        self.dev = dev
        self.serial: serial.Serial | None = None

    def open(self) -> None:
        if self.serial is None:
            self.serial = serial.Serial(self.dev, BAUDRATE, timeout=SER_TIMEOUT_S)

    def close(self) -> None:
        if self.serial is not None:
            self.serial.close()
        self.serial = None

    def fetch_data(self) -> str:
        assert self.serial is not None
        result = ""
        line = ""
        while True:
            c = self.serial.read(1).decode("utf-8", errors="replace")
            if c == "":
                continue
            if c == chr(13):
                continue
            line += c
            if c == chr(10):
                result += line
                line = ""
                continue
            if line.endswith("ch>"):
                break
        return result

    def cmd(self, text: str) -> str:
        self.open()
        assert self.serial is not None
        self.serial.reset_input_buffer()
        self.serial.write((text + "\r").encode())
        try:
            self.serial.readline()
        except Exception:
            pass
        return self.fetch_data()

    def ensure_running(self) -> None:
        out = self.cmd("status")
        if "Paused" in out:
            self.cmd("resume")

    def marker_peak(self, nr: int = 1) -> tuple[float, float]:
        self.ensure_running()
        out = self.cmd(f"marker {nr} peak")
        return parse_marker_peak_from_text(out, marker_nr=nr)

    def deviceid(self) -> int | None:
        out = self.cmd("deviceid")
        for ln in meaningful_lines(out):
            parts = ln.split()
            if len(parts) == 2 and parts[0] == "deviceid":
                try:
                    return int(parts[1])
                except ValueError:
                    return None
        return None


def meaningful_lines(text: str) -> list[str]:
    out: list[str] = []
    for ln in text.splitlines():
        ln = ln.strip()
        if not ln:
            continue
        if ln == "ch>" or ln.endswith("ch>"):
            continue
        out.append(ln)
    return out


def parse_marker_peak_from_text(text: str, marker_nr: int = 1) -> tuple[float, float]:
    for ln in meaningful_lines(text):
        parts = ln.split()
        if len(parts) == 4:
            try:
                m = int(parts[0])
                if m != marker_nr:
                    continue
                f_hz = float(parts[2])
                a_dbm = float(parts[3])
                return f_hz, a_dbm
            except ValueError:
                pass
    raise RuntimeError(f"Could not parse marker {marker_nr} from: {text!r}")


def iter_candidate_ports() -> list[str]:
    ports: list[str] = []
    for p in list_ports.comports():
        if p.vid == VID and p.pid == PID:
            ports.append(p.device)
    return ports


def upload_one_port(port: str) -> None:
    dev = None
    try:
        dev = tinySA(port)
        time.sleep(0.15)

        did = dev.deviceid()
        if did is None:
            log(f"{port}: could not read deviceid; skipping")
            return

        name = DEVICEID_TO_NAME.get(did)
        if not name:
            log(f"{port}: deviceid={did} not mapped; skipping")
            return

        peak_f_hz, peak_a_dbm = dev.marker_peak(nr=1)

        sname = sanitize_name(name)
        write_influxdb(f"{sname}_peak_frequency", peak_f_hz / 1e6)
        write_influxdb(f"{sname}_peak_amplitude", peak_a_dbm)

        log(f"{name} ({port}, id={did}): peak uploaded: f={peak_f_hz/1e6:.6f} MHz, a={peak_a_dbm:.2f} dBm")

    except Exception as e:
        log(f"{port}: PEAK ERROR: {e}")

    finally:
        if dev is not None:
            try:
                dev.close()
            except Exception:
                pass


def main() -> None:
    log("Initializing tinySA multi-device peak monitor (InfluxDB, deviceid-based naming)")

    if not DEVICEID_TO_NAME:
        log("DEVICEID_TO_NAME is empty. First run tinySA_set_deviceid_once.py to assign unique IDs.")
        return

    while True:
        t0 = time.time()
        ports = iter_candidate_ports()
        for port in ports:
            upload_one_port(port)
        dt = time.time() - t0
        time.sleep(max(0.0, PERIOD_S - dt))


if __name__ == "__main__":
    main()