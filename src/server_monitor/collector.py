from __future__ import annotations

from datetime import datetime
from typing import Protocol

from .models import GpuProcessMetrics, MonitorSnapshot, SystemMetrics
from .parsers import (
    CpuUsageTracker,
    memory_values_mib,
    parse_compute_apps_with_stats,
    parse_cpu_times,
    parse_gpu_query_with_stats,
    parse_meminfo,
    parse_pmon,
    parse_ps_output,
)
from .ssh_session import CommandResult


SYSTEM_QUERY = "head -n 1 /proc/stat; printf '__SM_MEMINFO__\\n'; cat /proc/meminfo"
CPU_RESAMPLE_QUERY = "sleep 0.2; head -n 1 /proc/stat"
GPU_QUERY = (
    "env LC_ALL=C nvidia-smi "
    "--query-gpu=index,uuid,name,utilization.gpu,memory.used,memory.total,temperature.gpu "
    "--format=csv,noheader,nounits"
)
COMPUTE_APPS_QUERY = (
    "env LC_ALL=C nvidia-smi "
    "--query-compute-apps=gpu_uuid,pid,process_name,used_gpu_memory "
    "--format=csv,noheader,nounits"
)
COMPUTE_APPS_FALLBACK_QUERY = (
    "env LC_ALL=C nvidia-smi "
    "--query-compute-apps=gpu_uuid,pid,process_name,used_memory "
    "--format=csv,noheader,nounits"
)
PMON_QUERY = "env LC_ALL=C nvidia-smi pmon -c 1 -s u"


def _error_detail(result: CommandResult) -> str:
    for stream in (result.stderr, result.stdout):
        lines = [line.strip() for line in stream.splitlines() if line.strip()]
        if lines:
            return lines[-1]
    return ""


class CommandRunner(Protocol):
    def run(self, command: str, timeout: float = 12.0) -> CommandResult: ...


class ServerMetricsCollector:
    def __init__(self, session: CommandRunner) -> None:
        self.session = session
        self._cpu_tracker = CpuUsageTracker()

    def collect(self) -> MonitorSnapshot:
        warnings: list[str] = []
        system = self._collect_system()

        gpu_result = self.session.run(GPU_QUERY)
        if gpu_result.exit_status != 0:
            detail = _error_detail(gpu_result)
            suffix = f"：{detail}" if detail else ""
            warnings.append(f"无法读取 NVIDIA GPU 状态{suffix}")
            return MonitorSnapshot(
                system=system,
                gpus=(),
                processes=(),
                captured_at=datetime.now(),
                warnings=tuple(warnings),
            )

        gpus, gpu_skipped = parse_gpu_query_with_stats(gpu_result.stdout)
        if gpu_skipped:
            if not gpus:
                detail = _error_detail(gpu_result)
                suffix = f"：{detail}" if detail else ""
                warnings.append(f"无法解析 NVIDIA GPU 输出{suffix}")
            else:
                warnings.append(f"已忽略 {gpu_skipped} 条无法解析的 GPU 状态记录。")

        uuid_to_index = {gpu.uuid: gpu.index for gpu in gpus}
        process_result = self.session.run(COMPUTE_APPS_QUERY)
        combined_error = f"{process_result.stderr}\n{process_result.stdout}".lower()
        if process_result.exit_status != 0 and "field" in combined_error:
            process_result = self.session.run(COMPUTE_APPS_FALLBACK_QUERY)
        if process_result.exit_status != 0:
            warnings.append("GPU 设备状态可用，但无法读取计算进程列表。")
            raw_processes = []
        else:
            raw_processes, process_skipped = parse_compute_apps_with_stats(process_result.stdout)
            if process_skipped:
                warnings.append(f"已忽略 {process_skipped} 条无法解析的 GPU 进程记录。")
        if any(process.gpu_uuid not in uuid_to_index for process in raw_processes):
            warnings.append("检测到无法映射到物理 GPU 的 MIG/未知设备任务，其 GPU ID 将显示为“GPU ?”。")

        pmon_by_process: dict[tuple[int, int], float | None] = {}
        if raw_processes:
            pmon_result = self.session.run(PMON_QUERY, timeout=15.0)
            if pmon_result.exit_status == 0:
                pmon_by_process = parse_pmon(pmon_result.stdout)
            else:
                warnings.append("当前驱动不支持进程级 GPU 利用率采样，表格中将显示“—”。")

        pid_set = sorted({process.pid for process in raw_processes})
        process_info = {}
        if pid_set:
            ps_failed = False
            for offset in range(0, len(pid_set), 200):
                pid_argument = ",".join(str(pid) for pid in pid_set[offset:offset + 200])
                ps_command = (
                    "env LC_ALL=C COLUMNS=4096 ps -ww "
                    f"-p {pid_argument} -o pid= -o user:64= -o etimes= -o args="
                )
                ps_result = self.session.run(ps_command)
                if ps_result.exit_status in (0, 1):
                    process_info.update(parse_ps_output(ps_result.stdout))
                else:
                    ps_failed = True
            if ps_failed:
                warnings.append("无法从 ps 获取部分 GPU 进程的用户和运行时间。")

        processes: list[GpuProcessMetrics] = []
        for raw_process in raw_processes:
            gpu_index = uuid_to_index.get(raw_process.gpu_uuid, -1)
            info = process_info.get(raw_process.pid)
            processes.append(
                GpuProcessMetrics(
                    gpu_index=gpu_index,
                    gpu_uuid=raw_process.gpu_uuid,
                    pid=raw_process.pid,
                    user=info.user if info else "未知",
                    command=(info.command if info and info.command else raw_process.process_name),
                    vram_used_mib=raw_process.vram_used_mib,
                    gpu_utilization_percent=pmon_by_process.get((gpu_index, raw_process.pid)),
                    uptime_seconds=info.uptime_seconds if info else None,
                )
            )

        return MonitorSnapshot(
            system=system,
            gpus=tuple(sorted(gpus, key=lambda gpu: gpu.index)),
            processes=tuple(sorted(processes, key=lambda process: (process.gpu_index, process.pid))),
            captured_at=datetime.now(),
            warnings=tuple(warnings),
        )

    def _collect_system(self) -> SystemMetrics:
        result = self.session.run(SYSTEM_QUERY)
        if result.exit_status != 0:
            raise RuntimeError(_error_detail(result) or "无法读取 /proc 系统指标。")
        try:
            stat_text, meminfo_text = result.stdout.split("__SM_MEMINFO__", 1)
        except ValueError as exc:
            raise RuntimeError("服务器返回的 /proc 指标格式不完整。") from exc

        cpu_percent = self._cpu_tracker.update(parse_cpu_times(stat_text))
        if cpu_percent is None:
            resample = self.session.run(CPU_RESAMPLE_QUERY)
            if resample.exit_status != 0:
                raise RuntimeError(_error_detail(resample) or "无法对 CPU 使用率进行采样。")
            cpu_percent = self._cpu_tracker.update(parse_cpu_times(resample.stdout)) or 0.0

        meminfo = parse_meminfo(meminfo_text)
        total, used, available, free = memory_values_mib(meminfo)
        return SystemMetrics(
            cpu_percent=cpu_percent,
            memory_total_mib=total,
            memory_used_mib=used,
            memory_available_mib=available,
            memory_free_mib=free,
        )
