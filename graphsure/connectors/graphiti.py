"""Graphiti: the check runs on each episode, after Graphiti decides what to join and before it saves.

    graphiti = Graphiti(driver)
    trust = protect(graphiti, "trust.db")        # the one added line
    await graphiti.add_episode(...)              # as usual, and the same for add_episode_bulk
    report = await trust.report()

Graphiti 1.0 has a slot for this, `before_commit_write`, in its concurrent mode. If you don't use that mode,
`protect` turns it on with one episode at a time, so episodes still go in one after another. If the judge can't be
reached, `add_episode` fails and nothing of that episode's facts is saved. Add it again later.

Each text episode counts as a document. A thing kept apart becomes its own thing in the graph, with its episode in
its name, and the episode's facts go with it.

Only episodes with source=EpisodeType.text are checked. Chat messages (and JSON) go through as Graphiti decided,
because one short message says too little to compare: in a trial, 12 messages split one person into four. Also not
checked: `add_triplet`, because you wrote those facts yourself. One thing under two names is left to Graphiti's own AI.
The memory file holds passages from your episodes, even with store_raw_episode_content=False.
"""

import asyncio
import sys
from collections import defaultdict
from datetime import datetime, timezone
from uuid import NAMESPACE_URL, uuid4, uuid5

from ..formats import Thing, shorten
from .building import checker_for, learn, summary


def protect(graphiti, memory="graphsure.db", judge=None, **options):
    """Put the check inside this Graphiti. A `before_commit_write` you already use still runs, before this one."""
    try:
        from graphiti_core.ingestion.config import ConcurrentIngestionConfig
    except ImportError as error:
        raise RuntimeError("This needs Graphiti 1.0 or later: older versions have no slot for a check.") from error
    checker = checker_for(memory, judge, options)  # first, so that a no leaves this Graphiti as it was
    config = graphiti.concurrent_ingestion
    if config is None:
        config = graphiti.concurrent_ingestion = ConcurrentIngestionConfig(window=1)
    elif config.enabled_for_group:
        print("graphsure: your enabled_for_group setting leaves some groups out of Graphiti's concurrent mode. "
              "Those groups are not checked.", file=sys.stderr)
    return Trust(graphiti, config, checker)


