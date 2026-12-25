from __future__ import annotations

from PySide6.QtCore import QSortFilterProxyModel, QTimer, Qt, Signal
from PySide6.QtGui import QAction, QGuiApplication, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMenu,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QStackedWidget,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from ..models import GpuMetrics, MonitorSnapshot
from .process_table import ProcessTableModel, SORT_ROLE


def _format_capacity(mib: float) -> str:
    if mib >= 1024:
        return f"{mib / 1024:.1f} GiB"
    return f"{mib:,.0f} MiB"


def _severity(value: float) -> str:
    if value >= 90:
        return "hot"
    if value >= 75:
        return "warm"
    return "normal"


def _set_dynamic_property(widget: QWidget, name: str, value: str) -> None:
    if widget.property(name) == value:
        return
    widget.setProperty(name, value)
    style = widget.style()
    style.unpolish(widget)
    style.polish(widget)


class MetricCard(QFrame):
    def __init__(self, title: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("MetricCard")
        self.setMinimumWidth(260)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(8)
        title_label = QLabel(title)
        title_label.setObjectName("CardTitle")
        self.value_label = QLabel("—")
        self.value_label.setObjectName("MetricValue")
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setTextVisible(False)
        self.detail_label = QLabel("等待首次数据刷新")
        self.detail_label.setObjectName("Muted")
        self.detail_label.setWordWrap(True)
        layout.addWidget(title_label)
        layout.addWidget(self.value_label)
        layout.addWidget(self.progress)
        layout.addWidget(self.detail_label)

    def update_metric(self, percent: float, value: str, detail: str) -> None:
        self.value_label.setText(value)
        self.progress.setValue(round(max(0.0, min(100.0, percent))))
        _set_dynamic_property(self.progress, "severity", _severity(percent))
        self.detail_label.setText(detail)
        self.progress.setAccessibleName(f"{value}，{detail}")


class GpuCard(QFrame):
    def __init__(self, gpu_index: int, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.gpu_index = gpu_index
        self.setObjectName("GpuCard")
        self.setMinimumWidth(270)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(7)

        header = QHBoxLayout()
        self.id_label = QLabel(f"GPU {gpu_index}")
        self.id_label.setObjectName("SectionTitle")
        self.temperature_label = QLabel("— °C")
        self.temperature_label.setObjectName("Muted")
        header.addWidget(self.id_label)
        header.addStretch()
        header.addWidget(self.temperature_label)
        self.name_label = QLabel("—")
        self.name_label.setObjectName("Muted")
        self.name_label.setWordWrap(True)

        gpu_row = QHBoxLayout()
        gpu_title = QLabel("核心利用率")
        gpu_title.setObjectName("CardTitle")
        self.gpu_value = QLabel("—")
        gpu_row.addWidget(gpu_title)
        gpu_row.addStretch()
        gpu_row.addWidget(self.gpu_value)
        self.gpu_progress = QProgressBar()
        self.gpu_progress.setRange(0, 100)
        self.gpu_progress.setTextVisible(False)

        memory_row = QHBoxLayout()
        memory_title = QLabel("显存占用")
        memory_title.setObjectName("CardTitle")
        self.memory_value = QLabel("—")
        memory_row.addWidget(memory_title)
        memory_row.addStretch()
        memory_row.addWidget(self.memory_value)
        self.memory_progress = QProgressBar()
        self.memory_progress.setRange(0, 100)
        self.memory_progress.setTextVisible(False)

        layout.addLayout(header)
        layout.addWidget(self.name_label)
        layout.addSpacing(3)
        layout.addLayout(gpu_row)
        layout.addWidget(self.gpu_progress)
        layout.addLayout(memory_row)
        layout.addWidget(self.memory_progress)

    def update_gpu(self, gpu: GpuMetrics) -> None:
        self.name_label.setText(gpu.name)
        utilization = gpu.utilization_percent
        self.gpu_value.setText(f"{utilization:.0f}%" if utilization is not None else "—")
        self.gpu_progress.setValue(round(utilization or 0.0))
        self.gpu_progress.setAccessibleName(
            f"GPU {gpu.index} 核心利用率 {utilization:.0f}%"
            if utilization is not None
            else f"GPU {gpu.index} 核心利用率不可用"
        )
        _set_dynamic_property(self.gpu_progress, "severity", _severity(utilization or 0.0))

        memory_percent = gpu.memory_percent
        if gpu.memory_used_mib is not None and gpu.memory_total_mib is not None and memory_percent is not None:
            used_text = _format_capacity(gpu.memory_used_mib)
            total_text = _format_capacity(gpu.memory_total_mib)
            self.memory_value.setText(f"{used_text} / {total_text} · {memory_percent:.0f}%")
            self.memory_progress.setValue(round(memory_percent))
            self.memory_progress.setAccessibleName(f"GPU {gpu.index} 显存占用率 {memory_percent:.0f}%")
            _set_dynamic_property(self.memory_progress, "severity", _severity(memory_percent))
        else:
            used_text = _format_capacity(gpu.memory_used_mib) if gpu.memory_used_mib is not None else "—"
            total_text = _format_capacity(gpu.memory_total_mib) if gpu.memory_total_mib is not None else "—"
            self.memory_value.setText("—" if used_text == "—" and total_text == "—" else f"{used_text} / {total_text}")
            self.memory_progress.setValue(0)
            self.memory_progress.setAccessibleName(f"GPU {gpu.index} 显存信息不可用")
            _set_dynamic_property(self.memory_progress, "severity", "normal")

        if gpu.temperature_c is None:
            temperature = "温度 —"
        else:
            temperature = f"{gpu.temperature_c:.0f} °C"
            if gpu.temperature_c >= 85:
                temperature += " · 高温"
            elif gpu.temperature_c >= 75:
                temperature += " · 偏高"
        self.temperature_label.setText(temperature)


class GpuGrid(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._cards: dict[int, GpuCard] = {}
        self._column_count = 1
        self._grid = QGridLayout(self)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setHorizontalSpacing(12)
        self._grid.setVerticalSpacing(12)

    def set_gpus(self, gpus: tuple[GpuMetrics, ...]) -> None:
        active = {gpu.index for gpu in gpus}
        for index in list(self._cards):
            if index not in active:
                card = self._cards.pop(index)
                self._grid.removeWidget(card)
                card.deleteLater()
        for gpu in gpus:
            card = self._cards.get(gpu.index)
            if card is None:
                card = GpuCard(gpu.index)
                self._cards[gpu.index] = card
            card.update_gpu(gpu)
        self._relayout()

    def resizeEvent(self, event) -> None:  # noqa: N802
        desired = max(1, min(4, self.width() // 285))
        if desired != self._column_count:
            self._column_count = desired
            self._relayout()
        super().resizeEvent(event)

    def _relayout(self) -> None:
        while self._grid.count():
            self._grid.takeAt(0)
        for column in range(4):
            self._grid.setColumnStretch(column, 0)
        cards = [self._cards[index] for index in sorted(self._cards)]
        for position, card in enumerate(cards):
            self._grid.addWidget(card, position // self._column_count, position % self._column_count)
        for column in range(self._column_count):
            self._grid.setColumnStretch(column, 1)


class DashboardPage(QWidget):
    refresh_requested = Signal()
    interval_changed = Signal(int)
    disconnect_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("AppRoot")
        self._build_ui()

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(22, 18, 22, 20)
        outer.setSpacing(13)

        toolbar = QHBoxLayout()
        brand = QLabel("SERVERMONITOR")
        brand.setObjectName("BrandMark")
        self.endpoint_label = QLabel("未连接")
        self.endpoint_label.setObjectName("Muted")
        self.status_chip = QLabel("未连接")
        self.status_chip.setObjectName("StatusChip")
        self.status_chip.setProperty("state", "disconnected")
        self.last_update_label = QLabel("尚未刷新")
        self.last_update_label.setObjectName("Muted")
        self.interval_spin = QSpinBox()
        self.interval_spin.setRange(1, 300)
        self.interval_spin.setValue(5)
        self.interval_spin.setSuffix(" 秒")
        self.interval_spin.setAccessibleName("自动刷新周期")
        self.interval_spin.valueChanged.connect(self.interval_changed)
        self.refresh_button = QPushButton("立即刷新")
        self.refresh_button.clicked.connect(self.refresh_requested)
        self.disconnect_button = QPushButton("断开连接")
        self.disconnect_button.setObjectName("DangerButton")
        self.disconnect_button.clicked.connect(self.disconnect_requested)
        toolbar.addWidget(brand)
        toolbar.addSpacing(8)
        toolbar.addWidget(self.endpoint_label)
        toolbar.addWidget(self.status_chip)
        toolbar.addStretch()
        toolbar.addWidget(self.last_update_label)
        toolbar.addSpacing(10)
        toolbar.addWidget(QLabel("刷新周期"))
        toolbar.addWidget(self.interval_spin)
        toolbar.addWidget(self.refresh_button)
        toolbar.addWidget(self.disconnect_button)
        outer.addLayout(toolbar)

        self.warning_banner = QLabel("")
        self.warning_banner.setObjectName("WarningBanner")
        self.warning_banner.setWordWrap(True)
        self.warning_banner.hide()
        outer.addWidget(self.warning_banner)

        summary_row = QHBoxLayout()
        summary_row.setSpacing(12)
        self.cpu_card = MetricCard("CPU 总体使用率")
        self.memory_card = MetricCard("系统物理内存")
        summary_row.addWidget(self.cpu_card, 1)
        summary_row.addWidget(self.memory_card, 1)
        outer.addLayout(summary_row)

        gpu_heading = QHBoxLayout()
        gpu_title = QLabel("GPU 状态")
        gpu_title.setObjectName("SectionTitle")
        self.gpu_count_label = QLabel("0 张设备")
        self.gpu_count_label.setObjectName("Muted")
        gpu_heading.addWidget(gpu_title)
        gpu_heading.addWidget(self.gpu_count_label)
        gpu_heading.addStretch()
        outer.addLayout(gpu_heading)

        self.gpu_grid = GpuGrid()
        gpu_scroll = QScrollArea()
        gpu_scroll.setWidgetResizable(True)
        gpu_scroll.setFrameShape(QFrame.Shape.NoFrame)
        gpu_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        gpu_scroll.setMinimumHeight(190)
        gpu_scroll.setMaximumHeight(355)
        gpu_scroll.setWidget(self.gpu_grid)
        outer.addWidget(gpu_scroll)

        task_heading = QHBoxLayout()
        task_title = QLabel("GPU 任务详情")
        task_title.setObjectName("SectionTitle")
        self.task_count_label = QLabel("0 个任务")
        self.task_count_label.setObjectName("Muted")
        task_heading.addWidget(task_title)
        task_heading.addWidget(self.task_count_label)
        task_heading.addStretch()
        task_note = QLabel("进程利用率来自 nvidia-smi pmon 的瞬时采样；不支持时显示“—”")
        task_note.setObjectName("Muted")
        task_heading.addWidget(task_note)
        outer.addLayout(task_heading)

        self.process_model = ProcessTableModel(self)
        self.proxy_model = QSortFilterProxyModel(self)
        self.proxy_model.setSourceModel(self.process_model)
        self.proxy_model.setSortRole(SORT_ROLE)
        self.proxy_model.setDynamicSortFilter(True)
        self.table = QTableView()
        self.table.setModel(self.proxy_model)
        self.table.setSortingEnabled(True)
        self.table.sortByColumn(0, Qt.SortOrder.AscendingOrder)
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._show_table_menu)

        empty_page = QWidget()
        empty_layout = QVBoxLayout(empty_page)
        empty_layout.addStretch()
        empty_label = QLabel("当前没有 GPU 计算任务")
        empty_label.setObjectName("Muted")
        empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_layout.addWidget(empty_label)
        empty_layout.addStretch()
        self.table_stack = QStackedWidget()
        self.table_stack.addWidget(empty_page)
        self.table_stack.addWidget(self.table)
        self.table_stack.setMinimumHeight(190)
        outer.addWidget(self.table_stack, 1)

        self._refresh_shortcut = QShortcut(QKeySequence("Ctrl+R"), self, activated=self.refresh_requested)

    def prepare_connection(self, endpoint: str, interval: int) -> None:
        self.cpu_card.update_metric(0.0, "—", "等待首次数据刷新")
        self.memory_card.update_metric(0.0, "—", "等待首次数据刷新")
        self.gpu_grid.set_gpus(())
        self.gpu_count_label.setText("0 张设备")
        self.process_model.set_processes(())
        self.task_count_label.setText("0 个任务")
        self.table_stack.setCurrentIndex(0)
        self.last_update_label.setText("尚未刷新")
        self.endpoint_label.setText(endpoint)
        self.interval_spin.blockSignals(True)
        self.interval_spin.setValue(interval)
        self.interval_spin.blockSignals(False)
        self.set_status("connecting", "正在连接…")
        self.warning_banner.hide()

    def set_status(self, state: str, text: str) -> None:
        self.status_chip.setText(text)
        _set_dynamic_property(self.status_chip, "state", state)
        can_refresh = state not in {"connecting", "reconnecting"}
        self.refresh_button.setEnabled(can_refresh)
        self._refresh_shortcut.setEnabled(can_refresh)

    def update_snapshot(self, snapshot: MonitorSnapshot) -> None:
        selected_key = self._selected_process_key()
        scroll_position = self.table.verticalScrollBar().value()
        system = snapshot.system
        self.cpu_card.update_metric(system.cpu_percent, f"{system.cpu_percent:.1f}%", "所有逻辑核心的平均使用率")
        memory_detail = (
            f"已用 {_format_capacity(system.memory_used_mib)} / 总计 {_format_capacity(system.memory_total_mib)} · "
            f"可用 {_format_capacity(system.memory_available_mib)} · 空闲 {_format_capacity(system.memory_free_mib)}"
        )
        self.memory_card.update_metric(system.memory_percent, f"{system.memory_percent:.1f}%", memory_detail)
        self.gpu_grid.set_gpus(snapshot.gpus)
        self.gpu_count_label.setText(f"{len(snapshot.gpus)} 张设备")
        self.process_model.set_processes(snapshot.processes)
        self.task_count_label.setText(f"{len(snapshot.processes)} 个任务")
        self.table_stack.setCurrentIndex(1 if snapshot.processes else 0)
        self.last_update_label.setText(f"更新于 {snapshot.captured_at:%H:%M:%S}")
        self.warning_banner.setText("  ·  ".join(snapshot.warnings))
        self.warning_banner.setVisible(bool(snapshot.warnings))
        self._restore_table_position(selected_key, scroll_position)

    def show_connection_warning(self, message: str) -> None:
        self.warning_banner.setText(message)
        self.warning_banner.show()

    def _show_table_menu(self, position) -> None:
        proxy_index = self.table.indexAt(position)
        if not proxy_index.isValid():
            return
        source_index = self.proxy_model.mapToSource(proxy_index)
        process = self.process_model.process_at(source_index.row())
        if process is None:
            return
        menu = QMenu(self)
        copy_command = QAction("复制完整命令", menu)
        copy_pid = QAction("复制 PID", menu)
        copy_command.triggered.connect(lambda: QGuiApplication.clipboard().setText(process.command))
        copy_pid.triggered.connect(lambda: QGuiApplication.clipboard().setText(str(process.pid)))
        menu.addAction(copy_command)
        menu.addAction(copy_pid)
        menu.exec(self.table.viewport().mapToGlobal(position))

    def _selected_process_key(self) -> tuple[str, int] | None:
        selected_rows = self.table.selectionModel().selectedRows()
        if not selected_rows:
            return None
        source_index = self.proxy_model.mapToSource(selected_rows[0])
        process = self.process_model.process_at(source_index.row())
        return (process.gpu_uuid, process.pid) if process else None

    def _restore_table_position(self, selected_key: tuple[str, int] | None, scroll_position: int) -> None:
        if selected_key is not None:
            for source_row in range(self.process_model.rowCount()):
                process = self.process_model.process_at(source_row)
                if process and (process.gpu_uuid, process.pid) == selected_key:
                    proxy_index = self.proxy_model.mapFromSource(self.process_model.index(source_row, 0))
                    if proxy_index.isValid():
                        self.table.selectRow(proxy_index.row())
                    break
        QTimer.singleShot(0, lambda: self.table.verticalScrollBar().setValue(scroll_position))
