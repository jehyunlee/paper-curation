"""Exercise local Zotero publication in a mock corpus, without a network or live peers."""
import hashlib
import json
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import sync_zotero as sync  # noqa: E402
from lib import review_deletion as deletion  # noqa: E402
from lib.corpus_store import (  # noqa: E402
    RESERVATION_NAME, CorpusStoreError, corpus_index_lock, corpus_operation_lock,
)


class ReviewDeletionTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.papers = self.root / "docs/papers"
        self.papers.mkdir(parents=True)
        self.index = self.papers / "_papers_index.json"
        self.topic = self.root / "docs/example"
        self.topic.mkdir()
        self.classifier = self.topic / "_new_classification.json"
        self.cache = self.root / ".cache"
        self.ledger = self.cache / "kg-review-deletions"
        self.rows = []
        self.items = []
        self.enterContext(patch.object(sync, "log"))
        self.enterContext(patch.object(sync, "PAPERS_DIR", str(self.papers)))
        self.enterContext(patch.object(sync, "COLLECTIONS", {"example": "K"}))
        self.enterContext(patch.object(sync, "get_topic_dir", return_value=self.topic))
        self.fetch = self.enterContext(patch.object(sync, "fetch_zotero_items", return_value=self.items))

    def add(self, slug, *, present=False, other=False, review=b"review\r\n"):
        row = {"slug": slug, "title": f"Study {slug} 논문", "doi": "10.0/" + slug,
               "topics": ["example", "other"] if other else ["example"],
               "primary_topic": "example", "classifications": {"example": {"분류": 1}}}
        self.rows.append(row)
        self.index.write_bytes(json.dumps(self.rows).encode())
        self.classifier.write_bytes(json.dumps({"assignments": [{"slug": p["slug"]} for p in self.rows]}).encode())
        if review is not None:
            folder = self.papers / slug
            folder.mkdir()
            (folder / "review.md").write_bytes(review)
            (folder / "image.png").write_bytes(b"image")
        if present:
            self.items.append({"key": slug, "title": row["title"], "doi": row["doi"],
                               "arxiv_id": "", "title_norm": sync.normalize_title(row["title"])})
        return row

    def receipt(self, slug):
        return self.ledger / (hashlib.sha256(slug.encode()).hexdigest() + ".json")

    def test_only_final_deletion_publishes_the_exact_old_version(self):
        row = self.add("1_삭제")
        self.add("2_shared", other=True)
        self.add("3_kept", present=True)
        self.add("4_retitled", present=True)
        self.items[-1].update(title="New name", title_norm="newname")
        self.index.chmod(0o644)
        with corpus_operation_lock(self.papers, exclusive=True):
            sync._run_sync("example")
        self.assertEqual(self.index.stat().st_mode & 0o777, 0o644)
        papers = json.loads(self.index.read_bytes())
        self.assertEqual([p["slug"] for p in papers], ["2_shared", "3_kept", "4_retitled"])
        self.assertEqual(papers[0]["topics"], ["other"])
        self.assertEqual(papers[0]["primary_topic"], "other")
        self.assertEqual(papers[-1]["title"], "New name")
        self.assertEqual([a["slug"] for a in json.loads(self.classifier.read_bytes())["assignments"]],
                         ["3_kept", "4_retitled"])
        self.assertEqual((self.papers / "2_shared/review.md").read_bytes(), b"review\r\n")
        self.assertFalse((self.papers / row["slug"]).exists())
        backup = next((self.cache / "kg-peer/history").glob("zotero-*"))
        self.assertEqual(json.loads((backup / "rows.json").read_bytes()), [row])
        self.assertEqual((backup / "deleted/1_삭제/image.png").read_bytes(), b"image")
        self.assertEqual((backup / "deleted/1_삭제/review.md").read_bytes(), b"review\r\n")
        path = self.receipt(row["slug"])
        self.assertEqual(list(self.ledger.iterdir()), [path])
        receipt = json.loads(path.read_bytes())
        self.assertIsNotNone(datetime.fromisoformat(receipt.pop("deleted_at")).tzinfo)
        canonical = json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
        self.assertEqual(receipt, {"slug": row["slug"], "source": "zotero-final", "action": "delete",
                                   "version": [hashlib.sha256(b"review\r\n").hexdigest(),
                                               hashlib.sha256(canonical).hexdigest()]})

    def test_no_receipts_for_missing_or_empty_reviews_or_stale_markers(self):
        self.add("1_index", review=None)
        self.add("2_empty", review=b" \n")
        self.add("3_folder")
        (self.papers / "3_folder/review.md").unlink()
        self.ledger.mkdir(parents=True)
        self.receipt("1_index").write_bytes(b"old marker")
        sync._run_sync("example", force_delete=True)
        self.assertEqual(json.loads(self.index.read_bytes()), [])
        self.assertEqual(list(self.ledger.iterdir()), [])
        self.assertEqual(next(self.cache.glob("kg-peer/history/*/old-receipts/*")).read_bytes(), b"old marker")

    def test_guard_and_dry_run_preserve_corpus(self):
        self.add("1_kept", present=True)
        self.add("2_excess")
        before = self.index.read_bytes()
        sync._run_sync("example", dry_run=True, force_delete=True)
        self.assertFalse((self.papers / "._papers_index.json.flock").exists())
        sync._run_sync("example")
        self.items.clear()
        sync._run_sync("example")
        self.assertEqual(self.index.read_bytes(), before)
        self.assertTrue((self.papers / "2_excess/review.md").exists())
        self.assertFalse(self.cache.exists())

    def test_changed_index_during_fetch_is_preserved(self):
        self.add("1_review")
        new = self.index.read_bytes() + b"\n"

        def change_index(_key):
            self.index.write_bytes(new)
            return []

        self.fetch.side_effect = change_index
        sync._run_sync("example", force_delete=True)
        self.assertEqual(self.index.read_bytes(), new)
        self.assertTrue((self.papers / "1_review/review.md").exists())
        self.assertFalse(self.cache.exists())

    def test_symlink_reservation_or_duplicate_does_not_remove_any_data(self):
        self.add("1_first")
        self.add("2_second")
        second = self.papers / "2_second"
        marker = second / RESERVATION_NAME
        marker.touch()
        with self.assertRaises(CorpusStoreError):
            sync._run_sync("example", force_delete=True)
        marker.unlink()
        (second / "review.md").unlink()
        (second / "review.md").symlink_to(self.papers / "1_first/review.md")
        with self.assertRaises(CorpusStoreError):
            sync._run_sync("example", force_delete=True)
        self.index.write_bytes(json.dumps(self.rows + [dict(self.rows[0], topics=["other"])]).encode())
        with self.assertRaisesRegex(CorpusStoreError, "Duplicate"):
            sync._run_sync("example", force_delete=True)
        self.assertTrue((self.papers / "1_first/review.md").exists())
        self.assertTrue((second / "review.md").is_symlink())
        self.assertEqual(list(self.ledger.glob("*.json")), [])

    def test_failed_index_or_second_receipt_rolls_back_everything(self):
        self.add("1_first")
        self.add("2_second")
        self.ledger.mkdir(parents=True)
        first = self.receipt("1_first")
        first.write_bytes(b"prior receipt")
        before, assignments = self.index.read_bytes(), self.classifier.read_bytes()
        replace = deletion._replace

        def fail_once(path, data):
            if path == fail_at:
                if path.parent == self.ledger:
                    self.assertEqual(json.loads(self.index.read_bytes()), [])
                    self.assertEqual(json.loads(first.read_bytes())["slug"], "1_first")
                raise OSError("simulated failure")
            return replace(path, data)

        for fail_at in (self.index, self.receipt("2_second")):
            with self.subTest(fail_at=fail_at), patch.object(deletion, "_replace", side_effect=fail_once):
                with self.assertRaisesRegex(OSError, "simulated failure"):
                    sync._run_sync("example", force_delete=True)
                self.assertEqual(self.index.read_bytes(), before)
                self.assertEqual(self.classifier.read_bytes(), assignments)
                self.assertEqual(first.read_bytes(), b"prior receipt")
                self.assertEqual(list(self.ledger.iterdir()), [first])
                for row in self.rows:
                    self.assertEqual((self.papers / row["slug"] / "review.md").read_bytes(), b"review\r\n")

    def test_busy_index_leaves_review_untouched(self):
        self.add("1_review")
        with corpus_index_lock(self.papers), patch.object(
                deletion, "corpus_index_lock", lambda p: corpus_index_lock(p, timeout=0)):
            sync._run_sync("example", force_delete=True)
        self.assertTrue((self.papers / "1_review/review.md").exists())
        self.assertFalse(self.cache.exists())


if __name__ == "__main__":
    unittest.main()
