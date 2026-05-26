# ============================================================
# Tektronix RSA6114A spectrum acquisition
#
# Target:
#   IP address: 192.168.1.156
#   Center:     1.373 GHz
#   Span:       20 MHz = +/- 10 MHz
#   RBW:        1 kHz or 10 kHz
#
# Trigger modes:
#   TRIGGER_MODE = "internal"   -> free-run / immediate acquisition
#   TRIGGER_MODE = "external"   -> wait for external TTL trigger
#
# Output:
#   One CSV per trace:
#       H:\data\data\YYYYMMDD\rsa_traces\rsa6114a_trace_TIMESTAMP.csv
#
# CSV columns:
#   Frequency_Hz, Power_dBm
# ============================================================

from __future__ import annotations

from pathlib import Path
from datetime import datetime
import socket
import time

import numpy as np
import pandas as pd
import pyvisa


# ============================================================
# User settings
# ============================================================

IP_ADDRESS = "192.168.1.156"

CENTER_HZ = 1.373e9
SPAN_HZ = 20e6

# Choose one
RBW_HZ = 1e3
# RBW_HZ = 10e3

REFERENCE_LEVEL_DBM = 10.0

# ------------------------------------------------------------
# Trigger mode
# ------------------------------------------------------------
# "internal" = free-run / immediate acquisition
# "external" = external TTL trigger
TRIGGER_MODE = "internal"
# TRIGGER_MODE = "external"

# ------------------------------------------------------------
# External trigger settings
# ------------------------------------------------------------
# Use "EXTFront" for front-panel Trig In.
# Use "EXTRear" for rear-panel Trig 2 In.
TRIGGER_SOURCE = "EXTFront"

# For 5 V TTL into high impedance, 2.5 V is a reasonable starting point.
# For 3.3 V TTL, use ~1.5 V.
TRIGGER_LEVEL_V = 2.5

TRIGGER_SLOPE = "RISe"       # "RISe" or "FALL"

# For normal TTL, high-Z is safest.
# If your TTL source is designed to drive 50 ohm, use "OHM50".
TRIGGER_IMPEDANCE = "OHM5K"  # "OHM5K" or "OHM50"

# Timeout while waiting for external trigger
TRIGGER_TIMEOUT_MS = 30_000

# ------------------------------------------------------------
# Number of traces
# ------------------------------------------------------------
# Set to 10, 100, or None for infinite.
MAX_TRACES = 10
# MAX_TRACES = 100
# MAX_TRACES = None

# Delay between traces in internal/free-run mode.
# For external mode, this delay happens after each triggered acquisition.
TRACE_DELAY_S = 0.0

# ------------------------------------------------------------
# Output directory
# ------------------------------------------------------------
# Creates:
#   H:\data\data\YYYYMMDD\rsa_traces
OUTPUT_ROOT = Path(r"H:\data\data")


# ============================================================
# VISA resource candidates
# ============================================================

SOCKET_PORT_CANDIDATES = [5005, 4000, 5025]


def make_resource_candidates(ip_address: str) -> list[str]:
    resources = [
        f"TCPIP0::{ip_address}::inst0::INSTR",
        f"TCPIP::{ip_address}::inst0::INSTR",
        f"TCPIP0::{ip_address}::INSTR",
        f"TCPIP::{ip_address}::INSTR",
    ]

    for port in SOCKET_PORT_CANDIDATES:
        resources.extend(
            [
                f"TCPIP0::{ip_address}::{port}::SOCKET",
                f"TCPIP::{ip_address}::{port}::SOCKET",
            ]
        )

    return resources


# ============================================================
# Helper functions
# ============================================================

def make_output_dir() -> Path:
    date_str = datetime.now().strftime("%Y%m%d")
    out_dir = OUTPUT_ROOT / date_str / "rsa_traces"
    out_dir.mkdir(parents=True, exist_ok=True)
    return out_dir


def make_output_csv_path(out_dir: Path, trace_index: int) -> Path:
    timestamp_str = datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:-3]
    return out_dir / f"rsa6114a_trace_{timestamp_str}_n{trace_index:04d}.csv"


