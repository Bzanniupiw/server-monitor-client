from __future__ import annotations

import time
from dataclasses import replace

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QMainWindow, QMessageBox, QStackedWidget

from ..demo import DemoMonitorWorker
from ..models import ConnectionCredentials, MonitorSnapshot
from ..settings import ConnectionProfile, SettingsRepository
from ..ssh_session import UnknownHostKeyError
from ..worker import MonitorWorker
from .dashboard_page import DashboardPage
from .login_page import LoginPage


SHUTDOWN_TIMEOUT_SECONDS = 4.0


class MainWindow(QMainWindow):
    def __init__(self, start_demo: bool = False) -> None:
        super().__init__()
        self.setWindowTitle("ServerMonitor Client")
        self.resize(1240, 820)
        self.setMinimumSize(1020, 650)
        self.settings = SettingsRepository()
        self.worker: MonitorWorker | DemoMonitorWorker | None = None
        self._retired_workers: list[object] = []
        self._active_profile: ConnectionProfile | None = None
        self._remember_current = False
        self._outage_dialog_shown = False
        self._closing = False
        self._force_close = False
        self._close_deadline: float | None = None

        self.pages = QStackedWidget()
        self.login_page = LoginPage(self.settings)
        self.dashboard_page = DashboardPage()
        self.pages.addWidget(self.login_page)
        self.pages.addWidget(self.dashboard_page)
        self.setCentralWidget(self.pages)

        self.login_page.connect_requested.connect(self._start_connection)
        self.login_page.cancel_requested.connect(self._cancel_connecting)
        self.login_page.profile_delete_requested.connect(self._delete_profile)
        self.dashboard_page.refresh_requested.connect(self._force_refresh)
        self.dashboard_page.interval_changed.connect(self._change_interval)
        self.dashboard_page.disconnect_requested.connect(self._disconnect)

        geometry = self.settings.window_geometry()
        if geometry:
            self.restoreGeometry(geometry)
        if start_demo:
            QTimer.singleShot(0, self.start_demo)

    def _start_connection(self, credentials: ConnectionCredentials, interval: int, remember: bool) -> None:
        self._stop_current_worker()
        self._active_profile = replace(self.login_page.current_profile(), refresh_interval=interval)
        self._remember_current = remember
        self._outage_dialog_shown = False
        self.login_page.show_error("")
        self.login_page.set_busy(True)
        worker = MonitorWorker(credentials, self.settings.known_hosts_path, interval, self)
        self.worker = worker
        self._wire_worker(worker)
        worker.host_key_unknown.connect(lambda error, active=worker: self._confirm_host_key(active, error))
        worker.start()

    def start_demo(self) -> None:
        self._stop_current_worker()
        self._active_profile = None
        self._remember_current = False
        worker = DemoMonitorWorker(2, self)
        self.worker = worker
        self._wire_worker(worker)
        self.dashboard_page.prepare_connection("demo@lab-gpu-01:22", 2)
        self.pages.setCurrentWidget(self.dashboard_page)
        worker.start()

    def _wire_worker(self, worker: object) -> None:
        worker.connected.connect(lambda endpoint, active=worker: self._connected(active, endpoint))
        worker.snapshot_ready.connect(lambda snapshot, active=worker: self._snapshot(active, snapshot))
        worker.status_changed.connect(lambda state, text, active=worker: self._status(active, state, text))
        worker.refresh_warning.connect(lambda message, active=worker: self._refresh_warning(active, message))
        worker.connection_lost.connect(
            lambda message, delay, active=worker: self._connection_lost(active, message, delay)
        )
        worker.connection_recovered.connect(lambda active=worker: self._connection_recovered(active))
        worker.fatal_error.connect(lambda message, active=worker: self._fatal_error(active, message))
        worker.finished.connect(lambda active=worker: self._worker_finished(active))

    def _connected(self, worker: object, endpoint: str) -> None:
        if self._closing or worker is not self.worker:
            return
        if isinstance(worker, DemoMonitorWorker):
            interval = 2
        elif self._active_profile is not None:
            interval = self._active_profile.refresh_interval
        else:
            interval = self.login_page.interval_spin.value()
        self.dashboard_page.prepare_connection(endpoint, interval)
        self.pages.setCurrentWidget(self.dashboard_page)
        self.login_page.set_busy(False)
        if self._remember_current and isinstance(worker, MonitorWorker) and self._active_profile is not None:
            self.settings.save_profile(self._active_profile)
            self.login_page.reload_profiles(prefer_last=True)
        self.login_page.clear_secrets()

    def _snapshot(self, worker: object, snapshot: MonitorSnapshot) -> None:
        if self._closing or worker is not self.worker:
            return
        self._outage_dialog_shown = False
        self.dashboard_page.update_snapshot(snapshot)

    def _status(self, worker: object, state: str, text: str) -> None:
        if not self._closing and worker is self.worker:
            self.dashboard_page.set_status(state, text)

    def _refresh_warning(self, worker: object, message: str) -> None:
        if not self._closing and worker is self.worker:
            self.dashboard_page.show_connection_warning(message)

    def _connection_lost(self, worker: object, message: str, delay: int) -> None:
        if self._closing or worker is not self.worker:
            return
        self.dashboard_page.set_status("reconnecting", f"{delay} 秒后重连")
        self.dashboard_page.show_connection_warning(f"连接已中断：{message} 正在自动重连，最后一次数据已保留。")
        if not self._outage_dialog_shown:
            self._outage_dialog_shown = True
            QMessageBox.warning(
                self,
                "服务器连接中断",
                f"{message}\n\n客户端将自动尝试重新连接；也可以返回登录页更换服务器。",
            )

    def _connection_recovered(self, worker: object) -> None:
        if not self._closing and worker is self.worker:
            self._outage_dialog_shown = False
            self.dashboard_page.set_status("connected", "已重新连接")

    def _fatal_error(self, worker: object, message: str) -> None:
        if self._closing or worker is not self.worker:
            return
        self._active_profile = None
        self.login_page.set_busy(False)
        self.login_page.show_error(message)
        self.pages.setCurrentWidget(self.login_page)
        QMessageBox.critical(self, "连接失败", message)

    def _confirm_host_key(self, worker: MonitorWorker, error: UnknownHostKeyError) -> None:
        if self._closing or worker is not self.worker:
            worker.decide_host_key(False)
            return
        text = (
            f"这是首次连接到 {error.hostname}。\n\n"
            f"密钥类型：{error.key_type}\n"
            f"SHA-256 指纹：\n{error.fingerprint}\n\n"
            "请通过服务器管理员或其他可信渠道核对该指纹。确认信任并保存吗？"
        )
        answer = QMessageBox.question(
            self,
            "确认服务器主机指纹",
            text,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        worker.decide_host_key(answer == QMessageBox.StandardButton.Yes)

    def _force_refresh(self) -> None:
        worker = self.worker
        if worker is not None:
            worker.force_refresh()

    def _change_interval(self, seconds: int) -> None:
        worker = self.worker
        if worker is not None:
            worker.set_interval(seconds)
        if self._remember_current and isinstance(worker, MonitorWorker) and self._active_profile is not None:
            self._active_profile = replace(self._active_profile, refresh_interval=seconds)
            self.settings.save_profile(self._active_profile)
            self.login_page.reload_profiles(prefer_last=True)

    def _delete_profile(self, profile_id: str) -> None:
        self.settings.delete_profile(profile_id)
        self.login_page.reload_profiles()

    def _disconnect(self) -> None:
        self._stop_current_worker()
        self._active_profile = None
        self.pages.setCurrentWidget(self.login_page)
        self.login_page.set_busy(False)

    def _cancel_connecting(self) -> None:
        self._stop_current_worker()
        self._active_profile = None
        self.login_page.set_busy(False)
        self.login_page.show_error("连接已取消。")

    def _stop_current_worker(self) -> None:
        worker = self.worker
        if worker is None:
            return
        self.worker = None
        if worker not in self._retired_workers:
            self._retired_workers.append(worker)
        worker.request_stop()

    def _worker_finished(self, worker: object) -> None:
        if worker is self.worker:
            self.worker = None
            self.login_page.set_busy(False)
        if worker in self._retired_workers:
            self._retired_workers.remove(worker)
        worker.deleteLater()

    def closeEvent(self, event) -> None:  # noqa: N802
        self.settings.save_window_geometry(self.saveGeometry())
        if self._force_close:
            event.accept()
            return
        workers = ([self.worker] if self.worker is not None else []) + list(self._retired_workers)
        running_workers = [worker for worker in workers if worker.isRunning()]
        if not running_workers:
            event.accept()
            return
        for worker in workers:
            worker.request_stop()
        event.ignore()
        if not self._closing:
            self._closing = True
            self._close_deadline = time.monotonic() + SHUTDOWN_TIMEOUT_SECONDS
            self.setEnabled(False)
            self.setWindowTitle("ServerMonitor Client · 正在安全退出…")
            QTimer.singleShot(100, self._close_when_workers_stop)

    def _close_when_workers_stop(self) -> None:
        workers = ([self.worker] if self.worker is not None else []) + list(self._retired_workers)
        if any(worker.isRunning() for worker in workers):
            if self._close_deadline is not None and time.monotonic() >= self._close_deadline:
                self._force_close = True
                self.close()
                return
            QTimer.singleShot(100, self._close_when_workers_stop)
            return
        self.close()
