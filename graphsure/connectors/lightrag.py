"""LightRAG: the check runs during the build, before two things with one name are joined.

    rag = LightRAG(...)
    trust = protect(rag, "trust.db")
    await rag.initialize_storages()
    await rag.ainsert(texts, file_paths=names)
    await trust.join_names()          # optional: "CMA" and its full name become one thing
    report = await trust.report()

Needs LightRAG 1.5.8 or later, which has the slot this fits into. LightRAG already keeps each
document's text, so nothing else is needed. If the judge can't be reached, LightRAG marks the
document as failed, and `await trust.retry()` runs it again. Nothing is joined unchecked.
"""

import asyncio
import inspect
import sys
import uuid
from collections import OrderedDict

from ..cost import build_tokens
from ..folder import Folder
from ..formats import NO_SOURCE, NOT_CHECKED, SOURCE_CHANGED, UNCONFIRMED, Label, Thing, combine, fingerprint, shorten
from ..text import definition, title_of
from ..watch import ASK, EVERY, READY, SAME as UNCHANGED, WAITS, Paused, Watcher, only_one, say_state
from .building import NotAgreed, checker_for

SEP = "<SEP>"
BY_HAND = {"manual_creation", "UNKNOWN"}   # what LightRAG writes as the source of a part that came with none


def protect(rag, memory="graphsure.db", judge=None, **options):
    """Put the check inside a LightRAG build. A validator you already use still runs, before this one."""
    if not hasattr(rag, "kg_extraction_validator"):
        raise RuntimeError("This needs LightRAG 1.5.8 or later: older versions have no slot for a check.")
    return Trust(rag, checker_for(memory, judge, options))


async def fixed_copy(rag, copy, fixes):
    """Build a second graph with the fixes you said yes to. The first is only read.

        copy = LightRAG(working_dir="rag_storage_fixed", workspace="fixed", ...)       # and the same settings
        await copy.initialize_storages()
        await fixed_copy(rag, copy, Fixes(connect("graph.toml"), Checker("graph.trust.db")))

    LightRAG's AI doesn't read the documents again: what it found is copied over. It does write new descriptions, and
    makes new search vectors, so each one is only about its own thing. Nothing goes to the judge.
    Returns {"documents": how many, "failed": {file: why}}.
    """
    from lightrag.base import DocStatus

    from ..fixes import FixError

    if rag.workspace == copy.workspace:
        raise FixError("The copy needs a workspace of its own, such as LightRAG(..., workspace=\"fixed\").")
    if await copy.doc_status.get_docs_by_statuses(list(DocStatus)):
        raise FixError("There are documents in the copy already, so nothing was done. Give it an empty workspace.")
    names, ids, texts, files = fixes.new_names(), [], [], []
    documents = await rag.doc_status.get_docs_by_statuses(list(DocStatus))
    for doc_id, document in documents.items():
        text = (await rag.full_docs.get_by_id(doc_id) or {}).get("content")
        if not text:
            continue
        chunks = await rag.text_chunks.get_by_ids(list(document.chunks_list or ()))
        read = list(dict.fromkeys(key for chunk in chunks if chunk for key in chunk.get("llm_cache_list") or ()))
        saved = {key: row for key, row in zip(read, await rag.llm_response_cache.get_by_ids(read)) if row} if read else {}
        if saved:
            await copy.llm_response_cache.upsert(saved)
        ids.append(doc_id), texts.append(text), files.append(document.file_path or "unknown")
    before = copy.kg_extraction_validator

    async def validator(chunk_key, chunk_text, nodes, edges):
        if before:
            result = before(chunk_key, chunk_text, nodes, edges)
            nodes, edges = await result if inspect.isawaitable(result) else result
        chunk = await copy.text_chunks.get_by_id(chunk_key) or {}
        source = _source(chunk.get("file_path"), chunk.get("full_doc_id"))
        return _rename_and_join(nodes, edges, lambda name: names.get((name, source), name))

    copy.kg_extraction_validator = validator
    await copy.ainsert(texts, ids=ids, file_paths=files)
    made = await copy.doc_status.get_docs_by_statuses(list(DocStatus))
    fixes.built(f"LightRAG workspace {copy.workspace or copy.working_dir}")
    return {"documents": len(ids), "failed": {d.file_path: d.error_msg or "It wasn't read." for d in made.values()
                                              if getattr(d.status, "value", d.status) != "processed"}}


