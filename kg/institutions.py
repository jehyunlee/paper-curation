"""Institution identity for queries and ranking. A label is only a search key."""
from __future__ import annotations

from collections import defaultdict
import re
import unicodedata


KINDS = {"institution", "institution_parent"}
_COUNTRIES = {
    "United States": ("us", "usa", "u s", "u s a", "united states of america", "미국"),
    "China": ("cn", "chn", "중국"),
    "United Kingdom": ("uk", "gb", "britain", "영국"),
    "South Korea": ("kr", "republic of korea", "대한민국", "한국"),
    "Japan": ("jp", "일본"), "Canada": ("ca", "캐나다"),
    "Germany": ("de", "독일"), "France": ("fr", "프랑스"),
}


def normalize(text):
    return " ".join(re.findall(r"[^\W_]+", unicodedata.normalize("NFKC", str(text)).casefold()))


_ALIASES = {normalize(term): country for country, aliases in _COUNTRIES.items()
            for term in (country, *aliases)}
_ROR = re.compile(r"\b(?:(?:https? )?ror (?:org )?)?0[a-z0-9]{6}\d{2}\b")


def _ror(value):
    return re.sub(r"^(?:https?://)?ror\.org/", "", str(value or "").strip().rstrip("/"), flags=re.I).casefold()


def _country(value):
    return _ALIASES.get(normalize(value), value)


def ranking_countries(terms, view):
    """Recognise country names as ranking constraints, not paper keywords."""
    aliases = {**_ALIASES, **{normalize(n["country"]): _country(n["country"])
                                for n in view["nodes"].values() if n.get("country")}}
    result = set()
    for name, country in sorted(aliases.items(), key=lambda pair: -len(pair[0])):
        words = set(name.split())
        if words and words <= terms:
            result.add(country)
            terms.difference_update(words)
    return result


class Directory:
    def __init__(self, view):
        self.view = view
        self.by_name = defaultdict(set)
        self.identity = {}
        self.members = defaultdict(list)
        self.country = {}
        self.hint = {}
        self.names = {}
        legacy = defaultdict(list)
        for key, node in view["nodes"].items():
            if node["kind"] not in KINDS:
                continue
            label = node["label"]
            country = node.get("country") or ""
            suffix = re.search(r"\s+\(([^()]+)\)$", label)
            if suffix and (normalize(suffix[1]) in _ALIASES or suffix[1] == country):
                country = country or suffix[1]
                label = label[:suffix.start()]
            name = normalize(label)
            ror, iid = _ror(node.get("ror_id")), node.get("institution_id")
            identity = ("ror", ror) if ror else (("institution", str(iid)) if iid else ("node", key))
            self.identity[key] = identity
            self.members[identity].append(key)
            self.by_name[name].add(identity)
            self.names.setdefault(identity, label)
            if country:
                self.country[identity] = _country(country)
            if node.get("country_hint"):
                self.hint[identity] = node["country_hint"]
            if not (ror or iid or node.get("country_hint") or node.get("country")):
                legacy[name].append(key)

        # Older snapshots had no IDs. Only coalesce the unambiguous legacy
        # pair "Google" / parent "Google (United States)", never two RORs.
        for name, keys in legacy.items():
            if len(keys) != 2 or len(self.by_name[name]) != 2:
                continue
            plain, parent = sorted(keys, key=lambda k: view["nodes"][k]["kind"])
            a, b = self.identity[plain], self.identity[parent]
            if (view["nodes"][plain]["kind"] == "institution"
                    and view["nodes"][parent]["kind"] == "institution_parent"
                    and b in self.country and a not in self.country):
                self.identity[parent] = a
                self.by_name[name].remove(b)
                self.members[a].extend(self.members.pop(b))
                self.country[a] = self.country[b]

    def label(self, identity, *, details=False):
        name = self.names[identity]
        if not details and len(self.by_name[normalize(name)]) == 1:
            return name
        parts = [self.country.get(identity) or
                 (f"{self.hint[identity]} 추정" if identity in self.hint else "국가 미확인")]
        parts.append("ROR " + identity[1] if identity[0] == "ror"
                     else "노드 " + str(self.members[identity][0]))
        return f"{name} ({' · '.join(parts)})"

    def resolve(self, text, selected, noise, *, named_only=False):
        """Return a label, graph roots and the unconsumed subject of a query."""
        padded = " " + text + " "
        names = [name for name in self.by_name if len(name) >= 2 and name not in noise
                 and name != "ai" and " " + name + " " in padded]
        name = max(names, key=len, default="")
        selected = self.identity.get(selected)
        ror_match = _ROR.search(text)
        if name:
            options = self.by_name[name]
            padded = padded.replace(" " + name + " ", " ")
        elif ror_match:
            options = {("ror", ror_match[0].split()[-1])} & self.members.keys()
        elif selected and not named_only:
            options = self.by_name[normalize(self.names[selected])]
        else:
            return None

        remaining = set(options)
        if ror_match:
            remaining &= {("ror", ror_match[0].split()[-1])}
            padded = padded.replace(ror_match[0], " ")
        aliases = {**_ALIASES, **{normalize(self.country[o]): self.country[o]
                                  for o in options if o in self.country}}
        countries = set()
        for alias in sorted(aliases, key=len, reverse=True):
            if " " + alias + " " in padded:
                countries.add(aliases[alias])
                padded = padded.replace(" " + alias + " ", " ")
        if countries:
            remaining = {o for o in remaining if self.country.get(o) in countries}
        if selected in remaining:
            remaining = {selected}
        if len(remaining) != 1:
            choices = " / ".join(sorted(self.label(o, details=True) for o in options))
            message = "기관을 하나로 확인할 수 없습니다. 국가 또는 ROR ID를 명시하거나 기관 노드를 선택해 주세요."
            return (message + " " + choices).strip(), [], ""
        identity, = remaining
        return self.label(identity), self.members[identity], padded

    def roots(self, key):
        """All top-level parents. A cyclic branch alone proves no hierarchy."""
        stack, seen, roots = [self.identity[key]], set(), set()
        while stack:
            org = stack.pop()
            if org in seen:
                continue
            seen.add(org)
            parents = {self.identity[e["target"]] for k in self.members[org]
                       for e in self.view["adjacent"].get(k, ())
                       if e["source"] == k and e["relation"] == "part_of"
                       and e["target"] in self.identity}
            if not parents:
                roots.add(org)
            stack.extend(parents - seen)
        return roots
