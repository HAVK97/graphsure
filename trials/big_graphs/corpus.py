"""Make the test set: 5,000 Wikinews stories that mention Britain, Australia or New Zealand, and the things in each.

    pip install pyarrow
    python3 corpus.py wikinews.parquet corpus.json      # OPENAI_API_KEY set. About $0.90 with GPT-6 Luna

The parquet file is the one in https://huggingface.co/datasets/izumi-lab/wikinews-en-20230728 (CC BY 2.5).
"""

import json
import os
import random
import re
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor

PLACES = "Australia|New Zealand|United Kingdom|Britain|British|England|Scotland|Wales"
PAGES = (r"(Category|Wikinews|Portal|User|Template|News briefs|Talk|Help|File|Comments|Wikinews Shorts|Module|MediaWiki)[: ]")
FOOTER = r"\n[^\n]*(Have an opinion|Share this|This page is archived)"
ABOUT_THE_SITE = re.compile(
    r"talk page|administrators$|editprotected|archiv|external links|listed sources|^sources$|^wikinews$|^article|^this |"
    r"^the article|^correction|^share|^articles|public domain|^page$|^sources and", re.I)
PROMPT = """List the entities in the text for a knowledge graph: every clearly defined and meaningful person, organisation, place, event, product, law, document, concept, object and date-independent group that the text says something about, including unnamed but specific ones it describes (for example Police, The Victims, Bridge Collapse). Use title case and consistent full names. One per line as name|type, type being one of Person, Organization, Location, Event, Concept, Content, Artifact, Group, Other. No other output."""


def stories(path):
    import pyarrow.parquet

    kept, seen = [], set()
    for x in pyarrow.parquet.read_table(path).to_pylist():
        title, text = x["title"], x["text"]
        if (re.match(PAGES, title) or "Wikinews Shorts" in title or not 800 <= len(text) <= 9000
                or not re.search(PLACES, text) or text[:200] in seen):
            continue
        seen.add(text[:200])
        kept.append((title, text))
    random.Random(5).shuffle(kept)
    return [(f"{i:04d} " + re.sub(r"[/\\]", "-", title)[:80], f"{title}\n\n{text}")
            for i, (title, text) in enumerate(kept[:5000])]


def things(story):
    source, text = story
    body = json.dumps({"model": "gpt-6-luna", "reasoning_effort": "none", "max_completion_tokens": 1500, "messages": [
        {"role": "system", "content": PROMPT}, {"role": "user", "content": text}]}).encode()
    headers = {"Authorization": f"Bearer {os.environ['OPENAI_API_KEY']}", "Content-Type": "application/json"}
    for attempt in range(6):
        try:
            request = urllib.request.Request("https://api.openai.com/v1/chat/completions", body, headers)
            with urllib.request.urlopen(request, timeout=90) as reply:
                said = json.load(reply)["choices"][0]["message"]["content"]
            break
        except OSError:
            if attempt == 5:
                raise
            time.sleep(2 ** attempt)
    found = {}
    for line in said.splitlines():
        if "|" in line:
            name, kind = line.rsplit("|", 1)
            found.setdefault(name.strip(" -*"), kind.strip())
    footer = re.search(FOOTER, text)
    return {"source": source, "text": (text[:footer.start()] if footer else text).strip(),
            "things": [x for x in found.items() if x[0] and not ABOUT_THE_SITE.search(x[0])]}


if __name__ == "__main__":
    with ThreadPoolExecutor(48) as pool:
        made = [x for x in pool.map(things, stories(sys.argv[1])) if len(x["text"]) >= 300]
    with open(sys.argv[2], "w") as out:
        json.dump(made, out, ensure_ascii=False)
    print(len(made), "stories")
