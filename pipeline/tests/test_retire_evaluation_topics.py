"""Isolated migration checks for generated topic artifacts."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lib.retire_evaluation_topics import migrate_topics  # noqa: E402


class RetireTopicEvaluationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.docs = Path(temp.name) / "docs"
        self.docs.mkdir()

    def write(self, relative, text):
        path = self.docs / relative
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_bytes(text.encode())
        return path

    def apply(self):
        return migrate_topics(self.docs, Path.write_bytes)

    def test_metadata_and_summaries_preserve_non_rating_scores_and_order(self):
        paper = {"slug": "001_sample", "title": "Evaluation of precision", "topics": ["ai4s"],
                 "score": 4, "scores": {"novelty": 4, "technical": 4, "overall": 4},
                 "verdict": "legacy", "classifications": {"ai4s": {"score": .82}},
                 "citation_count": 36, "tags": ["한글"], "extra": {"score": .1}}
        expected = {k: v for k, v in paper.items() if k not in {"score", "scores", "verdict"}}
        other = {"slug": "002_sample", "scores": {"accuracy": .95}}
        paths = [self.write(name, json.dumps([paper, other], ensure_ascii=False, indent=2) + "\n")
                 for name in ("papers/_papers_index.json", "_papers_index.json", "ai4s/_all_papers.json")]
        summaries = [{"category": "Results", "avg_score": 4, "papers": [paper, other],
                      "sub_themes": [{"name": "Similarity", "score": .5}]}]
        summary = self.write("ai4s/_category_summaries.json", json.dumps(summaries))
        untouched = [self.write(name, json.dumps([paper])) for name in
                     ("ai4s/_search_index.json", "ai4s/_paper_connections.json",
                      "other/_all_papers.json", "papers/_category_summaries.json",
                      ".private/_category_summaries.json", "notes/_category_summaries.json")]
        before = {path: path.read_bytes() for path in paths + [summary] + untouched}
        collected = {}
        dry = migrate_topics(self.docs, collected.__setitem__)
        self.assertEqual(set(collected), set(paths + [summary]))
        for path, data in before.items():
            self.assertEqual(path.read_bytes(), data)
        stats = self.apply()
        self.assertEqual(dry, stats)
        self.assertEqual(stats["changed"], 4)
        self.assertEqual(stats["paper_records"], 3)
        self.assertEqual(stats["summary_categories"], 1)
        self.assertEqual(stats["summary_papers"], 1)
        for path in paths:
            self.assertEqual(path.read_text(), json.dumps([expected, other], ensure_ascii=False, indent=2) + "\n")
        self.assertEqual(json.loads(summary.read_bytes()),
                         [{"category": "Results", "papers": [expected, other],
                           "sub_themes": summaries[0]["sub_themes"]}])
        for path in untouched:
            self.assertEqual(path.read_bytes(), before[path])
        self.assertFalse(any(self.apply().values()))

    def test_topic_legacy_cards_scientific_evaluation_and_date_sort(self):
        css = ".paper-score { color: blue; }\n.score-badge { display: flex; }\n"
        score_sort = """<button class="sort-btn" onclick="sortCards('score','desc')">평점</button>"""
        keep_sort = """<button class="sort-btn" onclick="sortCards('date','asc')">출판일</button>"""
        sort_js = """function sortCards(key, order) {
          let va, vb;
          if (key === 'date') { va = a.dataset.date || ''; vb = b.dataset.date || ''; }
          else { va = parseFloat(a.dataset.score) || 0; vb = parseFloat(b.dataset.score) || 0; }
          if (order === 'asc') return va > vb ? 1 : va < vb ? -1 : 0;
        }"""
        scientific = ('<div class="section"><div class="section-label">Evaluation</div>'
                      '<p>Evaluation accuracy 4/5, score: 0.8</p></div>')
        ranked = '<div data-score="0.92">hit</div><script>items.sort((a,b)=>b.score-a.score)</script>'
        card = ('<div class="paper-card" data-date="2025" data-score="4.0" data-topic="demo">'
                '<span class="paper-score">4/5</span><h3>Title</h3>' + scientific +
                '<div class="section"><div class="section-label">Evaluation</div>\n'
                '<div class="scores"><span class="score-badge">Overall: 4</span></div>\n'
                '<p class="verdict">Legacy\nreview</p></div></div>')
        listing = self.write("topic/index.html", css + score_sort + keep_sort + card + ranked + sort_js)
        cross = self.write("_cross/index.html", css + score_sort + keep_sort + sort_js)
        stats = self.apply()
        self.assertEqual(stats["topic_pages"], 2)
        self.assertEqual(stats["cards"], 1)
        self.assertEqual(stats["evaluation_sections"], 1)
        result = listing.read_text()
        for kept in (scientific, ranked, '<h3>Title</h3>', 'data-date="2025" data-topic="demo"'):
            self.assertIn(kept, result)
        for text in (result, cross.read_text()):
            for marker in ("dataset.score", "score-badge", "paper-score", "verdict", "sortCards('score'"):
                self.assertNotIn(marker, text)
            self.assertIn("dataset.date", text)
            self.assertIn(keep_sort, text)
        self.assertFalse(any(self.apply().values()))

    def test_network_preserves_links_coordinates_and_scientific_data(self):
        node = {"id": "001_sample", "score": 4, "year": "2025", "ux": .82,
                "title": "score: 0.75", "metrics": {"score": .88}}
        links = 'const linksRaw = [{"source":"a","target":"b","score":0.991}];'
        network = self.write("_cross/network.html", "const nodesRaw = " + json.dumps([node]) + ";\n"
                             + links + "\n" + r"""d.year+' \u00B7 score:'+d.score+'</div>'
n.year+' \u00B7 score:'+n.score+'</div>'
d.year+" &middot; score:"+d.score+" &middot; "+nc.length+" connections"
#tooltip .tt-score { color: red; }
<span class="tt-score"></span>""")
        stats = self.apply()
        result = network.read_text()
        self.assertEqual(stats["network_nodes"], 1)
        self.assertEqual(stats["network_pages"], 1)
        del node["score"]
        self.assertEqual(json.loads(result.splitlines()[0].removeprefix("const nodesRaw = ")[:-1]), [node])
        self.assertIn(links, result)
        self.assertIn("tt-swatch", result)
        self.assertIn('d.year+" &middot; "+nc.length+" connections"', result)
        for fragment in (".score", "tt-score", "middot; score:"):
            self.assertNotIn(fragment, result)
        self.assertFalse(any(self.apply().values()))

    def test_moc_only_removes_numeric_rubric_suffix_and_preserves_line_endings(self):
        link = "- [[papers/001_Evaluation/review|Model — score: 0.92]]"
        other = "Experiment — score: 4.0\r\n- [[notes/study]] — score: 4.0\r\n"
        path = self.write("demo/MOC_Categories.md", other + link + " — score: 4.25\r\n")
        self.assertEqual(self.apply()["moc_links"], 1)
        self.assertEqual(path.read_bytes(), (other + link + "\r\n").encode())
        self.assertFalse(any(self.apply().values()))

    def test_linked_output_refused_before_callback(self):
        source = self.docs.parent / "outside"
        source.write_bytes(b'[{"slug":"001_sample","score":4}]')
        (self.docs / "_papers_index.json").symlink_to(source)
        with self.assertRaises(ValueError):
            migrate_topics(self.docs, lambda *_: self.fail("no writes permitted"))


if __name__ == "__main__":
    unittest.main()
