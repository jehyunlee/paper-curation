import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from check_public_assets import check


class PublicManifestTest(unittest.TestCase):
    def test_plan_excludes_private_index_copies_and_private_only_papers(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            docs = root / "docs"
            (root / "wrangler.toml").write_text('[assets]\ndirectory="./dist-public"\n')
            for name in ("public-demo", "local", "papers/001_A", "papers/002_B"):
                (docs / name).mkdir(parents=True)
                (docs / name / "index.html").write_text("test")
            for slug in ("001_A", "002_B"):
                (docs / "papers" / slug / "review.md").write_text("# review")
            index = [{"slug": "001_A", "topics": ["public-demo", "local"]},
                     {"slug": "002_B", "topics": ["local"]}]
            (docs / "papers/_papers_index.json").write_text(json.dumps(index))
            (docs / "_papers_index.json").write_text("private copy")
            policy = docs / ".assetsignore"
            policy.write_text("_papers_index.json\npapers/_papers_index.json\nlocal/\n")
            before = {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}
            report = check(root, include_files=True)
            self.assertEqual(report["public_topics"], ["public-demo"])
            self.assertEqual(report["paper_count"], 1)
            self.assertTrue(report["excluded_legacy_index_present"])
            self.assertEqual(set(report["files"]), {"public-demo/index.html", "papers/001_A/index.html"})
            self.assertEqual(before, {p: p.read_bytes() for p in root.rglob("*") if p.is_file()})
            policy.write_text("papers/_papers_index.json\nlocal/\n")
            with self.assertRaises(ValueError):
                check(root)
