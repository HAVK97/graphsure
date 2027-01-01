"""The AI model that answers small questions. Swap it by settings: address, model name, key."""

import http.client
import json
import os
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from urllib.parse import urlsplit

SIMPLE = {
    "type": "choice",
    "instructions": "Two mentions come from two different documents. "
                    "Do mention A and mention B name the same real-world thing?",
    "criteria": {
        "same": "Both mentions name one and the same real-world thing, "
                "even if the names are written differently.",
        "related": "They name two separate things with a direct link, such as a part and "
                   "its whole, an owner and what it owns, or a place and something in it.",
        "different": "They name two separate things with no direct link, "
                     "even if the names look alike.",
    },
}
DEFINITION = {
    "type": "choice",
    "instructions": "Two documents use the same name. Do they mean the same particular thing by it?",
    "criteria": {
        "same": "Both documents mean one and the same particular person, organisation, place, product, "
                "event, document or decision.",
        "kind": "The name is not a particular one but a kind of thing or an idea, such as consumers, "
                "tablets, competition or fuel, and it means the same in both.",
        "separate": "Each document means its own particular one. The names match, but these are two "
                    "different events, documents, decisions, groups or people, such as two deals each "
                    "called 'the deal' or two crashes each with 'the driver'.",
    },
}


class JudgeError(RuntimeError):
    pass


@dataclass(frozen=True)
class Limits:
    """Join two mentions only when both scores reach these. Fitted to one model, so test before reusing."""

    simple: float
    definition: float
    clearly_different: float = 0.10  # either score under this: kept apart without calling it a doubt
    # Two different names need more to be joined, because a wrong join is the worse mistake.
    names_simple: float = 0.80
    names_definition: float = 0.95
    names_ask: float = 0.50          # both scores at least this: worth asking a person

    def answer(self, simple, definition):
        if simple >= self.simple and definition >= self.definition:
            return "same"
        return "different" if min(simple, definition) < self.clearly_different else "unsure"

    def answer_names(self, simple, definition):
        """The same, for two mentions that use different names."""
        if simple >= self.names_simple and definition >= self.names_definition:
            return "same"
        return "unsure" if min(simple, definition) >= self.names_ask else "different"


TESTED = {"jev-1.16.0": Limits(simple=0.70, definition=0.90)}
# The same model by another way in. It uses the same limits, but nobody has compared its scores with going direct yet.
NOT_COMPARED = {"typesafe/jev-1.16": TESTED["jev-1.16.0"]}
# Ways to reach a judge: the setting that holds its key, its address, and the model there. The first key found is used.
ROUTES = (("JUDGE_KEY", "https://api.typesafe.ai/v1/systemone", "jev-1.16.0"),
          ("OPENROUTER_API_KEY", "https://openrouter.ai/api/v1/systemone", "typesafe/jev-1.16"))
OPENROUTER = "openrouter.ai"


def goes_to(host):
    """Who gets the passages, for people to read before they agree."""
    return f"{host}, a hosted service" + (" that passes them on to TypeSafe" if host == OPENROUTER else "")


def caution(host):
    """What to know about the results by this way in, or nothing."""
    return ("Our tests called Jev directly. The same model through OpenRouter hasn't been compared with that yet, so its "
            "answers may differ.") if host == OPENROUTER else ""


def no_key():
    """How to give the judge a key."""
    return ("the judge needs a key. Set one of these in your environment, not in a file: "
            + " or ".join(f"{setting} ({urlsplit(address).hostname})" for setting, address, _ in ROUTES))


