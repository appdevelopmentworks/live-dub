"""設定の読み込み（段階0では toml だけ。SQLite の settings 表は段階1で足す）。"""

from __future__ import annotations

import ipaddress
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG = REPO_ROOT / "config" / "livedub.example.toml"


class ConfigError(ValueError):
    """設定の書き方が正しくない。"""


def is_loopback(host: str | None) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host or "").is_loopback
    except ValueError:
        return False


def require_loopback_url(url: str, name: str) -> str:
    parts = urlsplit(url)
    if parts.scheme != "http" or not is_loopback(parts.hostname):
        raise ConfigError(f"{name} はこの PC の中（http://127.0.0.1:ポート）だけ使えます: {url}")
    return url.rstrip("/")


@dataclass(frozen=True)
class Config:
    data: dict[str, Any]

    def __getitem__(self, section: str) -> dict[str, Any]:
        try:
            return self.data[section]
        except KeyError:
            raise ConfigError(f"設定に [{section}] がありません") from None

    @property
    def data_dir(self) -> Path:
        # 絶対パスならそのまま、相対パスならリポジトリの直下から
        return REPO_ROOT / self["app"]["data_dir"]


def load_config(path: Path | None = None) -> Config:
    path = path or DEFAULT_CONFIG
    try:
        with path.open("rb") as f:
            config = Config(tomllib.load(f))
    except FileNotFoundError:
        raise ConfigError(f"設定ファイルがありません: {path}") from None
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(f"設定ファイルを読めません: {path}: {e}") from None
    for section in ("llm", "tts"):
        require_loopback_url(config[section]["base_url"], f"[{section}] base_url")
    if not is_loopback(config["server"]["host"]):
        raise ConfigError(f"[server] host は 127.0.0.1 だけ使えます: {config['server']['host']}")
    return config
