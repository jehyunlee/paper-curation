"""Short-lived, branching scope history. Never use an assistant's prose as a source."""
from collections import OrderedDict
from dataclasses import dataclass, replace
import re
import secrets
import threading
import time

if __package__:
    from . import scope_context
else:
    import scope_context


@dataclass(frozen=True)
class _Turn:
    created: float
    view: tuple
    questions: tuple
    papers: tuple
    focus: tuple
    comparison: tuple | None


def _view(value):
    scope = value.get("scope", {})
    mode = scope.get("mode", "overview")
    return scope.get("snapshot_id"), mode, scope.get("topic") if mode == "topic" else None


def _papers(result):
    # Only the server's final citations qualify. Never read search candidates,
    # answer text, user-provided history, attached documents or web references.
    refs = {}
    for ref in result.get("citations", ()):
        sid, node = ref.get("id"), ref.get("node_id")
        if not isinstance(sid, str) or not re.fullmatch(r"G[1-9]\d{0,5}", sid):
            continue
        if sid in refs or ref.get("kind") != "paper" or not isinstance(node, str) or not re.fullmatch(
                r"n(?:\d+|[a-f0-9]{20})", node):
            refs[sid] = None
        else:
            refs[sid] = node
    return tuple((sid, node) for sid, node in refs.items() if node)


_CITATION = re.compile(r"\[\s*([Gg]\d+)\s*\]")
_POSITION = r"(첫|두|세|네|다섯|여섯|일곱|여덟|아홉|열|\d{1,4})\s*(?:번째|째)"
_ORDINAL = re.compile(rf"(?<!\w)(?:{_POSITION}\s*(?:와|과|및|,)\s*)*{_POSITION}\s*논문")
_NUMBER = {word: i for i, word in enumerate("첫 두 세 네 다섯 여섯 일곱 여덟 아홉 열".split(), 1)}
_NUMBER["한"] = 1
_PREVIOUS = re.compile(
    r"(?<!\w)(?:방금|앞서|위(?:의)?|앞의|직전|이전\s*답변(?:에서|의)?|[이그](?=\s))\s*"
    r"(?:답변(?:에서|의|에)?\s*)?(?:(?:인용|제시|언급|추천|소개|정리|비교|설명|나열)(?:한|된|했던|해\s*준)\s*)?"
    r"(?:(한|두|세|네|다섯|여섯|일곱|여덟|아홉|열|\d{1,4})\s*(?:편|개)?\s*(?:의\s*)?)?논문(들)?")
_SINGLE = re.compile(r"[이그]\s+논문")
_EXCLUDE = re.compile(r"제외|빼|뺀|말고|대신|배제|제거|생략")
_TARGET = rf"(?:{_CITATION.pattern}|{_POSITION})(?:\s*논문들?)?"
_EXCLUDED = re.compile(
    rf"\s*(?:그\s*중(?:에서)?\s*)?(?:{_TARGET}\s*(?:와|과|및|,)\s*)*{_TARGET}"
    r"\s*(?:만|을|를|은|는)?\s*")


def _excluded_targets(question, group):
    """Only complement an explicit, contiguous list. A mixed request needs clarification."""
    action = _EXCLUDE.search(question)
    if not action:
        return None
    prefix = question[:action.start()]
    if group and not question[:group.start()].strip():
        prefix = re.sub(r"^\s*(?:중(?:에서)?)?\s*", "", prefix[group.end():])
    tail = question[action.end():]
    if (not _EXCLUDED.fullmatch(prefix) or _EXCLUDE.search(tail) or _CITATION.search(tail)
            or re.search(_POSITION, tail) or re.match(r"\s*(?:하지|시키지|지|안|말|마)", tail)
            or action[0] in {"대신", "말고"} and "나머지" not in tail):
        raise ValueError("제외할 논문만 [G번호] 또는 순서로 지정해 주세요.")
    return re.findall(_POSITION, prefix)


