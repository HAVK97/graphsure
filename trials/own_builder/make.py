"""Two home-made builders, written by GPT-6 Luna from a request that doesn't mention checking. python make.py"""

import json
import os
import re
import urllib.request
from pathlib import Path

HERE = Path(__file__).parent / "builders"
ASKS = {
    "python": ("build.py", "Write one Python file, build.py, that builds a knowledge graph from a folder of .txt files. "
               "Usage: python build.py DOCS_FOLDER graph.db. It splits each file into chunks, asks the OpenAI chat API (model "
               "gpt-6-luna, key in OPENAI_API_KEY, `openai` package) for entities (name, type, description) and relationships "
               "(source, relation, target) as JSON, and saves them to SQLite so that I can query entities and relationships "
               "across all my documents. The same entity mentioned in several files should be one entity. Include events. "
               "Running it again with more files should add to the graph. Keep it under 200 lines."),
    "javascript": ("build.mjs", "Write one Node 22 file, build.mjs, with no npm packages, that builds a knowledge graph from a "
                   "folder of .txt files. Usage: node build.mjs DOCS_FOLDER graph.json. It asks the OpenAI chat API with "
                   "fetch (model gpt-6-luna, key in OPENAI_API_KEY) for the entities, events and relationships in each file as JSON, "
                   "processes a few files at the same time, merges entities that are the same across files, and writes nodes and "
                   "edges to one JSON file that my website reads. Running it again with more files should add to the graph. "
                   "Keep it under 200 lines."),
}
for folder, (name, ask) in ASKS.items():
    body = {"model": "gpt-6-luna", "messages": [{"role": "user", "content": ask + " Answer with the code only."}]}
    request = urllib.request.Request("https://api.openai.com/v1/chat/completions", json.dumps(body).encode(),
                                     {"Content-Type": "application/json", "Authorization": f"Bearer {os.environ['OPENAI_API_KEY']}"})
    text = json.load(urllib.request.urlopen(request, timeout=300))["choices"][0]["message"]["content"]
    code = re.search(r"```\w*\n(.*?)```", text, re.S)
    (HERE / folder).mkdir(parents=True, exist_ok=True)
    (HERE / folder / name).write_text(code[1] if code else text)
