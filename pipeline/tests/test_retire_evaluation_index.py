"""Synthetic search migration tests. No corpus, model or network access."""
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import build_cross_index as cross
from build_search_index import parse_review, source_fingerprint
from lib.retire_evaluation_index import OFFLINE, OFFLINE_BIN, migrate_search, snapshot_search
from lib.review_sections import without_evaluation


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read(path):
    return json.loads(path.read_bytes())


def write(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


class SearchMigrationTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.topic = self.root / "alpha"
        self.topic.mkdir()
        self.combined = self.root / "_cross"
        self.combined.mkdir()
        self.review = self.root / "papers" / "paper" / "review.md"
        self.review.parent.mkdir(parents=True)
        self.review.write_text("# Study\n## How\nEvidence\n## Evaluation\n- Overall: 3/5\n"
                               "**총평**: assessment\n## Related Papers\n[[link]]\n", encoding="utf-8")
        self.review.with_name("notes.md").write_text("Private note")
        self.notes = {"include_text": False, "include_personal_notes": True}
        self.papers = {"paper": {"title": "Evaluation of retrieval", "year": 2026}}
        fp, count = self.fingerprint()
        chunks = [{"slug": "paper", "section": section, "text": text, "text_sha": f"id{i}"}
                  for i, (section, text) in enumerate([
                      ("How", "Evidence"), ("Evaluation", "총평: assessment"),
                      ("Evaluation", "Overall accuracy reached 95%."),
                      ("Evaluation", "Novelty: 3/5"), ("My Notes", "총평: private note"),
                  ])]
        self.index = {"retrieval_mode": "hybrid", "model": "model", "dim": 2,
                      "quant": "int8-l2norm", "count": len(chunks), "chunks": chunks,
                      "papers": self.papers, "source_fingerprint": fp, "source_file_count": count,
                      "source_options": self.notes, "emb_file": cross.EMB_BIN}
        self.json = self.topic / cross.SEARCH_INDEX
        self.bin = self.topic / cross.EMB_BIN
        write(self.json, self.index)
        self.bin.write_bytes(b"\xff\x00xx\x80\x7fyy89")

    def fingerprint(self):
        return source_fingerprint("alpha", self.papers, docs_dir=self.root,
                                  papers_dir=self.root / "papers", **self.notes)

    def clean_reviews(self):
        self.review.write_text(without_evaluation(self.review.read_text(encoding="utf-8")),
                               encoding="utf-8")

    def merge(self):
        with patch.object(cross, "DOCS_DIR", self.root):
            return cross.merge_indexes(["alpha"], mode="hybrid")

    def variants(self):
        merged, blob, _ = self.merge()
        write(self.combined / cross.SEARCH_INDEX, merged)
        (self.combined / cross.EMB_BIN).write_bytes(blob)
        write(self.combined / cross.CROSS_META, {"paper_count": 1, "chunk_count": 5})
        for folder in (self.topic, self.combined):
            base = folder / cross.SEARCH_INDEX
            local = read(base)
            local.update(source_index_sha256=digest(base), emb_file=OFFLINE_BIN, model="offline")
            for chunk in local["chunks"]:
                chunk["text_sha"] += "-offline"
            write(folder / OFFLINE, local)
            (folder / OFFLINE_BIN).write_bytes(b"AByyCDxxEF")

    def test_preserves_vectors_and_scientific_evidence_and_relinks_both_copies(self):
        self.variants()
        before = snapshot_search(self.root)
        plan = {}
        migrate_search(self.root, plan.__setitem__, before=before, dry_run=True)
        self.assertEqual(read(self.json)["count"], 5)
        self.clean_reviews()
        stats = migrate_search(self.root, Path.write_bytes, before=before)
        self.assertEqual(stats["removed"], 8)
        self.assertEqual(stats["stale"], [])
        for folder in (self.topic, self.combined):
            source = folder / cross.SEARCH_INDEX
            result = read(source)
            self.assertEqual(result["chunks"], [self.index["chunks"][i] for i in (0, 2, 4)])
            self.assertEqual(result["papers"], self.papers)
            self.assertEqual((folder / cross.EMB_BIN).read_bytes(), b"\xff\x00\x80\x7f89")
            offline = read(folder / OFFLINE)
            self.assertEqual(offline["source_index_sha256"], digest(source))
            self.assertEqual(offline["source_fingerprint"], result["source_fingerprint"])
            self.assertEqual([c["text_sha"] for c in offline["chunks"]],
                             ["id0-offline", "id2-offline", "id4-offline"])
            self.assertEqual((folder / OFFLINE_BIN).read_bytes(), b"ABCDEF")
            self.assertEqual(offline.get("source_indexes"), result.get("source_indexes"))
        self.assertEqual(read(self.json)["source_fingerprint"], self.fingerprint()[0])
        self.assertEqual(read(self.combined / cross.CROSS_META), {"paper_count": 1, "chunk_count": 3})
        expected, _, _ = self.merge()
        self.assertEqual(expected["source_fingerprint"], result["source_fingerprint"])
        self.assertEqual(expected["source_indexes"], result["source_indexes"])
        self.assertEqual(set(plan), {self.combined / cross.CROSS_META} |
                         {p / name for p in (self.topic, self.combined)
                          for name in (cross.SEARCH_INDEX, cross.EMB_BIN, OFFLINE, OFFLINE_BIN)})
        stats = migrate_search(self.root, lambda *_: self.fail("second write"),
                               before=snapshot_search(self.root))
        self.assertEqual(stats["changed"], 0)

    def test_preexisting_stale_topic_and_stale_links_are_never_certified(self):
        self.variants()
        original_cross = read(self.combined / cross.SEARCH_INDEX)
        self.review.with_name("notes.md").write_text("Unindexed longer note")
        self.bin.write_bytes(b"0123456789")  # old aggregate is now stale
        offline = self.topic / OFFLINE
        write(offline, dict(read(offline), source_index_sha256="different"))
        before = snapshot_search(self.root)
        self.clean_reviews()
        stats = migrate_search(self.root, Path.write_bytes, before=before)
        self.assertEqual(len(stats["stale"]), 3)
        self.assertEqual(read(self.json)["source_fingerprint"], self.index["source_fingerprint"])
        self.assertNotEqual(read(self.json)["source_fingerprint"], self.fingerprint()[0])
        self.assertEqual(read(offline)["source_index_sha256"], "different")
        self.assertEqual(read(self.combined / cross.SEARCH_INDEX)["source_indexes"],
                         original_cross["source_indexes"])

    def test_bad_sizes_and_post_snapshot_vector_changes_fail_before_publishing(self):
        before = snapshot_search(self.root)
        self.bin.write_bytes(b"0123456789")
        with self.assertRaisesRegex(ValueError, "changed"):
            migrate_search(self.root, lambda *_: self.fail("wrote corrupt index"), before=before)
        self.bin.write_bytes(b"short")
        with self.assertRaisesRegex(ValueError, "size mismatch"):
            snapshot_search(self.root)

    def test_inconsistent_offline_rows_are_not_relinked_even_with_matching_source_sha(self):
        self.variants()
        path = self.topic / OFFLINE
        index = read(path)
        index["chunks"][1]["text"] = "Held-out benchmark"
        write(path, index)
        before = snapshot_search(self.root)
        self.clean_reviews()
        result = migrate_search(self.root, Path.write_bytes, before=before)
        self.assertIn("alpha/" + OFFLINE, result["stale"])
        self.assertNotEqual(read(path)["source_index_sha256"], digest(self.json))
        self.assertEqual(read(path)["chunks"][1]["text"], "Held-out benchmark")

    def test_sparse_mode_never_writes_dense_bytes_or_certifies_without_snapshot(self):
        index = dict(self.index, retrieval_mode="bm25", dim=0, model=None, quant=None)
        del index["emb_file"]
        write(self.json, index)
        self.clean_reviews()
        original = self.bin.read_bytes()
        migrate_search(self.root, Path.write_bytes)
        self.assertEqual(self.bin.read_bytes(), original)
        self.assertEqual(read(self.json)["count"], 3)
        self.assertEqual(read(self.json)["source_fingerprint"], self.index["source_fingerprint"])

    def test_future_indexing_keeps_scientific_evaluation_and_drops_old_verdict(self):
        science = "Overall accuracy reached 95% on the held-out benchmark with three repeats."
        method = "Our Evaluation protocol uses exactly the same fixed splits across all models."
        self.review.write_text(
            f"# Evaluation of retrieval\n\n## How\n{method}\n\n## Evaluation\n{science}\n\n"
            "## Evaluation\n\n- Overall: 3/5\n\n**총평**: " + "obsolete judgement " * 10,
            encoding="utf-8")
        result = parse_review(self.review, "paper", include_source_text=False,
                              include_personal_notes=False)
        self.assertEqual(result["title"], self.papers["paper"]["title"])
        self.assertEqual(result["chunks"], [{"section": "How", "text": method},
                                            {"section": "Evaluation", "text": science}])


if __name__ == "__main__":
    unittest.main()
