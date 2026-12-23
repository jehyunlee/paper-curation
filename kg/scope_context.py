"""Normalize calendar references and explicit scope continuations before retrieval."""
from datetime import date
import re


_YEARS = {"올해": 0, "금년": 0, "작년": 1, "지난해": 1, "재작년": 2}
_PARTICLES = {"와": "과", "는": "은", "가": "이", "를": "을", "로": "으로"}
# Skip quoted titles, links, identifiers and file/topic references as a unit.
_CALENDAR = re.compile(
    r"""["'“‘「『《`][^"'”’」』》`\n]*["'”’」』》`]|(?:https?://|www\.|10\.\d{4,9}/|[#@])\S+"""
    r"|(?<![\w#@./+-])(?P<year>올해|금년|작년|지난해|재작년)"
    r"(?P<particle>와|는|가|를|로)?(?![./+-]\w)"
    r"(?=\W|$|부터|까지|이후|이전|에|의|도|만|과|은|이|을|으로|대비|보다|초|말|상반기|하반기)", re.I)
_READING = re.compile(
    r"\s*(?:초|말|상반기|하반기)?(?:에(?:는)?)?\s*(?:(?:내가|제가|직접|이미|전에)\s*)*"
    r"(?:읽|봤|본\s|찾아본|살펴본|저장한|다운로드한|스크랩한|검토한)")
_FOLLOWUP = re.compile(
    r"^\s*(?:(?:그러면|그럼)[,\s]+)?(?:"
    r"그\s*중(?:에서)?|거기(?:서|에서)|(?:그|이|앞선|위)\s*(?:논문들|연구들|자료들|결과)\s*중|"
    r"(?:앞서(?:\s*(?:지정한|검색한|사용한))?|앞선|이전|앞의|위|같은|동일한|그)\s*(?:의\s*)?(?:검색\s*)?(?:범위|조건)|"
    r"(?:위|앞의|그|이)\s*(?:두|2개)\s*(?:토픽|그룹|집단|자료군))"
    r"(?:에서는|에서|으로|로|에는|에|중에서|중|의|을|를|은|는|도)?(?=\W|$)[\s,，:]*")
_RESET = re.compile(
    r"#\w|(?:전체|모든)\s*(?:지식\s*)?(?:그래프|KG|토픽)|(?:지식\s*그래프|KG)\s*전체|"
    r"전체\s*(?:소장\s*)?논문에서|(?:현재|선택한)\s*토픽|새(?:로운)?\s*(?:범위|조건)", re.I)
_RESET_PREFIX = re.compile(
    r"^\s*(?:새(?:로운)?\s*(?:질문|주제)(?:으로|인데)?|(?:앞선|이전|기존|모든|앞의)\s*(?:검색\s*)?"
    r"(?:조건|범위|필터|질문|대화)(?:을|를|은|는)?\s*(?:모두\s*)?(?:잊고|무시하고|초기화하고|해제하고)|"
    r"전체\s*(?:지식\s*)?(?:그래프|KG|토픽)에서)(?=\W|$)[\s,，:]*", re.I)
_TRANSITION = re.compile(r"^\s*(?:그럼|그러면|이번에는|이번엔|이제는|이제|다시)(?=\W|$)[\s,，:]*")
_ALL_YEARS = re.compile(
    r"^(?:(?:전체|전|모든)\s*(?:기간|연도)(?:으로|로|에서)?|(?:기간|연도|년도|시간)\s*"
    r"(?:제한|필터|조건)(?:을|를|은|는)?\s*(?:풀고|풀어|해제|없애|없이|빼고))")
_OPERATION = re.compile(
    r"^(?:은|는|을|를|도|까지|만|으로|로)?\s*(?:같이\s*)?"
    r"(?:(?P<add>포함|추가|넣어|합쳐)|(?P<remove>제외|빼)|(?P<set>좁혀|좁히|한정|제한|바꿔|변경))"
    r"(?=\W|$|해|하고|고|서|줘|주세요)")
