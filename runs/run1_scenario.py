"""Run 1: the reproducible variant 12 scenario through EMQX Cloud, with live checks T1–T6, T9, T10.

Precondition: the D1 mini runs the scenario build (-DHUMIDITY_SOURCE_SIMULATED=1) and
processor/archive.db does not exist. The run resets the device so the scenario starts from its
first sample, then reacts to the telemetry sequence numbers in the device log:

  seq 6        the device sends this reading twice                  → T4 duplicate stored once
  seq 15       tester sends a text value and a wrong unit           → T5 rejected
               tester sends device_id archive-02 on archive-01      → T6 rejected
  seq 22       tester sends a 10-minute-old reading of 80 %RH       → T9 stored as late, ignored
  seq 18–27    90 s above 65 %RH, then exactly 65.0 %RH             → T2 no command
  seq 50       processor restarted in the middle of the humid run   → T10 run continues
  seq 68       5 min above 65 %RH since the gap                     → T1 dehumidifier_on + ACK
  seq 97–98    exactly 55.0 %RH                                     → T3 stays on
  seq 99       54 %RH                                               → T3 dehumidifier_off + ACK

The run ends after seq 106 (about 18.5 minutes) and saves API snapshots.

Usage: python runs/run1_scenario.py
"""
import queue
import time

from run_lib import DeviceMonitor, Run

FAULT_SEQ = 15
STALE_SEQ = 22
RESTART_SEQ = 50
LAST_SEQ = 106
SETTLE_S = 5


def main() -> None:
    run = Run("run1_scenario")
    readings: queue.Queue[int] = queue.Queue()
    device = DeviceMonitor(run, readings.put)
    try:
        run.start_api()
        run.start_processor()
        device.start_with_reset()
        follow_scenario(run, readings)
        time.sleep(SETTLE_S)
        run.snapshot_api()
    finally:
        device.close()
        run.close()
        run.note("run finished")


def follow_scenario(run: Run, readings: "queue.Queue[int]") -> None:
    while True:
        seq = readings.get()
        if seq == FAULT_SEQ:
            run.inject("t5", "t6")
        elif seq == STALE_SEQ:
            run.inject("t9")
        elif seq == RESTART_SEQ:
            run.stop_processor()
            run.start_processor()
        elif seq >= LAST_SEQ:
            return


if __name__ == "__main__":
    main()
