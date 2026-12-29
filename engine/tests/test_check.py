import httpx

from livedub.check import CheckItem, check_llm, check_tts, to_json, to_text


def ollama(models=("muse-glimmer-1.5:latest",), thinking=None):
    def handler(request):
        return httpx.Response(200, json={
            "/api/version": {"version": "1"},
            "/api/tags": {"models": [{"name": n, "size": 1e9} for n in models]},
            "/api/show": {"thinking": thinking} if thinking else {},
        }[request.url.path])
    return httpx.MockTransport(handler)


def refuse(request):
    raise httpx.ConnectError("refused")


GLIMMER = {"values": ["low", "xhigh"], "default": "xhigh"}


def test_llm_ok_shows_think_values(config):
    items = check_llm(config, ollama(thinking=GLIMMER))
    assert [i.status for i in items] == ["ok"] * 3
    assert "送る値 low" in items[-1].detail and "xhigh" in items[-1].detail


def test_llm_warns_when_think_is_not_accepted(config):
    config["llm"]["think"] = "false"
    assert check_llm(config, ollama(thinking=GLIMMER))[-1].status == "warn"


def test_llm_without_thinking_is_ok(config):
    assert check_llm(config, ollama())[-1].status == "ok"


def test_llm_missing_model_tells_how_to_get_it(config):
    last = check_llm(config, ollama(models=()))[-1]
    assert last.status == "fail" and last.fix == "ollama pull muse-glimmer-1.5:latest"


def test_services_not_running(config):
    for check in (check_llm, check_tts):
        items = check(config, httpx.MockTransport(refuse))
        assert [i.status for i in items] == ["fail"] and "起動" in items[0].fix


def test_tts_uses_first_style_when_not_chosen(config):
    speakers = [{"name": "まお", "styles": [{"name": "ノーマル", "id": 11}]}]
    t = httpx.MockTransport(lambda r: httpx.Response(200, json="1.0" if r.url.path == "/version" else speakers))
    assert "使う声 まお/ノーマル" in check_tts(config, t)[-1].detail
    config["tts"]["speaker_name"] = "いない人"
    assert check_tts(config, t)[-1].status == "fail"


def test_output():
    ok, warn, ng = (CheckItem("g", "n", s, "d", "f" if s == "fail" else "") for s in ("ok", "warn", "fail"))
    assert to_json([ok, warn])["ok"] is True
    assert to_json([ok, ng])["ok"] is False
    assert "直し方: f" in to_text([ng])
