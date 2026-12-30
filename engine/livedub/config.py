"""設定の読み込み。toml の初期値に、画面で変えた設定（settings.py）、コマンドの --set の順に重ねる。"""

from __future__ import annotations

import copy
import ipaddress
import logging
import tomllib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

log = logging.getLogger(__name__)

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
    initial: dict[str, Any] = field(default_factory=dict)  # 画面やコマンドで変える前の値

    def __getitem__(self, section: str) -> dict[str, Any]:
        try:
            return self.data[section]
        except KeyError:
            raise ConfigError(f"設定に [{section}] がありません") from None

    @property
    def data_dir(self) -> Path:
        # 絶対パスならそのまま、相対パスならリポジトリの直下から
        return REPO_ROOT / self["app"]["data_dir"]


def apply_override(data: dict[str, Any], text: str) -> None:
    """「asr.beam_size=1」の形で、設定の1項目を上書きする。値は toml の書き方（文字列は引用符なしでもよい）。"""
    key, eq, raw = text.partition("=")
    if not eq:
        raise ConfigError(f"設定にない項目です: {text}（例 asr.partial_enabled=false）")
    try:
        value = tomllib.loads(f"v = {raw}")["v"]
    except tomllib.TOMLDecodeError:
        value = raw.strip()
    set_value(data, key.strip(), value)


def set_value(data: dict[str, Any], key: str, value: Any) -> None:
    """key は「asr.beam_size」の形。もとからある項目を、同じ種類の値にだけ変えられる。"""
    section, _, name = key.partition(".")
    if not isinstance(data.get(section), dict) or name not in data[section]:
        raise ConfigError(f"設定にない項目です: {key}（例 asr.partial_enabled=false）")
    old = data[section][name]
    number = isinstance(old, (int, float)) and not isinstance(old, bool)
    if not (type(value) in (int, float) if number else type(value) is type(old)):
        raise ConfigError(f"値の種類が違います: {key} = {value!r}（今の値 {old!r}）")
    data[section][name] = value


def load_config(path: Path | None = None, overrides: Sequence[str] = (), saved: Mapping[str, Any] | None = None) -> Config:
    path = path or DEFAULT_CONFIG
    try:
        with path.open("rb") as f:
            data = tomllib.load(f)
            config = Config(data, copy.deepcopy(data))
    except FileNotFoundError:
        raise ConfigError(f"設定ファイルがありません: {path}") from None
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(f"設定ファイルを読めません: {path}: {e}") from None
    for key, value in (saved or {}).items():
        try:
            set_value(config.data, key, value)
        except ConfigError as e:  # 前の版で保存した、いまはない項目など。起動できなくなるより、初期値で動くほうがよい
            log.warning("保存してある設定を使いません: %s", e)
    for text in overrides:
        apply_override(config.data, text)
    for section in ("llm", "tts"):
        require_loopback_url(config[section]["base_url"], f"[{section}] base_url")
    if not is_loopback(config["server"]["host"]):
        raise ConfigError(f"[server] host は 127.0.0.1 だけ使えます: {config['server']['host']}")
    return config
