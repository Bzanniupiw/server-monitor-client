from __future__ import annotations

from collections import deque
from collections.abc import Iterable

import pytest

from server_monitor.collector import (
    COMPUTE_APPS_FALLBACK_QUERY,
    COMPUTE_APPS_QUERY,
    CPU_RESAMPLE_QUERY,
    GPU_QUERY,
    PMON_QUERY,
    SYSTEM_QUERY,
    ServerMetricsCollector,
)
from server_monitor.ssh_session import CommandResult


MEMINFO = (
    "MemTotal:       32768000 kB\n"
    "MemFree:         1000000 kB\n"
    "MemAvailable:    8000000 kB\n"
    "Buffers:          500000 kB\n"
    "Cached:          6000000 kB\n"
)


def result(stdout: str = "", stderr: str = "", status: int = 0) -> CommandResult:
    return CommandResult(stdout=stdout, stderr=stderr, exit_status=status)


def system_output(cpu_line: str, meminfo: str = MEMINFO) -> str:
    return f"{cpu_line}\n__SM_MEMINFO__\n{meminfo}"


class FakeSession:
    def __init__(
        self,
        responses: dict[str, CommandResult | Iterable[CommandResult]],
    ) -> None:
        self._responses: dict[str, deque[CommandResult]] = {}
        for command, configured in responses.items():
            if isinstance(configured, CommandResult):
                queue = deque([configured])
            else:
                queue = deque(configured)
            self._responses[command] = queue
        self.calls: list[tuple[str, float]] = []

    def run(self, command: str, timeout: float = 12.0) -> CommandResult:
        self.calls.append((command, timeout))
        if command not in self._responses:
            pytest.fail(f"Unexpected command: {command}")
        queue = self._responses[command]
        if not queue:
            pytest.fail(f"No FakeSession response left for: {command}")
        return queue.popleft()


def initial_system_responses() -> dict[str, CommandResult]:
    return {
        SYSTEM_QUERY: result(
            system_output("cpu 100 10 30 400 20 5 15 0 0 0")
        ),
        CPU_RESAMPLE_QUERY: result("cpu 120 10 40 430 25 5 20 0 0 0\n"),
    }


def test_collect_joins_and_sorts_complete_snapshot() -> None:
    ps_command = (
        "env LC_ALL=C COLUMNS=4096 ps -ww -p 1234,2345 "
        "-o pid= -o user:64= -o etimes= -o args="
    )
    responses = initial_system_responses()
    responses.update(
        {
            GPU_QUERY: result(
                "1, GPU-bbbb, NVIDIA RTX 6000, 12, 3000, 24576, 40\n"
                "0, GPU-aaaa, NVIDIA A100, 87, 20000, 40960, 71\n"
            ),
            COMPUTE_APPS_QUERY: result(
                "GPU-bbbb, 1234, /usr/bin/python3, 3000\n"
                "GPU-aaaa, 2345, worker, 1000\n"
                "GPU-aaaa, 1234, /usr/bin/python3, 18500\n"
            ),
            PMON_QUERY: result(
                "# gpu pid type sm mem enc dec command\n"
                "0 1234 C 72 18 0 0 python\n"
                "0 2345 C - - - - worker\n"
                "1 1234 C 11 4 0 0 python\n"
            ),
            ps_command: result(
                '1234 alice 93784 python train.py --config "a b.yaml"\n'
            ),
        }
    )
    session = FakeSession(responses)

    snapshot = ServerMetricsCollector(session).collect()

    assert snapshot.system.cpu_percent == pytest.approx(50.0)
    assert snapshot.system.memory_total_mib == pytest.approx(32_000.0)
    assert snapshot.system.memory_used_mib == pytest.approx(24_187.5)
    assert snapshot.system.memory_available_mib == pytest.approx(7_812.5)
    assert snapshot.system.memory_free_mib == pytest.approx(976.5625)
    assert [gpu.index for gpu in snapshot.gpus] == [0, 1]
    assert [
        (process.gpu_index, process.pid) for process in snapshot.processes
    ] == [(0, 1234), (0, 2345), (1, 1234)]

    gpu0_python, gpu0_worker, gpu1_python = snapshot.processes
    assert gpu0_python.user == "alice"
    assert gpu0_python.command == 'python train.py --config "a b.yaml"'
    assert gpu0_python.vram_used_mib == 18_500.0
    assert gpu0_python.gpu_utilization_percent == 72.0
    assert gpu0_python.uptime_seconds == 93_784
    assert gpu0_worker.user == "未知"
    assert gpu0_worker.command == "worker"
    assert gpu0_worker.gpu_utilization_percent is None
    assert gpu0_worker.uptime_seconds is None
    assert gpu1_python.user == "alice"
    assert gpu1_python.gpu_utilization_percent == 11.0
    assert snapshot.warnings == ()

    assert session.calls == [
        (SYSTEM_QUERY, 12.0),
        (CPU_RESAMPLE_QUERY, 12.0),
        (GPU_QUERY, 12.0),
        (COMPUTE_APPS_QUERY, 12.0),
        (PMON_QUERY, 15.0),
        (ps_command, 12.0),
    ]


