print("DEBUG: tinySA_set_deviceid_once.py")  # fmt: off

import time
from datetime import datetime

import serial
from serial.tools import list_ports


def ts() -> str:
    return datetime.now().strftime("%Y-%m-%dT%H:%M:%S")


def log(msg: str) -> None:
    print(f"[{ts()}] {msg}", flush=True)


VID = 0x0483
PID = 0x5740
BAUDRATE = 115200
SER_TIMEOUT_S = 0.3


# --------- EDIT THIS ONCE ---------
# Assign each physical tinySA a unique integer ID.
# Example:
# Somehow only accepct even IDs
ID_BY_PORT = {
    "COM8": 25043060,
    "COM10": 25043100,
    # "COM11": 103,
}
# ---------------------------------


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


def iter_candidate_ports() -> list[str]:
    ports: list[str] = []
    for p in list_ports.comports():
        if p.vid == VID and p.pid == PID:
            ports.append(p.device)
    return ports


def read_deviceid(dev: tinySA) -> int | None:
    out = dev.cmd("deviceid")
    # Typical: "deviceid 0"
    for ln in meaningful_lines(out):
        parts = ln.split()
        if len(parts) == 2 and parts[0] == "deviceid":
            try:
                return int(parts[1])
            except ValueError:
                return None
    return None


def main() -> None:
    ports = iter_candidate_ports()
    if not ports:
        log("No VID/PID=0483:5740 devices found.")
        return

    log("Found ports: " + ", ".join(ports))

    for port in ports:
        dev = None
        try:
            dev = tinySA(port)
            time.sleep(0.15)

            before = read_deviceid(dev)
            log(f"{port}: deviceid (before) = {before}")

            new_id = ID_BY_PORT.get(port)
            if new_id is None:
                log(f"{port}: no ID_BY_PORT entry; skipping")
                continue

            dev.cmd(f"deviceid {new_id}")
            # persist to flash
            dev.cmd("saveconfig")

            after = read_deviceid(dev)
            log(f"{port}: deviceid (after)  = {after}")

        finally:
            if dev is not None:
                try:
                    dev.close()
                except Exception:
                    pass


if __name__ == "__main__":
    main()