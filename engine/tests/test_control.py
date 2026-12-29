from livedub.api.control import Cue


def speaking(event, uid=1):
    return {"type": "speaking", "event": event, "id": uid}


def test_start_and_end_are_passed_on():
    cue = Cue()
    assert cue.feed(speaking("start", 7)) == {"type": "tts_start", "utt": 7}
    assert cue.feed(speaking("skipped", 8)) is None  # 読む前に飛ばした、別の文
    assert cue.feed(speaking("end", 7)) == {"type": "tts_end", "utt": 7}
    assert cue.feed({"type": "partial", "text": "x"}) is None


def test_pausing_in_the_middle_brings_the_sound_back():
    cue = Cue()
    cue.feed(speaking("start", 7))
    assert cue.feed({"type": "paused", "paused": True}) == {"type": "tts_end", "utt": 7}
    assert cue.feed({"type": "paused", "paused": False}) == {"type": "tts_start", "utt": 7}


def test_pausing_between_sentences_changes_nothing():
    cue = Cue()
    assert cue.feed({"type": "paused", "paused": True}) is None
    assert cue.feed({"type": "paused", "paused": False}) is None


def test_skipping_while_paused_does_not_lower_the_sound_on_resume():
    cue = Cue()
    cue.feed(speaking("start", 7))
    cue.feed({"type": "paused", "paused": True})
    assert cue.feed(speaking("end", 7)) is None  # もう知らせてある
    assert cue.feed({"type": "paused", "paused": False}) is None
