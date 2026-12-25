from __future__ import annotations

import threading
import time
from pathlib import Path

from PySide6.QtCore import QThread, Signal

from .collector import ServerMetricsCollector
from .models import ConnectionCredentials
from .ssh_session import (
    SshAuthenticationError,
    SshHostKeyMismatchError,
    SshSession,
    SshSessionError,
    UnknownHostKeyError,
)


class MonitorWorker(QThread):
    connected = Signal(str)
    snapshot_ready = Signal(object)
    status_changed = Signal(str, str)
    refresh_warning = Signal(str)
    connection_lost = Signal(str, int)
    connection_recovered = Signal()
    fatal_error = Signal(str)
    host_key_unknown = Signal(object)

    def __init__(
        self,
        credentials: ConnectionCredentials,
        known_hosts_path: Path,
        refresh_interval: int = 5,
        parent: object | None = None,
    ) -> None:
        super().__init__(parent)
        self.credentials = credentials
        self.known_hosts_path = known_hosts_path
        self._interval = max(1, int(refresh_interval))
        self._interval_lock = threading.Lock()
        self._wait_condition = threading.Condition()
        self._wake_version = 0
        self._stop_event = threading.Event()
        self._host_key_event = threading.Event()
        self._trust_host_key = False
        self._session_lock = threading.Lock()
        self._session: SshSession | None = None

    def set_interval(self, seconds: int) -> None:
        with self._interval_lock:
            self._interval = max(1, int(seconds))
        self._signal_wake()

    def force_refresh(self) -> None:
        self._signal_wake()

    def decide_host_key(self, trust: bool) -> None:
        self._trust_host_key = trust
        self._host_key_event.set()

    def request_stop(self) -> None:
        self._stop_event.set()
        self._host_key_event.set()
        self._signal_wake()
        with self._session_lock:
            session = self._session
        if session is not None:
            session.close()

    def _signal_wake(self) -> None:
        with self._wait_condition:
            self._wake_version += 1
            self._wait_condition.notify_all()

    def run(self) -> None:
        session = SshSession(self.credentials, self.known_hosts_path)
        with self._session_lock:
            self._session = session
        if self._stop_event.is_set():
            session.close()
            with self._session_lock:
                self._session = None
            return

        connected_once = False
        retry_index = 0
        retry_delays = (1, 2, 5, 10, 30)

        try:
            while not self._stop_event.is_set():
                try:
                    self.status_changed.emit("connecting" if not connected_once else "reconnecting", "正在连接服务器…")
                    self._connect_with_host_key_confirmation(session)
                except SshAuthenticationError as exc:
                    if self._stop_event.is_set():
                        return
                    self.fatal_error.emit(str(exc))
                    return
                except SshHostKeyMismatchError as exc:
                    if self._stop_event.is_set():
                        return
                    self.fatal_error.emit(str(exc))
                    return
                except UnknownHostKeyError:
                    if self._stop_event.is_set():
                        return
                    self.fatal_error.emit("已取消信任该服务器，连接未建立。")
                    return
                except SshSessionError as exc:
                    if self._stop_event.is_set():
                        return
                    session.close()
                    if not connected_once:
                        self.fatal_error.emit(str(exc))
                        return
                    delay = retry_delays[min(retry_index, len(retry_delays) - 1)]
                    retry_index += 1
                    self.connection_lost.emit(str(exc), delay)
                    if self._interruptible_wait(delay):
                        return
                    continue

                if self._stop_event.is_set():
                    return
                collector = ServerMetricsCollector(session)
                awaiting_recovery = connected_once
                if not connected_once:
                    connected_once = True
                    self.connected.emit(self.credentials.endpoint)

                while not self._stop_event.is_set():
                    try:
                        self.status_changed.emit("refreshing", "正在刷新…")
                        snapshot = collector.collect()
                        if self._stop_event.is_set():
                            return
                        if awaiting_recovery:
                            self.connection_recovered.emit()
                            awaiting_recovery = False
                        retry_index = 0
                        self.snapshot_ready.emit(snapshot)
                        self.status_changed.emit("connected", "已连接")
                    except SshSessionError as exc:
                        if self._stop_event.is_set():
                            return
                        session.close()
                        delay = retry_delays[min(retry_index, len(retry_delays) - 1)]
                        retry_index += 1
                        self.connection_lost.emit(str(exc), delay)
                        if self._interruptible_wait(delay):
                            return
                        break
                    except Exception as exc:
                        if self._stop_event.is_set():
                            return
                        if awaiting_recovery:
                            self.connection_recovered.emit()
                            awaiting_recovery = False
                        self.status_changed.emit("warning", "采集异常")
                        self.refresh_warning.emit(f"本次数据刷新失败：{exc}")

                    with self._interval_lock:
                        interval = self._interval
                    if self._interruptible_wait(interval):
                        return
        except Exception as exc:
            if not self._stop_event.is_set():
                self.fatal_error.emit(f"后台监控发生错误：{exc}")
        finally:
            try:
                session.close()
            finally:
                with self._session_lock:
                    self._session = None

    def _connect_with_host_key_confirmation(self, session: SshSession) -> None:
        try:
            session.connect()
        except UnknownHostKeyError as exc:
            self._trust_host_key = False
            self._host_key_event.clear()
            self.host_key_unknown.emit(exc)
            while not self._stop_event.is_set():
                if self._host_key_event.wait(0.2):
                    break
            if self._stop_event.is_set() or not self._trust_host_key:
                raise
            session.trust_host_key(exc)
            session.connect()

    def _interruptible_wait(self, seconds: int) -> bool:
        with self._wait_condition:
            if self._stop_event.is_set():
                return True
            start_version = self._wake_version
            deadline = time.monotonic() + max(0, seconds)
            while not self._stop_event.is_set() and self._wake_version == start_version:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                self._wait_condition.wait(remaining)
            return self._stop_event.is_set()