_CONNECT = re.compile(r"^(?:하고|해서|해|고|서도|서|에)?\s*(?:해\s*)?(?:줘|주세요|보자|봐줘)?[\s,，.?!:]*")
_REPEAT = re.compile(r"(?:다시|계산해|집계해|세어|정리해|알려|보여|줘|주세요|[\s,.?!])*")
_ONLY_PERIOD = re.compile(
    r"^(?:만|은|는|으로|로|에는|에|만으로)?\s*(?:다시\s*)?(?:봐|보여|정리해|검색해|분석해|대상으로)?\s*"
    r"(?:줘|주세요|보자|볼까)?[\s.!?]*$")
_PIVOT = re.compile(
    r"(?:한계|방법론?|연구\s*방법|성과|결과|검증\s*방식|연구\s*목표|실험\s*조건|차이점|시사점|근거)"
    r"(?:은|는|도|을|를|만|어때|어떻게|더|자세히|간단히|구체적으로|설명|알려|비교|정리|해|줘|주세요|\s|[?.!])*")
_TASK = re.compile(r"(?:^|\s)(?:(?:관련|주요|연구|논문|논문의|예시|대표|검증|실험|측정)\s*)*"
                   r"(?:논문\s*수|방법론?|한계|결과|성과|사례|방식|목표|조건|차이점|시사점|근거|논문|질문)?"
                   r"(?:은|는|도|을|를|만|어때|어떻게|더|자세히|간단히|구체적으로|찾아|설명|알려|비교|정리|해|줘|주세요|\s|[?.!])+$")


def pivot(text):
    return _PIVOT.fullmatch(_TRANSITION.sub("", text))


def continues(text):
    """A short change of analytical focus, or an explicit reference to the same set."""
    prefix = _FOLLOWUP.match(text)
    return bool((pivot(text) or prefix and prefix.end() < len(text)) and not _RESET.search(text))


def subject(previous):
    """Keep subject words from the user's request, not the preceding answer."""
    return _TASK.sub("", previous).strip(" ,.?")


def reset(text):
    """An explicit reset severs the chain of user constraints."""
    return _RESET_PREFIX.sub("", text)


def edit(text, period):
    """Recognize an edit at the start of a turn. Ordinary dated questions are independent."""
    def rest(tail):
        ask = _CONNECT.sub("", tail.strip())
        return "" if _REPEAT.fullmatch(ask) else ask

    instruction = _TRANSITION.sub("", text)
    if match := _ALL_YEARS.match(instruction):
        return "all", "", rest(instruction[match.end():])
    if match := re.match(r"#[\w+-]+", instruction):
        tag = re.sub(r"(?:까지|으로|은|는|을|를|도|만|로)$", "", match[0])
        tail = instruction[match.end():].strip()
        if "#" not in tail and (change := _OPERATION.match(tail)):
            return change.lastgroup, tag, rest(tail[change.end():])
    elif match := period.match(instruction):
        tail = instruction[match.end():].strip()
        if change := _OPERATION.match(tail):
            return change.lastgroup, match[0], rest(tail[change.end():])
        if _ONLY_PERIOD.fullmatch(tail):
            return "set", match[0], ""
        if instruction != text or re.match(r"^(?:만|으로|로)\s+", tail):
            return "set", match[0], re.sub(r"^(?:만|으로|로|에는|은|는)\s+", "", tail)
    return None


def normalize(question, history, *, today=None):
    """Return the current text, calendar note and (only when requested) last user turn."""
    anchor = (today or date.today()).year
    years = {}

    def replace(match):
        word = match["year"]
        if not word or _READING.match(question, match.end()):
            return match[0]
        years[word] = f"{anchor - _YEARS[word]}년"
        return years[word] + _PARTICLES.get(match["particle"], "")

    text = _CALENDAR.sub(replace, question)
    note = ", ".join(f"{word}({year})" for word, year in years.items())
    if note:
        note += " 기준입니다."
    inherited = ""
    prefix = _FOLLOWUP.match(text)
    if continues(text):
        inherited = next((turn["content"] for turn in reversed(history) if turn["role"] == "user"), "")
        if inherited and prefix:
            text = text[prefix.end():]
    return text, note, inherited
