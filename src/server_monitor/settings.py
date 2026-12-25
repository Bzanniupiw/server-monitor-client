from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path

from PySide6.QtCore import QByteArray, QSettings, QStandardPaths


@dataclass(frozen=True, slots=True)
class ConnectionProfile:
    profile_id: str
    label: str
    host: str
    port: int
    username: str
    auth_method: str
    private_key_path: str
    refresh_interval: int = 5


class SettingsRepository:
    def __init__(self) -> None:
        self._settings = QSettings()

    @property
    def known_hosts_path(self) -> Path:
        root = Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppConfigLocation))
        return root / "known_hosts"

    def profiles(self) -> list[ConnectionProfile]:
        raw = self._settings.value("connections/profiles", "[]", type=str)
        try:
            items = json.loads(raw)
        except (TypeError, json.JSONDecodeError):
            return []
        if not isinstance(items, list):
            return []
        profiles: list[ConnectionProfile] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            try:
                host = str(item["host"]).strip()
                username = str(item["username"]).strip()
                port = int(item["port"])
                auth_method = str(item["auth_method"])
                refresh_interval = int(item.get("refresh_interval", 5))
                if not host or not username or not 1 <= port <= 65_535:
                    continue
                if auth_method not in {"password", "key"}:
                    continue
                profile_id = str(item.get("profile_id", "")).strip()
                if not profile_id:
                    profile_id = f"{username}@{host}:{port}|{auth_method}"
                label = str(item.get("label", "")).strip() or f"{username}@{host}:{port}"
                profiles.append(
                    ConnectionProfile(
                        profile_id=profile_id,
                        label=label,
                        host=host,
                        port=port,
                        username=username,
                        auth_method=auth_method,
                        private_key_path=str(item.get("private_key_path", "")),
                        refresh_interval=max(1, min(300, refresh_interval)),
                    )
                )
            except (KeyError, TypeError, ValueError):
                continue
        return profiles

    def save_profile(self, profile: ConnectionProfile) -> None:
        profiles = [item for item in self.profiles() if item.profile_id != profile.profile_id]
        profiles.insert(0, profile)
        self._settings.setValue(
            "connections/profiles",
            json.dumps([asdict(item) for item in profiles[:10]], ensure_ascii=False),
        )
        self._settings.setValue("connections/last_profile", profile.profile_id)

    def delete_profile(self, profile_id: str) -> None:
        profiles = [item for item in self.profiles() if item.profile_id != profile_id]
        self._settings.setValue(
            "connections/profiles",
            json.dumps([asdict(item) for item in profiles], ensure_ascii=False),
        )
        if self.last_profile_id() == profile_id:
            self._settings.remove("connections/last_profile")

    def last_profile_id(self) -> str:
        return self._settings.value("connections/last_profile", "", type=str)

    def save_window_geometry(self, geometry: QByteArray) -> None:
        self._settings.setValue("window/geometry", geometry)

    def window_geometry(self) -> QByteArray | None:
        value = self._settings.value("window/geometry")
        return value if isinstance(value, QByteArray) else None
