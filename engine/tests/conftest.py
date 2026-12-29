import copy

import pytest

from livedub.config import Config, load_config


@pytest.fixture
def config() -> Config:
    return Config(copy.deepcopy(load_config().data))
