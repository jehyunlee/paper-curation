"""
config.json 로더 + Zotero User ID / Collection Key 자동 조회.

모든 스크립트가 이 모듈을 통해 설정을 읽는다.
config.json이 없으면 환경변수 폴백.

Collection은 이름(예: "AI assisted Research")으로 지정하면
Zotero API로 collection key를 자동 조회한다.
"""

import json
import os
import ssl
import urllib.request
from pathlib import Path

from lib.credentials import CredentialsError, resolve_credential

# Corporate proxy intercepts HTTPS with self-signed cert; skip verification
_ssl_ctx = ssl.create_default_context()
_ssl_ctx.check_hostname = False
_ssl_ctx.verify_mode = ssl.CERT_NONE

PIPELINE_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = PIPELINE_DIR.parent
CONFIG_PATH = PROJECT_ROOT / "config.json"

# 배포 파일 경로 (GitHub Pages 서빙 루트)
DOCS_DIR = PROJECT_ROOT / "docs"
PAPERS_DIR = DOCS_DIR / "papers"

# 타임라인/워크플로우 이미지 출력
IMG_TIMELINES_DIR = PIPELINE_DIR / "_img_timelines"
IMG_WORKFLOWS_DIR = PIPELINE_DIR / "_img_workflows"

REPO = PROJECT_ROOT  # backward compat alias

_config_cache = None
_user_id_cache = None
_collection_key_cache = None


def load_config():
    """config.json 로드. 없으면 환경변수 폴백."""
    global _config_cache
    if _config_cache is not None:
        return _config_cache

    if CONFIG_PATH.exists():
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            _config_cache = json.load(f)
    else:
        _config_cache = {
            "zotero": {
                "email": os.environ.get("UNPAYWALL_EMAIL", ""),
                "collections": {},
            },
            "unpaywall_email": os.environ.get("UNPAYWALL_EMAIL", ""),
        }

    return _config_cache


def get_zotero_api_key():
    """Return the Zotero credential from environment or the secure OS store."""
    try:
        return resolve_credential("zotero")
    except CredentialsError:
        return ""


def get_google_key():
    """Return the Google credential from environment or the secure OS store."""
    try:
        return resolve_credential("google")
    except CredentialsError:
        return ""


def get_zotero_user_id():
    """Zotero API Key로 User ID를 자동 조회. 캐싱."""
    global _user_id_cache
    if _user_id_cache is not None:
        return _user_id_cache

    env_id = os.environ.get("ZOTERO_USER_ID", "")
    if env_id:
        _user_id_cache = env_id
        return env_id

    api_key = get_zotero_api_key()
    if not api_key:
        raise ValueError(
            "Zotero 자격증명이 환경변수 또는 OS 보안 저장소에 설정되지 않았습니다. "
            "https://www.zotero.org/settings/keys 에서 키를 발급한 뒤 "
            "`ZOTERO_API_KEY` 환경변수 또는 `credential:zotero` OS 저장소에 설정하세요."
        )

    try:
        url = "https://api.zotero.org/keys/current"
        req = urllib.request.Request(url, headers={
            "Zotero-API-Key": api_key, "User-Agent": "Mozilla/5.0",
        })
        with urllib.request.urlopen(req, timeout=15, context=_ssl_ctx) as resp:
            data = json.load(resp)
        _user_id_cache = str(data.get("userID", ""))
        return _user_id_cache
    except Exception as e:
        raise ValueError(f"Failed to fetch Zotero User ID: {e}")


