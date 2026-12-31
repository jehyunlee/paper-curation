"""
Programmatic API for the paper-curation pipeline.

Existing CLI entrypoints (search_papers.py, register_zotero.py, ...) remain
fully functional; this package exposes their core work as importable
functions so callers can compose them without subprocess overhead.

Public functions are re-exported here so the typical usage is::

    from pipeline.api import search, register, classify, timeline, deploy

    search(topic="ai4s", days=7)
    register(topic="ai4s")
    classify(topic="ai4s")
    timeline(topic="ai4s")
    deploy(topic="ai4s", push=True)

Module-level imports are lazy (done inside each wrapper) so that
importing :mod:`pipeline.api` is cheap and side-effect free.

Phase 1 design: each ``_run_X(...)`` lives inside the original CLI script
and is the single shared body between the CLI ``main()`` and the public
API. Phase 2/3 will add caching, tool-use schemas, and threaded
parallelism inside these ``_run_X`` functions without touching call
sites.
"""

from pathlib import Path
import sys


_PIPELINE = Path(__file__).resolve().parent.parent
if str(_PIPELINE) not in sys.path:
    sys.path.insert(0, str(_PIPELINE))


# --------------------------------------------------------------------------- #
# Search / Zotero registration / sync
# --------------------------------------------------------------------------- #

def search(topic, *, days=7, max_papers=20, threshold=0.5,
           skip_arxiv=False, since=None, until=None):
    """Run multi-source paper search (arXiv + Semantic Scholar + OpenAlex).

    Returns the result dict that ``search_papers.py`` would have saved to
    ``docs/{topic}/_search_results.json``.
    """
    from search_papers import _run_search
    return _run_search(topic=topic, days=days, max_papers=max_papers,
                       threshold=threshold, skip_arxiv=skip_arxiv,
                       since=since, until=until)


def register(topic, *, input_path=None, dry_run=False):
    """Register search results to Zotero + download PDFs."""
    from register_zotero import _run_register
    return _run_register(topic=topic, input_path=input_path, dry_run=dry_run)


def register_fix_pdfs(topic, *, dry_run=False):
    """Retry PDF downloads for items in the Zotero collection missing PDFs."""
    from register_zotero import _run_fix_pdfs
    return _run_fix_pdfs(topic=topic, dry_run=dry_run)


def register_fix_metadata(topic, *, dry_run=False, limit=None):
    """Backfill thin metadata on existing Zotero items."""
    from register_zotero import _run_fix_metadata
    return _run_fix_metadata(topic=topic, dry_run=dry_run, limit=limit)


def sync(topic, *, dry_run=False):
    """Sync Zotero deletions/renames back into _papers_index.json."""
    from sync_zotero import _run_sync
    return _run_sync(topic=topic, dry_run=dry_run)


def dedup_zotero(topic, *, execute=False):
    """Detect (and optionally remove) Zotero duplicates."""
    from dedup_zotero import _run_dedup
    return _run_dedup(topic=topic, execute=execute)


# --------------------------------------------------------------------------- #
# PDF/text/figure extraction + review writing
# --------------------------------------------------------------------------- #

def extract_text(pdf_path, slug_dir):
    """Extract text.md from a PDF into ``slug_dir``."""
    from run_update_force import extract_text as _impl
    return _impl(pdf_path, slug_dir)


def extract_figures(pdf_path, slug_dir, *, validate_with_gemini=False):
    """Crop PDF figures locally. Sending images to Gemini requires explicit opt-in."""
    from run_update_force import extract_figures as _impl
    return _impl(pdf_path, slug_dir, validate_with_gemini=validate_with_gemini)


def write_review(item, slug_dir, figures):
    """Generate review.md for a single paper (Phase 3 will switch this to
    Anthropic tool-use schemas)."""
    from run_update_force import write_review as _impl
    return _impl(item, slug_dir, figures)


def curate(topic, *, mode="curate", concurrency=16, slugs="",
           strict_pdf=False, timeline=False, also_reclassify=False,
           skip_dedup=False, dedup_execute=False, dry_run=False):
    """End-to-end curation batch (PDF → review → classify → timeline → deploy).

    This is the programmatic equivalent of ``run_update_force.py``.
    """
    from run_update_force import _run_curate
    return _run_curate(topic=topic, mode=mode, concurrency=concurrency,
                       slugs=slugs, strict_pdf=strict_pdf, timeline=timeline,
                       also_reclassify=also_reclassify,
                       skip_dedup=skip_dedup, dedup_execute=dedup_execute,
                       dry_run=dry_run)


