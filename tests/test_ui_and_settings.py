from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication

from server_monitor.models import ConnectionCredentials, GpuMetrics
from server_monitor.settings import ConnectionProfile, SettingsRepository
from server_monitor.ui.dashboard_page import DashboardPage, GpuCard
from server_monitor.ui.login_page import LoginPage
from server_monitor.ui.main_window import MainWindow
from server_monitor.worker import MonitorWorker


@pytest.fixture(scope="session")
def qt_app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app  # type: ignore[return-value]


@pytest.fixture()
def isolated_settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> SettingsRepository:
    ini_path = tmp_path / "settings.ini"
    monkeypatch.setattr(
        "server_monitor.settings.QSettings",
        lambda: QSettings(str(ini_path), QSettings.Format.IniFormat),
    )
    return SettingsRepository()


def test_settings_repository_saves_dedupes_caps_and_deletes(isolated_settings: SettingsRepository) -> None:
    for idx in range(12):
        isolated_settings.save_profile(
            ConnectionProfile(
                profile_id=f"u{idx}@host-{idx}:22|password",
                label=f"Server {idx}",
                host=f"host-{idx}",
                port=22,
                username=f"u{idx}",
                auth_method="password",
                private_key_path="",
                refresh_interval=idx + 1,
            )
        )

    saved = isolated_settings.profiles()
    assert len(saved) == 10
    assert saved[0].host == "host-11"
    assert isolated_settings.last_profile_id() == "u11@host-11:22|password"

    isolated_settings.delete_profile("u11@host-11:22|password")
    assert isolated_settings.last_profile_id() == ""
    assert len(isolated_settings.profiles()) == 9


def test_login_page_delete_button_and_enter_submit(
    qt_app: QApplication, isolated_settings: SettingsRepository
) -> None:
    page = LoginPage(isolated_settings)
    assert page.delete_profile_button.isEnabled() is False

    page.set_busy(True)
    page.set_busy(False)
    assert page.delete_profile_button.isEnabled() is False

    submitted: list[tuple[ConnectionCredentials, int, bool]] = []
    page.connect_requested.connect(lambda c, i, r: submitted.append((c, i, r)))
    page.host_edit.setText("gpu.example.com")
    page.username_edit.setText("alice")
    page.password_edit.setText("secret")
    page.password_edit.returnPressed.emit()

    assert len(submitted) == 1
    assert submitted[0][0].host == "gpu.example.com"


def test_switching_server_does_not_overwrite_previous_profile_on_interval_change(
    qt_app: QApplication,
    isolated_settings: SettingsRepository,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    profile_a = ConnectionProfile(
        profile_id="alice@server-a:22|password",
        label="Cluster A",
        host="server-a",
        port=22,
        username="alice",
        auth_method="password",
        private_key_path="",
        refresh_interval=5,
    )
    isolated_settings.save_profile(profile_a)
    monkeypatch.setattr("server_monitor.ui.main_window.SettingsRepository", lambda: isolated_settings)

    window = MainWindow()
    assert window.login_page.host_edit.text() == "server-a"

    # Edit fields to connect to server-b while combo still points to server-a
    window.login_page.host_edit.setText("server-b")
    window.login_page.password_edit.setText("secret")
    creds = ConnectionCredentials("server-b", 22, "alice", "password", password="secret")

    # Simulate _start_connection without launching a real thread
    window._active_profile = window.login_page.current_profile()
    window._remember_current = True
    worker = MonitorWorker(creds, isolated_settings.known_hosts_path, 5, window)
    window.worker = worker

    window._connected(worker, creds.endpoint)

    assert window.login_page.host_edit.text() == "server-b"
    assert isolated_settings.last_profile_id() == "alice@server-b:22|password"

    window._change_interval(15)

    profiles_by_id = {p.profile_id: p for p in isolated_settings.profiles()}
    assert profiles_by_id["alice@server-a:22|password"].refresh_interval == 5
    assert profiles_by_id["alice@server-b:22|password"].refresh_interval == 15
    assert isolated_settings.last_profile_id() == "alice@server-b:22|password"
    window.worker = None
    window.close()


def test_gpu_card_renders_dash_for_missing_vram_and_dashboard_toggles_shortcut(qt_app: QApplication) -> None:
    card = GpuCard(0)
    card.update_gpu(GpuMetrics(0, "GPU-0", "NVIDIA MIG", None, None, None, None))
    assert card.gpu_value.text() == "—"
    assert card.memory_value.text() == "—"
    assert card.temperature_label.text() == "温度 —"

    dashboard = DashboardPage()
    dashboard.set_status("reconnecting", "5 秒后重连")
    assert dashboard.refresh_button.isEnabled() is False
    assert dashboard._refresh_shortcut.isEnabled() is False
    dashboard.set_status("connected", "已连接")
    assert dashboard.refresh_button.isEnabled() is True
    assert dashboard._refresh_shortcut.isEnabled() is True