def test_second_collection_reuses_cpu_baseline_without_resample() -> None:
    session = FakeSession(
        {
            SYSTEM_QUERY: [
                result(system_output("cpu 100 10 30 400 20 5 15 0 0 0")),
                result(system_output("cpu 140 10 50 460 30 5 25 0 0 0")),
            ],
            CPU_RESAMPLE_QUERY: result("cpu 120 10 40 430 25 5 20 0 0 0\n"),
            GPU_QUERY: [result(), result()],
            COMPUTE_APPS_QUERY: [result(), result()],
        }
    )
    collector = ServerMetricsCollector(session)

    first = collector.collect()
    second = collector.collect()

    assert first.system.cpu_percent == pytest.approx(50.0)
    assert second.system.cpu_percent == pytest.approx(50.0)
    assert [call for call in session.calls if call[0] == CPU_RESAMPLE_QUERY] == [
        (CPU_RESAMPLE_QUERY, 12.0)
    ]
    assert all(call[0] != PMON_QUERY for call in session.calls)
    assert all(" ps " not in call[0] for call in session.calls)


def test_gpu_query_failure_reads_error_from_stdout_or_stderr() -> None:
    responses = initial_system_responses()
    responses[GPU_QUERY] = result(
        stdout="NVIDIA-SMI has failed because it couldn't communicate with the driver.\n",
        status=9,
    )
    session = FakeSession(responses)

    snapshot = ServerMetricsCollector(session).collect()

    assert snapshot.gpus == ()
    assert snapshot.processes == ()
    assert len(snapshot.warnings) == 1
    assert "无法读取 NVIDIA GPU 状态" in snapshot.warnings[0]
    assert "couldn't communicate" in snapshot.warnings[0]
    assert [command for command, _ in session.calls] == [
        SYSTEM_QUERY,
        CPU_RESAMPLE_QUERY,
        GPU_QUERY,
    ]


def test_unparseable_gpu_output_emits_warning_instead_of_silent_empty() -> None:
    responses = initial_system_responses()
    responses.update(
        {
            GPU_QUERY: result(stdout="No devices were found\n"),
            COMPUTE_APPS_QUERY: result(stdout="No running processes found\n"),
        }
    )

    snapshot = ServerMetricsCollector(FakeSession(responses)).collect()

    assert snapshot.gpus == ()
    assert any("No devices were found" in warning for warning in snapshot.warnings)


def test_compute_apps_falls_back_when_field_error_is_in_stdout() -> None:
    ps_command = (
        "env LC_ALL=C COLUMNS=4096 ps -ww -p 1234 "
        "-o pid= -o user:64= -o etimes= -o args="
    )
    responses = initial_system_responses()
    responses.update(
        {
            GPU_QUERY: result("0, GPU-aaaa, NVIDIA A100, 87, 20000, 40960, 71\n"),
            COMPUTE_APPS_QUERY: result(
                stdout='Field "used_gpu_memory" is not a valid field to query.\n',
                status=2,
            ),
            COMPUTE_APPS_FALLBACK_QUERY: result("GPU-aaaa, 1234, python, 4096\n"),
            PMON_QUERY: result("0 1234 C 55 10 0 0 python\n"),
            ps_command: result("1234 alice 120 python run.py\n"),
        }
    )

    snapshot = ServerMetricsCollector(FakeSession(responses)).collect()

    assert len(snapshot.processes) == 1
    assert snapshot.processes[0].vram_used_mib == 4096.0
    assert snapshot.warnings == ()


def test_compute_apps_failure_keeps_gpu_data_and_skips_enrichment() -> None:
    responses = initial_system_responses()
    responses.update(
        {
            GPU_QUERY: result("0, GPU-aaaa, NVIDIA A100, 87, 20000, 40960, 71\n"),
            COMPUTE_APPS_QUERY: result(stderr="not permitted", status=1),
        }
    )
    session = FakeSession(responses)

    snapshot = ServerMetricsCollector(session).collect()

    assert len(snapshot.gpus) == 1
    assert snapshot.processes == ()
    assert snapshot.warnings == ("GPU 设备状态可用，但无法读取计算进程列表。",)
    assert all(command != PMON_QUERY for command, _ in session.calls)
    assert all(" ps " not in command for command, _ in session.calls)


