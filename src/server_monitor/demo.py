from __future__ import annotations

import math
import threading
import time
from datetime import datetime

from PySide6.QtCore import QThread, Signal

from .models import GpuMetrics, GpuProcessMetrics, MonitorSnapshot, SystemMetrics


class DemoMonitorWorker(QThread):
    connected = Signal(str)
    snapshot_ready = Signal(object)
    status_changed = Signal(str, str)
    refresh_warning = Signal(str)
    connection_lost = Signal(str, int)
    connection_recovered = Signal()
    fatal_error = Signal(str)

    def __init__(self, refresh_interval: int = 2, parent: object | None = None) -> None:
        super().__init__(parent)
        self._interval = max(1, int(refresh_interval))
        self._interval_lock = threading.Lock()
        self._stop_event = threading.Event()
        self._wait_condition = threading.Condition()
        self._wake_version = 0
        self._tick = 0

    def set_interval(self, seconds: int) -> None:
        with self._interval_lock:
            self._interval = max(1, int(seconds))
        self._signal_wake()

    def force_refresh(self) -> None:
        self._signal_wake()

    def request_stop(self) -> None:
        self._stop_event.set()
        self._signal_wake()

    def _signal_wake(self) -> None:
        with self._wait_condition:
            self._wake_version += 1
            self._wait_condition.notify_all()

    def run(self) -> None:
        self.connected.emit("demo@lab-gpu-01:22")
        while not self._stop_event.is_set():
            self.status_changed.emit("refreshing", "正在刷新…")
            self.snapshot_ready.emit(self._snapshot())
            self.status_changed.emit("connected", "演示数据")
            with self._interval_lock:
                interval = self._interval
            with self._wait_condition:
                start_version = self._wake_version
                deadline = time.monotonic() + interval
                while not self._stop_event.is_set() and self._wake_version == start_version:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        break
                    self._wait_condition.wait(remaining)

    def _snapshot(self) -> MonitorSnapshot:
        self._tick += 1
        wave = (math.sin(self._tick / 2.5) + 1) / 2
        return MonitorSnapshot(
            system=SystemMetrics(
                cpu_percent=22 + wave * 31,
                memory_total_mib=257_800,
                memory_used_mib=141_200 + wave * 8_000,
                memory_available_mib=116_600 - wave * 8_000,
                memory_free_mib=18_400,
            ),
            gpus=(
                GpuMetrics(0, "GPU-DEMO-0", "NVIDIA A100 80GB", 92.0, 62_410, 81_920, 71.0),
                GpuMetrics(1, "GPU-DEMO-1", "NVIDIA A100 80GB", 37.0 + wave * 15, 31_280, 81_920, 58.0),
                GpuMetrics(2, "GPU-DEMO-2", "NVIDIA A100 80GB", 0.0, 8, 81_920, 36.0),
                GpuMetrics(3, "GPU-DEMO-3", "NVIDIA A100 80GB", 74.0, 48_756, 81_920, 65.0),
            ),
            processes=(
                GpuProcessMetrics(
                    0, "GPU-DEMO-0", 18742, "alice",
                    "python train.py --config configs/llm.yaml", 58_940, 91.0, 93_784,
                ),
                GpuProcessMetrics(
                    0, "GPU-DEMO-0", 19211, "bob",
                    "python evaluate.py --checkpoint latest", 3_470, 4.0, 4_382,
                ),
                GpuProcessMetrics(
                    1, "GPU-DEMO-1", 20318, "chen",
                    "python finetune.py --model llama", 31_280, 44.0, 28_115,
                ),
                GpuProcessMetrics(
                    3, "GPU-DEMO-3", 16807, "diana",
                    "python3 inference_server.py --port 8080", 48_756, 73.0, 182_006,
                ),
            ),
            captured_at=datetime.now(),
        )
