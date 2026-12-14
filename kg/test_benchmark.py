"""All fixtures are synthetic and offline, independent of the private dataset."""
from collections import Counter
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from kg import benchmark, benchmark_cases as cases, benchmark_eval as ev


QUOTE = "가상 테스트가 자료와 원문을 구분할 수 있도록 서로 다른 근거 위치를 검토한다."


def question(task="method"):
    return dict(id="q", task=task, split="dev", scope={}, question="방법을 설명해 줘.",
                expected=dict(conditions=dict(topics=[], years=[]), slugs=["a"],
                              evidence=[dict(slug="a", quote=QUOTE, field="review.md",
                                             line=2, section="How")]))


def example_paper(slug, year="2024", topics=("x",)):
    return dict(title="Independent benchmark case " + slug, year=year, author="Author " + slug,
                doi="10.1000/" + slug, topics=list(topics))


class GoldTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.folder = self.root / "papers"
        self.folder.mkdir()
        self.db = self.root / ".cache/bibliography.sqlite3"
        self.db.parent.mkdir()
        rows = [dict(slug=slug, title=slug, authors=["A"], date="2025", topics=["x"],
                     doi="10.1000/" + slug, doi_status="verified" if slug == "a" else "conflict")
                for slug in "ab"]
        (self.folder / "_papers_index.json").write_text(json.dumps(rows))
        with closing(sqlite3.connect(self.db)) as conn:
            conn.executescript("""
                CREATE TABLE papers(paper_id, slug, doi, publication_date);
                CREATE TABLE authors(author_id, display_name);
                CREATE TABLE paper_authors(paper_id, author_id, author_order);
                INSERT INTO papers VALUES(1,'a','10.1000/a','2024-02-29'), (2,'b','10.1000/b','2025-02-29');
                INSERT INTO authors VALUES(10,'A'), (20,'B');
                INSERT INTO paper_authors VALUES(1,10,1), (2,20,1), (2,10,2);
            """)
        (self.folder / "a").mkdir()
        self.review = self.folder / "a/review.md"
        self.review.write_text("## How\n- " + QUOTE + "\n", encoding="utf-8")

    def test_source_crosscheck_and_date_fallback(self):
        before = self.db.read_bytes()
        rows, _ = cases.records(self.folder, self.db)
        self.assertEqual(self.db.read_bytes(), before)
        self.assertEqual((rows["a"]["author"], rows["a"]["year"], rows["a"]["doi"]),
                         ("A", "2024", "10.1000/a"))
        self.assertEqual((rows["b"]["author"], rows["b"]["year"], rows["b"]["doi"]),
                         ("", "2025", ""))
        Path(str(self.db) + "-wal").write_bytes(b"busy")
        with self.assertRaisesRegex(ValueError, "WAL"):
            cases.records(self.folder, self.db)

    def test_review_quote_must_be_a_literal_local_line(self):
        ref = cases.review_quote(self.folder, "a", "How")
        self.assertEqual(ref, question()["expected"]["evidence"][0])
        self.assertIn(ref["quote"], self.review.read_text().splitlines()[ref["line"] - 1])
        self.assertIsNone(cases.review_quote(self.folder, "../papers/a", "How"))
        self.assertIsNone(cases.review_quote(self.folder, "a", "Achievement"))

    def test_month_first_dates_long_limitations_and_heading_only_lines(self):
        self.assertEqual(cases._year("12/2022"), "2022")
        self.assertEqual(cases._year("10/2005"), "2005")
        self.assertEqual(cases._year("13/2022"), "")
        self.review.write_text("## Limitation & Further Study\n" + QUOTE + " " + "검증" * 150 +
                               "\n### Data Artifacts\n" + QUOTE + "\n## How\n### 실험의 순서\n**" +
                               QUOTE + "**\n- " + QUOTE + "\n", encoding="utf-8")
        ref = cases.review_quote(self.folder, "a", "Limitation")
        self.assertEqual((ref["line"], ref["quote"]), (2, QUOTE))
        self.assertEqual(cases.review_quote(self.folder, "a", "How")["line"], 8)

    def test_population_counts_union_and_range_boundaries(self):
        docs = dict(a=example_paper("a", "2024", ["x", "y"]), b=example_paper("b", "2025", ["y"]),
                    c=example_paper("c", "", ["x"]), d=example_paper("d", "2023", ["x"]))
        with patch.object(cases, "COUNTS", [("x y", 2024, 2025, "등록 논문 수는?"),
                                            ("x", 2010, 2010, "등록 논문 수는?")]):
            a, b = [r["expected"] for r in cases.aggregate_cases(docs)]
        self.assertEqual((a["count"], a["population_sha256"]), (2, cases.digest(["a", "b"])))
        self.assertEqual(b["count"], 0)

    def test_generate_does_not_retrieve_and_keeps_disjoint_split(self):
        docs = {}
        for t, *_ in cases.OPEN + cases.COMPARE:
            for _ in range(2):
                s = str(len(docs))
                docs[s] = dict(example_paper(s), title="Independent test record " + t + s)
        for t1, t2, term, _ in cases.CROSS:
            for topic in (t1, t2):
                s = str(len(docs))
                docs[s] = dict(example_paper(s, topics=[topic]), title="Synthetic paper on " + term + s)
        topics = set(" ".join(item[0] for item in cases.COUNTS).split())
        for _ in range(60):
            s = str(len(docs))
            docs[s] = example_paper(s, topics=sorted(topics))
        with (patch.object(cases, "records", return_value=(docs, {})),
              patch.object(cases, "review_quote", side_effect=lambda folder, slug, section:
                           dict(slug=slug, field="review.md", quote=QUOTE, line=2, section=section)),
              patch("kg.chat.GraphCorpus", side_effect=AssertionError)):
            dataset = cases.generate(self.folder, self.db)
            self.assertEqual(dataset, cases.generate(self.folder, self.db))
        items = dataset["cases"]
        self.assertEqual(len({c["question"] for c in items}), 100)
        self.assertEqual(len({c["id"] for c in items}), 100)
        held = [r for r in items if r["split"] == "heldout"]
        dev = [r for r in items if r["split"] == "dev"]
        self.assertEqual(Counter(c["task"] for c in dev), Counter(c["task"] for c in held))
        slugs = [s for r in items for s in r["expected"]["slugs"]]
        self.assertEqual(len(set(slugs)), len(slugs))

    def test_partial_clue_must_be_unique_in_scope(self):
        a = example_paper("a")
        a.update(title="Synthetic report about treatment allocations in the lab")
        c = question("author")
        cases.partial_questions([c], {"a": a, "b": a})
        self.assertNotIn("clues", c["expected"])
        cases.partial_questions([c], {"a": a, "b": dict(a, year="2019")})
        self.assertEqual(c["expected"]["conditions"]["years"], ["2024"])
        self.assertNotIn(a["title"], c["question"])
        self.assertNotIn(a["author"], c["question"])

    def test_offline_production_entrypoint_receives_no_labels(self):
        _, inputs = cases.records(self.folder, self.db)
        q = question()
        data = dict(inputs=inputs, cases=[q, dict(q, id="held", split="heldout")])
        with patch.dict(os.environ, KG_LOCAL_EMBED="1"), patch("kg.chat.GraphCorpus") as cls:
            corpus = cls.return_value
            corpus._view.return_value = dict(nodes={})
            def fetch(question, history, scope):
                self.assertNotIn("KG_LOCAL_EMBED", os.environ)
                return [], [], {}
            corpus.retrieve.side_effect = fetch
            result = ev.evaluate(data, self.root / "kg", self.folder, "dev")
            corpus.retrieve.assert_called_once_with(q["question"], [], {})
            self.assertEqual(result["summary"]["papers"]["hit_at_5"], 0)
            self.assertNotIn("semantic", result["summary"])
            self.assertNotIn("semantic", result["results"][0])
            self.assertEqual(os.environ["KG_LOCAL_EMBED"], "1")
            self.review.write_text("## How\n" + QUOTE + " changed")
            with self.assertRaisesRegex(ValueError, "review evidence changed"):
                ev.evaluate(data, self.root / "kg", self.folder)

    def test_local_embed_reports_actual_outcomes_and_restores_environment(self):
        _, inputs = cases.records(self.folder, self.db)
        responses = [
            {"search": {"semantic": "local", "semantic_hits": 3}},
            {"search": {"semantic": "local", "semantic_hits": 0}},
            {"search": {"semantic": "unavailable", "semantic_hits": 0}},
            {"search": {"semantic": "no_coverage"}},
            {"search": {"semantic": "disabled"}},
            {"retrieval": "registry-count"},
        ]
        data = dict(inputs=inputs, cases=[dict(question(), id=str(i)) for i in range(len(responses))])
        feed = iter(responses)
        def fetch(*args):
            self.assertEqual(os.environ.get("KG_LOCAL_EMBED"), "1")
            return [], [], next(feed)
        with patch.dict(os.environ, KG_LOCAL_EMBED="0"), patch("kg.chat.GraphCorpus") as cls:
            corpus = cls.return_value
            corpus._view.return_value = dict(nodes={})
            corpus.retrieve.side_effect = fetch
            result = ev.evaluate(data, self.root / "kg", self.folder, "dev", local_embed=True)
            self.assertEqual(os.environ["KG_LOCAL_EMBED"], "0")
            self.assertTrue(result["local_embed"])
            self.assertEqual([r["semantic"] for r in result["results"]],
                             ["local", "local", "unavailable", "no_coverage", "disabled", "not_applicable"])
            self.assertEqual(result["results"][0]["semantic_hits"], 3)
            checks = dict(success=2, failed=2, not_applicable=2, with_hits=1,
                          states=dict(local=2, unavailable=1, no_coverage=1, disabled=1, not_applicable=1))
            for report in (result["summary"], result["by_split"]["dev"], result["by_task"]["method"]):
                self.assertEqual(report["semantic"], checks)
            del os.environ["KG_LOCAL_EMBED"]
            corpus.retrieve.side_effect = RuntimeError("interrupted")
            with self.assertRaisesRegex(RuntimeError, "interrupted"):
                ev.evaluate(data, self.root / "kg", self.folder, local_embed=True)
            self.assertNotIn("KG_LOCAL_EMBED", os.environ)

    def test_private_write(self):
        out = self.root / "answer.json"
        benchmark.write_private(out, {"n": 1})
        self.assertEqual(json.loads(out.read_bytes()), {"n": 1})
        self.assertEqual(out.stat().st_mode & 0o077, 0)
        for name in ("docs", "kg"):
            with self.assertRaises(ValueError):
                benchmark.write_private(benchmark.ROOT / name / "bad.json", {})


