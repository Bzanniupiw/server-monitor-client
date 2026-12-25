from __future__ import annotations

import threading
from pathlib import Path

import paramiko
import pytest
from paramiko.hostkeys import InvalidHostKey

from server_monitor.models import ConnectionCredentials
from server_monitor.ssh_session import (
    SshAuthenticationError,
    SshHostKeyMismatchError,
    SshSession,
    SshSessionError,
    UnknownHostKeyError,
)


class FakeTransport:
    def __init__(self) -> None:
        self.keepalive: int | None = None

    def is_active(self) -> bool:
        return True

    def is_authenticated(self) -> bool:
        return True

    def set_keepalive(self, seconds: int) -> None:
        self.keepalive = seconds


class FakeClient:
    def __init__(self) -> None:
        self.transport = FakeTransport()
        self.connect_kwargs: dict[str, object] = {}
        self.policy = None
        self.closed = False
        self.host_keys = paramiko.HostKeys()

    def load_system_host_keys(self) -> None:
        pass

    def load_host_keys(self, path: str) -> None:
        self.host_keys.load(path)

    def get_host_keys(self) -> paramiko.HostKeys:
        return self.host_keys

    def set_missing_host_key_policy(self, policy: object) -> None:
        self.policy = policy

    def connect(self, **kwargs: object) -> None:
        self.connect_kwargs = kwargs

    def get_transport(self) -> FakeTransport:
        return self.transport

    def close(self) -> None:
        self.closed = True


def test_credentials_repr_redacts_password_and_passphrase() -> None:
    credentials = ConnectionCredentials(
        host="gpu.example.com",
        port=22,
        username="alice",
        auth_method="key",
        password="do-not-print-password",
        private_key_path="id_ed25519",
        passphrase="do-not-print-passphrase",
    )

    rendered = repr(credentials)

    assert "do-not-print-password" not in rendered
    assert "do-not-print-passphrase" not in rendered


@pytest.mark.parametrize(
    ("credentials", "expected_secret_key", "expected_secret"),
    [
        (
            ConnectionCredentials("host", 22, "alice", "password", password="server-secret"),
            "password",
            "server-secret",
        ),
        (
            ConnectionCredentials(
                "host",
                2222,
                "alice",
                "key",
                private_key_path="C:/keys/id_ed25519",
                passphrase="key-secret",
            ),
            "passphrase",
            "key-secret",
        ),
    ],
)
def test_connect_disables_agent_and_uses_the_selected_secret_only(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    credentials: ConnectionCredentials,
    expected_secret_key: str,
    expected_secret: str,
) -> None:
    import server_monitor.ssh_session as module

    client = FakeClient()
    monkeypatch.setattr(module.paramiko, "SSHClient", lambda: client)
    session = SshSession(credentials, tmp_path / "known_hosts")

    session.connect()

    assert client.connect_kwargs["allow_agent"] is False
    assert client.connect_kwargs["look_for_keys"] is False
    assert client.connect_kwargs[expected_secret_key] == expected_secret
    if credentials.auth_method == "key":
        assert "password" not in client.connect_kwargs
        assert client.connect_kwargs["key_filename"] == credentials.private_key_path
    else:
        assert "passphrase" not in client.connect_kwargs
        assert "key_filename" not in client.connect_kwargs
    assert client.transport.keepalive == 30