# --------------------------------------------------------------------------- #
# Master index / topic modelling / classification
# --------------------------------------------------------------------------- #

def build_papers_index(topic="ai4s"):
    """Rebuild docs/papers/_papers_index.json from review.md files."""
    from build_papers_index import _run_build_index
    return _run_build_index(topic=topic)


def topic_model(topic, *, skip_connections=False, skip_classification=False,
                min_cats=8, max_cats=12):
    """Run UMAP + HDBSCAN clustering and persist the bundle."""
    from topic_modeling import _run_topic_model
    return _run_topic_model(topic=topic, skip_connections=skip_connections,
                            skip_classification=skip_classification,
                            min_cats=min_cats, max_cats=max_cats)


def classify(topic, *, slugs=None, dry_run=False):
    """Assign primary/all_categories using the persisted HDBSCAN bundle.

    `slugs` may be a list of slug-prefixes or a comma-separated string.
    """
    from classify_papers import _run_classify
    return _run_classify(topic=topic, slugs=slugs, dry_run=dry_run)


# --------------------------------------------------------------------------- #
# Narrative generation (Haiku/Sonnet/Opus)
# --------------------------------------------------------------------------- #

def category_summary(topic, *, regen_ko=False, categories=None):
    """Build _category_summaries.json (Korean descriptions + sub-themes).

    `categories` is an optional list of category names to selectively regenerate.
    """
    from build_category_summaries import _run_category_summary
    return _run_category_summary(topic=topic, regen_ko=regen_ko,
                                 categories=categories)


def insights(topic, *, insights_only=False, connections_only=False, categories=None):
    """Extract cross-category insights + paper_connections."""
    from extract_insights import _run_insights
    return _run_insights(topic=topic, insights_only=insights_only,
                         connections_only=connections_only,
                         categories=categories)


def timeline(topic, *, main_only=False, category_only=False,
             narrative_only=False, images_only=False, candidates=3,
             categories=None, force_narrative=False, refresh_main=False):
    """Generate timeline narrative + PaperBanana images."""
    from generate_timelines import _run_timeline
    return _run_timeline(topic=topic, main_only=main_only,
                         category_only=category_only,
                         narrative_only=narrative_only,
                         images_only=images_only, candidates=candidates,
                         categories=categories,
                         force_narrative=force_narrative,
                         refresh_main=refresh_main)


def audio(slug, *, speakers=2, language="ko", audience="student",
          length=10, tone="friendly", focus="", direction=None, speed=1.0,
          out=None, regenerate_script=False):
    """Generate only an audio artifact; never send it by email."""
    from generate_audio import _run_audio
    return _run_audio(
        slug, speakers=speakers, language=language, audience=audience,
        length=length, tone=tone, focus=focus, direction=direction,
        speed=speed, out=out, regenerate_script=regenerate_script)


def feature(request, *, execute=False):
    """Use the exact capability plan/result contract shared with Curio."""
    from run_feature import run_request
    return run_request(request, execute=execute)


# --------------------------------------------------------------------------- #
# HTML / network / search index / deploy
# --------------------------------------------------------------------------- #

def network(topic):
    """Build D3.js force-directed network HTML for a topic."""
    from generate_network import _run_network
    return _run_network(topic=topic)


def build_search_index(topic, *, mode="hybrid", model="gemini-embedding-001",
                       limit=None, dry_run=False, include_text="auto"):
    """Build the Deep Research index; ``dry_run=True`` is strictly read-only."""
    from build_search_index import _run_search_index
    return _run_search_index(topic=topic, mode=mode, model=model, limit=limit,
                             dry_run=dry_run, include_text=include_text)


def query_search_index(topic="_cross", query="", *, top_k=10, mode="hybrid",
                       min_year=None, max_year=None, query_vector=None,
                       docs_dir=None):
    """Read/query an existing index without rebuilding or mutating it."""
    from query_search_index import query_search_index as _query_search_index
    return _query_search_index(
        topic, query, top_k=top_k, mode=mode, min_year=min_year,
        max_year=max_year, query_vector=query_vector, docs_dir=docs_dir)


