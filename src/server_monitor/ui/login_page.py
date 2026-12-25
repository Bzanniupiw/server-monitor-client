from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from ..models import ConnectionCredentials
from ..settings import ConnectionProfile, SettingsRepository


class LoginPage(QWidget):
    connect_requested = Signal(object, int, bool)
    cancel_requested = Signal()
    profile_delete_requested = Signal(str)

    def __init__(self, settings: SettingsRepository, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.settings = settings
        self._busy = False
        self.setObjectName("AppRoot")
        self.setMinimumSize(720, 650)
        self._build_ui()
        self.reload_profiles()

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(28, 28, 28, 28)
        outer.addStretch()

        card = QFrame()
        card.setObjectName("LoginCard")
        card.setMaximumWidth(540)
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(38, 34, 38, 34)
        card_layout.setSpacing(16)

        brand = QLabel("SERVERMONITOR")
        brand.setObjectName("BrandMark")
        title = QLabel("连接服务器")
        title.setObjectName("PageTitle")
        subtitle = QLabel("通过安全的 SSH 会话查看 CPU、内存和 GPU 任务状态")
        subtitle.setObjectName("Muted")
        subtitle.setWordWrap(True)
        card_layout.addWidget(brand)
        card_layout.addWidget(title)
        card_layout.addWidget(subtitle)
        card_layout.addSpacing(6)

        history_row = QHBoxLayout()
        self.profile_combo = QComboBox()
        self.profile_combo.addItem("选择历史连接…", None)
        self.profile_combo.currentIndexChanged.connect(self._profile_selected)
        self.delete_profile_button = QPushButton("删除")
        self.delete_profile_button.setEnabled(False)
        self.delete_profile_button.clicked.connect(self._delete_profile)
        history_row.addWidget(self.profile_combo, 1)
        history_row.addWidget(self.delete_profile_button)
        card_layout.addLayout(history_row)

        form = QFormLayout()
        form.setHorizontalSpacing(14)
        form.setVerticalSpacing(12)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        self.host_edit = QLineEdit()
        self.host_edit.setPlaceholderText("例如 192.168.1.20 或 gpu.example.com")
        self.host_edit.setAccessibleName("服务器地址")
        self.port_spin = QSpinBox()
        self.port_spin.setRange(1, 65535)
        self.port_spin.setValue(22)
        self.port_spin.setAccessibleName("SSH 端口")
        host_row = QHBoxLayout()
        host_row.setContentsMargins(0, 0, 0, 0)
        host_row.addWidget(self.host_edit, 1)
        host_row.addWidget(self.port_spin)
        host_widget = QWidget()
        host_widget.setLayout(host_row)

        self.username_edit = QLineEdit()
        self.username_edit.setPlaceholderText("Linux 用户名")
        self.username_edit.setAccessibleName("用户名")
        self.auth_combo = QComboBox()
        self.auth_combo.addItem("密码", "password")
        self.auth_combo.addItem("私钥文件", "key")
        self.auth_combo.currentIndexChanged.connect(self._auth_changed)

        self.auth_stack = QStackedWidget()
        password_page = QWidget()
        password_layout = QHBoxLayout(password_page)
        password_layout.setContentsMargins(0, 0, 0, 0)
        self.password_edit = QLineEdit()
        self.password_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.password_edit.setPlaceholderText("SSH 密码")
        self.password_edit.setAccessibleName("SSH 密码")
        password_layout.addWidget(self.password_edit)

        key_page = QWidget()
        key_layout = QVBoxLayout(key_page)
        key_layout.setContentsMargins(0, 0, 0, 0)
        key_layout.setSpacing(8)
        key_path_row = QHBoxLayout()
        self.key_path_edit = QLineEdit()
        self.key_path_edit.setPlaceholderText("选择 OpenSSH 私钥文件")
        self.key_path_edit.setAccessibleName("私钥文件路径")
        browse_button = QPushButton("浏览…")
        browse_button.clicked.connect(self._browse_key)
        key_path_row.addWidget(self.key_path_edit, 1)
        key_path_row.addWidget(browse_button)
        self.passphrase_edit = QLineEdit()
        self.passphrase_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.passphrase_edit.setPlaceholderText("私钥口令（如果有）")
        self.passphrase_edit.setAccessibleName("私钥口令")
        key_layout.addLayout(key_path_row)
        key_layout.addWidget(self.passphrase_edit)
        self.auth_stack.addWidget(password_page)
        self.auth_stack.addWidget(key_page)

        for line_edit in (
            self.host_edit,
            self.username_edit,
            self.password_edit,
            self.key_path_edit,
            self.passphrase_edit,
        ):
            line_edit.returnPressed.connect(self._submit)

        form.addRow("服务器", host_widget)
        form.addRow("用户名", self.username_edit)
        form.addRow("认证方式", self.auth_combo)
        form.addRow("凭证", self.auth_stack)
        card_layout.addLayout(form)

        options = QHBoxLayout()
        self.remember_checkbox = QCheckBox("保存此连接配置（不保存密码）")
        self.remember_checkbox.setChecked(True)
        self.interval_spin = QSpinBox()
        self.interval_spin.setRange(1, 300)
        self.interval_spin.setValue(5)
        self.interval_spin.setSuffix(" 秒刷新")
        options.addWidget(self.remember_checkbox)
        options.addStretch()
        options.addWidget(self.interval_spin)
        card_layout.addLayout(options)

        self.error_label = QLabel("")
        self.error_label.setObjectName("ErrorText")
        self.error_label.setWordWrap(True)
        self.error_label.hide()
        card_layout.addWidget(self.error_label)

        self.connect_button = QPushButton("连接")
        self.connect_button.setObjectName("PrimaryButton")
        self.connect_button.setMinimumHeight(42)
        self.connect_button.setDefault(True)
        self.connect_button.clicked.connect(self._button_clicked)
        card_layout.addWidget(self.connect_button)

        security_note = QLabel("首次连接会显示服务器主机指纹；确认后才会保存并信任。")
        security_note.setObjectName("Muted")
        security_note.setWordWrap(True)
        card_layout.addWidget(security_note)

        center_row = QHBoxLayout()
        center_row.addStretch()
        center_row.addWidget(card)
        center_row.addStretch()
        outer.addLayout(center_row)
        outer.addStretch()

    def reload_profiles(self, prefer_last: bool = False) -> None:
        selected = self.profile_combo.currentData() if self.profile_combo.count() else None
        selected_id = selected.profile_id if isinstance(selected, ConnectionProfile) else None
        target_id = (
            self.settings.last_profile_id()
            if prefer_last
            else (selected_id or self.settings.last_profile_id())
        )
        self.profile_combo.blockSignals(True)
        self.profile_combo.clear()
        self.profile_combo.addItem("选择历史连接…", None)
        select_index = 0
        for profile in self.settings.profiles():
            self.profile_combo.addItem(profile.label, profile)
            if profile.profile_id == target_id:
                select_index = self.profile_combo.count() - 1
        self.profile_combo.setCurrentIndex(select_index)
        self.profile_combo.blockSignals(False)
        if select_index:
            self._profile_selected(select_index)
        else:
            self.delete_profile_button.setEnabled(False)

    def set_busy(self, busy: bool, message: str = "") -> None:
        self._busy = busy
        for widget in (
            self.profile_combo,
            self.host_edit,
            self.port_spin,
            self.username_edit,
            self.auth_combo,
            self.auth_stack,
            self.remember_checkbox,
            self.interval_spin,
        ):
            widget.setEnabled(not busy)
        has_profile = isinstance(self.profile_combo.currentData(), ConnectionProfile)
        self.delete_profile_button.setEnabled(not busy and has_profile)
        self.connect_button.setEnabled(True)
        self.connect_button.setText(message or ("取消连接" if busy else "连接"))

    def show_error(self, message: str) -> None:
        self.error_label.setText(message)
        self.error_label.setVisible(bool(message))

    def clear_secrets(self) -> None:
        self.password_edit.clear()
        self.passphrase_edit.clear()

    def current_profile(self) -> ConnectionProfile:
        credentials = self._credentials()
        profile_id = f"{credentials.username}@{credentials.host}:{credentials.port}|{credentials.auth_method}"
        existing_label = next(
            (item.label for item in self.settings.profiles() if item.profile_id == profile_id),
            "",
        )
        return ConnectionProfile(
            profile_id=profile_id,
            label=existing_label or credentials.endpoint,
            host=credentials.host,
            port=credentials.port,
            username=credentials.username,
            auth_method=credentials.auth_method,
            private_key_path=credentials.private_key_path,
            refresh_interval=self.interval_spin.value(),
        )

    def _credentials(self) -> ConnectionCredentials:
        auth_method = self.auth_combo.currentData()
        return ConnectionCredentials(
            host=self.host_edit.text().strip(),
            port=self.port_spin.value(),
            username=self.username_edit.text().strip(),
            auth_method=auth_method,
            password=self.password_edit.text() if auth_method == "password" else "",
            private_key_path=self.key_path_edit.text().strip() if auth_method == "key" else "",
            passphrase=self.passphrase_edit.text() if auth_method == "key" else "",
        )

    def _submit(self) -> None:
        if self._busy:
            return
        self.show_error("")
        credentials = self._credentials()
        if not credentials.host:
            self.show_error("请输入服务器 IP 地址或域名。")
            self.host_edit.setFocus()
            return
        if not credentials.username:
            self.show_error("请输入 Linux 用户名。")
            self.username_edit.setFocus()
            return
        if credentials.auth_method == "password" and not credentials.password:
            self.show_error("请输入 SSH 密码。")
            self.password_edit.setFocus()
            return
        if credentials.auth_method == "key":
            if not credentials.private_key_path:
                self.show_error("请选择 SSH 私钥文件。")
                self.key_path_edit.setFocus()
                return
            if not Path(credentials.private_key_path).is_file():
                self.show_error("指定的私钥文件不存在或无法读取。")
                self.key_path_edit.setFocus()
                return
        self.connect_requested.emit(
            credentials,
            self.interval_spin.value(),
            self.remember_checkbox.isChecked(),
        )

    def _button_clicked(self) -> None:
        if self._busy:
            self.cancel_requested.emit()
        else:
            self._submit()

    def _profile_selected(self, index: int) -> None:
        profile = self.profile_combo.itemData(index)
        self.delete_profile_button.setEnabled(not self._busy and isinstance(profile, ConnectionProfile))
        if not isinstance(profile, ConnectionProfile):
            return
        self.host_edit.setText(profile.host)
        self.port_spin.setValue(profile.port)
        self.username_edit.setText(profile.username)
        auth_index = self.auth_combo.findData(profile.auth_method)
        self.auth_combo.setCurrentIndex(max(0, auth_index))
        self.key_path_edit.setText(profile.private_key_path)
        self.interval_spin.setValue(profile.refresh_interval)
        self.password_edit.clear()
        self.passphrase_edit.clear()

    def _delete_profile(self) -> None:
        profile = self.profile_combo.currentData()
        if isinstance(profile, ConnectionProfile):
            self.profile_delete_requested.emit(profile.profile_id)

    def _auth_changed(self, index: int) -> None:
        self.auth_stack.setCurrentIndex(0 if self.auth_combo.itemData(index) == "password" else 1)

    def _browse_key(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "选择 SSH 私钥", str(Path.home()), "所有文件 (*)")
        if path:
            self.key_path_edit.setText(path)
