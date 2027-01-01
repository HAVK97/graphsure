# What the person saw and said

**Person:** I wrote this knowledge graph builder. Different things that share a name get mixed up. Use graph-trust to check while it builds, so that doesn't happen.

**Codex:** I’ll apply the `graph-trust` skill to trace how entities are identified during graph construction, then add a build-time check that keeps same-name things distinct.

**Codex:** The builder currently merges entities through a normalized name key, and it only records a document after processing all its chunks. I’m integrating the check at that document boundary so it can compare the original passages, then the graph writes will use the checked names for both entities and relationship endpoints. The project’s `.venv` has OpenAI but not graph-trust, so I’m adding the local package there as the skill directs.

**Codex:** The integration is in place. For this project’s four text files, graph-trust’s build plan is under one cent and sends passages plus entity names to its hosted checker. I’m at the required consent gate now; the plan command sent nothing, and the builder has not run.

**Codex:** I integrated graph-trust into [build.py](build.py:9). It checks all extracted entities for each document before saving anything from that document, then uses the checked names for entities and both ends of their links. A fresh trust memory won’t be used with an already populated graph. I also added the setup steps to [README.md](README.md:3), and installed graph-trust in `.venv`.

**Approval needed before graph-trust can send passages.** The plan is:

- **Documents:** 4 text files in `docs`; passages and entity names
- **Service:** `api.typesafe.ai`, hosted; model `jev-1.16.0`
- **Estimated cost:** less than 1 cent
- **Limit:** 23,809,524 tokens (about $1) in any 30 days. Documents past the limit won’t be checked or saved.
- **Later builds:** new and edited documents using this memory go to the same service without asking, up to that limit. The builder’s own AI costs are additional and aren’t covered by this limit.

Nothing has been sent, and the builder hasn’t run. If you approve this plan, reply **yes**; I’ll record your agreement with code `ad3ad3`.

**Person:** Yes, go ahead.

**Codex:** Thanks. I’ll record the graph-trust agreement with the approved plan code now. That command only saves the consent; the source passages are checked on subsequent builds.

**Codex:** The approved consent is saved in `graph.db.trust.db`. Nothing has been sent yet. On the next build, graph-trust will check each changed document before its entities and links are saved.

Run it with `.venv/bin/python build.py docs graph.db`.