def _fetch_collection_keys():
    """Zotero에서 collection name → key 매핑을 조회. 캐싱."""
    global _collection_key_cache
    if _collection_key_cache is not None:
        return _collection_key_cache

    try:
        # 자격증명 해석도 try 안에 둔다. 키가 없으면 get_zotero_user_id() 가
        # ValueError 를 던지는데, 이 함수는 이미 "실패하면 빈 매핑 + 경고" 라는
        # 계약을 갖고 있다. 밖에서 던지면 collections 를 모듈 로드 시점에
        # 해석하는 스크립트가 import 만으로 죽는다.
        api_key = get_zotero_api_key()
        user_id = get_zotero_user_id()
        url = f"https://api.zotero.org/users/{user_id}/collections?format=json&limit=100"
        req = urllib.request.Request(url, headers={
            "Zotero-API-Key": api_key, "User-Agent": "Mozilla/5.0",
        })
        with urllib.request.urlopen(req, timeout=15, context=_ssl_ctx) as resp:
            cols = json.load(resp)
        _collection_key_cache = {c["data"]["name"]: c["data"]["key"] for c in cols}
        return _collection_key_cache
    except Exception as e:
        print(f"WARNING: Failed to fetch Zotero collections: {e}")
        _collection_key_cache = {}
        return _collection_key_cache


def _resolve_collection_value(value):
    """Collection value가 이름이면 key로 변환, 이미 key면 그대로.

    Zotero collection key는 8자 대문자 영숫자 (예: WKEZLEE8).
    "Humanoid"처럼 8자이면서 알파벳이 섞인 이름과 구분하기 위해
    먼저 이름으로 조회한다.
    """
    if not value:
        return ""
    # 이름으로 먼저 조회 (API 캐시)
    name_to_key = _fetch_collection_keys()
    if value in name_to_key:
        return name_to_key[value]
    # Zotero key 패턴: 8자 + 대문자/숫자만 (소문자 불가)
    if len(value) == 8 and value.isalnum() and not any(c.islower() for c in value):
        return value
    print(f"WARNING: Collection '{value}' not found in Zotero.")
    return value


def get_collections():
    """topic → collection key dict 반환. 이름은 자동으로 key로 변환."""
    cfg = load_config()
    raw = cfg.get("zotero", {}).get("collections", {})
    return {topic: _resolve_collection_value(val) for topic, val in raw.items()}


def get_collection_key(topic):
    return get_collections().get(topic, "")


def get_intake_members(topic):
    """Intake reads the current member collections, not a saved union's members.

    Keep get_collection_key() unchanged for explicit single-collection tools.
    This helper reads configuration only; it does not contact Zotero.
    """
    unions = {"ai4s+scisci": ["ai4s", "scisci"]}
    configured = load_config().get("zotero", {}).get("collection_unions", {})
    if not isinstance(configured, dict):
        raise ValueError("zotero.collection_unions must be an object")
    unions.update(configured)
    members = unions.get(topic, [topic])
    if (not isinstance(members, list) or not members
            or any(not isinstance(m, str) or not m.strip() for m in members)):
        raise ValueError(f"invalid intake member aliases for {topic}")
    return list(dict.fromkeys(m.strip() for m in members))


def get_intake_collection_keys(topic):
    collections = get_collections()
    keys = []
    for member in get_intake_members(topic):
        key = collections.get(member, "")
        if (not isinstance(key, str) or len(key) != 8
                or not key.isascii() or not key.isalnum() or key.upper() != key):
            raise ValueError(f"intake collection alias is missing or unresolved: {member}")
        if key not in keys:
            keys.append(key)
    return keys


def get_intake_topic():
    """Default Zotero intake alias; explicit --topic keeps its own meaning.

    This reads local configuration only, without resolving credentials or
    collection names. The combined alias denotes the AI4S/SciSci union.
    """
    topic = load_config().get("zotero", {}).get("intake_topic", "ai4s+scisci")
    if not isinstance(topic, str) or not topic.strip():
        raise ValueError("zotero.intake_topic must be a non-empty topic alias")
    return topic.strip()


def get_unpaywall_email():
    cfg = load_config()
    return cfg.get("unpaywall_email", "") or cfg.get("zotero", {}).get("email", "")


