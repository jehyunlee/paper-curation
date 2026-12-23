"""Build a comparison from public review passages of the final cited papers."""
import re

if __package__:
    from . import answer_text, inquiry_focus, review_passages, works
else:
    import answer_text, inquiry_focus, review_passages, works


_ROUTES = {"method-examples", "method", "transfer", "paper-comparison"}
_LIST = re.compile(r"^(?:[-+*]|\d+[.)])\s+")
_UNSAFE = re.compile(r"\[[ABGS]\d+(?:\.\d+)?\]|…|\.{3}|<[^>]+>|\[\[|\b(?:file|data|javascript):|\x00", re.I)


def _plain(line):
    line = _LIST.sub("", line.strip())
    # Older reviews put several independently titled findings on one line.
    first = re.split(r"(?<=\.)\s+(?=\*\*[^*]+\*\*\s*[:：])", line, maxsplit=1)[0]
    return first.replace("**", "").strip()


def _passages(raw):
    """Keep sentences and complete list entries. Never join adjacent bullets."""
    fields = {name: [] for name in ("essence", "how", "achievement", "limitation")}
    for name, _, block in review_passages.blocks(raw):
        if name not in fields:
            continue
        for line in block.splitlines():
            text = _plain(line)
            if (len(text) < 6 or text.startswith(("*", "_", "`")) or text.endswith((":", "：", ",", ";"))
                    or _UNSAFE.search(text)):
                continue
            # Preserve the conditions of a finding or limitation alongside the result.
            if name in {"achievement", "limitation"}:
                if len(text) <= 210:
                    fields[name].append(text)
            else:
                fields[name].extend(s for s in answer_text.sentences(text) if 6 <= len(s) <= 250)
    return fields


def _row(raw, citation, context, labels):
    fields = _passages(raw)
    ref = citation["id"]
    method = labels.get(ref, "")
    if context["retrieval"] == "method-examples":
        # The discovery label was matched to this exact excerpt, not any other method in the paper.
        quote = citation["excerpt"]
        if not method or _UNSAFE.search(quote) or not any(
                quote in block for section, _, block in review_passages.blocks(raw)
                if section in {"essence", "how", "originality"}):
            return None
        approach = _plain(quote)
    else:
        # A named baseline or an auxiliary ablation later in the review may not
        # be the method behind the paper's main finding. Label only this passage.
        choices = [s for s in fields["essence"] if len(s) >= 35] or fields["how"]
        if not choices:
            return None
        excerpt = citation["excerpt"].replace("**", "")
        approach = next((s for s in choices if s in excerpt), choices[0])
        if not method and not re.search(r"기준선|비교 대상|대조군|baseline|보다 |대비", approach, re.I):
            shared = set(context.get("shared_methods", ()))
            names = inquiry_focus.method_mentions(approach)
            method = " · ".join(sorted(names & shared or names)[:2])
    return dict(ref=ref, method=method, approach=approach,
                effect=next(iter(fields["achievement"]), ""), limit=next(iter(fields["limitation"]), ""))


def attach(corpus, scope, result):
    """Only enrich completed answers. Never enlarge the model's inputs or list of citations."""
    context = result["context"]
    route = context.get("retrieval")
    if result.get("status") != "completed" or route not in _ROUTES or not result.get("citations"):
        return
    labels = {}
    if route == "method-examples" and context.get("deeper_evidence"):
        return  # A synthesis table no longer has the discovery method labels.
    if route == "method-examples":
        labels = {r["refs"][0]: r["cells"][0] for r in result["presentation"]["rows"]}
    elif route == "paper-comparison":
        labels = {f"G{i}": name for i, name in enumerate(context.get("comparison_names", ()), 2)}
    nodes = corpus._view(scope)["nodes"]
    rows, seen = [], set()
    for citation in result["citations"]:
        node = nodes.get(citation.get("node_id"))
        url = citation.get("url")
        if (citation.get("kind") != "paper" or not node or node["kind"] != "paper"
                or not url or works.key(node) in seen or not citation.get("excerpt")):
            continue
        path, canonical = corpus._review_path(node)
        if url != canonical or path != corpus.papers_root / node["slug"] / "review.md":
            continue
        raw, _ = corpus._review(node, (), raw=True)
        if len(raw) == 64000:
            raw = raw.rpartition("\n")[0]  # the last line may end mid-qualification
        row = _row(raw, citation, context, labels)
        if row:
            seen.add(works.key(node))
            rows.append(row)
    if rows:
        context["method_rows"] = rows