class Trust:
    def __init__(self, rag, checker):
        self.rag, self.checker = rag, checker
        self._before = rag.kg_extraction_validator
        self._documents = OrderedDict()
        self._learning = {}
        self._replacing = {}    # file name -> what its old version was remembered as, until the new one arrives
        self._replaced = set()  # new versions that may still have remarks left over from the old one
        self._synced = None

        async def validator(*chunk):  # LightRAG deep-copies its settings, and only a plain function survives that
            return await self._validate(*chunk)

        rag.kg_extraction_validator = validator
        self._delete = rag.adelete_by_doc_id

        async def delete(doc_id, *args, **kwargs):  # so a deletion made anywhere in this program is noticed
            result = await self._delete(doc_id, *args, **kwargs)
            if result.status in ("success", "not_found"):
                self._forget_document(doc_id)
            return result

        rag.adelete_by_doc_id = delete

    async def _validate(self, chunk_key, chunk_text, nodes, edges):
        if self._before:
            result = self._before(chunk_key, chunk_text, nodes, edges)
            nodes, edges = await result if inspect.isawaitable(result) else result
        types = {name: "thing" for pair in edges for name in pair}
        types.update({name: records[0].get("entity_type") or "thing" for name, records in nodes.items() if records})
        if not types:
            return nodes, edges
        if self._synced is None:
            self._synced = asyncio.ensure_future(self.sync())
        await self._synced
        source, document = await self._document_of(chunk_key, chunk_text, nodes, edges)
        old = self._replacing.pop(_file_of(source), None)
        if old:
            self.checker.memory.move_source(old, source)
            self._replaced.add(source)
        await asyncio.gather(*(self._learn(name) for name in types))
        things = [Thing(name, source, chunk_text, kind) for name, kind in types.items()]
        # Names are joined after the build, because either one may already be in the graph.
        report = await asyncio.to_thread(self.checker.check, [], {source: document}, things, names=False)
        names = {c.thing.name: c.identity for c in report.things}
        return _rename(nodes, edges, names)

    async def _document_of(self, chunk_key, chunk_text, nodes=None, edges=None):
        """(source name, full text). The source name holds LightRAG's id, as two files can share a name."""
        chunk = await self.rag.text_chunks.get_by_id(chunk_key) or {}
        doc_id, file = chunk.get("full_doc_id"), chunk.get("file_path")
        if not doc_id:
            records = [r for group in (nodes or {}, edges or {}) for rs in group.values() for r in rs]
            file = file or next((r["file_path"] for r in records if r.get("file_path")), "unknown")
            return _source(file, chunk_key), chunk_text
        if doc_id not in self._documents:
            row = await self.rag.full_docs.get_by_id(doc_id) or {}
            self._documents[doc_id] = row.get("content") or chunk_text
            while len(self._documents) > 32:
                self._documents.popitem(last=False)
        return _source(file, doc_id), self._documents.get(doc_id) or chunk_text

    async def _learn(self, name):
        """A thing LightRAG already had before the check was switched on: remember what it stands for,
        so a new document's thing is compared with it, not quietly joined."""
        if name not in self._learning:
            self._learning[name] = asyncio.ensure_future(self._learn_once(name))
        try:
            await self._learning[name]
        except BaseException:
            self._learning.pop(name, None)
            raise

    async def _learn_once(self, name):
        memory = self.checker.memory
        if memory.mentions(name) or memory.of_identity(name):
            return
        node = await self.rag.chunk_entity_relation_graph.get_node(name)
        seen = set()
        for chunk_key in ((node or {}).get("source_id") or "").split(SEP):
            chunk = await self.rag.text_chunks.get_by_id(chunk_key) if chunk_key else None
            if not chunk:
                continue
            source, document = await self._document_of(chunk_key, chunk["content"])
            if source in seen:
                continue
            seen.add(source)
            memory.save_mention({
                "node": name, "source": source, "name": name, "type": node.get("entity_type") or "thing",
                "title": title_of(document), "definition": definition(name, document, chunk["content"]),
                "passage": chunk["content"], "fingerprint": fingerprint(document), "identity": name,
                "label": NOT_CHECKED, "why": "Joined before the check was switched on.", "changed": 0})

    async def report(self, expected=()):
        """What the check found in the graph as it stands. `expected` is the files you meant to include."""
        from lightrag.base import DocStatus

        await self.sync()
        documents = await self.rag.doc_status.get_docs_by_statuses(list(DocStatus))
        by_source = {}
        for m in self.checker.memory.mentions():
            by_source.setdefault(m["source"], []).append(m)
        unused, files, things = [], set(), {}
        for doc_id, document in documents.items():
            files.add(shorten(document.file_path or ""))
            found = by_source.get(_source(document.file_path, doc_id), [])
            status = getattr(document.status, "value", document.status)
            if not found:
                unused.append((document.file_path, document.error_msg or f"Nothing was found in it ({status})."))
            elif status == "failed":
                unused.append((document.file_path, document.error_msg or "LightRAG failed part way through it."))
            for m in found:
                things.setdefault(m["identity"], []).append(self.checker.recall(m))
        unused += [(name, "It never reached LightRAG.") for name in expected if shorten(name) not in files]
        labels = {identity: combine(checked) for identity, checked in things.items()}
        no_source = {}
        for node in await self.rag.chunk_entity_relation_graph.get_all_nodes():
            name = node.get("entity_id") or node.get("id")
            if name and BY_HAND & set(_sources(node)):
                no_source[name] = labels[name] = self.label(name, node)
        apart = {i: labels[i] for i, checked in things.items() if all(c.thing.name != i for c in checked)}
        others = {i: sorted({c.thing.name for c in checked} - {i}) for i, checked in things.items() if i not in apart}
        return {"things": labels, "kept_apart": apart, "unused_files": unused,
                "other_names": {i: names for i, names in others.items() if names},
                "unconfirmed": {i: x for i, x in labels.items() if x.label == UNCONFIRMED}, "no_source": no_source}

    def label(self, name, data=None):
        """The trust label of a thing. `data` is what LightRAG holds for it, which says if part of it has no source."""
        found = [self.checker.recall(m) for m in self.checker.memory.of_identity(name)]
        by_hand = bool(data) and bool(BY_HAND & set(_sources(data)))
        if not found:
            return Label(NOT_CHECKED, NO_SOURCE if by_hand else "Added before the check was switched on.")
        label = combine(found)
        return Label(label.label, f"{label.why} Part of it was added with no source text, and that part isn't checked."
                     ) if by_hand else label

    def annotate(self, answer):
        """Add trust labels to what `rag.aquery_data(...)` returns, so an AI can read them before using it."""
        data = answer.get("data") or {}
        for thing in data.get("entities", []):
            name = thing["entity_name"]
            label = self.label(name, thing)
            thing.update(trust=label.label, trust_why=label.why)
            others = sorted({m["name"] for m in self.checker.memory.of_identity(name)} - {name})
            if others and "[" not in name:
                thing["other_names"] = others
        changed = {_file_of(source) for source in self.checker.memory.changed_sources()}
        for link in data.get("relationships", []):
            why = [NO_SOURCE if BY_HAND & set(_sources(link)) else "Links aren't checked yet, only merges."]
            why += [f"{end!r} is unconfirmed." for end in (link["src_id"], link["tgt_id"])
                    if self.label(end).label == UNCONFIRMED]
            files = set((link.get("file_path") or "").split(SEP))
            link.update(trust=SOURCE_CHANGED if files & changed else NOT_CHECKED, trust_why=" ".join(why))
        return answer

    def source_changed(self, files):
        """{file name: its text now}. Marks the parts whose passage has gone from the file."""
        by_name = {shorten(name): text for name, text in files.items()}
        return self.checker.source_changed({
            source: by_name[shorten(_file_of(source))]
            for source in {m["source"] for m in self.checker.memory.mentions()}
            if shorten(_file_of(source)) in by_name})

    async def update(self, files, remove_missing=False):
        """Bring the graph in line with your files as they are now: a folder, or {file name: its text}.

        New files are added. An edited file replaces its old version, and only what changed goes to the judge.
        Files LightRAG has and you didn't list are named under "missing", and deleted only if you ask: all of them
        with remove_missing=True, or with "deleted" only those that an earlier update saw in the folder.

        If the limit someone agreed to would be passed, the files that don't fit are left as they are and named
        under "held". Files that failed before, for example because the judge was away, are run again.
        """
        from lightrag.base import DocStatus

        memory, folder, state, unreadable = self.checker.memory, None, None, {}
        if not hasattr(files, "items"):
            folder = Folder(files)
            state = folder.state(memory)
            files, unreadable = folder.read()
        files = dict(files)
        names = {shorten(name): name for name in (*files, *unreadable)}
        if len(names) < len(files) + len(unreadable):
            raise ValueError("Two of these files share a name. LightRAG tells files apart by name, without folders.")
        await self.sync()
        have, failed_before = {}, set()
        for doc_id, document in (await self.rag.doc_status.get_docs_by_statuses(list(DocStatus))).items():
            if await self.rag.full_docs.get_by_id(doc_id):
                have.setdefault(shorten(document.file_path or "unknown"), []).append(doc_id)
                if getattr(document.status, "value", document.status) == "failed":
                    failed_before.add(shorten(document.file_path or "unknown"))
        missing = sorted(name for name in have if name not in names)
        done = {"added": [], "edited": [], "same": [], "removed": [], "failed": [], "held": [], "retried": [],
                "copies": {}, "unreadable": unreadable, "missing": missing}
        if remove_missing:
            seen = {shorten(row["path"]) for row in memory.files()}
            wanted = [n for n in missing if remove_missing is True or n in seen]
            for short in wanted:  # first, because LightRAG refuses a renamed file while it has the same text already
                problem = await self._remove(have[short])
                done["failed" if problem else "removed"].append((short, problem) if problem else short)
            done["missing"] = [n for n in missing if n not in wanted]
        texts = {short: [(await self.rag.full_docs.get_by_id(i) or {}).get("content", "") for i in ids]
                 for short, ids in have.items()}
        held = {fingerprint(text): short for short, found in texts.items() if short not in done["removed"] for text in found}
        new, edited = [], []
        for short, name in names.items():
            if name in unreadable:
                continue
            now = fingerprint(files[name])
            if short in have and now in map(fingerprint, texts[short]):
                done["retried" if short in failed_before else "same"].append(name)
            elif held.get(now, short) != short and held[now] in names:
                done["copies"][name] = names[held[now]]     # LightRAG keeps one of two files with the same text
            else:
                held[now] = short
                (edited if short in have else new).append(name)
        fits = self._fitting(files, edited + new, sum(len(t) for found in texts.values() for t in found))
        done["held"] = [name for name in edited + new if name not in fits]
        done["added"] = [name for name in new if name in fits]
        for name in edited:
            if name not in fits:
                continue
            short = shorten(name)
            self._replacing[short] = _source(short, have[short][0])
            problem = await self._remove(have[short])
            if problem:
                self._replacing.pop(short)
                done["failed"].append((name, problem))
            else:
                done["edited"].append(name)
        fresh = done["added"] + done["edited"]
        if fresh:
            await self.rag.ainsert([files[name] for name in fresh], file_paths=fresh)
        if done["retried"]:
            await self.retry()
        if fresh or done["retried"]:
            await self._tidy()
            done["failed"] += await self._still_failed(fresh + done["retried"])
            done["joined"] = await self.join_names()
        later = sorted({*done["held"], *(name for name, _ in done["failed"])})
        if later:
            memory.log("left for later", files=later)
        if folder:
            folder.remember(memory, {m["source"]: m["fingerprint"] for m in memory.mentions()}, state, seen=True, leave=later)
        return done

    def _fitting(self, files, names, characters):
        """The files that what is left of the limit should be enough for, by a rough guess."""
        left = getattr(self.checker.judge, "left", None)
        if left is None:
            return set(names)
        fits, whole = set(), characters + sum(len(files[name]) for name in names)
        for name in names:
            left -= build_tokens(len(files[name]), whole)
            if left < 0:
                break
            fits.add(name)
        return fits

    async def _still_failed(self, names):
        from lightrag.base import DocStatus

        wanted = {shorten(name): name for name in names}
        failed = await self.rag.doc_status.get_docs_by_statuses([DocStatus.FAILED])
        return [(wanted[short], d.error_msg or "LightRAG failed part way through it.") for d in failed.values()
                if (short := shorten(d.file_path or "")) in wanted]

    async def follow(self, documents, every=EVERY, deletes=0, once=False):
        """Keep the graph in line with a folder from inside your program, until this is cancelled.

            keeping = asyncio.create_task(trust.follow("my-docs"))

        Use this if your program keeps LightRAG open. Otherwise `graphsure watch` can start your program when files
        change. It needs a limit that someone agreed to. When it can't go on, it says so in the report and here, and
        carries on by itself once it can. Many files gone at once need a person: `deletes` is how many are meant to be.
        With `once`, it updates if needed and returns what `update` returned, or None.
        """
        judge, memory = self.checker.judge, self.checker.memory
        if not judge.is_local and getattr(judge, "limit", None) is None:
            raise NotAgreed("Nobody has agreed to a limit for updates that run by themselves. Run:\n  graphsure check --build "
                            f"--memory {memory.path} --documents {documents} --limit DOLLARS")
        watcher = Watcher(documents, memory, lambda: {m["source"]: m["fingerprint"] for m in memory.mentions()})
        watcher.allow, failed = deletes, 0
        with only_one(memory.path):
            try:
                while True:
                    pause = every
                    try:
                        look = await asyncio.to_thread(watcher.look)
                        if look.status == ASK:
                            raise Paused(look.why)
                        if look.status == READY:
                            if getattr(judge, "left", None) == 0:
                                raise Paused("The limit that was agreed for the judge is reached. This carries on as older "
                                             "spending drops out of it, or when someone agrees to a higher one.")
                            done = await self.update(documents, remove_missing="deleted")
                            left = sorted({*done["held"], *(name for name, _ in done["failed"])})
                            watcher.updated(look, left)
                            if left:
                                raise Paused(f"{len(left)} files wait for the next try: {', '.join(left[:5])}.")
                            say_state(memory, "running")
                            failed = 0
                            if once:
                                return done
                        elif look.status == UNCHANGED:
                            say_state(memory, "running")
                            failed = 0
                            if once:
                                return None
                        elif once:
                            pause = min(every, 2)
                    except Exception as error:  # it must outlive a judge or a drive that is away for a while
                        if once:
                            say_state(memory, "paused", str(error))
                            raise
                        pause, failed = max(every, WAITS[min(failed, len(WAITS) - 1)]), failed + 1
                        if say_state(memory, "paused", str(error)):
                            print(f"graphsure: updates are paused. {error}", file=sys.stderr)
                    await asyncio.sleep(pause)
            finally:
                if not once:
                    say_state(memory, "stopped")

    async def remove(self, *names):
        """Delete these files from LightRAG and from our memory."""
        from lightrag.base import DocStatus

        wanted = {shorten(name) for name in names}
        documents = await self.rag.doc_status.get_docs_by_statuses(list(DocStatus))
        problem = await self._remove([i for i, d in documents.items() if shorten(d.file_path or "") in wanted])
        if problem:
            raise RuntimeError(problem)

    async def _remove(self, doc_ids):
        for doc_id in doc_ids:
            result = await self.rag.adelete_by_doc_id(doc_id)
            if result.status not in ("success", "not_found"):
                return result.message
        return ""

    def _forget_document(self, doc_id):
        held = set(self._replacing.values())
        gone = [s for s in self.checker.memory.sources() if s.split("/", 1)[0] == doc_id and s not in held]
        self._documents.pop(doc_id, None)
        self.checker.forget_source(*gone)
        self._learning.clear()

    async def sync(self):
        """Forget documents that were deleted while the check wasn't watching."""
        held = set(self._replacing.values())
        known = {s: s.split("/", 1)[0] for s in self.checker.memory.sources() if s not in held}
        if not known:
            return
        missing = await self.rag.doc_status.filter_keys(set(known.values()))
        if missing:
            missing = await self.rag.text_chunks.filter_keys(set(missing))
        if missing and missing == set(known.values()):
            print(f"graphsure: none of the documents in {self.checker.memory.path} are in this LightRAG graph. "
                  "Nothing was forgotten. If this is a new graph, give it a new memory file.", file=sys.stderr)
            return
        self.checker.forget_source(*(s for s, doc_id in known.items() if doc_id in missing))

    async def _tidy(self):
        """Once an edited file is fully read, forget what only its old version said."""
        for source in list(self._replaced):
            doc_id = source.split("/", 1)[0]
            status = await self.rag.doc_status.get_by_id(doc_id) or {}
            if getattr(status.get("status"), "value", status.get("status")) != "processed":
                continue
            row = await self.rag.full_docs.get_by_id(doc_id) or {}
            now = fingerprint(row.get("content") or "")
            self.checker.forget(m for m in self.checker.memory.mentions()
                                if m["source"] == source and m["fingerprint"] != now)
            self._replaced.discard(source)

    async def retry(self):
        """Run failed documents again, for example after the judge was out of reach. LightRAG reuses what its
        AI already read. On a LightRAG server, "reprocess failed" does the same."""
        from lightrag.kg.pipeline_ingress import PipelineIngressMessage
        from lightrag.kg.shared_storage import get_pipeline_ingress

        request = uuid.uuid4().hex
        ingress = await get_pipeline_ingress(self.rag.workspace)
        ingress.request_manual_retry(
            request, PipelineIngressMessage(kind="rescan", retry_failed=True, request_id=request))
        await self.rag.apipeline_process_enqueue_documents()
        await self._tidy()

    async def join_names(self):
        """Join one thing under two names, such as "CMA" and "Competition and Markets Authority", in the graph.

        Run it after adding documents, not while they are being read. `update` does it for you. Returns
        {name kept: the other names}. A doubt becomes a question for `ask`, where any join can be undone.
        """
        await self.sync()
        _, _, joined = await asyncio.to_thread(self.checker.join_names)
        await self.apply_answers()
        return joined

    async def ask(self, **options):
        """Open the questions screen, then bring the graph in line with the answers.

        Returns {old name: new name} for what was joined. Undoing an answer here, now or another day, splits the
        thing again.
        """
        from ..screen import ask

        await self.apply_answers()
        graph = self.rag.chunk_entity_relation_graph
        facts = {(m["node"], m["identity"]): 0 for m in self.checker.memory.mentions()}
        for node, identity in facts:
            facts[node, identity] = await graph.node_degree(identity) if await graph.has_node(identity) else 0
        renamed = await asyncio.to_thread(ask, self.checker, facts, **options)
        await self.apply_answers()
        return renamed

    async def apply_answers(self):
        """Make the graph match every saved answer. Safe to run again if it was interrupted."""
        rows = [r for r in self.checker.memory.asked() if r["joined"]]
        undone = [r["id"] for r in rows if r["undone"] and r["applied"]]
        if undone:
            # Splits go newest first, back to the oldest one undone, because a later join may have built on it.
            # Any that still stand are then joined again below.
            for row in reversed(rows):
                if row["applied"] and row["id"] >= undone[0]:
                    await _split(self.rag, row, self.checker.memory)
                    row.update(applied=0, graph=None)
                    self.checker.memory.mark_asked(row["id"], applied=0, graph=None)
        for row in rows:
            if not row["applied"] and not row["undone"]:
                graph = self.rag.chunk_entity_relation_graph
                there = [name for name in row["joined"] if await graph.has_node(name)]
                others = [name for name in there if name != row["into_identity"]]
                if others:
                    if not row["graph"]:  # saved first, so a join that is interrupted can still be undone
                        self.checker.memory.mark_asked(row["id"], graph=await _copy(self.rag, there))
                    await _join(self.rag, there, row["into_identity"])
                self.checker.memory.mark_asked(row["id"], applied=1)

    async def rejoin(self, name):
        """Undo: join a thing that was kept apart back to the one it was split from."""
        into = await asyncio.to_thread(self.checker.rejoin, name)
        await self.apply_answers()
        return into


