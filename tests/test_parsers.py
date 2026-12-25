from __future__ import annotations

import pytest

from server_monitor.models import CpuTimes
from server_monitor.parsers import (
    CpuUsageTracker,
    memory_values_mib,
    parse_compute_apps,
    parse_compute_apps_with_stats,
    parse_cpu_times,
    parse_gpu_query,
    parse_gpu_query_with_stats,
    parse_meminfo,
    parse_optional_number,
    parse_pmon,
    parse_ps_output,
)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (" 87 % ", 87.0),
        ("18.5 MiB", 18.5),
        ("+3 C", 3.0),
        ("71 °C", 71.0),
        ("N/A", None),
        ("[N/A]", None),
        ("[Not Supported]", None),
        ("-", None),
        ("", None),
        ("not supported", None),
        ("Error 99", None),
        ("[Unknown: 1]", None),
    ],
)
def test_parse_optional_number(raw: str, expected: float | None) -> None:
    assert parse_optional_number(raw) == expected


def test_parse_cpu_times_uses_aggregate_line_and_ignores_guest_fields() -> None:
    parsed = parse_cpu_times(
        "intr 123\n"
        "cpu  100 10 30 400 20 5 15 8 999 777\n"
        "cpu0 50 5 15 200 10 2 7 4 500 300\n"
    )

    assert parsed == CpuTimes(total=588, idle=420)


@pytest.mark.parametrize(
    "raw",
    [
        "cpu0 1 2 3 4\n",
        "cpu 1 2 3\n",
    ],
)
def test_parse_cpu_times_rejects_missing_or_short_aggregate_line(raw: str) -> None:
    with pytest.raises(ValueError):
        parse_cpu_times(raw)


def test_cpu_usage_tracker_needs_a_baseline_then_uses_deltas() -> None:
    tracker = CpuUsageTracker()

    assert tracker.update(CpuTimes(total=580, idle=420)) is None
    assert tracker.update(CpuTimes(total=650, idle=455)) == pytest.approx(50.0)


def test_cpu_usage_tracker_reseeds_after_non_increasing_total() -> None:
    tracker = CpuUsageTracker()

    assert tracker.update(CpuTimes(total=100, idle=80)) is None
    assert tracker.update(CpuTimes(total=90, idle=70)) is None
    assert tracker.update(CpuTimes(total=110, idle=80)) == pytest.approx(50.0)


def test_cpu_usage_tracker_clamps_pathological_idle_deltas() -> None:
    high_tracker = CpuUsageTracker()
    high_tracker.update(CpuTimes(total=100, idle=80))
    assert high_tracker.update(CpuTimes(total=150, idle=70)) == 100.0

    low_tracker = CpuUsageTracker()
    low_tracker.update(CpuTimes(total=100, idle=20))
    assert low_tracker.update(CpuTimes(total=150, idle=80)) == 0.0


def test_parse_meminfo_and_memory_values_use_mem_available() -> None:
    parsed = parse_meminfo(
        "MemTotal:       32768000 kB\n"
        "MemFree:         1000000 kB\n"
        "MemAvailable:    8000000 kB\n"
        "Buffers:          500000 kB\n"
        "Cached:          6000000 kB\n"
        "Malformed:       unknown\n"
        "line without colon\n"
    )

    assert parsed["MemTotal"] == 32_768_000
    assert parsed["MemAvailable"] == 8_000_000
    total, used, available, free = memory_values_mib(parsed)
    assert total == pytest.approx(32_000.0)
    assert used == pytest.approx(24_187.5)
    assert available == pytest.approx(7_812.5)
    assert free == pytest.approx(976.5625)


def test_memory_values_fall_back_to_cache_based_available_estimate() -> None:
    total, used, available, free = memory_values_mib(
        {
            "MemTotal": 4096,
            "MemFree": 128,
            "Buffers": 64,
            "Cached": 512,
            "SReclaimable": 128,
            "Shmem": 32,
        }
    )

    assert (total, used, available, free) == pytest.approx(
        (4.0, 3.21875, 0.78125, 0.125)
    )


@pytest.mark.parametrize(
    ("values", "expected_used", "expected_available"),
    [
        ({"MemTotal": 1024, "MemFree": 2048}, 0.0, 1.0),
        ({"MemTotal": 1024, "MemFree": 0, "Shmem": 2048}, 1.0, 0.0),
    ],
)
def test_memory_available_estimate_is_clamped_to_total(
    values: dict[str, int], expected_used: float, expected_available: float
) -> None:
    _, used, available, _ = memory_values_mib(values)
    assert used == expected_used
    assert available == expected_available