class ConversationStore:
    """Each opaque id addresses one immutable answer, so siblings cannot overwrite each other."""

    def __init__(self, *, ttl=3600, capacity=128):
        if ttl <= 0 or capacity <= 0:
            raise ValueError("대화 보관 시간과 개수는 양수여야 합니다.")
        self.ttl, self.capacity = ttl, capacity
        self._turns = OrderedDict()
        self._lock = threading.Lock()

    def _lookup(self, value):
        token = value.get("continuation_id")
        with self._lock:
            now = time.monotonic()
            while self._turns and now - next(iter(self._turns.values())).created >= self.ttl:
                self._turns.popitem(last=False)
            return self._turns.get(token) if isinstance(token, str) else None

    def _previous(self, value):
        turn = self._lookup(value)
        return turn if turn and turn.view == _view(value) else None

    def comparison(self, value, revision):
        """Resume the server's selection, isolated from edits on sibling turns."""
        turn = self._previous(value)
        if not turn or not turn.comparison:
            return None
        graph, attachments, prior = turn.comparison
        if revision != graph or tuple(value.get("attachments", ())) != attachments:
            return None
        return replace(prior, topics=list(prior.topics), groups=dict(prior.groups),
                       screened=dict(prior.screened))

    def remember(self, value, result, *, comparison=None):
        if result.get("status") != "completed" or result.get("context", {}).get("local_only"):
            return None
        question = value["question"].strip()
        prior = self.history(value, value.get("history", ())) if scope_context.reset(question) == question else ()
        questions = tuple(turn["content"] for turn in prior if turn["role"] == "user")[-19:]
        papers = _papers(result)
        # A pivot keeps the requested set, even if the last answer cited only a
        # subset. An ordinary search's citations must never narrow the next turn.
        focus = ()
        if value.get("continuation_id") and not value.get("deepen"):
            try:
                focus = self.referenced_papers(value, question) or ()
            except ValueError:
                # The parent can expire between planning and receiving a reply.
                pass
        token = secrets.token_urlsafe(24)
        saved = None
        if comparison:
            revision, resolution = comparison
            # Keep IDs and constraints only. Never retain a document, model output
            # or copy of the bibliography in a conversation branch.
            saved = (revision, tuple(value.get("attachments", ())),
                     replace(resolution, topics=list(resolution.topics), dates={},
                             groups={k: frozenset(v) for k, v in resolution.groups.items()},
                             screened=dict(resolution.screened)))
        with self._lock:
            self._turns[token] = _Turn(time.monotonic(), _view(value), (*questions, question), papers, focus, saved)
            while len(self._turns) > self.capacity:
                self._turns.popitem(last=False)
        return token

    def history(self, value, recent_history):
        """Only for scope resolution. The existing short prompt history stays separate."""
        previous = self._lookup(value)
        if previous is None:
            return recent_history
        if previous.view != _view(value):
            return []
        return [{"role": "user", "content": q} for q in previous.questions]

    def referenced_papers(self, value, question):
        if scope_context.reset(question) != question:
            return None
        markers = [sid.upper() for sid in _CITATION.findall(question)]
        ordinals = [n for match in _ORDINAL.finditer(question) for n in re.findall(_POSITION, match[0])]
        group = _PREVIOUS.search(question)
        singular = group and _SINGLE.fullmatch(group[0])
        if not markers and not ordinals:
            if not group and not value.get("scope", {}).get("selected_id") and scope_context.continues(question):
                previous = self._previous(value)
                if previous and previous.focus:
                    return previous.focus
            if not group or (singular and (value.get("scope", {}).get("selected_id") or not value.get("continuation_id"))):
                return None
            if re.match(r"(?:을|를|은|는)?\s*(?:대신|말고)", question[group.end():]):
                return None
        excluded = _excluded_targets(question, group)
        if excluded is not None:
            ordinals = excluded
        previous = self._previous(value)
        if not previous:
            raise ValueError("직전 답변을 확인할 수 없습니다. 같은 대화에서 논문을 다시 찾거나 제목을 지정해 주세요.")
        refs = dict(previous.papers)
        nodes = tuple(dict.fromkeys(refs.values()))
        if not nodes:
            raise ValueError("직전 답변에 인용된 KG 논문이 없습니다. 논문 제목을 지정해 주세요.")
        if any(sid not in refs for sid in markers):
            raise ValueError("지정한 번호가 직전 답변의 논문 출처에 없습니다. [G번호]를 확인해 주세요.")
        positions = [_NUMBER.get(word) or int(word) for word in ordinals]
        if not all(1 <= position <= len(nodes) for position in positions):
            raise ValueError(f"직전 답변에 인용된 논문은 {len(nodes)}편입니다. 논문 순서를 확인해 주세요.")
        selected = dict.fromkeys([refs[sid] for sid in markers] + [nodes[i - 1] for i in positions])
        count = group and group[1]
        if (singular and not selected and len(nodes) != 1) or (count and (_NUMBER.get(count) or int(count)) != len(nodes)):
            raise ValueError(f"직전 답변에 인용된 논문은 {len(nodes)}편입니다. 원하는 논문의 [G번호]를 지정해 주세요.")
        if excluded is None:
            return tuple(selected) or nodes
        remaining = tuple(node for node in nodes if node not in selected)
        if not remaining:
            raise ValueError("지정한 논문을 제외하면 직전 답변에 남는 인용 논문이 없습니다.")
        return remaining
