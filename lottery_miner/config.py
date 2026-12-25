"""Small, explicit configuration surface for the local solo miner.

Configuration contains references to credentials, never RPC passwords. Read a
flat TOML file with :func:`load_settings`; CLI flags can supply the final
``overrides`` mapping. Validation also runs when constructing Settings directly.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, fields
from pathlib import Path
import re
import tomllib
from urllib.parse import urlsplit


class ConfigError(ValueError):
    """The configuration cannot be used safely or has an invalid value."""


@dataclass(frozen=True)
class Settings:
    mode: str = "demo"
    chain: str = "regtest"
    host: str = "127.0.0.1"
    port: int = 8787
    workers: int = 1
    refresh_seconds: float = 5
    batch_size: int = 4096
    rpc_url: str = "http://127.0.0.1:18443"
    rpc_cookie: str | None = None
    rpc_user: str | None = None
    rpc_password_env: str = "BITCOIN_RPC_PASSWORD"
    payout_address: str = ""
    rpc_timeout: float = 10

    def __post_init__(self) -> None:
        for name in ("mode", "chain", "host", "rpc_url", "rpc_password_env", "payout_address"):
            if not isinstance(getattr(self, name), str):
                raise ConfigError(f"{name} must be a string")
        for name in ("rpc_cookie", "rpc_user"):
            value = getattr(self, name)
            if value is not None and (not isinstance(value, str) or not value.strip()):
                raise ConfigError(f"{name} must be a nonempty string when provided")
        if self.mode not in ("demo", "core"):
            raise ConfigError("mode must be 'demo' or 'core'")
        if self.chain not in ("regtest", "main", "testnet4"):
            raise ConfigError("chain must be 'regtest', 'main', or 'testnet4'")
        if self.host != "127.0.0.1":
            raise ConfigError("host must be 127.0.0.1; this dashboard is local only")
        self._integer("port", 0, 65535)
        self._integer("workers", 1, 32)
        self._integer("batch_size", 256, 65536)
        self._number("refresh_seconds", 1, 60)
        self._number("rpc_timeout", 1, 60)
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", self.rpc_password_env):
            raise ConfigError("rpc_password_env must be an environment variable name")
        if self.rpc_cookie is not None and self.rpc_user is not None:
            raise ConfigError("choose rpc_cookie or rpc_user, not both")
        if self.rpc_user is not None and (":" in self.rpc_user or any(c in self.rpc_user for c in "\r\n")):
            raise ConfigError("rpc_user must not contain a colon or a newline")
        self._validate_rpc_url()

    def _integer(self, name: str, minimum: int, maximum: int) -> None:
        value = getattr(self, name)
        if type(value) is not int or not minimum <= value <= maximum:
            raise ConfigError(f"{name} must be an integer from {minimum} to {maximum}")

    def _number(self, name: str, minimum: float, maximum: float) -> None:
        value = getattr(self, name)
        if type(value) not in (int, float) or not minimum <= value <= maximum:
            raise ConfigError(f"{name} must be a number from {minimum} to {maximum}")

    def _validate_rpc_url(self) -> None:
        try:
            parts = urlsplit(self.rpc_url)
            port = parts.port
        except ValueError:
            raise ConfigError("rpc_url is not a valid loopback HTTP URL") from None
        if (
            parts.scheme != "http"
            or parts.hostname not in ("127.0.0.1", "localhost", "::1")
            or parts.username is not None
            or parts.password is not None
            or parts.query
            or parts.fragment
            or "?" in self.rpc_url
            or "#" in self.rpc_url
            or any(c.isspace() or ord(c) < 32 for c in self.rpc_url)
            or "\\" in self.rpc_url
            or (port is not None and not 1 <= port <= 65535)
        ):
            raise ConfigError(
                "rpc_url must be an HTTP loopback URL without credentials, query, or fragment"
            )

    def public(self) -> dict:
        """Settings safe to return to the browser; omit credential references."""
        values = asdict(self)
        for key in ("rpc_url", "rpc_cookie", "rpc_user", "rpc_password_env", "rpc_timeout"):
            values.pop(key)
        return values


def load_settings(path: str | Path | None = None, overrides: dict | None = None) -> Settings:
    """Load flat TOML, apply explicit overrides, and reject misspelled options.

    A cookie path is resolved relative to the configuration file, making startup
    independent of the shell's working directory. ``~`` is expanded in paths.
    Values in overrides use the current working directory for relative paths.
    """
    values: dict = {}
    config_path: Path | None = None
    if path is not None:
        config_path = Path(path).expanduser().resolve()
        try:
            with config_path.open("rb") as handle:
                values = tomllib.load(handle)
        except OSError:
            raise ConfigError("could not read configuration file; check its path and permissions") from None
        except tomllib.TOMLDecodeError:
            raise ConfigError("configuration is not valid TOML") from None
    if overrides is not None:
        if not isinstance(overrides, dict):
            raise ConfigError("overrides must be a mapping")
        values.update(overrides)
    known = {field.name for field in fields(Settings)}
    unknown = sorted(set(values) - known, key=str)
    if unknown:
        raise ConfigError("unknown configuration option(s): " + ", ".join(str(key) for key in unknown))
    # Validate before path manipulation, so incorrect types produce ConfigError.
    settings = Settings(**values)
    if settings.rpc_cookie is not None:
        cookie_path = Path(settings.rpc_cookie).expanduser()
        if not cookie_path.is_absolute() and config_path is not None and not (overrides and "rpc_cookie" in overrides):
            cookie_path = config_path.parent / cookie_path
        values["rpc_cookie"] = str(cookie_path.resolve())
        settings = Settings(**values)
    return settings
