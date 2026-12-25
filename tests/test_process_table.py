from __future__ import annotations

from PySide6.QtCore import Qt

from server_monitor.models import GpuProcessMetrics
from server_monitor.ui.process_table import ProcessTableModel, SORT_ROLE, format_uptime


def _process(**overrides: object) -> GpuProcessMetrics:
    values: dict[str, object] = {
        "gpu_index": 2,
        "gpu_uuid": "GPU-test",
        "pid": 9012,
        "user": "alice",
        "command": "python train.py --epochs 20",
        "vram_used_mib": 18_500.0,
        "gpu_utilization_percent": 72.0,
        "uptime_seconds": 93_784,
    }
    values.update(overrides)
    return GpuProcessMetrics(**values)  # type: ignore[arg-type]


def test_format_uptime() -> None:
    assert format_uptime(None) == "—"
    assert format_uptime(59) == "00:00:59"
    assert format_uptime(3_661) == "01:01:01"
    assert format_uptime(93_784) == "1天 02:03:04"


def test_process_table_has_human_display_and_numeric_sort_roles() -> None:
    model = ProcessTableModel()
    model.set_processes((_process(),))

    displays = [
        model.data(model.index(0, column), Qt.ItemDataRole.DisplayRole)
        for column in range(model.columnCount())
    ]
    sort_values = [model.data(model.index(0, column), SORT_ROLE) for column in range(model.columnCount())]

    assert displays == [
        "GPU 2",
        "9012",
        "alice",
        "python train.py --epochs 20",
        "18,500 MiB",
        "72%",
        "1天 02:03:04",
    ]
    assert sort_values == [2, 9012, "alice", "python train.py --epochs 20", 18_500.0, 72.0, 93_784]


def test_unknown_values_sort_before_real_values_and_display_dash() -> None:
    model = ProcessTableModel()
    model.set_processes(
        (_process(gpu_index=-1, vram_used_mib=None, gpu_utilization_percent=None, uptime_seconds=None),)
    )

    assert model.data(model.index(0, 0), Qt.ItemDataRole.DisplayRole) == "GPU ?"
    assert model.data(model.index(0, 4), Qt.ItemDataRole.DisplayRole) == "—"
    assert model.data(model.index(0, 5), Qt.ItemDataRole.DisplayRole) == "—"
    assert model.data(model.index(0, 6), Qt.ItemDataRole.DisplayRole) == "—"
    assert model.data(model.index(0, 4), SORT_ROLE) == -1.0
    assert model.data(model.index(0, 5), SORT_ROLE) == -1.0
    assert model.data(model.index(0, 6), SORT_ROLE) == -1
