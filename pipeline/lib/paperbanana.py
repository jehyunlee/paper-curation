"""PaperBanana wrapper: path management, agent initialization, and diagram generation."""
import asyncio
import base64
import json
import logging
import os
import shutil
import sys
from io import BytesIO
from pathlib import Path

logger = logging.getLogger(__name__)

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from config_loader import get_paperbanana_dir

_pb_dir = get_paperbanana_dir()
if not _pb_dir:
    raise ValueError(
        "paperbanana_dir not set. "
        "Set it in config.json or PAPERBANANA_DIR env var. "
        "Clone from: https://github.com/dwzhu-pku/PaperBanana"
    )
PAPERBANANA_DIR = Path(_pb_dir)


def _ensure_path():
    """Add PaperBanana to sys.path if not already there."""
    if str(PAPERBANANA_DIR) not in sys.path:
        sys.path.insert(0, str(PAPERBANANA_DIR))


def _ensure_config():
    """Copy model_config.template.yaml to model_config.yaml if missing."""
    configs_dir = PAPERBANANA_DIR / "configs"
    config_path = configs_dir / "model_config.yaml"
    template_path = configs_dir / "model_config.template.yaml"
    if not config_path.exists() and template_path.exists():
        shutil.copy2(template_path, config_path)


def _load_prepare_bench():
    """Return PaperBanana's ``scripts/prepare_bench.prepare``.

    The Hub dataset ships Parquet (``data/<task>/<split>-*.parquet``); ``prepare``
    writes the ``{test,ref}.json`` + ``images/`` layout the Retriever reads.
    ``scripts`` is not a package, so load the file by location.
    """
    import importlib.util

    script = PAPERBANANA_DIR / "scripts" / "prepare_bench.py"
    spec = importlib.util.spec_from_file_location("paperbanana_prepare_bench", script)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load {script}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.prepare


def _ensure_dataset(task_name: str = "diagram"):
    """Prepare PaperBananaBench reference data from the Hub if not present."""
    data_dir = PAPERBANANA_DIR / "data" / "PaperBananaBench" / task_name
    if not ((data_dir / "ref.json").exists() and (data_dir / "images").is_dir()):
        try:
            logger.info(f"Preparing PaperBananaBench/{task_name} from the Hugging Face Hub...")
            _load_prepare_bench()([task_name], PAPERBANANA_DIR / "data")
        except ImportError as e:
            logger.warning(f"PaperBananaBench prepare needs huggingface_hub and pyarrow ({e}) "
                           "— using retrieval_setting=none")
        except Exception as e:
            logger.warning(f"Dataset download failed: {e} — using retrieval_setting=none")
    _prune_ref_to_available(data_dir)