class Judge:
    def __init__(self, url=None, model=None, key=None, limits=None):
        url, model = url or os.environ.get("JUDGE_URL"), model or os.environ.get("JUDGE_MODEL")
        setting, address, usual = ROUTES[0]
        if url:  # a key is only ever sent to the service it belongs to
            setting, address, usual = next((r for r in ROUTES if urlsplit(r[1]).hostname == urlsplit(url).hostname), ROUTES[0])
        elif not key:
            setting, address, usual = next((r for r in ROUTES if os.environ.get(r[0])), ROUTES[0])
        self.url, self.model = url or address, model or usual
        self._key = key or os.environ.get(setting, "")
        self._setting = "the key you gave" if key else setting
        self.limits = limits or TESTED.get(self.model) or NOT_COMPARED.get(self.model)
        if not self.limits:
            raise JudgeError(f"No tested limits for the judge {self.model!r}. The same score can mean something "
                             "else from another model, so test it first, then pass limits=Limits(...).")

    @property
    def host(self):
        return urlsplit(self.url).hostname or self.url

    @property
    def ready(self):
        """Is there a key, or no need for one?"""
        return bool(self._key) or self.is_local

    @property
    def is_local(self):
        return self.host in ("localhost", "127.0.0.1", "::1")

    def same_thing(self, a, b):
        """The two merge scores for two mentions, and the tokens used.

        Each mention is a dict: name, type, passage, title, definition.
        """
        sides = (("A", a), ("B", b))
        simple, used = self.ask("\n\n".join(
            f'Mention {x}: "{m["name"]}" ({m["type"]})\nSource text {x}: {m["passage"]}' for x, m in sides), SIMPLE)
        defined, more = self.ask("\n\n".join(
            f'Mention {x}: "{m["name"]}" ({m["type"]})\nDocument {x}: {m["title"]}\n'
            f"What document {x} says about it: {m['definition']}" for x, m in sides), DEFINITION)
        try:
            return float(simple["same"]), 1 - float(defined["separate"]), used + more
        except (KeyError, TypeError, ValueError) as error:
            raise JudgeError(f"{self.host} answered without the scores this needs ({error}). Nothing was decided from it.") from error

    def ask(self, state, question):
        body = json.dumps({"model": self.model, "state": state, "questions": {"q": question}}).encode()
        headers = {"Authorization": f"Bearer {self._key}", "Content-Type": "application/json",
                   "User-Agent": "graphsure"}
        code, problem = 0, ""
        for attempt in range(6):
            if attempt:
                time.sleep(2 ** (attempt - 1))
            try:
                with urllib.request.urlopen(urllib.request.Request(self.url, body, headers), timeout=60) as reply:
                    reply = json.load(reply)
                if "error" in reply and "answers" not in reply:  # OpenRouter can send a failure as if it went well
                    code, problem = _failure(reply["error"])
                    if _final(code):
                        break
                    continue
                self._same_model(reply.get("model"))
                # If it doesn't say how much it read, count that here, or the agreed limit would never be reached.
                used = (reply.get("usage") or {}).get("input_tokens") or len(body) // 3
                return reply["answers"]["q"]["probabilities"], used
            except urllib.error.HTTPError as error:
                code, problem = error.code, f"{error.code}: {error.read().decode(errors='replace')[:300]}"
                if _final(code):
                    break
            except (OSError, http.client.HTTPException, json.JSONDecodeError) as error:
                problem = str(error)
            except (KeyError, TypeError, AttributeError) as error:
                raise JudgeError(f"{self.host} answered in a format this can't read (missing {error}).") from error
        raise JudgeError(self._explain(code) + problem)

    def _explain(self, code):
        where = f"The judge at {self.host}"
        if code == 401:
            return f"{where} refused {self._setting}. Check that it is right and still active. It said: "
        if code == 402:
            return f"{where} says there is no credit left. Add some{' at openrouter.ai/credits' if self.host == OPENROUTER else ''}, then run this again. It said: "
        if code == 429:
            return f"{where} is getting too many requests from this key. Wait a while, then run this again. It said: "
        return f"{where} did not answer. "

    def _same_model(self, answered):
        """OpenRouter says which model answered. The limits only fit the one that was asked for."""
        def bare(name):
            return name.rsplit("/", 1)[-1].lower()

        if self.host == OPENROUTER and answered and not re.match(re.escape(bare(self.model)) + r"(?!\d)", bare(answered)):
            raise JudgeError(f"{self.host} answered with the model {answered}, not {self.model}. The limits don't fit it, so "
                             "nothing was decided from it.")


def _final(code):
    """Is there no point in trying again?"""
    return code not in (0, 408, 429) and code < 500


def _failure(error):
    """(code, what it said) from the body of a failed request."""
    if not isinstance(error, dict):
        return 0, str(error)[:300]
    code = error.get("code")
    return code if isinstance(code, int) else 0, f"{code}: {str(error.get('message'))[:300]}"
