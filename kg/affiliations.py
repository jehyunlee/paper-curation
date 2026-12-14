"""One evidence rule for paper affiliations, separate from author employment."""
from pathlib import Path
import sys

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pipeline.lib.evidence import RESOLVED_SOURCES, UNRESOLVED_SOURCE


GUESSED = {UNRESOLVED_SOURCE, "unmarked-multi"}
_STRONG = {*RESOLVED_SOURCES, "scopus+pdf"}


def confirmed(edge, *, strict=False):
    """Raw PDF is useful for surveys. A shared-institution claim needs stronger evidence."""
    sources = edge.get("provenance") or []
    if isinstance(sources, str):
        sources = [sources]
    for source in sources:
        if not isinstance(source, str):
            continue
        source = source.removeprefix("link:")
        if source in _STRONG or (source == "pdf" and not strict):
            return True
    return False


def paper_members(nodes, edges):
    """Compute confirmed distinct works per entity, including indirect geography."""
    from collections import defaultdict
    members = defaultdict(set)
    parents = []
    for edge in edges:
        src, dst = edge["source"], edge["target"]
        relation = edge["relation"]
        if relation in {"located_in", "part_of"}:
            parents.append((src, dst))
            continue
        if relation == "affiliated_with" and not confirmed(edge):
            continue
        if nodes[dst]["kind"] == "paper":
            src, dst = dst, src
        if nodes[src]["kind"] == "paper" and nodes[dst]["kind"] != "paper":
            members[dst].add(nodes[src].get("work_id") or src)
    # A parent may itself be a child. Set union terminates even on a cycle.
    changed = True
    while changed:
        changed = False
        for child, parent in parents:
            previous = len(members[parent])
            members[parent].update(members[child])
            changed |= len(members[parent]) != previous
    return members
