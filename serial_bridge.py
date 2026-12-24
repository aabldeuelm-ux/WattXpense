#!/usr/bin/env python3
"""WattXpense USB serial bridge - plug-and-play, no Wi-Fi needed.

Plug the ESP32 in via USB; this script auto-detects the serial port,
reads JSON telemetry lines from the firmware, posts them to the backend
with the device token, polls the backend for relay commands, forwards
them over serial, and forwards the firmware's relay acks back.

Usage:
    python3 serial_bridge.py --token wxdev_...            # local backend
    python3 serial_bridge.py --token wxdev_... --api https://wattxpense.vercel.app
    WATTXPENSE_DEVICE_TOKEN=wxdev_... python3 serial_bridge.py
    python3 serial_bridge.py --token wxdev_... --port /dev/cu.usbserial-110
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import platform
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

BAUD = 115200
PORT_PATTERNS = [
    "/dev/cu.usbserial*", "/dev/cu.SLAB_USBtoUART*", "/dev/cu.wchusbserial*",
    "/dev/cu.usbmodem*", "/dev/ttyUSB*", "/dev/ttyACM*",
]


def log(msg: str) -> None:
    print(f"[bridge] {msg}", flush=True)


def find_ports() -> list[str]:
    ports: list[str] = []
    for pattern in PORT_PATTERNS:
        ports.extend(sorted(glob.glob(pattern)))
    if platform.system() == "Windows":
        try:
            from serial.tools import list_ports  # type: ignore
            ports.extend(p.device for p in list_ports.comports())
        except Exception:
            ports.extend(f"COM{i}" for i in range(1, 21))
    return ports


# ---- pure helpers (unit-tested with a fake serial stream) -------------------

def parse_line(raw: str) -> dict | None:
    """Parse one serial line; return dict for JSON objects, else None."""
    raw = raw.strip()
    if not raw.startswith("{"):
        return None
    try:
        obj = json.loads(raw)
    except json.JSONDecodeError:
        return None
    return obj if isinstance(obj, dict) else None


def telemetry_payload(msg: dict, now: datetime | None = None) -> dict:
    """Convert a firmware telemetry line to the backend batch payload."""
    ts = msg.get("ts") or (now or datetime.now(timezone.utc)).isoformat()
    reading = {
        "ts": ts,
        "device_id": msg.get("device_id"),
        "current": msg.get("current_a", msg.get("current")),
        "voltage": msg.get("voltage_v", msg.get("voltage")),
        "power_w": msg.get("power_w"),
        "sensor_status": "ok",
        "measurement_status": "usb serial bridge",
        "simulated": False,
    }
    return {"readings": [{k: v for k, v in reading.items() if v is not None}]}


def relay_command_line(state: str) -> bytes:
    """Format a relay command for the firmware. state: 'on' | 'off'."""
    if state not in ("on", "off"):
        raise ValueError(f"bad relay state {state!r}")
    return (json.dumps({"type": "relay", "state": state}) + "\n").encode()


# ---- backend client ----------------------------------------------------------

class Backend:
    def __init__(self, api: str, token: str) -> None:
        self.api = api.rstrip("/")
        self.token = token

    def call(self, method: str, path: str, payload: dict | None = None):
        data = json.dumps(payload).encode() if payload is not None else None
        req = urllib.request.Request(
            self.api + path, data=data, method=method,
            headers={"Content-Type": "application/json",
                     "Authorization": f"Bearer {self.token}"})
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                return resp.status, json.loads(resp.read().decode() or "{}")
        except urllib.error.HTTPError as exc:
            try:
                return exc.code, json.loads(exc.read().decode() or "{}")
            except Exception:
                return exc.code, {}
        except OSError as exc:
            return 0, {"detail": str(exc)}

    def post_telemetry(self, msg: dict):
        return self.call("POST", "/api/device/telemetry", telemetry_payload(msg))

    def relay_state(self) -> str | None:
        status, body = self.call("GET", "/api/device/relay")
        if status == 200:
            return body.get("relay", {}).get("relay_state")
        return None

    def post_ack(self, state: str):
        return self.call("POST", "/api/device/relay/ack",
                         {"state": state, "note": "usb serial bridge"})


# ---- bridge loop -------------------------------------------------------------

def handle_message(msg: dict, backend: Backend) -> None:
    kind = msg.get("type")
    if kind == "telemetry":
        status, body = backend.post_telemetry(msg)
        log(f"reading {msg.get('device_id')} {msg.get('current_a')}A "
            f"{msg.get('voltage_v')}V {msg.get('power_w')}W -> API {status} "
            f"stored={body.get('stored', body.get('accepted', '?'))}")
    elif kind == "relay_ack":
        state = msg.get("state")
        if state in ("on", "off", "unknown", "error"):
            status, _ = backend.post_ack(state)
            log(f"relay ack '{state}' -> API {status}")
    elif kind == "hello":
        log(f"*** ESP32 online over USB: {msg.get('device_id')} ***")


def relay_poller(ser, backend: Backend, stop: threading.Event) -> None:
    sent: str | None = None
    while not stop.wait(2.0):
        state = backend.relay_state()
        if state in ("pending_on", "pending_off") and state != sent:
            target = "on" if state == "pending_on" else "off"
            ser.write(relay_command_line(target))
            sent = state
            log(f"relay command -> ESP32: {target}")
        elif state in ("on", "off", "unknown", "error"):
            sent = None


def run(port: str | None, backend: Backend) -> int:
    try:
        import serial  # type: ignore
    except ImportError:
        log("pyserial missing. Install:  python3 -m pip install pyserial")
        return 2
    log(f"backend {backend.api} - waiting for ESP32 on USB ...")
    while True:
        candidates = [port] if port else find_ports()
        opened = None
        for cand in candidates:
            try:
                opened = serial.Serial(cand, BAUD, timeout=1)
                log(f"*** ESP32 plugged in: {cand} ***")
                break
            except Exception:
                continue
        if opened is None:
            time.sleep(2)
            continue
        stop = threading.Event()
        poller = threading.Thread(target=relay_poller,
                                  args=(opened, backend, stop), daemon=True)
        poller.start()
        try:
            while True:
                line = opened.readline()
                if not line:
                    continue
                msg = parse_line(line.decode(errors="replace"))
                if msg:
                    handle_message(msg, backend)
        except Exception as exc:  # unplugged etc.
            log(f"serial disconnected ({exc}) - waiting for re-plug ...")
        finally:
            stop.set()
            try:
                opened.close()
            except Exception:
                pass
        if port:
            time.sleep(2)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api", default=os.environ.get(
        "WATTXPENSE_API", "http://127.0.0.1:8011"))
    parser.add_argument("--token", default=os.environ.get("WATTXPENSE_DEVICE_TOKEN"))
    parser.add_argument("--port", default=None, help="serial port (auto-detect if omitted)")
    args = parser.parse_args()
    if not args.token:
        log("device token required: --token wxdev_... or env WATTXPENSE_DEVICE_TOKEN")
        log("register the device in the dashboard (Devices -> Register a device, "
            "id esp32-main-01, tick relay) to get it")
        return 2
    try:
        return run(args.port, Backend(args.api, args.token))
    except KeyboardInterrupt:
        log("stopped")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
