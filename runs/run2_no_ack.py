"""Run 2: a command without ACK (T7), recovery after the device returns, and the real DHT11.

Precondition: the D1 mini runs the sensor build (DHT11 on D2); processor/archive.db holds run 1.

1. The device is held in reset through the RTS line of its USB-UART. The broker notices the lost
   connection after 1.5 × keepalive and publishes the device's Last Will: status offline.
2. While the device is away, archive-tester sends readings of 68 %RH (source "simulated") every
   10 s. After 5 minutes the rule issues dehumidifier_on; nobody answers, so after the 10 s TTL
   the command becomes "unknown", never "applied" (T7).
3. The device is released. It boots with the dehumidifier off and reports online; the processor
   sees that this differs from the rule and sends dehumidifier_on again, now acknowledged.
4. The real DHT11 readings (room air, below 55 %RH) then turn the dehumidifier off. The run ends
   after a few more minutes of real readings and saves API snapshots.

Usage: python runs/run2_no_ack.py
"""
import queue
import sys
import time
from datetime import datetime, timezone

from run_lib import REPOSITORY, DeviceMonitor, Run

sys.path.insert(0, str(REPOSITORY / "tools"))
from inject_faults import connect_tester, disconnect, publish_reading, valid_reading  # noqa: E402

HUMID_VALUE = 68.0
INJECT_PERIOD_S = 10
HUMID_READINGS = 32           # 310 s of readings: the rule needs 300 s above 65 %RH
WAIT_AFTER_COMMAND_S = 15     # longer than the 10 s command TTL
LWT_TIMEOUT_S = 90            # 1.5 × 30 s keepalive plus margin
SENSOR_READINGS = 18          # three minutes of real readings after the device returns
SETTLE_S = 5


def main() -> None:
    run = Run("run2_no_ack")
    readings: queue.Queue[int] = queue.Queue()
    device = DeviceMonitor(run, readings.put)
    try:
        run.start_api()
        device.hold_in_reset(True)
        run.note("device held in reset")
        run.start_processor()
        run.wait_for_processor_log("state=offline", LWT_TIMEOUT_S)
        run.note("broker published the Last Will: device offline")

        send_humid_readings(run)
        time.sleep(WAIT_AFTER_COMMAND_S)

        device.start_reading()
        device.hold_in_reset(False)
        run.note("device released")
        for _ in range(SENSOR_READINGS):
            readings.get()
        time.sleep(SETTLE_S)
        run.snapshot_api()
    finally:
        device.close()
        run.close()
        run.note("run finished")


def send_humid_readings(run: Run) -> None:
    tester = connect_tester()
    try:
        for number in range(1, HUMID_READINGS + 1):
            payload = {**valid_reading(datetime.now(timezone.utc)), "value": HUMID_VALUE}
            acknowledged = publish_reading(tester, payload)
            run.note(f"tester reading {number}/{HUMID_READINGS}: {HUMID_VALUE} %RH "
                     f"{'PUBACK' if acknowledged else 'no PUBACK'}")
            time.sleep(INJECT_PERIOD_S)
    finally:
        disconnect(tester)


if __name__ == "__main__":
    main()