class GradeTests(unittest.TestCase):
    def setUp(self):
        self.paper = {k: example_paper(k) for k in "abcdef"}
        self.ids = {"n" + k: k for k in self.paper}
        self.sources = [dict(id=k, title=k, text=QUOTE) for k in self.paper]
        self.cites = [dict(id=k, kind="paper", node_id="n" + k, url=f"/papers/{k}/index.html")
                      for k in self.paper]

    def score(self, q, **ctx):
        return ev.grade(q, (self.sources, self.cites, ctx), self.ids, self.paper)

    def test_source_discovery_is_separate_from_citation_and_support(self):
        q = question()
        self.assertTrue(self.score(q)["supported_at_5"])
        self.sources[0]["text"] = "근거가 다름"
        self.assertTrue(self.score(q)["cited_at_5"])
        self.assertFalse(self.score(q)["supported_at_5"])
        self.cites[0]["url"] = "/papers/b/index.html"
        self.assertTrue(self.score(q)["hit_at_5"])
        self.assertFalse(self.score(q)["cited_at_5"])

    def test_rank_distinct_papers_and_require_both_targets(self):
        q = question("comparison")
        q["expected"]["slugs"] = ["a", "f"]
        self.cites.insert(0, self.cites[0])
        result = self.score(q)
        self.assertTrue(result["hit_at_5"])
        self.assertFalse(result["all_at_5"])
        self.assertEqual(result["top5"], list("abcde"))
        self.assertEqual(result["found"], 1)
        q["task"] = "exploratory"
        summary = ev.summarize([dict(self.score(q), ms=3), dict(result, ms=5)])
        self.assertEqual(summary["papers"]["n"], 1)
        self.assertEqual(summary["illustrative_only"]["n"], 1)
        self.assertEqual(summary["p95_ms"], 5)

    def test_count_scope_source_and_conditions_are_independent(self):
        q = question("aggregate")
        q["expected"].update(count=6, conditions=dict(topics=["x"], years=["2024"]))
        ctx = dict(paper_count=6, filter_topics=["x"], filter_years=["2024"])
        self.assertTrue(self.score(q, **ctx)["scoped_count"])
        self.assertFalse(self.score(q, **ctx)["cited_count"])
        self.sources.append(dict(id="G", title="count", text=json.dumps({"논문 수": 6})))
        self.cites.append(dict(id="G", kind="graph"))
        self.assertTrue(self.score(q, **ctx)["cited_count"])
        self.paper["f"]["year"] = "2022"
        self.assertTrue(self.score(q, **ctx)["exact_count"])
        self.assertFalse(self.score(q, **ctx)["scoped_count"])

    def test_direct_count_requires_cited_matching_registry_count(self):
        q = question("aggregate")
        q["expected"].update(count=1234)
        claim = "전체에서 등록 논문은 1,234편입니다. 고유 연구는 999편입니다."
        self.sources.append(dict(id="G1", title="count", text=claim))
        self.cites.append(dict(id="G1", kind="graph"))
        result = self.score(q, paper_count=1234, direct_answer=claim + " [G1]")
        self.assertTrue(result["cited_count"])
        self.assertTrue(result["direct_count"])
        self.assertFalse(self.score(q, paper_count=1234, direct_answer=claim)["direct_count"])
        self.assertFalse(self.score(q, paper_count=1234, direct_answer=claim + " [G2]")["direct_count"])
        self.assertFalse(ev._registry_total(claim, 999))


if __name__ == "__main__":
    unittest.main()
