"""Distinct personal HTML and portable HWPX reference contracts."""

import io
import json
from pathlib import Path
import tempfile
import unittest
import zipfile
from xml.etree import ElementTree

from kg import answer_export as export, paper_refs
from kg.test_answers import example


class ReferenceTests(unittest.TestCase):
    def test_personal_attachment_and_author_mismatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "docs/papers"
            folder = root / "one"
            folder.mkdir(parents=True)
            (root.parent / "_zotero_keys.json").write_text(json.dumps({"one": "ABCD1234"}))
            (folder / "text.md").write_text("Paper")
            (folder / "review.md").write_text(
                "---\ntitle: Paper\nauthors:\n  - Alice Jones\ndate: '2025'\n---\n"
            )
            (folder / "bibliography.json").write_text(
                json.dumps(
                    dict(
                        authors=["Bob Smith"],
                        zotero=dict(key="1234ABCD", title="Paper", DOI="10.5555/incorrect"),
                    )
                )
            )
            paper = dict(kind="paper", url="/papers/one/index.html", label="Paper")
            result = dict(
                citations=[paper], context=dict(corpus=[paper.copy(), dict(url="/papers/%2e%2e/index.html")])
            )
            paper_refs.enrich(root, result)
            self.assertEqual(paper["pdf_key"], "ABCD1234")
            self.assertTrue(result["context"]["corpus"][0]["has_text"])
            self.assertNotIn("pdf_key", result["context"]["corpus"][1])
            self.assertIn("A. Jones", paper["bibliography"]["text"])
            self.assertNotIn("Smith", str(paper))
            self.assertFalse(paper["bibliography"]["url"])

    def test_elsevier_reference_forms(self):
        def entry(folder, review, zotero=None, **paper):
            folder.mkdir(parents=True)
            (folder / "review.md").write_text("---\n" + review + "---\n")
            if zotero is not None:
                (folder / "bibliography.json").write_text(json.dumps(dict(zotero=zotero)))
            return paper_refs.bibliography(folder, dict(label="x", **paper), {}, None)["text"]

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            people = "authors:\n  - Alice Jones\n  - Bo Kim 외 12명\n  - Carol Lee\ndate: '2026-12-02'\n"
            main = entry(root / "main", "title: Main Paper\n" + people, publication="NeurIPS · 본회의")
            self.assertEqual(main, "A. Jones, B. Kim, et al., Main Paper, in: Advances in Neural Information "
                                   "Processing Systems, 2026.")
            # A screening label is never printed; the OpenReview venue names the track or workshop.
            track = entry(root / "track", "title: Track Paper\n" + people,
                          dict(itemType="conferencePaper", extra="Venue: NeurIPS 2026 Evaluations and Datasets Track poster"),
                          publication="NeurIPS · 발표 미확인")
            self.assertIn(", in: Advances in Neural Information Processing Systems (Evaluations and Datasets Track), "
                          "2026.", track)
            workshop = entry(root / "ws", "title: Workshop Paper\n" + people,
                             dict(itemType="conferencePaper", extra="Venue: NeurIPS 2026 Workshop AI4Science poster\n"
                                  "Workshop: AI for Science: Verification"), publication="NeurIPS · 투고·심사")
            self.assertTrue(workshop.endswith(", in: NeurIPS Workshop on AI for Science: Verification, 2026."))
            for text in (main, track, workshop):
                self.assertNotRegex(text, r"[가-힣]")
            journal = entry(root / "journal", "title: Journal Paper\nauthors:\n  - Alice Jones\ndate: '2024'\n",
                            dict(itemType="journalArticle", title="Journal Paper", publicationTitle="Nature",
                                 volume="630", pages="493-500", DOI="10.1038/s41586-024-07487-w"))
            self.assertEqual(journal, "A. Jones, Journal Paper, Nature 630 (2024) 493–500. "
                                      "https://doi.org/10.1038/s41586-024-07487-w.")
            preprint = entry(root / "preprint", "title: Preprint Paper\nauthors:\n  - Alice Jones 등\ndate: '2025'\n"
                             "arxiv: '2503.17407'\n", dict(itemType="preprint", title="Preprint Paper"))
            self.assertEqual(preprint, "A. Jones et al., Preprint Paper, arXiv:2503.17407 (2025).")

    def test_only_canonical_public_identifiers(self):
        for u in [
            "file:///tmp/report",
            "zotero://open-pdf/library/items/ABC12345",
            "http://localhost:8888",
            "https://127.0.0.1",
            "https://[::1]",
            "https://192.168.0.2/",
            "https://doi.org.evil/10.1234/a",
            "https://doi.org/10.5555/a?key=abc",
            "https://reader:pw@openreview.net/forum?id=test",
        ]:
            self.assertFalse(paper_refs.public_url(u))
        self.assertEqual(
            paper_refs.public_url("https://openreview.net/pdf?id=a_1"), "https://openreview.net/forum?id=a_1"
        )
        self.assertEqual(paper_refs.public_url("2506.17238"), "https://arxiv.org/abs/2506.17238")

    @unittest.skipUnless(export.BUILD.is_file() and export.PYTHON.is_file(), "local HWPX engine")
    def test_public_numbers_in_body_tables_preview_and_fields(self):
        result = example()
        result["citations"].insert(0, dict(id="G3", kind="graph", label="내부 집계"))
        result["answer"] = "선별함. [G3]\n\n자료를 종합함. [G2] [G1]"
        result["presentation"]["rows"] = [dict(cells=["범위", "자료를 종합함."], refs=["G2", "G1", "G3"])]
        for c in result["citations"][1:]:
            c.update(
                pdf_key="ABCD1234",
                url="/papers/one/index.html",
                bibliography=dict(
                    text="A. Jones, Paper " + c["id"][-1] + ", Journal 2 (2025) 34–35.",
                    url="https://doi.org/10.5555/" + c["id"][-1],
                ),
            )
        data, _ = export.render("공개 분석 file:///Users/name/test", result, [])
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            self.assertIsNone(z.testzip())
            doc = ElementTree.fromstring(z.read("Contents/section0.xml"))
            text = "".join(el.text or "" for el in doc.findall(".//{*}t"))
            self.assertIn("[1] A. Jones, Paper 2", text)
            self.assertIn("[2] A. Jones, Paper 1", text)
            self.assertIn("[1, 2]", text)
            self.assertIn("자체 집계", text)
            self.assertIn("붙임 참고문헌", text)
            self.assertNotIn("참고자료(출처)", text)
            self.assertNotIn("[3]", text)
            self.assertEqual(
                [f.text for f in doc.findall(".//{*}stringParam") if f.get("name") == "Path"],
                ["https://doi.org/10.5555/2", "https://doi.org/10.5555/1"],
            )
            for path in z.namelist():
                if path.endswith((".xml", ".hpf", ".txt")):
                    self.assertNotRegex(
                        z.read(path).decode(),
                        r"localhost|127\.0\.0\.1|file:|zotero:|/papers/|ABCD1234|/Users/|\[I\]|\[G\d+\]",
                    )
