"""インストール版が、開発版の記録を引き継ぐ。"""

from livedub import main as main_module
from livedub.carry_over import carry_over
from livedub.config import load_config
from livedub.settings import read_saved
from livedub.store import Store


def old_records(folder):
    store = Store(folder / "livedub.sqlite")
    store.save_setting("tts.base_speed", 1.3)
    store.put_terms([{"en": "attention", "ja": "注意機構", "note": ""}])
    (folder / "sessions" / "7").mkdir(parents=True)
    (folder / "sessions" / "7" / "1.wav").write_bytes(b"RIFF")
    (folder / "overlay.json").write_text("{}")
    (folder / "duck_state.json").write_text("{}")
    return store


def test_everything_is_copied_even_while_the_old_one_is_open(tmp_path):
    old, new = tmp_path / "old", tmp_path / "new"
    old.mkdir()
    store = old_records(old)  # 開いたまま。書いた内容は、まだ -wal の側にある
    try:
        carry_over(old, new)
        assert store.glossary()[0]["ja"] == "注意機構"  # 元はそのまま
    finally:
        store.close()
    assert read_saved(new / "livedub.sqlite") == {"tts.base_speed": 1.3}
    copied = Store(new / "livedub.sqlite")
    assert [t["ja"] for t in copied.glossary()] == ["注意機構"]
    copied.close()
    assert (new / "sessions" / "7" / "1.wav").read_bytes() == b"RIFF"
    # 下げたままの音量の記録は、開発版が自分で戻すためのもの
    assert {p.name for p in new.iterdir()} == {"livedub.sqlite", "sessions", "overlay.json"}
    assert (old / "sessions" / "7" / "1.wav").exists()


def test_records_already_there_are_never_replaced(tmp_path, capsys):
    old, new = tmp_path / "old", tmp_path / "new"
    old.mkdir()
    old_records(old).close()
    Store(new / "livedub.sqlite").close()
    before = (new / "livedub.sqlite").read_bytes()
    assert main_module.main(["--set", f"app.data_dir={new}", "carry-over", "--from", str(old)]) == 1
    assert "すでに記録があります" in capsys.readouterr().err
    assert (new / "livedub.sqlite").read_bytes() == before and not (new / "sessions").exists()


def test_a_broken_copy_can_be_tried_again(tmp_path, capsys, monkeypatch):
    old, new = tmp_path / "old", tmp_path / "new"
    old.mkdir()
    old_records(old).close()
    command = ["--set", f"app.data_dir={new}", "carry-over", "--from", str(old)]
    with monkeypatch.context() as m:
        m.setattr("livedub.carry_over.shutil.copytree", lambda *a, **k: (_ for _ in ()).throw(OSError("空きがありません")))
        assert main_module.main(command) == 1
    assert "空きがありません" in capsys.readouterr().err and not (new / "livedub.sqlite").exists()
    assert main_module.main(command) == 0
    assert load_config(saved=read_saved(new / "livedub.sqlite"))["tts"]["base_speed"] == 1.3


def test_nothing_to_carry_over(tmp_path, capsys):
    assert main_module.main(["--set", f"app.data_dir={tmp_path / 'new'}", "carry-over", "--from", str(tmp_path)]) == 1
    assert "記録が見つかりません" in capsys.readouterr().err
    (tmp_path / "livedub.sqlite").write_bytes(b"not a database, not a database, not a database" * 30)
    assert main_module.main(["--set", f"app.data_dir={tmp_path / 'new'}", "carry-over", "--from", str(tmp_path)]) == 1
    assert not (tmp_path / "new" / "livedub.sqlite").exists()
