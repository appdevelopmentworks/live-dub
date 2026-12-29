import pytest

from livedub.config import DEFAULT_CONFIG, ConfigError, load_config, require_loopback_url


def test_example_config_loads(config):
    assert config["llm"]["model"] == "muse-glimmer-1.5:latest"
    assert config.data_dir.name == "data"


def test_missing_section_is_explained(config):
    with pytest.raises(ConfigError, match=r"\[nothing\]"):
        config["nothing"]


@pytest.mark.parametrize("url", ["http://127.0.0.1:11434", "http://localhost:10101/", "http://[::1]:1"])
def test_loopback_urls_are_accepted(url):
    assert require_loopback_url(url, "x") == url.rstrip("/")


@pytest.mark.parametrize("url", ["https://api.example.com", "http://192.168.0.5:11434", "http://0.0.0.0:1",
                                 "http://127.0.0.1.example.com", "http://127.0.0.1@example.com", "127.0.0.1:1", ""])
def test_outside_urls_are_rejected(url):
    with pytest.raises(ConfigError):
        require_loopback_url(url, "x")


@pytest.mark.parametrize("old,new", [
    ('base_url = "http://127.0.0.1:11434"', 'base_url = "http://example.com"'),
    ('host = "127.0.0.1"', 'host = "0.0.0.0"'),
])
def test_config_file_with_outside_address_is_rejected(tmp_path, old, new):
    text = DEFAULT_CONFIG.read_text(encoding="utf-8")
    assert old in text
    p = tmp_path / "c.toml"
    p.write_text(text.replace(old, new), encoding="utf-8")
    with pytest.raises(ConfigError):
        load_config(p)


def test_missing_file(tmp_path):
    with pytest.raises(ConfigError, match="ありません"):
        load_config(tmp_path / "none.toml")


def test_overrides():
    c = load_config(overrides=["asr.partial_enabled=false", "asr.model=large-v3-turbo", "sentence.hold_max_sec=1",
                               'tts.speaker_name="まお"'])
    assert c["asr"]["partial_enabled"] is False and c["asr"]["model"] == "large-v3-turbo"
    assert c["sentence"]["hold_max_sec"] == 1 and c["tts"]["speaker_name"] == "まお"


@pytest.mark.parametrize("text", ["asr.nothing=1", "nothing.x=1", "asr", "asr.beam_size=true", "asr.partial_enabled=1",
                                  "asr.beam_size=many", "llm.base_url=http://example.com"])
def test_bad_overrides(text):
    with pytest.raises(ConfigError):
        load_config(overrides=[text])
