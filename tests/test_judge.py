"""What the judge's service may send back, as OpenRouter's documentation describes it. No real service is called."""

import io
import json
import urllib.error

import pytest

from graphsure import judge as module
from graphsure.judge import SIMPLE, Judge, JudgeError

M = {"name": "CMA", "type": "org", "passage": "The CMA.", "title": "T", "definition": "The CMA."}


def good(question, model="typesafe/jev-1.16-20261216", **usage):
    labels = question["criteria"]
    return {"id": "x", "model": model, "provider": "TypeSafe", "usage": {"output_tokens": 3, **usage},
            "answers": {"q": {"type": "choice", "choice": "same", "confidence": 0.9,
                              "probabilities": {label: 0.9 if label == "same" else 0.05 for label in labels}}}}


@pytest.fixture
def service(monkeypatch):
    """Answers with whatever `service.reply(question)` gives: a body, or (HTTP code, body)."""
    class Service:
        sent, waited = [], []

        def open(self, request, timeout):
            body = json.loads(request.data)
            self.sent.append((request.full_url, request.headers, body))
            reply = self.reply(body["questions"]["q"])
            code, reply = reply if isinstance(reply, tuple) else (200, reply)
            data = io.BytesIO(json.dumps(reply).encode())
            if code != 200:
                raise urllib.error.HTTPError(request.full_url, code, "", {}, data)
            return data

    service = Service()
    service.sent, service.waited = [], []
    monkeypatch.setattr(module.urllib.request, "urlopen", service.open)
    monkeypatch.setattr(module.time, "sleep", service.waited.append)
    for name in ("JUDGE_KEY", "JUDGE_URL", "JUDGE_MODEL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("OPENROUTER_API_KEY", "or-key")
    return service


def error(code, message):
    return {"error": {"code": code, "message": message}}


def test_it_asks_openrouter_as_documented(service):
    service.reply = lambda q: good(q, input_tokens=400)
    simple, defined, used = Judge().same_thing(M, M)
    assert (simple, round(defined, 2), used) == (0.9, 0.95, 800)
    url, headers, body = service.sent[0]
    assert url == "https://openrouter.ai/api/v1/systemone" and headers["Authorization"] == "Bearer or-key"
    assert body["model"] == "typesafe/jev-1.16" and isinstance(body["state"], str) and body["questions"]["q"] == SIMPLE


@pytest.mark.parametrize("code, said", [(401, "refused OPENROUTER_API_KEY"), (402, "no credit left.*openrouter.ai/credits")])
@pytest.mark.parametrize("as_success", [False, True])
def test_a_bad_key_or_no_credit_says_so_at_once(service, code, said, as_success):
    service.reply = lambda q: error(code, "No.") if as_success else (code, error(code, "No."))
    with pytest.raises(JudgeError, match=said) as raised:
        Judge().same_thing(M, M)
    assert len(service.sent) == 1 and "or-key" not in str(raised.value)


@pytest.mark.parametrize("as_success", [False, True])
def test_a_busy_service_is_asked_again(service, as_success):
    service.reply = lambda q: good(q, input_tokens=1) if len(service.sent) > 2 else (
        error(502, "Busy.") if as_success else (502, error(502, "Busy.")))
    assert Judge().same_thing(M, M)[0] == 0.9 and service.waited == [1, 2]


def test_too_many_requests_gives_up_with_advice(service):
    service.reply = lambda q: (429, error(429, "Slow down."))
    with pytest.raises(JudgeError, match="too many requests.*Slow down"):
        Judge().same_thing(M, M)
    assert len(service.sent) == 6


@pytest.mark.parametrize("model", ["typesafe/jev-1.17-20270101", "typesafe/jev-1.160", "other/model"])
def test_another_model_answering_is_refused(service, model):
    service.reply = lambda q: good(q, model, input_tokens=1)
    with pytest.raises(JudgeError, match="not typesafe/jev-1.16"):
        Judge().same_thing(M, M)


@pytest.mark.parametrize("reply", [
    {}, [], {"answers": {}}, {"answers": {"q": {"type": "choice", "choice": "same"}}},
    {"answers": {"q": {"probabilities": {"related": 1.0}}}}, {"answers": {"q": {"probabilities": {"same": None}}}},
    {"error": "odd"}])
def test_an_odd_reply_never_becomes_a_decision(service, reply):
    service.reply = lambda q: reply
    with pytest.raises(JudgeError):
        Judge().same_thing(M, M)


def test_reading_is_counted_even_if_the_service_does_not(service):
    service.reply = lambda q: good(q)
    assert Judge().same_thing(M, M)[2] > 200
