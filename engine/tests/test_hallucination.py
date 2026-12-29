import numpy as np
import pytest

from livedub.engines.base import AsrResult
from livedub.pipeline.hallucination import drop_reason, rms_dbfs


@pytest.mark.parametrize("text,logprob,no_speech,rms,sec,expected", [
    ("Hello there.", -0.2, 0.1, -20, 3, None),
    ("", -0.2, 0.1, -20, 3, "empty"),
    ("...", -0.2, 0.1, -20, 3, "empty"),
    ("Hello there.", -1.1, 0.7, -20, 3, "no_speech"),
    ("Hello there.", -0.5, 0.7, -20, 3, None),
    ("Hello there.", -1.1, 0.5, -20, 3, None),
    ("Thank you.", -0.2, 0.1, -46, 3, "quiet"),
    ("Thank you for watching!", -0.2, 0.1, -20, 1.5, "phrase"),
    ("Subtitles by the community", -0.2, 0.1, -20, 1.5, "phrase"),
    ("Thank you for watching!", -0.2, 0.1, -20, 2.5, None),
    ("I want to thank you for watching", -0.2, 0.1, -20, 1.5, None),
    ("we go up, we go up, we go up", -0.2, 0.1, -20, 5, "loop"),
    ("so then we go up now we go up now we go up now", -0.2, 0.1, -20, 5, "loop"),
    ("we go up and we go up again", -0.2, 0.1, -20, 5, None),
    ("no no no no", -0.2, 0.1, -20, 5, None),
])
def test_drop_reason(config, text, logprob, no_speech, rms, sec, expected):
    assert drop_reason(AsrResult(text, logprob, no_speech), rms, sec, config["asr"]) == expected


def test_rms():
    assert rms_dbfs(np.full(100, 0.1)) == pytest.approx(-20)
    assert rms_dbfs(np.zeros(100)) == rms_dbfs(np.zeros(0)) == float("-inf")
