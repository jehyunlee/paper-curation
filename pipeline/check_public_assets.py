"""Preview public scope or validate a disposable render, without publishing."""
from __future__ import annotations

import argparse
import json
from contextlib import redirect_stdout
from pathlib import Path
import sys
import tempfile
import tomllib

from prepare_deploy import _discover_deployable_topics
from lib.public_assets import plan_assets


def check(root: Path, *, include_files=False):
    docs = root / "docs"
    config = tomllib.loads((root / "wrangler.toml").read_text(encoding="utf-8"))
    if config.get("assets", {}).get("directory") != "./dist-public":
        raise ValueError("Wrangler must use the staged dist-public directory")
    ignore = (docs / ".assetsignore").read_text(encoding="utf-8").splitlines()
    if not {"_papers_index.json", "papers/_papers_index.json"}.issubset(ignore):
        raise ValueError("Root and corpus indexes must both be excluded")
    topics = _discover_deployable_topics(docs)
    if not topics:
        raise ValueError("No public topics found")
    files = plan_assets(docs, topics)
    if any(Path(name).name == "_papers_index.json" for name in files):
        raise ValueError("Private index in public file list")
    return {
        "status": "ok", "scope": "pre-render", "public_topics": topics,
        "asset_count": len(files),
        "paper_count": sum(p.startswith("papers/") and p.endswith("/index.html") for p in files),
        "excluded_legacy_index_present": (docs / "_papers_index.json").exists(),
        **({"files": files} if include_files else {}),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--files", action="store_true", help="Include relative paths for local inspection")
    parser.add_argument("--stage", action="store_true", help="Render into temporary storage and verify without deploying")
    args = parser.parse_args()
    try:
        report = check(Path(__file__).resolve().parents[1], include_files=args.files)
        if args.stage:
            from prepare_deploy import _stage_public_site
            with tempfile.TemporaryDirectory(prefix="public-check-") as temp, redirect_stdout(sys.stderr):
                output = Path(temp) / "dist-public"
                _stage_public_site(output, report["public_topics"])
                paths = sorted(p.relative_to(output).as_posix() for p in output.rglob("*") if p.is_file())
                report.update(scope="staged", asset_count=len(paths))
                if args.files:
                    report["files"] = paths
    except (OSError, ValueError, SystemExit) as exc:
        print(json.dumps({"status": "blocked", "error": str(exc)}, ensure_ascii=False))
        return 1
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
