from __future__ import annotations

import base64
import hashlib
import os
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from .models import ConnectionCredentials

try:
    import paramiko
    from paramiko.hostkeys import HostKeyEntry, InvalidHostKey
except ImportError:  # pragma: no cover - only used for a friendly startup error
    paramiko = None  # type: ignore[assignment]
    HostKeyEntry = None  # type: ignore[assignment]
    InvalidHostKey = ValueError  # type: ignore[assignment]


MAX_COMMAND_OUTPUT_BYTES = 8 * 1024 * 1024


def _format_fingerprint(key: object) -> str:
    key_bytes = key.asbytes()  # type: ignore[attr-defined]
    digest = base64.b64encode(hashlib.sha256(key_bytes).digest()).decode("ascii").rstrip("=")
    return f"SHA256:{digest}"


def _safe_close(resource: object | None) -> None:
    if resource is None:
        return
    try:
        resource.close()  # type: ignore[attr-defined]
    except Exception:
        pass


def _load_host_keys_tolerant(host_keys: object, path: Path) -> None:
    """Load OpenSSH known_hosts lines while skipping unsupported markers or corrupt lines."""
    if paramiko is None or HostKeyEntry is None:
        return
    with path.open("r", encoding="utf-8", errors="replace") as handle:
        for lineno, raw_line in enumerate(handle, 1):
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            try:
                entry = HostKeyEntry.from_line(line, lineno)
            except (paramiko.SSHException, InvalidHostKey):
                continue
            if entry is None:
                continue
            key_type = entry.key.get_name()
            for hostname in entry.hostnames:
                host_keys.add(hostname, key_type, entry.key)  # type: ignore[attr-defined]


class SshSessionError(RuntimeError):
    pass


class SshAuthenticationError(SshSessionError):
    pass


class SshHostKeyMismatchError(SshSessionError):
    pass


class UnknownHostKeyError(SshSessionError):
    def __init__(self, hostname: str, key: object) -> None:
        self.hostname = hostname
        self.key = key
        self.fingerprint = _format_fingerprint(key)
        self.key_type = key.get_name()  # type: ignore[attr-defined]
        super().__init__(f"服务器 {hostname} 的主机密钥尚未信任。")


class _AskHostKeyPolicy:
    def missing_host_key(self, client: object, hostname: str, key: object) -> None:
        raise UnknownHostKeyError(hostname, key)


@dataclass(frozen=True, slots=True)
class CommandResult:
    stdout: str
    stderr: str
    exit_status: int