def check_tcp_port(ip_address: str, port: int, timeout_s: float = 1.0) -> bool:
    try:
        with socket.create_connection((ip_address, port), timeout=timeout_s):
            return True
    except OSError:
        return False


def print_network_preflight(ip_address: str):
    print("\nNetwork preflight:")
    for port in [111, *SOCKET_PORT_CANDIDATES]:
        state = "open" if check_tcp_port(ip_address, port) else "closed/no response"
        print(f"  TCP {ip_address}:{port} -> {state}")

    print(
        "  Note: TCP 111 is used by VXI-11 INSTR resources; "
        "5005 is TekVISA's default socket-server port; "
        "4000/5025 are common raw SCPI socket ports."
    )


def open_instrument(ip_address: str):
    rm = pyvisa.ResourceManager()

    print("Available VISA resources:")
    resources = rm.list_resources()
    for resource in resources:
        print("  ", resource)

    print_network_preflight(ip_address)

    last_error = None
    resource_candidates = make_resource_candidates(ip_address)

    for resource in resource_candidates:
        try:
            print(f"\nTrying resource: {resource}")
            inst = rm.open_resource(resource)

            inst.timeout = 20_000
            inst.write_termination = "\n"
            inst.read_termination = "\n"

            idn = inst.query("*IDN?").strip()
            print(f"Connected: {idn}")

            return rm, inst

        except Exception as exc:
            print(f"Failed: {exc}")
            last_error = exc

    rm.close()
    tried = "\n  ".join(resource_candidates)
    raise RuntimeError(
        f"Could not open instrument at {ip_address}.\n"
        f"Tried VISA resources:\n  {tried}\n"
        "Check that the RSA is powered on, on the same network, has this IP "
        "address, and has remote/VXI-11 or raw socket control enabled."
    ) from last_error


def write(inst, cmd: str):
    print(f">> {cmd}")
    inst.write(cmd)


def query(inst, cmd: str) -> str:
    print(f">> {cmd}")
    ans = inst.query(cmd).strip()
    print(f"<< {ans}")
    return ans


def wait_opc(inst, timeout_ms: int = 120_000):
    old_timeout = inst.timeout
    inst.timeout = timeout_ms
    try:
        ans = query(inst, "*OPC?")
        return ans
    finally:
        inst.timeout = old_timeout


def try_write(inst, cmd: str) -> bool:
    try:
        write(inst, cmd)
        return True
    except Exception as exc:
        print(f"[Warning] command failed: {cmd}")
        print(f"          {exc}")
        return False


def try_query(inst, cmd: str) -> str | None:
    try:
        return query(inst, cmd)
    except Exception as exc:
        print(f"[Warning] query failed: {cmd}")
        print(f"          {exc}")
        return None


def drain_errors(inst, max_count: int = 20):
    print("\nError queue:")
    for _ in range(max_count):
        try:
            err = query(inst, "SYSTem:ERRor?")
        except Exception as exc:
            print(f"Could not query SYSTem:ERRor?: {exc}")
            return

        if err.startswith("0") or "No error" in err or "No events" in err:
            break


def configure_spectrum(inst):
    print("\n============================================================")
    print("Configure Spectrum measurement")
    print("============================================================")

    write(inst, "*CLS")

    # Stop any running acquisition.
    try_write(inst, "ABORt")

    # Open/select Spectrum view.
    try_write(inst, "DISPlay:GENeral:MEASview:NEW SPECtrum")
    time.sleep(1.0)

    # Main spectrum settings.
    write(inst, f"SENSe:SPECtrum:FREQuency:CENTer {CENTER_HZ}")
    write(inst, f"SENSe:SPECtrum:FREQuency:SPAN {SPAN_HZ}")
    write(inst, f"SENSe:SPECtrum:BANDwidth:RESolution {RBW_HZ}")

    # Unit and display settings.
    try_write(inst, "UNIT:POWer DBM")
    try_write(inst, f"DISPlay:SPECtrum:Y:RLEVel {REFERENCE_LEVEL_DBM}")

    # Single acquisition mode.
    write(inst, "INITiate:CONTinuous OFF")

    wait_opc(inst)

    print("\nReadback:")
    try_query(inst, "SENSe:SPECtrum:FREQuency:CENTer?")
    try_query(inst, "SENSe:SPECtrum:FREQuency:SPAN?")
    try_query(inst, "SENSe:SPECtrum:BANDwidth:RESolution?")
    try_query(inst, "INITiate:CONTinuous?")


