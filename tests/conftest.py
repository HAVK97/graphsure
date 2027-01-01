import threading

import pytest

from graphsure import Checker, Limits

ASDA = ("Asda and Sainsbury's.\n\nThe proposed deal between Asda and Sainsbury's (the Merger) was blocked. "
        "The CMA led the review.")
FUEL = ("Asda and Arthur Foodstores.\n\nAsda bought petrol stations from Arthur (the Merger) in 2023. "
        "The CMA led the review.")
FUEL_NEWS = "News on Arthur Foodstores.\n\nThe Merger with Arthur was cleared. The CMA said so."


class FakeJudge:
    """Says two mentions differ if one is about Sainsbury's and the other about Arthur."""

    model, host, is_local, limits = "fake-1", "localhost", True, Limits(0.70, 0.90)

    def __init__(self, apart=(0.05, 0.02)):
        self.apart, self.asked, self._lock = apart, [], threading.Lock()

    def same_thing(self, a, b):
        with self._lock:
            self.asked.append((a["name"], a["title"][:30], b["title"][:30]))
        about = {"Arthur" in m["title"] for m in (a, b)}
        if a["name"].lower() == "merger" and len(about) == 2:
            return *self.apart, 100
        return 0.99, 0.99, 100


@pytest.fixture
def judge():
    return FakeJudge()


@pytest.fixture
def checker(judge):
    checker = Checker(judge=judge)
    yield checker
    checker.close()