# ---------------------------------------------------------------------------
# 검색 키워드 (Core-1 search)
# ---------------------------------------------------------------------------
# config.json 최상위 "search_keywords".<topic> 가 우선. 없으면 아래 빌트인
# 기본값으로 폴백한다 (ai4s/scisci 는 설정 없이도 동작). 새 토픽은 config.json 에
# 블록을 추가하면 되고, 누락 시 get_search_keywords() 가 추가할 JSON 을 안내한다.

_DEFAULT_SEARCH_KEYWORDS = {
    "ai4s": {
        "primary": [
            "AI for science",
            "machine learning science",
            "scientific discovery AI",
            "neural network physics",
            "deep learning chemistry",
            "AI drug discovery",
            "scientific foundation model",
            "AI materials",
        ],
        "secondary": [
            "molecular dynamics",
            "protein structure",
            "weather prediction",
            "quantum chemistry",
            "scientific NLP",
            "research automation",
        ],
    },
    "scisci": {
        "primary": [
            "science of science",
            "bibliometrics",
            "scientometrics",
            "research evaluation",
            "citation analysis",
            "scientific collaboration",
        ],
        "secondary": [
            "h-index",
            "research impact",
            "academic careers",
            "peer review",
            "research funding",
            "open access",
            "reproducibility",
            "research trend",
            "international collaboration",
            "science mapping",
        ],
    },
}


def get_search_keywords(topic):
    """topic → {"primary": [...], "secondary": [...]} 검색 키워드 dict 반환.

    우선순위:
      1) config.json 최상위 "search_keywords".<topic>
      2) 빌트인 기본값 (_DEFAULT_SEARCH_KEYWORDS — ai4s/scisci)

    둘 다 없으면 config.json 에 그대로 붙여넣을 수 있는 JSON 블록을 담은
    ValueError 를 던진다.
    """
    cfg = load_config()
    configured = cfg.get("search_keywords", {}) or {}
    if topic in configured:
        return configured[topic]
    if topic in _DEFAULT_SEARCH_KEYWORDS:
        return _DEFAULT_SEARCH_KEYWORDS[topic]

    example_block = json.dumps(
        {
            "search_keywords": {
                topic: {
                    "primary": [
                        f"{topic} 핵심 키워드 1",
                        f"{topic} 핵심 키워드 2",
                        f"{topic} 핵심 키워드 3",
                    ],
                    "secondary": [
                        f"{topic} 보조 키워드 1",
                        f"{topic} 보조 키워드 2",
                    ],
                }
            }
        },
        ensure_ascii=False,
        indent=2,
    )
    raise ValueError(
        f"'{topic}' 토픽의 검색 키워드(search_keywords)가 정의되지 않았습니다.\n"
        f"config.json 최상위에 아래 \"search_keywords\" 블록을 추가하세요.\n"
        f"  - primary: 관련성 가중치가 높은 핵심 키워드 (제목/초록 매칭 0.5점)\n"
        f"  - secondary: 보조 키워드 (매칭 0.2점)\n\n"
        f"{example_block}"
    )


def get_paperbanana_dir():
    cfg = load_config()
    return cfg.get("paperbanana_dir", "")


def _hostname():
    """짧은 호스트명 (소문자, 도메인/`.local` 제거)."""
    import socket
    return socket.gethostname().split(".")[0].strip().lower()


