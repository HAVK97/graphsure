"""What a check would send, to whom, and what it would cost. Worked out here first, before anything is sent."""

import re
import threading
import zlib
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from .judge import Judge, JudgeError
from .memory import Memory

# Dollars per million tokens sent, as listed in December 2026. Answers are free.
PRICES = {"api.typesafe.ai": 0.042, "openrouter.ai": 0.042}
# Measured on 58 news stories and meeting notes with jev-1.16.0. Other languages use more tokens for each letter.
CHARACTERS_A_TOKEN = 3.3
QUESTION_TOKENS = 150       # what the question itself adds to each request
# How often a name means what it usually means, by how it is written. The rest of the time it means something of its
# own, as "the victims" does in each story, and a name with many meanings needs many more questions. From the real
# answers on 1,000 news stories.
USUAL = {"name": 0.90, "word": 0.50, "date": 0.10}
DATE = re.compile(r"\d+|(mon|tues|wednes|thurs|fri|satur|sun)day|january|february|march|april|may|june|july|august|"
                  r"september|october|november|december", re.I)
SAME, UNSURE, DIFFERENT = (1.0, 1.0), (0.6, 0.95), (0.0, 0.5)
TOKENS_A_CHARACTER = 7.5    # of document text, in a build of about this many characters:
USUAL_BUILD = 350_000       # The rate grows with the square root of the size, as more documents share each name
LEAST_LIMIT = 250_000       # tokens. About a cent, so that a tiny check isn't stopped by a tiny limit


class OverLimit(JudgeError):
    pass


class DryJudge(Judge):
    """Sends nothing. Guesses each answer from how the name is written, and counts what would have been sent."""

    def __init__(self, judge):
        self.url, self.model, self.limits = judge.url, judge.model, judge.limits
        self.requests = self.characters = 0
        self._lock = threading.Lock()

    def same_thing(self, a, b):
        super().same_thing(a, b)
        chance = _chance(*sorted((a["name"] + a["title"], b["name"] + b["title"])))
        if a["name"] != b["name"]:
            return *(SAME if chance < 0.15 else UNSURE if chance < 0.22 else DIFFERENT), 0
        if all(_chance(m["name"], m["title"]) < USUAL[_kind(m)] for m in (a, b)):
            return *(SAME if chance < 0.96 else UNSURE), 0
        return *(UNSURE if chance < 0.6 else DIFFERENT), 0

    def ask(self, state, question):
        with self._lock:
            self.requests += 1
            self.characters += len(state)
        return {"same": 1.0, "separate": 0.0}, 0


def _chance(*parts):
    """A number from 0 to 1 that is always the same for the same texts, so a plan doesn't change by itself."""
    return zlib.crc32("\x1f".join(parts).encode("utf-8", "replace")) / 2**32


def _kind(m):
    """Builders write "The Victims" as if it were a name. The document shows whether it is one."""
    if DATE.fullmatch(m["name"]):
        return "date"
    return "name" if m["name"] in m["passage"] and m["name"][:1] != m["name"][:1].lower() else "word"


class CappedJudge:
    """The real judge, stopped once it has read as much as was agreed. What it settled by then is kept."""

    def __init__(self, judge, most):
        self._judge, self.most, self.used = judge, most, 0
        self._lock = threading.Lock()

    def __getattr__(self, name):
        return getattr(self._judge, name)

    def same_thing(self, a, b):
        if self.used >= self.most:
            raise OverLimit(f"Stopped at the agreed limit of {self.most:,} tokens. What was settled is saved, so "
                            "running the check again carries on from there.")
        simple, defined, used = self._judge.same_thing(a, b)
        with self._lock:
            self.used += used
        return simple, defined, used


DAYS = 30           # a limit on builds and unattended runs counts what was spent in this many days


class MeteredJudge:
    """The real judge for a build. It writes down what it reads, and stops at the limit a person agreed to, counting
    what every program spent on this graph."""

    def __init__(self, judge, memory, what="build", limit=None):
        self._judge, self._memory, self._what, self.limit = judge, memory, what, limit

    def __getattr__(self, name):
        return getattr(self._judge, name)

    @property
    def left(self):
        """Tokens left to spend, or None if no limit was agreed."""
        return None if self.limit is None else max(self.limit - spent_lately(self._memory, self._judge.host), 0)

    def same_thing(self, a, b):
        if self.left == 0:
            raise OverLimit(f"Stopped at the agreed limit of {self.limit:,} tokens in {DAYS} days. To go on sooner, a "
                            "person has to agree to a higher one.")
        simple, defined, used = self._judge.same_thing(a, b)
        self._memory.spend(self._what, self._judge.host, used)
        return simple, defined, used


def spent_lately(memory, host):
    since = datetime.now(timezone.utc) - timedelta(days=DAYS)
    return memory.spent(host, since.isoformat(timespec="seconds"))


@dataclass(frozen=True)
class Plan:
    host: str
    model: str
    is_local: bool
    comparisons: int
    tokens: int           # the estimate
    most: int             # the check stops itself here
    sources: tuple        # the documents that passages would be sent from
    of: int               # how many documents there are

    @property
    def price(self):
        return 0.0 if self.is_local else PRICES.get(self.host)

    def dollars(self, tokens):
        return None if self.price is None else tokens * self.price / 1e6


def agreed_to_build(memory, host):
    """What someone last agreed to, in this memory file, about builds sending passages to this service, or None.

    Its "limit" is in tokens for each 30 days. A yes from before there were limits has none.
    """
    return next((row["detail"] for row in reversed(memory.changes()) if row["what"] == "agreed"
                 and row["detail"].get("build") and row["detail"]["host"] == host), None)


def build_tokens(characters, whole):
    """A rough guess for this much text, in a graph made from `whole` characters."""
    return characters * TOKENS_A_CHARACTER * max(whole / USUAL_BUILD, 1e-3) ** 0.5


def build_plan(judge, folder):
    """What a build would send. It isn't read yet, so this goes by how much text the documents hold.

    Returns (dollars or None, files whose length was read, all files).
    """
    lengths = folder.lengths() if folder else {}
    known = [n for n in lengths.values() if n is not None]
    price = PRICES.get(judge.host)
    dollars = build_tokens(sum(known), sum(known)) * price / 1e6 if known and price is not None else None
    return dollars, len(known), len(lengths)


def plan(judge, memory, run, documents, **options):
    """Go through a check without a judge. `run(checker)` does the check. The real memory isn't touched.

    `options` are the real checker's, such as `most_things`, or the plan would be for a different check.
    """
    from .checker import Checker

    dry = DryJudge(judge)
    checker = Checker(memory.copy() if memory else Memory(), dry, quiet=True, **options)
    try:
        before = checker.memory.last_answer()
        run(checker)
        shown = checker.memory.asked_about(before, judge.model)
    finally:
        checker.close()
    tokens = round(dry.characters / CHARACTERS_A_TOKEN + dry.requests * QUESTION_TOKENS)
    return Plan(judge.host, judge.model, judge.is_local, dry.requests // 2, tokens, max(2 * tokens, LEAST_LIMIT),
                tuple(sorted(shown)), documents)


def money(dollars):
    """An amount as people say it."""
    if dollars is None:
        return "an unknown price"
    if dollars == 0:
        return "nothing"
    if dollars < 0.01:
        return "less than 1 cent"
    if dollars >= 0.995:
        return f"about ${dollars:.2f}"
    cents = f"{dollars * 100:.0f}"
    return f"about {cents} cent{'s' * (cents != '1')}"