def _prune_ref_to_available(data_dir: Path):
    """ref.json 에서 GT 이미지가 디스크에 없는 reference 엔트리를 제거한다.

    왜 (2026-06-12 실측): HF LFS 부분 다운로드로 ref.json 이 참조하는 이미지 중
    소수(예 298 중 4)가 누락될 수 있다. RetrieverAgent 가 그중 하나를 reference
    로 고르면 ``FileNotFoundError`` 로 *해당 카테고리 다이어그램 생성이 통째로
    실패* 한다(비결정적). 디렉토리 존재만 보던 기존 가드는 이를 못 잡았다.
    누락 엔트리만 외과적으로 제거하면 남은 다수(예 294)로 retrieval 품질을
    유지하면서 landmine 을 없앤다. 원본은 .orig 로 1회 백업, 멱등.
    """
    ref_path = data_dir / "ref.json"
    images_dir = data_dir / "images"
    if not ref_path.exists() or not images_dir.is_dir():
        return
    try:
        with open(ref_path, encoding="utf-8") as f:
            entries = json.load(f)
        if not isinstance(entries, list):
            return

        def _img_ok(e):
            p = e.get("path_to_gt_image") or ""
            if not p:
                return False
            cand = Path(p)
            for q in (cand, data_dir / p, images_dir / cand.name):
                if q.exists():
                    return True
            return False

        kept = [e for e in entries if _img_ok(e)]
        dropped = len(entries) - len(kept)
        if dropped <= 0:
            return
        backup = data_dir / "ref.orig.json"
        if not backup.exists():
            shutil.copy2(ref_path, backup)
        tmp = ref_path.with_suffix(".json.tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(kept, f, ensure_ascii=False)
        os.replace(tmp, ref_path)
        logger.warning(
            f"[paperbanana] ref.json: dropped {dropped} reference(s) with "
            f"missing GT images, kept {len(kept)} (backup: ref.orig.json)")
    except Exception as e:
        logger.warning(f"[paperbanana] ref.json prune skipped: {e}")


def rank_references(ref_entries: list, caption: str, method: str, k: int = 10) -> list[str]:
    """Pick the ``k`` reference diagrams for a figure by BM25 over caption + method.

    PaperBanana's own Retriever asks the main model to choose them and, to do
    so, sends the first 200 reference methodology sections — about 700K tokens
    — in every call. On Gemini 3.1 Pro's long-context rate that was ~$3 per
    diagram, ~$570 for the 190 diagrams of the 2026-12-24/25 regeneration,
    while the planner/critic calls that actually draw cost cents. The same
    pool is ranked here lexically (Deep Research's BM25) at no cost; the
    planner still receives the 10 full examples with their images.
    """
    from collections import Counter

    from query_search_index import _bm25_score, _build_bm25, tokenize

    query_terms = tokenize(f"{caption}\n{method}")
    if not query_terms:
        return []
    chunks = [{"text": f"{entry.get('visual_intent', '')}\n{entry.get('content', '')}"}
              for entry in ref_entries]
    documents, lengths, idf, average_length = _build_bm25(chunks, query_terms)
    scored = []
    for position, (tf, length) in enumerate(zip(documents, lengths)):
        score = _bm25_score(tf, length, idf, average_length, query_terms)
        if score > 0:
            scored.append((-score, position))
    scored.sort()
    return [str(ref_entries[position]["id"]) for _, position in scored[:k]]


def _local_retriever(base_cls, ref_path: Path):
    """PaperBanana Retriever whose ``auto`` setting ranks references locally."""

    class LocalRetrieverAgent(base_cls):
        async def process(self, data, retrieval_setting="auto"):
            if retrieval_setting != "auto":
                return await super().process(data, retrieval_setting=retrieval_setting)
            with open(ref_path, encoding="utf-8") as f:
                entries = json.load(f)
            data["top10_references"] = rank_references(
                entries, str(data.get("visual_intent") or ""), str(data.get("content") or ""))
            data["retrieved_examples"] = []  # planner loads the full examples from ref.json
            logger.info(f"[paperbanana] {len(data['top10_references'])} reference diagrams "
                        "chosen locally (BM25)")
            return data

    return LocalRetrieverAgent


def _extract_final_image_b64(result: dict, exp_mode: str) -> str | None:
    """Return the base64-encoded final image from a pipeline result dict.

    Same order as PaperBanana's ``skill/run.py``: the highest critic round that
    produced an image (no fixed 0–3 cap), then the stylist or planner image.
    """
    _ensure_path()
    from utils.critic_rounds import critic_round_indexes

    prefix = "target_diagram"
    for round_idx in reversed(critic_round_indexes(result, prefix)):
        key = f"{prefix}_critic_desc{round_idx}_base64_jpg"
        if result.get(key):
            return result[key]

    if exp_mode == "demo_full":
        key = f"{prefix}_stylist_desc0_base64_jpg"
    else:
        key = f"{prefix}_desc0_base64_jpg"
    return result.get(key)


def _failed_text_stage(result: dict, exp_mode: str) -> str | None:
    """Name the text stage whose model call failed, if any.

    PaperBanana's call helpers return the literal "Error" once retries are
    exhausted and the pipeline keeps going, so a failed Planner or Stylist
    still yields an image drawn from that placeholder, unrelated to the input.
    """
    stages = [("Planner", "target_diagram_desc0")]
    if exp_mode == "demo_full":
        stages.append(("Stylist", "target_diagram_stylist_desc0"))
    for name, key in stages:
        if str(result.get(key) or "").strip() in ("", "Error"):
            return name
    return None


def _resolve_output_path(output_path: str | Path | None) -> Path | None:
    """Resolve caller-relative output before PaperBanana changes process cwd."""
    if output_path is None:
        return None
    return Path(output_path).expanduser().resolve()


def generate_diagram(method: str, caption: str,
                     aspect_ratio: str = "16:9",
                     critic_rounds: int = 3,
                     exp_mode: str = "demo_full",
                     retrieval_setting: str = "auto",
                     output_path: str | Path | None = None) -> bytes | None:
    """Generate a diagram image via PaperBanana.

    Args:
        method: Markdown description of the diagram content.
        caption: Figure caption / visual intent string.
        aspect_ratio: Image aspect ratio (e.g. "16:9", "21:9", "3:2").
        critic_rounds: Number of PaperBanana critic iterations.
        exp_mode: "demo_full" (with Stylist) or "demo_planner_critic" (without).
        retrieval_setting: "auto" (reference learning), "none" (no refs).
        output_path: If provided, save the PNG bytes to this path.

    Returns:
        PNG image bytes, or None if generation failed.
    """
    prev_cwd = os.getcwd()
    # PaperBanana temporarily changes cwd below. Resolve a caller-relative target
    # before that transition so generated images stay in the requested project path.
    resolved_output = _resolve_output_path(output_path)
    try:
        _ensure_path()
        os.chdir(str(PAPERBANANA_DIR))
        _ensure_config()

        # Download reference dataset for auto retrieval
        ref_path = PAPERBANANA_DIR / "data" / "PaperBananaBench" / "diagram" / "ref.json"
        if retrieval_setting == "auto":
            _ensure_dataset("diagram")
            # If dataset still not available, fall back to none
            if not ref_path.exists():
                retrieval_setting = "none"
                logger.info("Reference data not available, using retrieval_setting=none")

        from agents.planner_agent import PlannerAgent
        from agents.visualizer_agent import VisualizerAgent
        from agents.critic_agent import CriticAgent
        from agents.retriever_agent import RetrieverAgent
        from agents.stylist_agent import StylistAgent
        from agents.vanilla_agent import VanillaAgent
        from agents.polish_agent import PolishAgent
        from utils import config
        from utils.paperviz_processor import PaperVizProcessor

        exp_config = config.ExpConfig(
            dataset_name="Demo",
            split_name="demo",
            exp_mode=exp_mode,
            retrieval_setting=retrieval_setting,
            work_dir=PAPERBANANA_DIR,
        )

        # "auto" ranks the reference pool on this machine instead of sending
        # it to the main model (see rank_references).
        retriever_cls = (_local_retriever(RetrieverAgent, ref_path)
                         if retrieval_setting == "auto" else RetrieverAgent)
        processor = PaperVizProcessor(
            exp_config=exp_config,
            vanilla_agent=VanillaAgent(exp_config=exp_config),
            planner_agent=PlannerAgent(exp_config=exp_config),
            visualizer_agent=VisualizerAgent(exp_config=exp_config),
            stylist_agent=StylistAgent(exp_config=exp_config),
            critic_agent=CriticAgent(exp_config=exp_config),
            retriever_agent=retriever_cls(exp_config=exp_config),
            polish_agent=PolishAgent(exp_config=exp_config),
        )

        data = {
            "filename": "diagram",
            "caption": caption,
            "content": method,
            "visual_intent": caption,
            "additional_info": {"rounded_ratio": aspect_ratio},
            "max_critic_rounds": critic_rounds,
            "candidate_id": 0,
        }

        logger.info(f"Generating diagram via PaperBanana "
                     f"(mode={exp_mode}, retrieval={retrieval_setting})...")

        async def _run():
            results = []
            async for result in processor.process_queries_batch(
                [data], max_concurrent=1, do_eval=False
            ):
                results.append(result)
            return results

        # Each generate_diagram call uses a fresh asyncio.run() event loop.
        # PaperBanana caches its async LLM clients (google-genai / AsyncAnthropic)
        # as module globals bound to the FIRST loop, so the 2nd+ call dies with
        # "Event loop is closed". Recreate the clients so they rebind to this loop.
        try:
            from utils import generation_utils as _gu
            _gu.reinitialize_clients()
        except Exception as _e:
            logger.warning(f"reinitialize_clients skipped: {_e}")
        results = asyncio.run(_run())

        if not results:
            logger.error("PaperBanana returned no results")
            return None

        failed_stage = _failed_text_stage(results[0], exp_mode)
        if failed_stage:
            logger.error(f"PaperBanana {failed_stage} model call failed after retries; "
                         "discarding the image drawn from its placeholder")
            return None

        b64 = _extract_final_image_b64(results[0], exp_mode)
        if not b64:
            logger.error("No image found in PaperBanana result")
            return None

        from PIL import Image

        if "," in b64:
            b64 = b64.split(",")[1]
        img_data = base64.b64decode(b64)

        img = Image.open(BytesIO(img_data))
        png_buf = BytesIO()
        img.save(png_buf, "PNG")
        png_bytes = png_buf.getvalue()

        if resolved_output is not None:
            resolved_output.parent.mkdir(parents=True, exist_ok=True)
            resolved_output.write_bytes(png_bytes)
            logger.info(f"Diagram saved: {resolved_output}")

        return png_bytes

    except Exception as e:
        # Log full traceback so root causes (e.g. ModuleNotFoundError for
        # PaperBanana's own deps) surface in the wrapper's stderr instead of
        # being swallowed into a generic "returned None". Then re-raise so the
        # outer watchdog/retry layer can decide whether it's transient.
        logger.exception(f"PaperBanana diagram generation failed: {e}")
        raise
    finally:
        os.chdir(prev_cwd)
