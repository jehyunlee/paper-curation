import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from kg import doi_recovery


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        (self.folder / "paper").mkdir()
        self.title = "Clustering research papers in a tiny illustrative dataset"
        self.p = dict(slug="paper", title=self.title, doi="", doi_status="missing", zotero_item_key="X")

    def recover(self, doi, body, *, tamper=False):
        folder = self.folder / "paper"
        raw = (self.title+"\n"+body).encode()
        digest = hashlib.sha256(raw).hexdigest()
        self.p["text_md_sha256"] = digest[:16]
        (folder / "text.md").write_bytes(raw + (b"edit" if tamper else b""))
        (folder / "bibliography.json").write_text(json.dumps({
            "schema": "bibliography-sidecar-1", "text_md_sha256": digest,
            "zotero": {"title": self.title, "DOI": doi, "key": "X"}}))
        result, _ = doi_recovery.project(self.folder, {"paper": self.p},
                                         [dict(slug="paper", title=self.title, doi=doi)])
        self.assertEqual(self.p["doi"], "")
        return result["paper"]

    def test_doi_proof_only_in_projection(self):
        paper = self.recover("10.1234/a", "Abstract\n...\n| https://doi.org/10.1234/a")
        self.assertEqual(paper["doi_evidence"]["line"], 4)
        self.assertTrue(paper["doi_verified"])

    def test_no_promotion_from_a_template_or_an_unrelated_document(self):
        for value in ("10.1145/nnnnnnn.nnnnnnn", "10.1007/s12555-xxx-xxxx-x"):
            self.assertFalse(self.recover(value, value)["doi"])
        for body in ("References\n10.1234/a", "Data availability\n10.1234/a",
                     "10.1234/b\n10.1234/a", "see 10.1234/a for detail", "10.1234/b"):
            self.assertFalse(self.recover("10.1234/a", body)["doi"])
        self.assertFalse(self.recover("10.1234/a", "10.1234/a", tamper=True)["doi"])
        self.p["doi_status"] = "conflict"
        self.assertFalse(self.recover("10.1234/a", "10.1234/a")["doi"])
