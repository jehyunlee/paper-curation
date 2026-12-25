"""Run one PaperBanana diagram in a process of its own.

``generate_diagram`` changes the process cwd, redirects nothing but prints its
progress to stdout, and PaperBanana keeps its async model clients in module
globals bound to one event loop. None of that is thread-safe, so
``generate_timelines`` runs every call through this script: each image gets
its own cwd, fds and event loop, several categories can render at once, and a
stuck call can be killed instead of leaking a thread.

Usage: python paperbanana_worker.py <job.json>

The job file holds ``method``, ``caption``, ``output_path`` and optionally
``aspect_ratio``, ``critic_rounds``, ``exp_mode``, ``retrieval_setting``.
Exit status: 0 image written, 3 PaperBanana returned no image, 1 error.
"""
from __future__ import annotations

import json
import logging
import sys
from pathlib import Path

PIPELINE_DIR = Path(__file__).resolve().parent.parent
if str(PIPELINE_DIR) not in sys.path:
    sys.path.insert(0, str(PIPELINE_DIR))


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: paperbanana_worker.py <job.json>", file=sys.stderr)
        return 2
    job = json.loads(Path(argv[1]).read_text(encoding="utf-8"))
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s",
                        stream=sys.stdout)
    from lib.paperbanana import generate_diagram

    png = generate_diagram(
        method=job["method"], caption=job["caption"],
        aspect_ratio=job.get("aspect_ratio", "16:9"),
        critic_rounds=int(job.get("critic_rounds", 3)),
        exp_mode=job.get("exp_mode", "demo_planner_critic"),
        retrieval_setting=job.get("retrieval_setting", "auto"),
        output_path=job["output_path"],
    )
    return 0 if png else 3


if __name__ == "__main__":
    sys.exit(main(sys.argv))