def topic_index(topic):
    """Render docs/{topic}/index.html (cards + Deep Research UI)."""
    from build_topic_index import _run_topic_index
    return _run_topic_index(topic=topic)


def review_to_html(*, slug=None, slugs=None, all_papers=False):
    """Convert review.md → index.html (for one slug, a range, or all)."""
    from review_to_html import _run_review_to_html
    return _run_review_to_html(slug=slug, slugs=slugs, all_papers=all_papers)


def deploy(topic=None, *, push=False, quality=90, dry_run=False):
    """PNG→WebP + Cloudflare wrangler deploy + gh-pages stub sync."""
    from prepare_deploy import _run_deploy
    return _run_deploy(topic=topic, push=push, quality=quality, dry_run=dry_run)


# --------------------------------------------------------------------------- #
# Validation / audit / recovery / cleanup
# --------------------------------------------------------------------------- #

def validate(topic, *, strict=False, fix=False):
    """Run the validation gate (figure refs, classification schema, etc.)."""
    from validate_papers import _run_validate
    return _run_validate(topic=topic, strict=strict, fix=fix)


def audit_matching(topic):
    """PDF↔review mismatch audit."""
    from audit_matching import _run_audit
    return _run_audit(topic=topic)


def fix_matching(topic, *, slugs=None, execute=False):
    """Recovery: delete artifacts for audit-flagged slugs so they get re-reviewed."""
    from fix_matching import _run_fix_matching
    return _run_fix_matching(topic=topic, slugs=slugs, execute=execute)


def cleanup(*, execute=False, purge_text=False):
    """Remove stale files (old timelines, caches) + prune narrative JSONs."""
    from cleanup import _run_cleanup
    return _run_cleanup(execute=execute, purge_text=purge_text)


def institution_report(topic="ai4s", *, top=15):
    """Top-N institution report: research-flow narrative, timeline chart,
    author-overlap labs, notable researchers, linked bibliography.

    Reads `.cache/bibliography.sqlite3` only — no corpus mutation, no API calls.
    Writes reports/source/{topic}_institutions_top{n}.md and
    reports/build/{topic}_institutions_top{n}.html.
    """
    from build_institution_report import (BUILD_DIR, SOURCE_DIR, fetch,
                                          render_html, render_markdown)
    institutions, meta = fetch(topic, top)
    SOURCE_DIR.mkdir(parents=True, exist_ok=True)
    BUILD_DIR.mkdir(parents=True, exist_ok=True)
    stem = f"{topic}_institutions_top{top}"
    md_path = SOURCE_DIR / f"{stem}.md"
    html_path = BUILD_DIR / f"{stem}.html"
    md_path.write_text(render_markdown(institutions, meta), encoding="utf-8")
    html_path.write_text(render_html(institutions, meta), encoding="utf-8")
    return {"topic": topic, "institutions": len(institutions),
            "papers_covered": sum(i["count"] for i in institutions),
            "md": str(md_path), "html": str(html_path)}


def affiliation_sources(*, check=False, refresh_ror=False):
    """Ensure the ROR index and curated group table exist (idempotent)."""
    import setup_affiliation_sources as setup
    if check:
        return setup.report()
    return {"dump": setup.ensure_dump(force=refresh_ror),
            "index": setup.ensure_index(force=refresh_ror),
            "curated": setup.ensure_curated_dict(),
            "state": setup.report()}


__all__ = [
    # search / zotero
    "search", "register", "register_fix_pdfs", "register_fix_metadata",
    "sync", "dedup_zotero",
    # extract / review
    "extract_text", "extract_figures", "write_review", "curate",
    # index / topic / classify
    "build_papers_index", "topic_model", "classify",
    # narrative
    "category_summary", "insights", "timeline", "audio", "feature",
    # html / network / search index / deploy
    "network", "build_search_index", "query_search_index",
    "topic_index", "review_to_html", "deploy",
    # validate / audit / cleanup
    "validate", "audit_matching", "fix_matching", "cleanup",
    # bibliography-backed reports
    "institution_report", "affiliation_sources",
]
