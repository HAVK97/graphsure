"""The example that needs no key: the judge's real answers about the made-up stories in `example/`, saved beside them."""

import json
import shutil
from pathlib import Path

from .judge import TESTED, JudgeError

HERE = Path(__file__).parent / "example"


def copy_to(folder):
    shutil.copytree(HERE, folder, ignore=shutil.ignore_patterns("answers.json"))


class SavedJudge:
    """Gives the saved answers and sends nothing. It knows only the example's own text."""

    host, is_local, ready = "the example's saved answers", True, True

    def __init__(self):
        saved = json.loads((HERE / "answers.json").read_text(encoding="utf-8"))
        self.model, self.asked = saved["model"], saved["asked"]
        self.limits = TESTED[self.model]
        self._answers = {self._pair(a["a"], a["b"]): (a["simple"], a["definition"]) for a in saved["answers"]}

    @staticmethod
    def _pair(a, b):
        return frozenset((m["name"], m["passage"]) for m in (a, b))

    def same_thing(self, a, b):
        try:
            return (*self._answers[self._pair(a, b)], 0)
        except KeyError:
            raise JudgeError("The example has no saved answer for this text.") from None