def test_parse_meminfo_requires_mem_total() -> None:
    with pytest.raises(ValueError, match="MemTotal"):
        parse_meminfo("MemFree: 100 kB\n")


def test_parse_gpu_query_handles_csv_quoting_units_na_and_bad_rows() -> None:
    parsed, skipped = parse_gpu_query_with_stats(
        '1, GPU-bbbb, "NVIDIA Foo, Engineering Sample", N/A, N/A, 49140, 35\n'
        "0, GPU-aaaa, NVIDIA A100-SXM4-40GB, 87 %, 20000 MiB, 40960 MiB, 71 C\n"
        "bad-index, GPU-bad, Bad GPU, 1, 2, 3, 4\n"
        "2, GPU-short, Too Few Columns, 1, 2\n"
    )

    assert skipped == 2
    assert [gpu.index for gpu in parsed] == [1, 0]
    assert parsed[0].uuid == "GPU-bbbb"
    assert parsed[0].name == "NVIDIA Foo, Engineering Sample"
    assert parsed[0].utilization_percent is None
    assert parsed[0].memory_used_mib is None
    assert parsed[0].memory_total_mib == 49_140.0
    assert parsed[0].memory_percent is None
    assert parsed[0].temperature_c == 35.0
    assert parsed[1].utilization_percent == 87.0
    assert parsed[1].memory_percent == pytest.approx(48.828125)


def test_parse_gpu_query_accepts_empty_output() -> None:
    assert parse_gpu_query("") == []


def test_parse_compute_apps_handles_multigpu_csv_na_invalid_pids_and_no_running_message() -> None:
    parsed, skipped = parse_compute_apps_with_stats(
        'GPU-aaaa, 1234, "python, train.py", 18500 MiB\n'
        "GPU-bbbb, 1234, /usr/bin/python3, 3000\n"
        "GPU-cccc, 2345, worker, [Not Supported]\n"
        "GPU-bad, not-a-pid, ignored, 42\n"
        "GPU-zero, 0, ignored, 42\n"
        "GPU-neg, -1, ignored, 42\n"
        "No running processes found\n"
    )

    assert skipped == 3
    assert [(item.gpu_uuid, item.pid) for item in parsed] == [
        ("GPU-aaaa", 1234),
        ("GPU-bbbb", 1234),
        ("GPU-cccc", 2345),
    ]
    assert parsed[0].process_name == "python, train.py"
    assert parsed[0].vram_used_mib == 18_500.0
    assert parsed[2].vram_used_mib is None


@pytest.mark.parametrize("raw", ["", "No running processes found\n"])
def test_parse_compute_apps_empty_cases(raw: str) -> None:
    assert parse_compute_apps(raw) == []


def test_parse_pmon_supports_extended_columns_duplicates_and_missing_values() -> None:
    parsed = parse_pmon(
        "# gpu        pid  type    sm   mem   enc   dec   command\n"
        "# Idx          #   C/G     %     %     %     %   name\n"
        "0           1234     C    72    18     0     0   python\n"
        "0           1234     G     -     -     -     -   python\n"
        "0           2345     C     -     -     -     -   python\n"
        "1           1234     C    11     4     0     0 0 0 python\n"
        "1           1234     C    28     6     0     0 0 0 python\n"
        "1              -     -     -     -     -     -   -\n"
        "0              0     C    99     0     0     0   invalid\n"
        "garbage line\n"
    )

    assert parsed == {
        (0, 1234): 72.0,
        (0, 2345): None,
        (1, 1234): 28.0,
    }


def test_parse_ps_output_preserves_command_arguments_and_optional_elapsed() -> None:
    parsed = parse_ps_output(
        ' 1234 alice 93784 python train.py --config "a b.yaml"\n'
        " 2345 1007 59 /opt/worker --name gpu job\n"
        " 3456 carol - [worker]\n"
        " 4567 dave 0\n"
        " PID USER ELAPSED COMMAND\n"
    )

    assert parsed[1234].user == "alice"
    assert parsed[1234].uptime_seconds == 93_784
    assert parsed[1234].command == 'python train.py --config "a b.yaml"'
    assert parsed[2345].user == "1007"
    assert parsed[2345].command == "/opt/worker --name gpu job"
    assert parsed[3456].uptime_seconds is None
    assert parsed[3456].command == "[worker]"
    assert parsed[4567].uptime_seconds == 0
    assert parsed[4567].command == ""