def configure_internal_trigger(inst):
    print("\n============================================================")
    print("Configure internal/free-run trigger")
    print("============================================================")

    write(inst, "*CLS")
    try_write(inst, "ABORt")

    # OFF/0 = Free Run, ON/1 = Triggered.
    write(inst, "TRIGger:SEQuence:STATus OFF")

    print("\nTrigger readback:")
    try_query(inst, "TRIGger:SEQuence:STATus?")

    drain_errors(inst)


def configure_external_trigger(inst):
    print("\n============================================================")
    print("Configure external TTL trigger")
    print("============================================================")

    write(inst, "*CLS")
    try_write(inst, "ABORt")

    # Single acquisition mode.
    write(inst, "INITiate:CONTinuous OFF")

    # ON/1 = Triggered mode.
    write(inst, "TRIGger:SEQuence:STATus ON")

    # Select trigger source.
    write(inst, f"TRIGger:SEQuence:EVENt:SOURce {TRIGGER_SOURCE}")

    if TRIGGER_SOURCE == "EXTFront":
        write(
            inst, f"TRIGger:SEQuence:EVENt:EXTFront:IMPedance {TRIGGER_IMPEDANCE}")
        write(inst, f"TRIGger:SEQuence:EVENt:EXTFront:LEVel {TRIGGER_LEVEL_V}")
        write(inst, f"TRIGger:SEQuence:EVENt:EXTFront:SLOPe {TRIGGER_SLOPE}")

    elif TRIGGER_SOURCE == "EXTRear":
        write(inst, f"TRIGger:SEQuence:EVENt:EXTRear:SLOPe {TRIGGER_SLOPE}")

    else:
        raise ValueError("TRIGGER_SOURCE must be 'EXTFront' or 'EXTRear'.")

    print("\nTrigger readback:")
    try_query(inst, "TRIGger:SEQuence:STATus?")
    try_query(inst, "TRIGger:SEQuence:EVENt:SOURce?")

    if TRIGGER_SOURCE == "EXTFront":
        try_query(inst, "TRIGger:SEQuence:EVENt:EXTFront:IMPedance?")
        try_query(inst, "TRIGger:SEQuence:EVENt:EXTFront:LEVel?")
        try_query(inst, "TRIGger:SEQuence:EVENt:EXTFront:SLOPe?")
    elif TRIGGER_SOURCE == "EXTRear":
        try_query(inst, "TRIGger:SEQuence:EVENt:EXTRear:SLOPe?")

    drain_errors(inst)


def acquire_once(inst, trace_index: int):
    print("\n============================================================")
    print(f"Acquire trace {trace_index}")
    print("============================================================")

    if TRIGGER_MODE.lower() == "external":
        print("Arming acquisition. Send external TTL trigger now...")

        old_timeout = inst.timeout
        inst.timeout = TRIGGER_TIMEOUT_MS

        try:
            write(inst, "INITiate:IMMediate")
            wait_opc(inst, timeout_ms=TRIGGER_TIMEOUT_MS)
        finally:
            inst.timeout = old_timeout

    else:
        write(inst, "INITiate:IMMediate")
        wait_opc(inst, timeout_ms=120_000)

    print("Acquisition complete.")


def fetch_spectrum_trace(inst) -> np.ndarray:
    print("\nFetch Spectrum Trace 1")

    cmd = "FETCh:SPECtrum:TRACe1?"

    old_timeout = inst.timeout
    inst.timeout = 120_000

    try:
        # Try binary float32 block first.
        print(f">> {cmd}  [binary float32 attempt]")
        y = inst.query_binary_values(
            cmd,
            datatype="f",
            is_big_endian=False,
            container=np.array,
        )
        y = np.asarray(y, dtype=float)
        print(f"<< binary trace, N = {len(y)}")
        return y

    except Exception as exc:
        print(f"[Warning] Binary fetch failed: {exc}")
        print("[Fallback] Trying ASCII fetch...")

        txt = query(inst, cmd)

        cleaned = (
            txt.replace("{", "")
               .replace("}", "")
               .replace(";", ",")
               .replace("\n", "")
        )

        vals = []
        for token in cleaned.split(","):
            token = token.strip()
            if not token:
                continue
            try:
                vals.append(float(token))
            except ValueError:
                pass

        y = np.asarray(vals, dtype=float)
        print(f"<< ASCII trace, N = {len(y)}")
        return y

    finally:
        inst.timeout = old_timeout


