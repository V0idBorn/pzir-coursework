"""Shared parts of the recorded end-to-end runs: processes, the device's serial log, API snapshots.

Every run writes into runs/out/<run name>/: device.log (Serial of the D1 mini), processor.log,
api.log, tools.log (fault injection output) and JSON snapshots of the API at the end. The Wi-Fi
network name and the LAN address are masked in device.log.
"""
import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.request
from collections.abc import Callable
from pathlib import Path

import serial

REPOSITORY = Path(__file__).resolve().parent.parent
PROCESSOR_DIR = REPOSITORY / "processor"
PYTHON = sys.executable
SERIAL_PORT = "COM6"
SERIAL_BAUD = 115200
API_URL = "http://127.0.0.1:8080"
CONNECT_TIMEOUT_S = 20
HTTP_TIMEOUT_S = 5
TELEMETRY_LINE = re.compile(r"telemetry seq=(\d+) \S+ %RH event=\S+ published$")
LAN_ADDRESS = re.compile(r"ip \d+\.\d+\.\d+\.\d+")


def wifi_ssid() -> str:
    header = (REPOSITORY / "firmware" / "archive_node" / "wifi_secrets.h").read_text(encoding="utf-8")
    return re.search(r'#define WIFI_SSID "([^"]*)"', header).group(1)


class Run:
    """Owns the output folder and the processes of one recorded run."""

    def __init__(self, name: str):
        self.out = REPOSITORY / "runs" / "out" / name
        self.out.mkdir(parents=True, exist_ok=True)
        self._processor: subprocess.Popen | None = None
        self._api: subprocess.Popen | None = None
        self._processor_starts = 0
        self._processor_log_offset = 0

    def note(self, text: str) -> None:
        line = f"{time.strftime('%H:%M:%S', time.gmtime())}Z run: {text}"
        print(line, flush=True)
        with open(self.out / "run.log", "a", encoding="utf-8") as log:
            log.write(line + "\n")

    def start_api(self) -> None:
        self._api = self._spawn("api.py", "api.log", "a")

    def start_processor(self) -> None:
        self._processor_starts += 1
        log_file = self.out / "processor.log"
        self._processor_log_offset = log_file.stat().st_size if log_file.exists() else 0
        self._processor = self._spawn("processor.py", "processor.log", "a")
        self.wait_for_processor_log("connected; subscribed", CONNECT_TIMEOUT_S)
        self.note(f"processor started (start #{self._processor_starts}) and subscribed")

    def stop_processor(self) -> None:
        self._processor.terminate()
        self._processor.wait()
        self.note("processor stopped")

    def inject(self, *cases: str) -> None:
        with open(self.out / "tools.log", "a", encoding="utf-8") as log:
            log.write(f"$ python tools/inject_faults.py {' '.join(cases)}\n")
            log.flush()
            subprocess.run([PYTHON, "-X", "utf8", str(REPOSITORY / "tools" / "inject_faults.py"), *cases],
                           stdout=log, stderr=subprocess.STDOUT, check=True, timeout=60)
        self.note(f"injected {', '.join(cases)}")

    def snapshot_api(self, device: str = "archive-01") -> None:
        for name, path in {"state": f"/api/devices/{device}/state",
                           "events": f"/api/devices/{device}/events?limit=100",
                           "commands": f"/api/devices/{device}/commands?limit=100",
                           "rejections": "/api/rejections?limit=100"}.items():
            with urllib.request.urlopen(API_URL + path, timeout=HTTP_TIMEOUT_S) as response:
                body = json.loads(response.read())
            (self.out / f"api_{name}.json").write_text(json.dumps(body, indent=2, ensure_ascii=False),
                                                     encoding="utf-8")
        self.note("API snapshots saved")

    def close(self) -> None:
        for process in (self._processor, self._api):
            if process and process.poll() is None:
                process.terminate()
                process.wait()

    def _spawn(self, script: str, log_name: str, mode: str) -> subprocess.Popen:
        log = open(self.out / log_name, mode, encoding="utf-8")
        environment = {"PYTHONUNBUFFERED": "1", "PYTHONDONTWRITEBYTECODE": "1"}
        return subprocess.Popen([PYTHON, "-X", "utf8", script], cwd=PROCESSOR_DIR, stdout=log,
                                stderr=subprocess.STDOUT, env={**os.environ, **environment})

    def wait_for_processor_log(self, marker: str, timeout_s: float) -> None:
        """Waits until the current processor process logs a line containing `marker`."""
        log_file = self.out / "processor.log"
        deadline = time.time() + timeout_s
        while time.time() < deadline:
            if log_file.exists():
                with open(log_file, encoding="utf-8") as log:
                    log.seek(self._processor_log_offset)
                    if marker in log.read():
                        return
            time.sleep(0.2)
        raise TimeoutError(f"'{marker}' did not appear in {log_file} within {timeout_s} s")


class DeviceMonitor:
    """Reads the device's Serial in a thread, writes it to device.log and reports telemetry seq."""

    def __init__(self, run: Run, on_telemetry: Callable[[int], None]):
        self._run = run
        self._on_telemetry = on_telemetry
        self._ssid = wifi_ssid()
        self._port = serial.Serial(SERIAL_PORT, SERIAL_BAUD, timeout=0.1)
        self._port.dtr = False
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._read, daemon=True)
        self.last_seq = 0

    def start_reading(self) -> None:
        self._thread.start()

    def start_with_reset(self) -> None:
        self.start_reading()
        self.hold_in_reset(True)
        time.sleep(0.1)
        self.hold_in_reset(False)
        self._run.note("device reset")

    def hold_in_reset(self, held: bool) -> None:
        self._port.rts = held

    def close(self) -> None:
        self._stop.set()
        if self._thread.is_alive():
            self._thread.join()
        self._port.close()

    def _read(self) -> None:
        with open(self._run.out / "device.log", "a", encoding="utf-8") as log:
            while not self._stop.is_set():
                raw = self._port.readline()
                if not raw:
                    continue
                line = raw.decode("utf-8", "replace").rstrip()
                if not line.startswith("["):
                    continue  # boot-loader output at another baud rate
                line = LAN_ADDRESS.sub("ip <lan>", line.replace(self._ssid, "<ssid>"))
                log.write(line + "\n")
                log.flush()
                match = TELEMETRY_LINE.search(line)
                if match:
                    self.last_seq = int(match.group(1))
                    self._on_telemetry(self.last_seq)
