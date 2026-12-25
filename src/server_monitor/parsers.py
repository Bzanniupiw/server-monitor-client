from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass

from .models import CpuTimes, GpuMetrics


_NUMBER_RE = re.compile(
    r"^\s*([-+]?\d+(?:\.\d+)?)\s*(?:%|mib|gib|kib|mb|gb|kb|°?c)?\s*$",
    re.IGNORECASE,
)
_MISSING_MARKERS = {"n/a", "[n/a]", "na", "-", "[not supported]", "not supported"}
_PS_RE = re.compile(r"^\s*(\d+)\s+(\S+)\s+(\d+|-)\s*(.*)$")


def parse_optional_number(value: str) -> float | None:
    cleaned = value.strip()
    if not cleaned or cleaned.lower() in _MISSING_MARKERS:
        return None
    match = _NUMBER_RE.match(cleaned)
    return float(match.group(1)) if match else None


def parse_cpu_times(text: str) -> CpuTimes:
    line = next((line for line in text.splitlines() if line.startswith("cpu ")), "")
    if not line:
        raise ValueError("/proc/stat 中没有找到 CPU 汇总行")
    values = [int(value) for value in line.split()[1:]]
    if len(values) < 4:
        raise ValueError("/proc/stat 的 CPU 汇总行字段不足")
    # guest/guest_nice 已包含在 user/nice 中，不能重复计入总时间。
    total = sum(values[:8])
    idle = values[3] + (values[4] if len(values) > 4 else 0)
    return CpuTimes(total=total, idle=idle)


class CpuUsageTracker:
    def __init__(self) -> None:
        self._previous: CpuTimes | None = None

    def update(self, current: CpuTimes) -> float | None:
        previous = self._previous
        self._previous = current
        if previous is None:
            return None
        total_delta = current.total - previous.total
        idle_delta = current.idle - previous.idle
        if total_delta <= 0:
            return None
        return max(0.0, min(100.0, (1.0 - idle_delta / total_delta) * 100.0))


def parse_meminfo(text: str) -> dict[str, int]:
    values: dict[str, int] = {}
    for line in text.splitlines():
        if ":" not in line:
            continue
        key, raw_value = line.split(":", 1)
        match = re.search(r"\d+", raw_value)
        if match:
            values[key] = int(match.group(0))
    if "MemTotal" not in values:
        raise ValueError("/proc/meminfo 中没有 MemTotal")
    return values


def memory_values_mib(values_kib: dict[str, int]) -> tuple[float, float, float, float]:
    total = values_kib["MemTotal"]
    free = values_kib.get("MemFree", 0)
    if "MemAvailable" in values_kib:
        available = values_kib["MemAvailable"]
    else:
        available = (
            free
            + values_kib.get("Buffers", 0)
            + values_kib.get("Cached", 0)
            + values_kib.get("SReclaimable", 0)
            - values_kib.get("Shmem", 0)
        )
    available = max(0, min(total, available))
    used = max(0, total - available)
    return tuple(value / 1024.0 for value in (total, used, available, free))  # type: ignore[return-value]


def _csv_rows(text: str) -> list[list[str]]:
    rows: list[list[str]] = []
    for row in csv.reader(io.StringIO(text), skipinitialspace=True):
        cleaned = [cell.strip() for cell in row]
        if cleaned and any(cleaned) and not cleaned[0].lower().startswith("no running"):
            rows.append(cleaned)
    return rows


def parse_gpu_query_with_stats(text: str) -> tuple[list[GpuMetrics], int]:
    gpus: list[GpuMetrics] = []
    skipped = 0
    for row in _csv_rows(text):
        if len(row) < 7:
            skipped += 1
            continue
        try:
            index = int(row[0])
        except ValueError:
            skipped += 1
            continue
        gpus.append(
            GpuMetrics(
                index=index,
                uuid=row[1],
                name=row[2],
                utilization_percent=parse_optional_number(row[3]),
                memory_used_mib=parse_optional_number(row[4]),
                memory_total_mib=parse_optional_number(row[5]),
                temperature_c=parse_optional_number(row[6]),
            )
        )
    return gpus, skipped


def parse_gpu_query(text: str) -> list[GpuMetrics]:
    gpus, _ = parse_gpu_query_with_stats(text)
    return gpus


@dataclass(frozen=True, slots=True)
class RawGpuProcess:
    gpu_uuid: str
    pid: int
    process_name: str
    vram_used_mib: float | None


def parse_compute_apps_with_stats(text: str) -> tuple[list[RawGpuProcess], int]:
    processes: list[RawGpuProcess] = []
    skipped = 0
    for row in _csv_rows(text):
        if len(row) < 4:
            skipped += 1
            continue
        try:
            pid = int(row[1])
        except ValueError:
            skipped += 1
            continue
        if pid <= 0:
            skipped += 1
            continue
        processes.append(
            RawGpuProcess(
                gpu_uuid=row[0],
                pid=pid,
                process_name=row[2],
                vram_used_mib=parse_optional_number(row[3]),
            )
        )
    return processes, skipped


def parse_compute_apps(text: str) -> list[RawGpuProcess]:
    processes, _ = parse_compute_apps_with_stats(text)
    return processes


def parse_pmon(text: str) -> dict[tuple[int, int], float | None]:
    """Return sampled SM utilization keyed by (GPU index, PID)."""
    utilization: dict[tuple[int, int], float | None] = {}
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        parts = stripped.split()
        if len(parts) < 4:
            continue
        try:
            gpu_index = int(parts[0])
            pid = int(parts[1])
        except ValueError:
            continue
        if pid <= 0:
            continue
        key = (gpu_index, pid)
        value = parse_optional_number(parts[3])
        if key in utilization:
            existing = utilization[key]
            if existing is not None and value is None:
                continue
            if existing is not None and value is not None:
                value = max(existing, value)
        utilization[key] = value
    return utilization


@dataclass(frozen=True, slots=True)
class ProcessInfo:
    user: str
    command: str
    uptime_seconds: int | None


def parse_ps_output(text: str) -> dict[int, ProcessInfo]:
    processes: dict[int, ProcessInfo] = {}
    for line in text.splitlines():
        match = _PS_RE.match(line)
        if not match:
            continue
        pid_text, user, elapsed_text, command = match.groups()
        elapsed = int(elapsed_text) if elapsed_text.isdigit() else None
        processes[int(pid_text)] = ProcessInfo(
            user=user,
            command=command.strip(),
            uptime_seconds=elapsed,
        )
    return processes