def test_pmon_and_ps_failures_degrade_process_fields_with_warnings() -> None:
    ps_command = (
        "env LC_ALL=C COLUMNS=4096 ps -ww -p 1234 "
        "-o pid= -o user:64= -o etimes= -o args="
    )
    responses = initial_system_responses()
    responses.update(
        {
            GPU_QUERY: result("0, GPU-aaaa, NVIDIA A100, 87, 20000, 40960, 71\n"),
            COMPUTE_APPS_QUERY: result("GPU-aaaa, 1234, python, 18500\n"),
            PMON_QUERY: result(stderr="Not Supported", status=1),
            ps_command: result(stderr="permission denied", status=2),
        }
    )

    snapshot = ServerMetricsCollector(FakeSession(responses)).collect()

    assert len(snapshot.processes) == 1
    process = snapshot.processes[0]
    assert process.user == "未知"
    assert process.command == "python"
    assert process.gpu_utilization_percent is None
    assert process.uptime_seconds is None
    assert snapshot.warnings == (
        "当前驱动不支持进程级 GPU 利用率采样，表格中将显示“—”。",
        "无法从 ps 获取部分 GPU 进程的用户和运行时间。",
    )


def test_unknown_gpu_uuid_is_retained_with_unknown_index() -> None:
    ps_command = (
        "env LC_ALL=C COLUMNS=4096 ps -ww -p 4321 "
        "-o pid= -o user:64= -o etimes= -o args="
    )
    responses = initial_system_responses()
    responses.update(
        {
            GPU_QUERY: result("0, GPU-known, NVIDIA A100, 5, 100, 1000, 30\n"),
            COMPUTE_APPS_QUERY: result("MIG-unknown, 4321, python, 400\n"),
            PMON_QUERY: result("0 4321 C 60 10 0 0 python\n"),
            ps_command: result("4321 bob 10 python train.py\n"),
        }
    )

    snapshot = ServerMetricsCollector(FakeSession(responses)).collect()

    assert len(snapshot.processes) == 1
    assert snapshot.processes[0].gpu_index == -1
    assert snapshot.processes[0].gpu_uuid == "MIG-unknown"
    assert snapshot.processes[0].gpu_utilization_percent is None


def test_ps_exit_status_one_is_treated_as_process_race_not_error() -> None:
    ps_command = (
        "env LC_ALL=C COLUMNS=4096 ps -ww -p 1234 "
        "-o pid= -o user:64= -o etimes= -o args="
    )
    responses = initial_system_responses()
    responses.update(
        {
            GPU_QUERY: result("0, GPU-aaaa, NVIDIA A100, 87, 20000, 40960, 71\n"),
            COMPUTE_APPS_QUERY: result("GPU-aaaa, 1234, python, 18500\n"),
            PMON_QUERY: result("0 1234 C 72 18 0 0 python\n"),
            ps_command: result(status=1),
        }
    )

    snapshot = ServerMetricsCollector(FakeSession(responses)).collect()

    assert snapshot.processes[0].user == "未知"
    assert snapshot.processes[0].command == "python"
    assert snapshot.warnings == ()


def test_system_query_failure_raises_runtime_error() -> None:
    session = FakeSession(
        {SYSTEM_QUERY: result(stderr="cat: /proc/meminfo: Permission denied", status=1)}
    )

    with pytest.raises(RuntimeError, match="Permission denied"):
        ServerMetricsCollector(session).collect()


def test_incomplete_system_output_raises_runtime_error() -> None:
    session = FakeSession({SYSTEM_QUERY: result("cpu 1 2 3 4\n")})

    with pytest.raises(RuntimeError, match="格式不完整"):
        ServerMetricsCollector(session).collect()


def test_initial_cpu_resample_failure_raises_runtime_error() -> None:
    session = FakeSession(
        {
            SYSTEM_QUERY: result(
                system_output("cpu 100 10 30 400 20 5 15 0 0 0")
            ),
            CPU_RESAMPLE_QUERY: result(stderr="connection reset", status=255),
        }
    )

    with pytest.raises(RuntimeError, match="connection reset"):
        ServerMetricsCollector(session).collect()
