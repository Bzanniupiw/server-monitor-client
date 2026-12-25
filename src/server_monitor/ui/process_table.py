from __future__ import annotations

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt

from ..models import GpuProcessMetrics


SORT_ROLE = int(Qt.ItemDataRole.UserRole) + 1


def format_uptime(seconds: int | None) -> str:
    if seconds is None:
        return "—"
    days, remainder = divmod(max(0, seconds), 86_400)
    hours, remainder = divmod(remainder, 3_600)
    minutes, secs = divmod(remainder, 60)
    clock = f"{hours:02d}:{minutes:02d}:{secs:02d}"
    return f"{days}天 {clock}" if days else clock


class ProcessTableModel(QAbstractTableModel):
    HEADERS = ("GPU ID", "PID", "使用者", "进程名 / 命令", "显存占用", "GPU 利用率", "运行时间")

    def __init__(self, parent: object | None = None) -> None:
        super().__init__(parent)
        self._rows: tuple[GpuProcessMetrics, ...] = ()

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(self._rows)

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(self.HEADERS)

    def headerData(  # noqa: N802
        self,
        section: int,
        orientation: Qt.Orientation,
        role: int = Qt.ItemDataRole.DisplayRole,
    ):
        if role == Qt.ItemDataRole.DisplayRole and orientation == Qt.Orientation.Horizontal:
            return self.HEADERS[section]
        return None

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or not (0 <= index.row() < len(self._rows)):
            return None
        row = self._rows[index.row()]
        column = index.column()
        if role == SORT_ROLE:
            return (
                row.gpu_index,
                row.pid,
                row.user.casefold(),
                row.command.casefold(),
                row.vram_used_mib if row.vram_used_mib is not None else -1.0,
                row.gpu_utilization_percent if row.gpu_utilization_percent is not None else -1.0,
                row.uptime_seconds if row.uptime_seconds is not None else -1,
            )[column]
        if role == Qt.ItemDataRole.DisplayRole:
            return (
                f"GPU {row.gpu_index}" if row.gpu_index >= 0 else "GPU ?",
                str(row.pid),
                row.user,
                row.command,
                f"{row.vram_used_mib:,.0f} MiB" if row.vram_used_mib is not None else "—",
                f"{row.gpu_utilization_percent:.0f}%" if row.gpu_utilization_percent is not None else "—",
                format_uptime(row.uptime_seconds),
            )[column]
        if role == Qt.ItemDataRole.ToolTipRole and column == 3:
            return row.command
        if role == Qt.ItemDataRole.TextAlignmentRole and column in (0, 1, 4, 5, 6):
            return int(Qt.AlignmentFlag.AlignCenter)
        return None

    def set_processes(self, processes: tuple[GpuProcessMetrics, ...]) -> None:
        self.beginResetModel()
        self._rows = processes
        self.endResetModel()

    def process_at(self, row: int) -> GpuProcessMetrics | None:
        return self._rows[row] if 0 <= row < len(self._rows) else None
