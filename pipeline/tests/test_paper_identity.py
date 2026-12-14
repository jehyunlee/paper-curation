from pathlib import Path
from tempfile import TemporaryDirectory
from hashlib import sha256
import unittest
from pipeline.lib.paper_identity import work_ids
from kg.works import key


class WorkTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.rows = []
        for slug in ("a", "b"):
            (self.root / slug).mkdir()
            (self.root / slug / "text.md").write_bytes(b"paper")
            self.rows.append(dict(slug=slug, authors=["Ana Lee"], title="Title",
                                  text_md_sha256=sha256(b"paper").hexdigest()[:16]))

    def test_full_hash_and_metadata_required(self):
        findings = []
        self.assertEqual(work_ids(self.rows, self.root, findings), {"a": "work:a", "b": "work:a"})
        self.rows[1]["authors"] = ["Ann Lee"]
        self.assertEqual(work_ids(self.rows, self.root, []), {})
        self.rows[1]["authors"] = ["Ana Lee"]
        (self.root / "a/text.md").write_bytes(b"changed")
        self.assertEqual(work_ids(self.rows, self.root, []), {})

    def test_unverified_or_conflicting_doi_does_not_merge(self):
        for row in self.rows:
            row.update(doi="10.5555/Test", doi_status="unverified", text_md_sha256="")
        self.assertNotEqual(key(self.rows[0]), key(self.rows[1]))
        self.assertFalse(work_ids(self.rows, self.root, []))
        for row in self.rows:
            row.update(doi_status="verified")
        self.rows[1]["doi"] = "https://doi.org/10.5555/test"
        self.assertEqual(work_ids(self.rows, self.root, []), {"a": "work:a", "b": "work:a"})
        self.rows[1]["title"] = "Different title"
        self.assertFalse(work_ids(self.rows, self.root, []))

    def test_zotero_collision_report_omits_private_identifier(self):
        for row in self.rows:
            row.update(zotero_item_key="PRIVATEKEY", text_md_sha256="")
        findings = []
        self.assertFalse(work_ids(self.rows, self.root, findings))
        self.assertEqual(findings[0]["issue"], "duplicate_zotero")
        self.assertNotIn("PRIVATEKEY", str(findings))
