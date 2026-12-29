import copy

import pytest

from livedub.config import Config, load_config


@pytest.fixture(autouse=True)
def downloads(tmp_path_factory, monkeypatch):
    """テストが本物のダウンロードフォルダーに書かないようにする。"""
    folder = tmp_path_factory.mktemp("Downloads")
    for module in ("livedub.recording", "livedub.api.routes"):
        monkeypatch.setattr(f"{module}.downloads_dir", lambda: folder)
    return folder


@pytest.fixture
def config() -> Config:
    return Config(copy.deepcopy(load_config().data))
