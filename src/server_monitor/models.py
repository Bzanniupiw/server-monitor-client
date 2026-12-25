from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal


AuthMethod = Literal["password", "key"]


@dataclass(frozen=True, slots=True)
class ConnectionCredentials:
    host: str
    port: int
    username: str
    auth_method: AuthMethod
    password: str = field(default="", repr=False)
    private_key_path: str = ""
    passphrase: str = field(default="", repr=False)
    timeout_seconds: float = 12.0

    @property
    def endpoint(self) -> str:
        return f"{self.username}@{self.host}:{self.port}"


@dataclass(frozen=True, slots=True)
class CpuTimes:
    total: int
    idle: int


@dataclass(frozen=True, slots=True)
class SystemMetrics:
    cpu_percent: float
    memory_total_mib: float
    memory_used_mib: float
    memory_available_mib: float
    memory_free_mib: float

    @property
    def memory_percent(self) -> float:
        if self.memory_total_mib <= 0:
            return 0.0
        return max(0.0, min(100.0, self.memory_used_mib / self.memory_total_mib * 100.0))


@dataclass(frozen=True, slots=True)
class GpuMetrics:
    index: int
    uuid: str
    name: str
    utilization_percent: float | None
    memory_used_mib: float | None
    memory_total_mib: float | None
    temperature_c: float | None

    @property
    def memory_percent(self) -> float | None:
        if self.memory_used_mib is None or self.memory_total_mib is None:
            return None
        if self.memory_total_mib <= 0:
            return 0.0
        return max(0.0, min(100.0, self.memory_used_mib / self.memory_total_mib * 100.0))


@dataclass(frozen=True, slots=True)
class GpuProcessMetrics:
    gpu_index: int
    gpu_uuid: str
    pid: int
    user: str
    command: str
    vram_used_mib: float | None
    gpu_utilization_percent: float | None
    uptime_seconds: int | None


@dataclass(frozen=True, slots=True)
class MonitorSnapshot:
    system: SystemMetrics
    gpus: tuple[GpuMetrics, ...]
    processes: tuple[GpuProcessMetrics, ...]
    captured_at: datetime = field(default_factory=datetime.now)
    warnings: tuple[str, ...] = ()
