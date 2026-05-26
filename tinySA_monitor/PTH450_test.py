print("DEBUG: dracal_pth450_vcp_multi_influx.py")  # fmt: off

import time
import threading
from datetime import datetime

import serial
from serial.tools import list_ports

from influxdb_write import write_influxdb


# ----------------------------- USER SETTINGS -----------------------------
BAUD = 115200
SER_TIMEOUT_S = 2.0

UPLOAD_EVERY_S = 10.0          # per device
DISCOVERY_EVERY_S = 30.0       # how often to look for newly plugged devices
LISTEN_PROBE_S = 2.0           # listen this long for a "D,..." line during discovery

# Map Dracal serial numbers -> human names
SERIAL_TO_NAME: dict[str, str] = {
    "E29763": "PTH450_Homodyne",
    "E29796": "PTH450_Sr3Ambient",
}

# Optionally restrict which COM ports are probed
ALLOW_PORTS: set[str] | None = None   # e.g. {"COM12", "COM9"} or None for all


# ----------------------------- Logging -----------------------------------
def ts() -> str:
    return datetime.now().strftime("%Y-%m-%dT%H:%M:%S")


def log(msg: str) -> None:
    print(f"[{ts()}] {msg}", flush=True)


def sanitize_name(name: str) -> str:
    return name.replace(" ", "_").replace("/", "_")


# ----------------------------- Parsing -----------------------------------
def parse_dracal_d_line(line: str) -> tuple[str, float, float, float]:
    """
    Parse:
      D,VCP-PTH450-CAL,E29763,,83266,Pa,24.16,C,16.99,%,*f5d6

    Returns:
      (serial_no, pressure_pa, temp_c, rh_percent)

    Robustly maps by units (Pa / C / %).
    """
    s = line.strip()
    if "*" in s:
        s = s.split("*", 1)[0]
    parts = [p.strip() for p in s.split(",")]

    if len(parts) < 10 or parts[0] != "D":
        raise ValueError("not a D line")

    serial_no = parts[2]

    v1, u1 = float(parts[4]), parts[5]
    v2, u2 = float(parts[6]), parts[7]
    v3, u3 = float(parts[8]), parts[9]

    pressure_pa = temp_c = rh_percent = None
    for v, u in [(v1, u1), (v2, u2), (v3, u3)]:
        ul = u.lower()
        if ul == "pa":
            pressure_pa = v
        elif ul == "c":
            temp_c = v
        elif ul in ("%", "rh", "%rh"):
            rh_percent = v

    if pressure_pa is None or temp_c is None or rh_percent is None:
        raise ValueError(f"missing channels: {(v1,u1,v2,u2,v3,u3)}")

    return serial_no, float(pressure_pa), float(temp_c), float(rh_percent)


def upload(serial_no: str, pressure_pa: float, temp_c: float, rh_percent: float) -> str:
    name = SERIAL_TO_NAME.get(serial_no, f"PTH450_{serial_no}")
    name = sanitize_name(name)

    write_influxdb(f"{name}_pressure_Pa", pressure_pa)
    write_influxdb(f"{name}_temperature_C", temp_c)
    write_influxdb(f"{name}_humidity_percent", rh_percent)

    return name


# ----------------------------- Device worker -----------------------------
def device_worker(port: str, stop_event: threading.Event) -> None:
    """
    Owns one COM port forever (until error), parsing D-lines and uploading periodically.
    """
    log(f"{port}: worker starting")
    ser = None
    last_upload = 0.0
    last_seen_serial = None

    try:
        ser = serial.Serial(port, BAUD, timeout=SER_TIMEOUT_S)
        while not stop_event.is_set():
            raw = ser.readline()
            if not raw:
                continue

            line = raw.decode(errors="ignore").strip()
            if not line.startswith("D,"):
                continue

            try:
                serial_no, p, t, rh = parse_dracal_d_line(line)
                last_seen_serial = serial_no

                now = time.time()
                if (now - last_upload) >= UPLOAD_EVERY_S:
                    dev = upload(serial_no, p, t, rh)
                    log(f"{port} {dev}: uploaded P={p:.0f} Pa, T={t:.2f} C, RH={rh:.2f} %")
                    last_upload = now

            except Exception as e:
                log(f"{port}: parse error: {e} | line={line!r}")

    except Exception as e:
        log(f"{port}: worker ERROR: {e}")

    finally:
        try:
            if ser is not None:
                ser.close()
        except Exception:
            pass
        log(f"{port}: worker exit (last SN={last_seen_serial})")


# ----------------------------- Discovery ----------------------------------
def list_candidate_ports() -> list[str]:
    ports = []
    for p in list_ports.comports():
        if ALLOW_PORTS is not None and p.device not in ALLOW_PORTS:
            continue

        desc = (p.description or "").lower()
        # Heuristic: Dracal VCP shows as USB Serial Device, but we exclude bluetooth / SOL
        if "bluetooth" in desc:
            continue
        if "sol" in desc or "management" in desc:
            continue

        ports.append(p.device)
    return ports


def port_looks_like_dracal(port: str) -> bool:
    """
    Quick probe: open port briefly and listen for a D-line.
    (No INFO needed since your devices stream D-lines already.)
    """
    ser = None
    try:
        ser = serial.Serial(port, BAUD, timeout=0.3)
        t0 = time.time()
        while (time.time() - t0) < LISTEN_PROBE_S:
            raw = ser.readline()
            if not raw:
                continue
            line = raw.decode(errors="ignore").strip()
            if line.startswith("D,"):
                # sanity: must parse
                parse_dracal_d_line(line)
                return True
        return False
    except Exception:
        return False
    finally:
        try:
            if ser is not None:
                ser.close()
        except Exception:
            pass


# ----------------------------- Main ---------------------------------------
def main() -> None:
    log("Initializing Dracal multi-device VCP monitor (InfluxDB)")

    workers: dict[str, tuple[threading.Thread, threading.Event]] = {}

    while True:
        # Start workers for newly discovered Dracal ports
        for port in list_candidate_ports():
            if port in workers:
                continue
            if port_looks_like_dracal(port):
                ev = threading.Event()
                th = threading.Thread(target=device_worker, args=(port, ev), daemon=True)
                workers[port] = (th, ev)
                th.start()
                log(f"{port}: started Dracal worker")
            else:
                # not a Dracal stream (or not currently streaming)
                pass

        # Clean up dead workers (if any)
        dead = [p for p, (th, _) in workers.items() if not th.is_alive()]
        for p in dead:
            workers.pop(p, None)
            log(f"{p}: worker removed (dead)")

        time.sleep(DISCOVERY_EVERY_S)


if __name__ == "__main__":
    main()