def make_frequency_axis(n_points: int) -> np.ndarray:
    start_hz = CENTER_HZ - SPAN_HZ / 2
    stop_hz = CENTER_HZ + SPAN_HZ / 2
    return np.linspace(start_hz, stop_hz, n_points)


def save_trace_csv(path: Path, f_hz: np.ndarray, p_dbm: np.ndarray):
    df = pd.DataFrame(
        {
            "Frequency_Hz": f_hz,
            "Power_dBm": p_dbm,
        }
    )
    df.to_csv(path, index=False)

    print(f"\nSaved CSV: {path}")
    print(
        f"N = {len(df)} | "
        f"start = {df['Frequency_Hz'].iloc[0]/1e9:.9f} GHz | "
        f"stop = {df['Frequency_Hz'].iloc[-1]/1e9:.9f} GHz | "
        f"df_med = {np.median(np.diff(f_hz)):.3f} Hz | "
        f"max = {np.nanmax(p_dbm):+.3f} dBm"
    )


def should_continue(trace_index: int) -> bool:
    if MAX_TRACES is None:
        return True
    return trace_index <= MAX_TRACES


# ============================================================
# Main
# ============================================================

def main():
    if TRIGGER_MODE.lower() not in {"internal", "external"}:
        raise ValueError('TRIGGER_MODE must be "internal" or "external".')

    out_dir = make_output_dir()

    print("\n============================================================")
    print("RSA6114A acquisition script")
    print("============================================================")
    print(f"IP address:       {IP_ADDRESS}")
    print(f"Center frequency: {CENTER_HZ/1e9:.9f} GHz")
    print(f"Span:             {SPAN_HZ/1e6:.3f} MHz")
    print(f"Start:            {(CENTER_HZ - SPAN_HZ/2)/1e9:.9f} GHz")
    print(f"Stop:             {(CENTER_HZ + SPAN_HZ/2)/1e9:.9f} GHz")
    print(f"RBW:              {RBW_HZ:.3f} Hz")
    print(f"Trigger mode:     {TRIGGER_MODE}")
    print(
        f"Max traces:       {'infinite' if MAX_TRACES is None else MAX_TRACES}")
    print(f"Output directory: {out_dir}")
    print("============================================================\n")

    rm = None
    inst = None

    try:
        rm, inst = open_instrument(IP_ADDRESS)

        print("\n============================================================")
        print("Basic instrument queries")
        print("============================================================")
        try_query(inst, "*IDN?")
        try_query(inst, "*OPT?")

        configure_spectrum(inst)

        if TRIGGER_MODE.lower() == "external":
            configure_external_trigger(inst)
        else:
            configure_internal_trigger(inst)

        trace_index = 1

        while should_continue(trace_index):
            try:
                acquire_once(inst, trace_index)

                p_dbm = fetch_spectrum_trace(inst)

                if len(p_dbm) == 0:
                    raise RuntimeError("Fetched trace has zero points.")

                f_hz = make_frequency_axis(len(p_dbm))

                out_csv = make_output_csv_path(out_dir, trace_index)
                save_trace_csv(out_csv, f_hz, p_dbm)

                trace_index += 1

                if TRACE_DELAY_S > 0:
                    time.sleep(TRACE_DELAY_S)

            except KeyboardInterrupt:
                print("\nKeyboardInterrupt received. Stopping acquisition loop.")
                break

            except Exception as exc:
                print(f"\n[Error] Trace {trace_index} failed:")
                print(exc)
                drain_errors(inst)
                raise

        print("\nAcquisition loop finished.")

        drain_errors(inst)

    finally:
        if inst is not None:
            try:
                try_write(inst, "ABORt")
            except Exception:
                pass
            inst.close()

        if rm is not None:
            rm.close()


if __name__ == "__main__":
    main()