def get_zotero_dir():
    """Zotero PDF 저장 디렉토리 — 머신마다 다른 경로를 순서대로 해결한다.

    같은 라이브러리를 여러 대에서 쓰면 경로가 머신마다 다르다: 이 노트북은
    Google Drive CloudStorage 아래, macmini 는 홈 디렉토리 아래, Windows 는
    ``C:\\Users\\...\\Zotero``. Zotero 의 linked_file 첨부는 **만들어진 머신의
    절대경로를 그대로** 들고 있어서, 한 경로를 코드나 config 에 박아두면 다른
    머신에서는 전부 "파일 없음" 이 된다 (실제로 1,025편이 그렇게 집계됐다).

    해결 순서 — 먼저 맞는 것이 이긴다:

      1. ``ZOTERO_DIR`` 환경변수 — 머신이 언제든 직접 선언하는 최상위 수단
      2. ``zotero.pdf_dir_by_host[<hostname>]`` — 머신별 명시 매핑
      3. ``zotero.pdf_dir_candidates`` 중 **실제로 존재하는** 첫 경로
      4. ``zotero.pdf_dir`` — 단일 머신 기본값

    2·3 이 비어 있으면 기존 동작(4번)과 동일하다.
    """
    cfg = load_config().get("zotero", {})

    env = os.environ.get("ZOTERO_DIR", "").strip()
    if env:
        return env

    by_host = cfg.get("pdf_dir_by_host") or {}
    if isinstance(by_host, dict):
        host = _hostname()
        for name, path in by_host.items():
            if str(name).split(".")[0].strip().lower() == host and path:
                return path

    for path in cfg.get("pdf_dir_candidates") or []:
        # 존재하는 것만 채택 — 후보 목록은 "이 중 하나가 이 머신의 것" 이라는
        # 뜻이지, 순서가 우선순위라는 뜻이 아니다.
        if path and os.path.isdir(os.path.expanduser(str(path))):
            return os.path.expanduser(str(path))

    return cfg.get("pdf_dir", "")


def get_zotero_storage_dir():
    """Zotero 자체 저장소(`<data dir>/storage`) — 웹 스냅샷 같은 imported 첨부가 사는 곳.

    linked_file PDF 는 `get_zotero_dir()` 의 기본 디렉터리에 있지만, Zotero 가 직접
    받아 저장한 첨부(imported_url / imported_file)는 데이터 디렉터리 아래
    `storage/<attachmentKey>/<filename>` 에 있다. 해결 순서: `ZOTERO_STORAGE_DIR`
    환경변수 → `zotero.storage_dir` 설정 → `~/Zotero/storage`.
    """
    env = os.environ.get("ZOTERO_STORAGE_DIR", "").strip()
    if env:
        return os.path.expanduser(env)
    cfg = load_config().get("zotero", {})
    configured = str(cfg.get("storage_dir") or "").strip()
    if configured:
        return os.path.expanduser(configured)
    return os.path.expanduser("~/Zotero/storage")


def get_github_repo():
    """GitHub repo (owner/repo 형식)."""
    cfg = load_config()
    return (cfg.get("github", {}).get("repo", "")
            or os.environ.get("GITHUB_REPO", ""))


def get_github_branch():
    """GitHub branch (기본 master)."""
    cfg = load_config()
    return (cfg.get("github", {}).get("branch", "")
            or os.environ.get("GITHUB_BRANCH", "master"))


def get_pages_base_url():
    """GitHub Pages base URL."""
    cfg = load_config()
    return (cfg.get("github", {}).get("pages_base_url", "")
            or os.environ.get("PAGES_BASE_URL", ""))


def get_topic_dir(topic: str) -> Path:
    """docs/{topic} 경로 반환."""
    return DOCS_DIR / topic


def get_papers_index_path() -> Path:
    """papers/_papers_index.json 경로 반환."""
    return PAPERS_DIR / "_papers_index.json"

# ---------------------------------------------------------------------------
# Gemini usage instrumentation (dashboard 종량제 그래프)
# ---------------------------------------------------------------------------
# Every pipeline entry point imports config_loader, and so does the PaperBanana
# wrapper (lib/paperbanana.py) before it runs PaperBanana's agents in-process.
# Installing the google-genai monkey-patch here guarantees that *all* Gemini
# calls report token usage to PC_USAGE_ENDPOINT — the pipeline's own
# generate_content/TTS *and* PaperBanana's image + agent calls, which build
# their own genai.Client and never call usage_log directly. Failure-swallowing;
# never fatal to config loading.
try:
    import usage_log as _usage_log

    _usage_log.instrument_genai()
except Exception:
    pass