class SshSession:
    def __init__(self, credentials: ConnectionCredentials, known_hosts_path: Path) -> None:
        self.credentials = credentials
        self.known_hosts_path = known_hosts_path
        self._client = None
        self._connecting_client = None
        self._active_channel = None
        self._closed_for_stop = False
        self._lock = threading.RLock()

    @property
    def is_active(self) -> bool:
        with self._lock:
            if self._client is None:
                return False
            transport = self._client.get_transport()
            return bool(transport and transport.is_active() and transport.is_authenticated())

    def connect(self) -> None:
        if paramiko is None:
            raise SshSessionError("缺少 Paramiko 依赖，请重新安装完整程序。")
        self.close()
        with self._lock:
            self._closed_for_stop = False

        client = paramiko.SSHClient()
        try:
            client.load_system_host_keys()
        except InvalidHostKey:
            try:
                system_known_hosts = Path.home() / ".ssh" / "known_hosts"
                if system_known_hosts.is_file():
                    _load_host_keys_tolerant(client.get_host_keys(), system_known_hosts)
            except OSError:
                pass
        except (OSError, paramiko.SSHException) as exc:
            _safe_close(client)
            raise SshSessionError(f"无法读取系统 SSH 主机密钥：{exc}") from exc

        if self.known_hosts_path.exists():
            try:
                client.load_host_keys(str(self.known_hosts_path))
            except InvalidHostKey:
                try:
                    _load_host_keys_tolerant(client.get_host_keys(), self.known_hosts_path)
                except OSError as exc:
                    _safe_close(client)
                    raise SshSessionError(f"无法读取已保存的服务器指纹：{exc}") from exc
            except (OSError, paramiko.SSHException) as exc:
                _safe_close(client)
                raise SshSessionError(f"无法读取已保存的服务器指纹：{exc}") from exc

        client.set_missing_host_key_policy(_AskHostKeyPolicy())
        kwargs: dict[str, object] = {
            "hostname": self.credentials.host,
            "port": self.credentials.port,
            "username": self.credentials.username,
            "timeout": self.credentials.timeout_seconds,
            "banner_timeout": self.credentials.timeout_seconds,
            "auth_timeout": self.credentials.timeout_seconds,
            "allow_agent": False,
            "look_for_keys": False,
        }
        if self.credentials.auth_method == "password":
            kwargs["password"] = self.credentials.password
        else:
            kwargs["key_filename"] = self.credentials.private_key_path
            if self.credentials.passphrase:
                kwargs["passphrase"] = self.credentials.passphrase

        with self._lock:
            if self._closed_for_stop:
                _safe_close(client)
                raise SshSessionError("连接已取消。")
            self._connecting_client = client

        try:
            client.connect(**kwargs)
        except UnknownHostKeyError:
            _safe_close(client)
            raise
        except paramiko.PasswordRequiredException as exc:
            _safe_close(client)
            raise SshAuthenticationError("私钥已加密，请输入私钥口令。") from exc
        except paramiko.AuthenticationException as exc:
            _safe_close(client)
            raise SshAuthenticationError("SSH 认证失败，请检查用户名和凭证。") from exc
        except paramiko.BadHostKeyException as exc:
            _safe_close(client)
            expected_fp = _format_fingerprint(exc.expected_key)
            received_fp = _format_fingerprint(exc.key)
            raise SshHostKeyMismatchError(
                "服务器主机密钥与历史记录不一致，已拒绝连接。\n"
                f"预期指纹：{expected_fp}\n"
                f"当前指纹：{received_fp}\n"
                f"若确认服务器已重装，请核对后清理本机 known_hosts（~/.ssh/known_hosts 或 {self.known_hosts_path}）。"
            ) from exc
        except (paramiko.SSHException, OSError, EOFError) as exc:
            _safe_close(client)
            if self._closed_for_stop:
                raise SshSessionError("连接已取消。") from exc
            raise SshSessionError(f"无法建立 SSH 连接：{exc}") from exc
        finally:
            with self._lock:
                if self._connecting_client is client:
                    self._connecting_client = None

        with self._lock:
            if self._closed_for_stop:
                _safe_close(client)
                raise SshSessionError("连接已取消。")
            transport = client.get_transport()
            if transport is not None:
                transport.set_keepalive(30)
            self._client = client

    def trust_host_key(self, error: UnknownHostKeyError) -> None:
        if paramiko is None:
            raise SshSessionError("缺少 Paramiko 依赖，请重新安装完整程序。")
        try:
            self.known_hosts_path.parent.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise SshSessionError(f"无法创建服务器指纹目录：{exc}") from exc

        host_keys = paramiko.HostKeys()
        if self.known_hosts_path.exists():
            try:
                host_keys.load(str(self.known_hosts_path))
            except InvalidHostKey:
                try:
                    _load_host_keys_tolerant(host_keys, self.known_hosts_path)
                except OSError as exc:
                    raise SshSessionError(f"无法读取已保存的服务器指纹：{exc}") from exc
            except (OSError, paramiko.SSHException) as exc:
                raise SshSessionError(f"无法读取已保存的服务器指纹：{exc}") from exc

        host_keys.add(error.hostname, error.key_type, error.key)
        temp_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                dir=self.known_hosts_path.parent,
                prefix=".known_hosts.",
                suffix=".tmp",
                delete=False,
                encoding="utf-8",
            ) as handle:
                temp_path = Path(handle.name)
            host_keys.save(str(temp_path))
            os.replace(temp_path, self.known_hosts_path)
            temp_path = None
        except OSError as exc:
            raise SshSessionError(f"无法保存服务器指纹：{exc}") from exc
        finally:
            if temp_path is not None and temp_path.exists():
                try:
                    temp_path.unlink()
                except OSError:
                    pass

    def run(self, command: str, timeout: float = 12.0) -> CommandResult:
        deadline = time.monotonic() + timeout
        with self._lock:
            client = self._client
            if client is None or self._closed_for_stop:
                raise SshSessionError("SSH 会话未连接。")
            transport = client.get_transport()
            if not transport or not transport.is_active() or not transport.is_authenticated():
                raise SshSessionError("SSH 会话未连接。")

        channel = None
        streams_to_close: list[object] = []
        exec_timed_out = threading.Event()
        timer: threading.Timer | None = None

        try:
            if hasattr(transport, "open_session"):
                remaining = max(0.05, deadline - time.monotonic())
                channel = transport.open_session(timeout=remaining)
                with self._lock:
                    if self._closed_for_stop:
                        _safe_close(channel)
                        raise SshSessionError("SSH 会话已关闭。")
                    self._active_channel = channel
                remaining = max(0.05, deadline - time.monotonic())
                channel.settimeout(remaining)

                def _abort_channel_on_timeout() -> None:
                    exec_timed_out.set()
                    _safe_close(channel)

                timer = threading.Timer(remaining, _abort_channel_on_timeout)
                timer.daemon = True
                timer.start()
                try:
                    channel.exec_command(command)
                finally:
                    timer.cancel()
                    timer = None
                if exec_timed_out.is_set() or time.monotonic() >= deadline:
                    raise SshSessionError(f"远程命令执行超时（{timeout:g} 秒）。")
                if hasattr(channel, "shutdown_write"):
                    channel.shutdown_write()
            else:
                stdin, stdout, stderr = client.exec_command(
                    command,
                    timeout=timeout,
                    get_pty=False,
                )
                streams_to_close.extend([stdout, stderr])
                _safe_close(stdin)
                channel = stdout.channel
                with self._lock:
                    if self._closed_for_stop:
                        _safe_close(channel)
                        raise SshSessionError("SSH 会话已关闭。")
                    self._active_channel = channel

            stdout_chunks: list[bytes] = []
            stderr_chunks: list[bytes] = []
            total_bytes = 0
            while True:
                if self._closed_for_stop:
                    raise SshSessionError("SSH 会话已关闭。")
                progressed = False
                if channel.recv_ready():
                    chunk = channel.recv(65_536)
                    if chunk:
                        total_bytes += len(chunk)
                        if total_bytes > MAX_COMMAND_OUTPUT_BYTES:
                            raise SshSessionError("远程命令输出超过安全大小限制。")
                        stdout_chunks.append(chunk)
                        progressed = True
                if channel.recv_stderr_ready():
                    chunk = channel.recv_stderr(65_536)
                    if chunk:
                        total_bytes += len(chunk)
                        if total_bytes > MAX_COMMAND_OUTPUT_BYTES:
                            raise SshSessionError("远程命令输出超过安全大小限制。")
                        stderr_chunks.append(chunk)
                        progressed = True
                eof_done = bool(getattr(channel, "eof_received", True))
                if (
                    channel.exit_status_ready()
                    and eof_done
                    and not channel.recv_ready()
                    and not channel.recv_stderr_ready()
                ):
                    break
                if time.monotonic() >= deadline:
                    raise SshSessionError(f"远程命令执行超时（{timeout:g} 秒）。")
                if not progressed:
                    time.sleep(0.02)
            status = channel.recv_exit_status()
            stdout_bytes = b"".join(stdout_chunks)
            stderr_bytes = b"".join(stderr_chunks)
        except SshSessionError:
            raise
        except (paramiko.SSHException, OSError, EOFError) as exc:
            if exec_timed_out.is_set() or time.monotonic() >= deadline:
                raise SshSessionError(f"远程命令执行超时（{timeout:g} 秒）。") from exc
            if self._closed_for_stop:
                raise SshSessionError("SSH 会话已关闭。") from exc
            raise SshSessionError(f"远程命令执行失败：{exc}") from exc
        finally:
            if timer is not None:
                timer.cancel()
            with self._lock:
                if self._active_channel is channel:
                    self._active_channel = None
            for stream in streams_to_close:
                _safe_close(stream)
            _safe_close(channel)

        return CommandResult(
            stdout=stdout_bytes.decode("utf-8", errors="replace"),
            stderr=stderr_bytes.decode("utf-8", errors="replace"),
            exit_status=status,
        )

    def close(self) -> None:
        with self._lock:
            self._closed_for_stop = True
            channel = self._active_channel
            connecting = self._connecting_client
            client = self._client
            self._active_channel = None
            self._connecting_client = None
            self._client = None
        _safe_close(channel)
        _safe_close(connecting)
        _safe_close(client)