class Trust:
    def __init__(self, graphiti, config, checker):
        self.graphiti, self.checker = graphiti, checker
        self._before, self._remove = config.before_commit_write, graphiti.remove_episode
        config.before_commit_write = self._before_write

        async def remove(episode_uuid, group_id):  # so a removal made anywhere in this program is noticed
            await self._remove(episode_uuid, group_id)
            self.checker.forget_source(*(s for s in checker.memory.sources() if _episode(s) == episode_uuid))

        graphiti.remove_episode = remove

    def _driver(self, group_id):
        return self.graphiti._resolve_request_scope(group_id)[1]  # on FalkorDB, each group is its own graph

    async def _before_write(self, change):
        """`change` is everything Graphiti is about to save: new things and facts, and additions to old ones."""
        if self._before:
            change = await self._before(change)
        driver, group = self._driver(change.group_id), change.group_id
        episodes = {e.uuid: e for e in change.episodes if _is_document(e)}
        if not episodes:
            return change
        created = {n.uuid: n for n in change.create_nodes}
        wanted = list({e.target_node_uuid for e in change.episodic_edges if e.source_node_uuid in episodes}
                      - created.keys())
        stored = {n.uuid: n for n in await driver.entity_node_ops.get_by_uuids(driver, wanted, group)} if wanted else {}
        nodes = {**created, **stored}
        family = {uuid: await self._family(driver, group, node, uuid in stored) for uuid, node in nodes.items()}

        seen = defaultdict(set)  # (episode, family) -> the graph's things
        for edge in change.episodic_edges:
            if edge.source_node_uuid in episodes and edge.target_node_uuid in nodes:
                seen[edge.source_node_uuid, family[edge.target_node_uuid]].add(edge.target_node_uuid)
        things = [Thing(name, _source(episodes[episode]), episodes[episode].content, _kind(nodes[uuid]), node=node)
                  for (episode, (node, name)), (uuid, *others) in seen.items()
                  if not others]  # an episode that tells two of them apart already knows better
        report = await asyncio.to_thread(
            self.checker.check, [], {_source(e): e.content for e in episodes.values()}, things, names=False)

        moves, new = {}, {}
        belongs = {(c.thing.node, _episode(c.thing.source)): _uuid(c.thing.node, c.thing.name, c.identity)
                   for c in report.things}
        names = {_uuid(c.thing.node, c.thing.name, c.identity): c.identity for c in report.things}
        for (episode, (node, _)), found in seen.items():
            to = belongs.get((node, episode))
            for uuid in (found if len(found) == 1 else ()):
                if to and to != uuid:
                    moves[uuid, episode] = to
                    new.setdefault(to, uuid)
        if not moves:
            return change
        there = {n.uuid for n in await driver.entity_node_ops.get_by_uuids(driver, list(new), group)}
        patches = change.patches_by_node()
        for to, uuid in new.items():
            if to not in there and to not in created:
                labels = [x for p in patches.get(uuid, ()) for x in p.labels] or nodes[uuid].labels
                change.create_nodes.append(_copy_of(nodes[uuid], to, names[to], labels))
        await self._redirect(change, driver, moves, episodes)
        return change

    async def _redirect(self, change, driver, moves, episodes):
        """Point this change at the right things. `moves` is {(thing, episode): the thing it should be}."""
        from graphiti_core.ingestion.change_set import AddEpisodesToEdge

        mentioned = defaultdict(set)
        for edge in change.episodic_edges:
            mentioned[edge.target_node_uuid].add(edge.source_node_uuid)
        # Things that no episode in this change means any more. What it would have done to them is dropped.
        left = {uuid for uuid, found in mentioned.items() if all((uuid, e) in moves for e in found)}

        for edge in change.episodic_edges:
            edge.target_node_uuid = moves.get((edge.target_node_uuid, edge.source_node_uuid), edge.target_node_uuid)
        added = []
        for edge in change.create_edges:
            for part in _parts(edge, moves):
                if edge.uuid in change.edges_ended_by_candidate and _ends(part) != _ends(edge):
                    part.invalid_at = part.expired_at = None  # it was ended by a fact about the other thing
                added.append(part)
        wanted = list({o.edge_uuid for o in change.edge_operations()})
        old = {e.uuid: e for e in await driver.entity_edge_ops.get_by_uuids(driver, wanted, group_id=change.group_id)
               } if wanted else {}
        operations = []
        for o in change.operations:
            if o.op == "patch_node":
                if o.node_uuid not in left:
                    operations.append(o)
                continue
            edge = old.get(o.edge_uuid)
            if edge is None:
                operations.append(o)
            elif o.op != "add_episodes_to_edge":
                if not left & set(_ends(edge)):
                    operations.append(o)
            else:
                # The episode says something the graph already had, but about the other thing: a new fact.
                for part in _parts(edge.model_copy(update={"episodes": o.episode_uuids}), moves):
                    if _ends(part) == _ends(edge):
                        operations.append(o.model_copy(update={"episode_uuids": part.episodes}))
                    else:
                        first = episodes.get(part.episodes[0])
                        added.append(part.model_copy(update={
                            "uuid": str(uuid4()), "created_at": _now(), "valid_at": None, "invalid_at": None,
                            "expired_at": None, "reference_time": first and first.valid_at, "attributes": {}}))
        for part in [p for p in added if {p.source_node_uuid, p.target_node_uuid} & set(moves.values())]:
            # The right thing may already have this very fact. Then the episode is one more source for it.
            for same in await driver.entity_edge_ops.get_between_nodes(driver, *_ends(part), change.group_id):
                if same.fact == part.fact and not same.invalid_at and part.episodes:
                    added.remove(part)
                    operations.append(AddEpisodesToEdge(edge_uuid=same.uuid, episode_uuids=part.episodes))
                    old[same.uuid] = same
                    break
        change.create_edges, change.operations = added, operations
        for episode in change.episodes:
            before = [u for u in episode.entity_edges if u in old]
            now = {o.edge_uuid for o in operations if o.op == "add_episodes_to_edge" and episode.uuid in o.episode_uuids}
            episode.entity_edges = list(dict.fromkeys(
                [*(u for u in before if u in now), *now, *(e.uuid for e in added if episode.uuid in e.episodes)]))
        fresh = [n.uuid for n in change.create_nodes]
        change.node_uuids = list(dict.fromkeys(u for u in (*change.node_uuids, *moves.values(), *fresh) if u not in left))
        for (uuid, episode), to in moves.items():
            change.node_first_episode.setdefault(to, episode)

    async def _family(self, driver, group, node, stored):
        """(the name we remember it by, its plain name). Things we split from one another share a family."""
        memory, key = self.checker.memory, f"{group}/{node.uuid}"
        rows = memory.mentions(key)
        if rows:
            return key, rows[0]["name"]
        for row in memory.of_identity(node.name):
            if _uuid(row["node"], row["name"], row["identity"]) == node.uuid:
                return row["node"], row["name"]
        if stored:
            seen = await driver.episode_node_ops.get_by_entity_node_uuid(driver, node.uuid, group)
            learn(memory, key, node.name, _kind(node),
                  [(_source(e), e.content, e.content) for e in sorted(seen, key=lambda e: e.valid_at) if e.content and _is_document(e)])
        return key, node.name

    async def report(self):
        """What the check found: things, kept_apart, unconfirmed, unused_files (episodes that added nothing),
        and not_checked (chat messages and JSON)."""
        documents, others = {}, []
        for group in {m["node"].split("/", 1)[0] for m in self.checker.memory.mentions()}:
            driver = self._driver(group)
            for e in await driver.episode_node_ops.get_by_group_ids(driver, [group]):
                if _is_document(e):
                    documents[_source(e)] = e.name
                else:
                    others.append(e.name)
        gone = self.checker.memory.sources() - documents.keys()
        if documents:
            self.checker.forget_source(*gone)  # removed elsewhere, or its save failed after the check
        return {**summary(self.checker, documents), "not_checked": others}

    async def ask(self, **options):
        """Open the questions screen, then bring the graph in line with the answers.

        Returns {old name: new name} for what was joined. Undoing an answer here, now or another day, splits the
        thing again.
        """
        from ..screen import ask

        await self.apply_answers()
        counts = defaultdict(int)
        for m in self.checker.memory.mentions():
            counts[m["node"], m["identity"]] += 1
        renamed = await asyncio.to_thread(ask, self.checker, dict(counts), **options)
        await self.apply_answers()
        return renamed

    async def rejoin(self, name):
        """Undo: join a thing that was kept apart back to the one it was split from."""
        into = await asyncio.to_thread(self.checker.rejoin, name)
        await self.apply_answers()
        return into

    async def apply_answers(self):
        """Make the graph match every saved answer. Safe to run again if it was interrupted."""
        rows = [r for r in self.checker.memory.asked() if r["joined"] and bool(r["applied"]) == bool(r["undone"])]
        for node in dict.fromkeys(r["node"] for r in rows):
            mine = [r for r in rows if r["node"] == node]
            saved = {uuid: summary for r in mine if r["undone"] for uuid, summary in (r["graph"] or {}).items()}
            before = await self._arrange(node, saved)
            for r in mine:
                self.checker.memory.mark_asked(r["id"], applied=int(not r["undone"]), graph=None if r["undone"] else before)

    async def _arrange(self, node, saved):
        """Move each episode's mentions and facts to the thing our memory says it means.

        `saved` is {thing: the summary to give back}. Returns the summaries as they were.
        """
        from graphiti_core.edges import EpisodicEdge
        from graphiti_core.utils.bulk_utils import add_nodes_and_edges_bulk

        memory, group = self.checker.memory, node.split("/", 1)[0]
        driver, rows = self._driver(group), memory.mentions(node)
        if not rows:
            return {}
        plain = rows[0]["name"]
        owner = {_episode(m["source"]): _uuid(node, plain, m["identity"]) for m in rows}
        identities = {m["identity"] for m in rows} | {i for r in memory.asked(node) for i in r["sides"]} | {plain}
        family = {_uuid(node, plain, i): i for i in identities}
        have = {n.uuid: n for n in await driver.entity_node_ops.get_by_uuids(driver, list(family), group)}
        if not have:
            return {}
        before = {uuid: n.summary for uuid, n in have.items()}
        moves = {(uuid, episode): to for uuid in have for episode, to in owner.items() if uuid != to}
        found, _, _ = await driver.execute_query(
            "MATCH (e:Episodic)-[r:MENTIONS]->(n:Entity) WHERE n.uuid IN $uuids "
            "RETURN r.uuid AS uuid, e.uuid AS episode, n.uuid AS thing", uuids=list(have))
        links = {}
        for uuid in have:
            links.update({e.uuid: e for e in await driver.entity_edge_ops.get_by_node_uuid(driver, uuid, group)})
        old, new = [], []
        for edge in links.values():
            parts = list(_parts(edge, moves))
            if len(parts) > 1 or _ends(parts[0]) != _ends(edge):
                await driver.entity_edge_ops.load_embeddings(driver, edge, group)
                old.append(edge.uuid)
                new += [p.model_copy(update={"fact_embedding": edge.fact_embedding}) for p in parts]
        there = {(r["episode"], r["thing"]) for r in found}
        mentions = {(e, moves[u, e]) for e, u in there if (u, e) in moves} - there
        start = next(iter(have.values()))
        nodes = [_copy_of(start, uuid, family[uuid], start.labels) for uuid in set(owner.values()) - have.keys()]
        staying = [n for uuid, n in have.items() if uuid in owner.values()]
        going = [n.summary for uuid, n in have.items() if uuid not in owner.values() and n.summary]
        for n in (*nodes, *staying):
            n.summary = saved.get(n.uuid, n.summary)
        if going and staying:  # what was known about a thing joins the one it became part of
            staying[0].summary = "\n".join([s for s in (staying[0].summary, *going) if s])
        for n in staying:
            if n.summary != before[n.uuid]:
                await driver.entity_node_ops.load_embeddings(driver, n, group)
                await driver.entity_node_ops.save(driver, n)
        # New parts are saved before old ones go, so stopping half way loses nothing. A moved fact gets a new id.
        swapped = [p.model_copy(update={"uuid": str(uuid4())}) for p in new]
        await add_nodes_and_edges_bulk(
            driver, [], [EpisodicEdge(group_id=group, source_node_uuid=e, target_node_uuid=u, created_at=_now())
                         for e, u in mentions], nodes, swapped, self.graphiti.embedder)
        for episode in await driver.episode_node_ops.get_by_uuids(
                driver, list({e for p in swapped for e in p.episodes}), group) if swapped else ():
            episode.entity_edges = [u for u in episode.entity_edges if u not in old] + [
                p.uuid for p in swapped if episode.uuid in p.episodes]
            await driver.episode_node_ops.save(driver, episode)
        if old:
            await driver.entity_edge_ops.delete_by_uuids(driver, old, group)
        wrong = [r["uuid"] for r in found if (r["thing"], r["episode"]) in moves]
        if wrong:
            await driver.episodic_edge_ops.delete_by_uuids(driver, wrong, group)
        empty = [uuid for uuid in have if uuid not in owner.values()]
        if empty:
            await driver.entity_node_ops.delete_by_uuids(driver, empty, group)
        return before