async def _join(rag, names, into):
    if await rag.chunk_entity_relation_graph.has_node(into):
        await rag.amerge_entities(list(dict.fromkeys([*names, into])), into)
    elif len(names) == 1:
        await rag.aedit_entity(names[0], {"entity_name": into})
    else:
        await rag.amerge_entities(names, into)


async def _copy(rag, names):
    """These things and their links as they are now, which is what undoing a join needs."""
    graph = rag.chunk_entity_relation_graph
    pairs = {tuple(sorted(pair)) for name in names for pair in await graph.get_node_edges(name) or ()}
    return {"things": {name: await _thing(rag, name) for name in names},
            "links": [[*pair, await _link(rag, *pair)] for pair in sorted(pairs)]}


async def _thing(rag, name):
    return _fields(await rag.chunk_entity_relation_graph.get_node(name), await rag.entity_chunks.get_by_id(name))


async def _link(rag, a, b):
    from lightrag.utils import make_relation_chunk_key

    return _fields(await rag.chunk_entity_relation_graph.get_edge(a, b),
                   await rag.relation_chunks.get_by_id(make_relation_chunk_key(a, b)))


async def _split(rag, row, memory):
    """Undo a join from the copy taken before it. What came only from documents deleted since is left out, and
    what documents have added since goes to the piece they belong to now.

    The pieces are made before the main thing is trimmed, so stopping half way loses nothing.
    """
    saved, into = row["graph"], row["into_identity"]
    graph = rag.chunk_entity_relation_graph
    if not saved or not await graph.has_node(into):
        return
    links_saved = {(a, b): data for a, b, data in saved["links"]}
    links_now = {pair: await _link(rag, *pair)
                 for pair in {tuple(sorted(e)) for e in await graph.get_node_edges(into) or ()}}
    now = await _thing(rag, into)
    everything = [now, *saved["things"].values(), *links_saved.values(), *links_now.values()]
    ids = list({c for data in everything for c in _list(data, "source_id")})
    chunks = {id: chunk for id, chunk in zip(ids, await rag.text_chunks.get_by_ids(ids)) if chunk}
    owners = {m["source"].split("/", 1)[0]: m["identity"] for m in memory.mentions(row["node"])}

    things = {name: kept for name, data in saved["things"].items() if (kept := _without(data, chunks))}
    for owner, data in _newer(now, saved["things"].values(), chunks, owners, into):
        things[owner] = _plus(things.get(owner), data)
    links = {pair: kept for pair, data in links_saved.items() if (kept := _without(data, chunks))}
    for pair, data in links_now.items():
        other = pair[0] if pair[1] == into else pair[1]
        before = [x for ends, x in links_saved.items() if other in ends]
        for owner, new in _newer(data, before, chunks, owners, into):
            ends = tuple(sorted((owner, other)))
            links[ends] = _plus(links.get(ends), new)

    for name, data in things.items():
        if name != into and not await graph.has_node(name):
            await rag.acreate_entity(name, data)
    for pair, data in links.items():
        if await graph.has_edge(*pair):
            if data != links_now.get(pair, data):
                await rag.aedit_relation(*pair, data)
        elif await graph.has_node(pair[0]) and await graph.has_node(pair[1]):
            await rag.acreate_relation(*pair, data)
    for pair in links_now.keys() - links.keys():
        await rag.adelete_by_relation(*pair)
    if into not in things:
        await rag.adelete_by_entity(into)
    elif things[into] != now:
        await rag.aedit_entity(into, things[into])


