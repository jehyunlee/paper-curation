"""An empty checkout can build a synthetic index, publish it locally and retrieve a paper."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from kg import build_knowledge_graph as builder, chat, evaluate_search, snapshots
from pipeline.lib.metrics.store import write_references


class OfflineWorkflowTests(unittest.TestCase):
    def test_review_to_search_without_a_private_index_or_database(self):
        pipeline = str(Path(__file__).resolve().parents[1] / "pipeline")
        with patch.object(sys, "path", [pipeline, *sys.path]):
            import build_papers_index as indexer

            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp).resolve()
                papers, kg, db = root / "docs/papers", root / "kg", root / "missing.sqlite3"
                for number, word in enumerate(("Telescope", "Battery"), 1):
                    paper = papers / f"{number:03d}_{word}"
                    paper.mkdir(parents=True)
                    doi = f"10.1234/example.{number}"
                    (paper / "review.md").write_text(f"# {word}\n> **DOI**: [{doi}](https://doi.org/{doi})\n")
                    (paper / "text.md").write_text(f"DOI: {doi}\nAbstract\nSynthetic fixture.")
                write_references(papers / "001_Telescope", slug="001_Telescope", title="Telescope",
                                 doi="10.1234/example.1", references=[{"n": 1, "doi": "10.1234/example.2"}])
                with patch.object(indexer, "PAPERS_DIR", str(papers)):
                    rows = indexer._run_build_index(topic="demo")
                self.assertEqual(len(rows), 2)
                required = {"slug", "title", "classifications", "topics", "has_pdf",
                            "text_md_sha256", "zotero_item_key", "doi_verified", "doi_status"}
                for row in rows:
                    self.assertFalse(required - row.keys())
                    self.assertEqual(row["doi_status"], "verified")
                    self.assertIs(row["doi_verified"], True)
                    self.assertEqual(row["topics"], ["demo"])
                index = papers / "_papers_index.json"
                version = snapshots.publish(kg, index, db, builder.build, builder.write_snapshot)
                metadata = json.loads((version / "metadata.json").read_bytes())
                self.assertEqual(metadata["citations"]["confirmed"], 1)
                self.assertEqual(metadata["counts"]["edges_by_relation"]["cites"], 1)
                report = evaluate_search.evaluate(chat.GraphCorpus(kg, papers), [
                    {"question": "telescope", "relevant": ["001_Telescope"]},
                    {"question": "battery", "relevant": ["002_Battery"]},
                ])
                self.assertEqual(report["snapshot_id"], version.name)
                self.assertEqual(report["after"]["hit@1"], 1)
                self.assertGreaterEqual(evaluate_search.check_views(chat.GraphCorpus(kg, papers), version.name), 2)
                self.assertFalse(db.exists())


if __name__ == "__main__":
    unittest.main()