def test_connect_tolerates_invalid_host_key_entries_in_system_and_local_known_hosts(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import server_monitor.ssh_session as module

    key = paramiko.ECDSAKey.generate()
    sys_key = paramiko.ECDSAKey.generate()
    valid_line = f"gpu.example.com {key.get_name()} {key.get_base64()}\n"
    local_known_hosts = tmp_path / "known_hosts"
    local_known_hosts.write_text(
        "@cert-authority *.example.com ssh-ed25519 AAAA\n" + valid_line,
        encoding="utf-8",
    )
    fake_home = tmp_path / "home"
    (fake_home / ".ssh").mkdir(parents=True)
    (fake_home / ".ssh" / "known_hosts").write_text(
        "@revoked * ssh-ed25519 AAAA\n"
        f"sys.example.com {sys_key.get_name()} {sys_key.get_base64()}\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: fake_home))

    class FailingSystemKeysClient(FakeClient):
        def load_system_host_keys(self) -> None:
            raise InvalidHostKey("@revoked ...", ValueError("bad padding"))

    client = FailingSystemKeysClient()
    monkeypatch.setattr(module.paramiko, "SSHClient", lambda: client)
    credentials = ConnectionCredentials("gpu.example.com", 22, "alice", "password", password="secret")
    session = SshSession(credentials, local_known_hosts)

    session.connect()

    assert client.host_keys.check("gpu.example.com", key) is True
    assert client.host_keys.check("sys.example.com", sys_key) is True


def test_connect_maps_encrypted_key_and_host_key_mismatch_errors(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import server_monitor.ssh_session as module

    credentials = ConnectionCredentials("gpu.example.com", 22, "alice", "key", private_key_path="id_ed25519")

    class PassphraseClient(FakeClient):
        def connect(self, **kwargs: object) -> None:
            raise paramiko.PasswordRequiredException("private key file is encrypted")

    monkeypatch.setattr(module.paramiko, "SSHClient", lambda: PassphraseClient())
    with pytest.raises(SshAuthenticationError, match="私钥已加密"):
        SshSession(credentials, tmp_path / "known_hosts").connect()

    expected_key = paramiko.ECDSAKey.generate()
    got_key = paramiko.ECDSAKey.generate()

    class MismatchClient(FakeClient):
        def connect(self, **kwargs: object) -> None:
            raise paramiko.BadHostKeyException("gpu.example.com", got_key, expected_key)

    monkeypatch.setattr(module.paramiko, "SSHClient", lambda: MismatchClient())
    with pytest.raises(SshHostKeyMismatchError) as exc_info:
        SshSession(credentials, tmp_path / "known_hosts").connect()
    assert "SHA256:" in str(exc_info.value)
    assert "known_hosts" in str(exc_info.value)


def test_trust_host_key_saves_atomically_and_tolerates_corrupt_existing_lines(tmp_path: Path) -> None:
    known_hosts = tmp_path / "nested" / "known_hosts"
    known_hosts.parent.mkdir(parents=True, exist_ok=True)
    known_hosts.write_text("@cert-authority *.example.com ssh-ed25519 AAAA\n", encoding="utf-8")

    key = paramiko.ECDSAKey.generate()
    error = UnknownHostKeyError("gpu.example.com", key)
    credentials = ConnectionCredentials("gpu.example.com", 22, "alice", "password", password="secret")
    session = SshSession(credentials, known_hosts)

    session.trust_host_key(error)

    reloaded = paramiko.HostKeys(str(known_hosts))
    assert reloaded.check("gpu.example.com", key) is True


class FakeStdin:
    def close(self) -> None:
        pass


class NeverEndingChannel:
    def __init__(self) -> None:
        self.closed = False
        self.eof_received = False

    def recv_ready(self) -> bool:
        return False

    def recv_stderr_ready(self) -> bool:
        return False

    def exit_status_ready(self) -> bool:
        return False

    def close(self) -> None:
        self.closed = True


class FakeStream:
    def __init__(self, channel: NeverEndingChannel) -> None:
        self.channel = channel

    def close(self) -> None:
        pass


class CommandClient(FakeClient):
    def __init__(self, channel: NeverEndingChannel) -> None:
        super().__init__()
        self.channel = channel

    def exec_command(self, command: str, timeout: float, get_pty: bool):
        stream = FakeStream(self.channel)
        return FakeStdin(), stream, stream


def test_remote_command_has_a_total_deadline(tmp_path: Path) -> None:
    credentials = ConnectionCredentials("host", 22, "alice", "password", password="secret")
    session = SshSession(credentials, tmp_path / "known_hosts")
    channel = NeverEndingChannel()
    session._client = CommandClient(channel)  # type: ignore[attr-defined]

    with pytest.raises(SshSessionError, match="执行超时"):
        session.run("never-finishes", timeout=0.03)

    assert channel.closed is True


def test_blocking_exec_command_is_aborted_by_watchdog_deadline(tmp_path: Path) -> None:
    class HangingExecChannel:
        def __init__(self) -> None:
            self.closed_event = threading.Event()

        def settimeout(self, timeout: float) -> None:
            pass

        def exec_command(self, command: str) -> None:
            self.closed_event.wait(2.0)
            raise paramiko.SSHException("Channel closed.")

        def close(self) -> None:
            self.closed_event.set()

    class SessionTransport(FakeTransport):
        def __init__(self, channel: HangingExecChannel) -> None:
            super().__init__()
            self.channel = channel

        def open_session(self, timeout: float | None = None) -> HangingExecChannel:
            return self.channel

    channel = HangingExecChannel()
    client = FakeClient()
    client.transport = SessionTransport(channel)  # type: ignore[assignment]
    credentials = ConnectionCredentials("host", 22, "alice", "password", password="secret")
    session = SshSession(credentials, tmp_path / "known_hosts")
    session._client = client  # type: ignore[attr-defined]

    with pytest.raises(SshSessionError, match="执行超时"):
        session.run("hangs-before-reply", timeout=0.08)

    assert channel.closed_event.is_set() is True


def test_run_returns_output_and_closes_channel_on_normal_exit(tmp_path: Path) -> None:
    class CompletedChannel:
        def __init__(self) -> None:
            self._stdout = [b"hello "]
            self._stderr = [b"warn"]
            self.eof_received = True
            self.closed = False
            self.write_shutdown = False

        def settimeout(self, timeout: float) -> None:
            pass

        def exec_command(self, command: str) -> None:
            pass

        def shutdown_write(self) -> None:
            self.write_shutdown = True

        def recv_ready(self) -> bool:
            return bool(self._stdout)

        def recv(self, size: int) -> bytes:
            return self._stdout.pop(0)

        def recv_stderr_ready(self) -> bool:
            return bool(self._stderr)

        def recv_stderr(self, size: int) -> bytes:
            return self._stderr.pop(0)

        def exit_status_ready(self) -> bool:
            return True

        def recv_exit_status(self) -> int:
            return 0

        def close(self) -> None:
            self.closed = True

    class SessionTransport(FakeTransport):
        def __init__(self, channel: CompletedChannel) -> None:
            super().__init__()
            self.channel = channel

        def open_session(self, timeout: float | None = None) -> CompletedChannel:
            return self.channel

    channel = CompletedChannel()
    client = FakeClient()
    client.transport = SessionTransport(channel)  # type: ignore[assignment]
    credentials = ConnectionCredentials("host", 22, "alice", "password", password="secret")
    session = SshSession(credentials, tmp_path / "known_hosts")
    session._client = client  # type: ignore[attr-defined]

    result = session.run("echo hello", timeout=2.0)

    assert result.stdout == "hello "
    assert result.stderr == "warn"
    assert result.exit_status == 0
    assert channel.write_shutdown is True
    assert channel.closed is True