def _newer(now, before, chunks, owners, into):
    """(piece, data) for each piece that documents have added to since the join."""
    old = {key: {x for data in before for x in _list(data, key)} for key in ("source_id", "description")}
    fresh = [x for x in _list(now, "description") if x not in old["description"]] or _list(now, "description")
    parts = {}
    for c in _list(now, "source_id"):
        if c not in old["source_id"] and c in chunks:
            parts.setdefault(owners.get(chunks[c].get("full_doc_id"), into), []).append(c)
    for owner, ids in parts.items():
        out = {**now, "source_id": SEP.join(ids), "description": SEP.join(fresh),
               "file_path": SEP.join(dict.fromkeys(chunks[c].get("file_path") or "unknown" for c in ids))}
        yield owner, out if "weight" not in now else {**out, "weight": float(len(ids))}


def _plus(own, new):
    if not own:
        return new
    both = {key: SEP.join(dict.fromkeys(_list(own, key) + _list(new, key)))
            for key in ("source_id", "description", "file_path")}
    if "weight" in own:
        both["weight"] = own["weight"] + new["weight"]
    return {**own, **both}


def _without(data, chunks):
    """This part without the passages that have been deleted since, or None if they were all it had."""
    left = [c for c in _list(data, "source_id") if c in chunks]
    if len(left) == len(_list(data, "source_id")):
        return data
    files = SEP.join(dict.fromkeys(chunks[c].get("file_path") or "unknown" for c in left))
    return {**data, "source_id": SEP.join(left), "file_path": files} if left else None


