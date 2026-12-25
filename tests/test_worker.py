from __future__ import annotations

from pathlib import Path

import paramiko
import pytest

from server_monitor.models import ConnectionCredentials
from server_monitor.ssh_session import (
    SshAuthenticationError,
    SshHostKeyMismatchError,
    SshSessionError,
    UnknownHostKeyError,
)
from server_monitor.worker import MonitorWorker


def _credentials(host: str = "gpu.example.org", port: int = 22) -> ConnectionCredentials:
    return ConnectionCredentials(host, port, "alice", "key", private_key_path="id_ed25519")


class RecordingSession:
    def __init__(
        self,
        connect_behaviors: list[Exception | None] | None = None,
    ) -> None:
        self._connect_behaviors = list(connect_behaviors or [None])
        self.connect_calls = 0
        self.close_calls = 0
        self.trusted_errors: list[UnknownHostKeyError] = []

    def connect(self) -> None:
        self.connect_calls += 1
        index = min(self.connect_calls - 1, len(self._connect_behaviors) - 1)
        behavior = self._connect_behaviors[index]
        if behavior is not None:
            raise behavior

    def trust_host_key(self, error: UnknownHostKeyError) -> None:
        self.trusted_errors.append(error)

    def close(self) -> None:
        self.close_calls += 1


class RecordingCollector:
    def __init__(self, behaviors: list[object]) -> None:
        self._behaviors = list(behaviors)
        self.calls = 0

    def collect(self) -> object:
        self.calls += 1
        index = min(self.calls - 1, len(self._behaviors) - 1)
        item = self._behaviors[index]
        if isinstance(item, Exception):
            raise item
        return item


def _install_fakes(
    monkeypatch: pytest.MonkeyPatch,
    session: RecordingSession,
    collector: RecordingCollector,
) -> None:
    import server_monitor.worker as worker_module

    monkeypatch.setattr(worker_module, "SshSession", lambda *_: session)
    monkeypatch.setattr(worker_module, "ServerMetricsCollector", lambda *_: collector)


@pytest.mark.parametrize(
    "error",
    [
        SshAuthenticationError("bad credentials"),
        SshHostKeyMismatchError("host key mismatch"),
        SshSessionError("connection refused"),
    ],
)
def test_initial_connect_errors_emit_fatal_without_retrying(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, error: Exception
) -> None:
    session = RecordingSession([error])
    collector = RecordingCollector([object()])
    _install_fakes(monkeypatch, session, collector)
    worker = MonitorWorker(_credentials(), tmp_path / "known_hosts")
    errors: list[str] = []
    worker.fatal_error.connect(errors.append)

    worker.run()

    assert session.connect_calls == 1
    assert collector.calls == 0
    assert errors == [str(error)]
    assert session.close_calls >= 1


def test_host_key_confirmation_accept_and_reject(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    unknown_error = UnknownHostKeyError("gpu.example.org", paramiko.ECDSAKey.generate())

    # Accept path
    session = RecordingSession([unknown_error, None])
    collector = RecordingCollector([object()])
    _install_fakes(monkeypatch, session, collector)
    worker = MonitorWorker(_credentials(), tmp_path / "known_hosts")
    worker.host_key_unknown.connect(lambda _err: worker.decide_host_key(True))
    monkeypatch.setattr(worker, "_interruptible_wait", lambda _s: (worker.request_stop(), True)[1])

    worker.run()

    assert session.connect_calls == 2
    assert session.trusted_errors == [unknown_error]
    assert collector.calls == 1

    # Reject path
    session2 = RecordingSession([unknown_error])
    collector2 = RecordingCollector([object()])
    _install_fakes(monkeypatch, session2, collector2)
    worker2 = MonitorWorker(_credentials(), tmp_path / "known_hosts")
    errors: list[str] = []
    worker2.fatal_error.connect(errors.append)
    worker2.host_key_unknown.connect(lambda _err: worker2.decide_host_key(False))

    worker2.run()

    assert session2.trusted_errors == []
    assert collector2.calls == 0
    assert errors == ["已取消信任该服务器，连接未建立。"]


def test_disconnect_reconnects_with_backoff_and_emits_recovery(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    session = RecordingSession([None, SshSessionError("still down"), None])
    collector = RecordingCollector([SshSessionError("network dropped"), object()])
    _install_fakes(monkeypatch, session, collector)
    worker = MonitorWorker(_credentials(), tmp_path / "known_hosts", refresh_interval=5)

    lost_events: list[tuple[str, int]] = []
    recovered: list[bool] = []
    waits: list[int] = []
    worker.connection_lost.connect(lambda msg, delay: lost_events.append((msg, delay)))
    worker.connection_recovered.connect(lambda: recovered.append(True))

    def wait(seconds: int) -> bool:
        waits.append(seconds)
        if len(waits) >= 3:
            worker.request_stop()
            return True
        return False

    monkeypatch.setattr(worker, "_interruptible_wait", wait)
    worker.run()

    assert lost_events == [("network dropped", 1), ("still down", 2)]
    assert waits == [1, 2, 5]
    assert recovered == [True]
    assert session.connect_calls == 3


def test_non_ssh_collection_error_emits_warning_signal_and_short_status(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    session = RecordingSession([None])
    collector = RecordingCollector([RuntimeError("permission denied on /proc/meminfo")])
    _install_fakes(monkeypatch, session, collector)
    worker = MonitorWorker(_credentials(), tmp_path / "known_hosts")

    statuses: list[tuple[str, str]] = []
    warnings: list[str] = []
    worker.status_changed.connect(lambda state, text: statuses.append((state, text)))
    worker.refresh_warning.connect(warnings.append)
    monkeypatch.setattr(worker, "_interruptible_wait", lambda _s: (worker.request_stop(), True)[1])

    worker.run()

    assert ("warning", "采集异常") in statuses
    assert warnings == ["本次数据刷新失败：permission denied on /proc/meminfo"]


def test_request_stop_closes_active_session(tmp_path: Path) -> None:
    session = RecordingSession()
    worker = MonitorWorker(_credentials(), tmp_path / "known_hosts")
    worker._session = session  # type: ignore[assignment]

    worker.request_stop()

    assert session.close_calls == 1