def _parts(edge, moves):
    """One fact, split by which things each of its episodes means. The first part keeps its id."""
    groups = {}
    for episode in edge.episodes or [None]:
        ends = tuple(moves.get((end, episode), end) for end in _ends(edge))
        groups.setdefault(ends, []).append(episode)
    for number, ((a, b), episodes) in enumerate(groups.items()):
        yield edge.model_copy(update={"source_node_uuid": a, "target_node_uuid": b,
                                      "episodes": [e for e in episodes if e],
                                      **({"uuid": str(uuid4())} if number else {})})


def _ends(edge):
    return edge.source_node_uuid, edge.target_node_uuid


def _copy_of(node, uuid, name, labels):
    """A new thing like this one. Its summary is left blank for Graphiti to write from its own episodes."""
    return node.model_copy(update={"uuid": uuid, "name": name, "labels": list(labels), "name_embedding": None,
                                   "summary": "", "attributes": {}, "created_at": _now()})


def _uuid(node, plain, identity):
    """A thing's id in Graphiti. One we made gets its id from its name, so it can always be found again."""
    return node.split("/", 1)[1] if identity == plain else str(uuid5(NAMESPACE_URL, f"graphsure:{node}:{identity}"))


def _is_document(episode):
    return getattr(episode.source, "value", episode.source) == "text"


def _kind(node):
    return next((label for label in node.labels if label != "Entity"), "thing")


def _source(episode):
    return f"{episode.uuid}/{shorten(episode.name or 'unknown')}"


def _episode(source):
    return source.split("/", 1)[0]


def _now():
    return datetime.now(timezone.utc)