def _list(data, key):
    return [x for x in (data.get(key) or "").split(SEP) if x]


def _fields(data, tracked):
    """What LightRAG lets us write back. It shortens long source lists, and keeps the full one beside them."""
    out = {key: data[key] for key in ("entity_type", "description", "keywords", "source_id", "file_path", "weight")
           if data.get(key) is not None}
    out["source_id"] = SEP.join((tracked or {}).get("chunk_ids") or _list(data, "source_id"))
    out["description"] = out.get("description") or "No description."
    if "weight" in out:
        out["weight"] = max(float(out["weight"]), float(len(_list(out, "source_id"))))
    return out


def _sources(data):
    """The ids of the passages behind a part. One added by hand has a placeholder, or nothing at all."""
    return _list(data, "source_id") or ["UNKNOWN"]


def _source(file, doc_id):
    return f"{doc_id}/{shorten(file or 'unknown')}"


def _file_of(source):
    return source.split("/", 1)[-1]


def _rename(nodes, edges, names):
    """LightRAG joins things by name, so two things stay apart once their names differ."""
    if all(name == new for name, new in names.items()):
        return nodes, edges
    nodes = {names.get(n, n): [{**r, "entity_name": names.get(n, n)} for r in records]
             for n, records in nodes.items()}
    edges = {(names.get(a, a), names.get(b, b)):
             [{**r, "src_id": names.get(r["src_id"], r["src_id"]), "tgt_id": names.get(r["tgt_id"], r["tgt_id"])}
              for r in records] for (a, b), records in edges.items()}
    return nodes, edges


def _rename_and_join(nodes, edges, name_of):
    """The same, where two names in one passage may become one. A link from a thing to itself then says nothing."""
    things, links = {}, {}
    for n, records in nodes.items():
        things.setdefault(name_of(n), []).extend({**r, "entity_name": name_of(n)} for r in records)
    for (a, b), records in edges.items():
        if name_of(a) != name_of(b) or a == b:
            links.setdefault((name_of(a), name_of(b)), []).extend(
                {**r, "src_id": name_of(r["src_id"]), "tgt_id": name_of(r["tgt_id"])} for r in records)
    return things, links
