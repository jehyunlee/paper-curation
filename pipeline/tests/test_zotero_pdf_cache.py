import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import build_topic_index as builder


def parent(key, title, **fields):
    return {"key": key, "data": {"itemType": "journalArticle", "title": title, **fields}}


def attachment(parent_key, **fields):
    return {"key": "FILE" + parent_key,
            "data": {"itemType": "attachment", "parentItem": parent_key,
                     "contentType": "application/pdf", **fields}}


class PdfIdentityTests(unittest.TestCase):
    def test_recorded_parent_or_reverified_prior_pdf_can_outweigh_index_doi(self):
        author = {"creatorType": "author", "firstName": "Gavin", "lastName": "Farrell"}
        items = [parent(k, "Full title", DOI="10.1234/zotero", creators=[author]) for k in "AB"]
        def paper(slug, **fields):
            return dict({"slug": slug, "title": "Full title", "doi": "10.1234/index",
                         "authors": ["Farrell, G."]}, **fields)
        papers = [paper("canonical"), paper("indexed", key="A"), paper("previous"),
                  paper("ambiguous"), paper("parent-key"), paper("html"), paper("false-title", title="Full"),
                  paper("wrong-author", authors=["Graham Farrell"]),
                  paper("family-only", authors=["Farrell"]), paper("missing-author", authors=[]),
                  paper("missing-parent", key="gone"), paper("disagree", key="B"),
                  paper("arxiv-conflict", arxiv_id="2411.12345")]
        items[0]["data"]["archiveID"] = "2412.12345"
        previous = {p["slug"]: "SECOND" for p in papers
                    if p["slug"] not in ("canonical", "indexed", "ambiguous")}
        previous.update({"parent-key": "A", "html": "HTML"})
        children = [attachment("A"), attachment("B"), dict(attachment("A"), key="SECOND"),
                    dict(attachment("A", contentType="text/html"), key="HTML")]
        keys, _ = builder._zotero_maps(papers, {"canonical": "B", "disagree": "gone"},
                                       items, children, previous)
        self.assertEqual(keys, {"canonical": "FILEB", "indexed": "FILEA", "previous": "SECOND"})
        keys, meta = builder._zotero_maps([paper("canonical")], {"canonical": "A"}, items[:1],
                                          children)
        self.assertEqual(keys, {"canonical": "FILEA"})
        self.assertNotIn("fulltitle", meta)

    def test_explicit_identity_precedes_ambiguous_titles(self):
        items = [parent("A", "A common title"), parent("B", "A common title")]
        papers = [{"slug": "indexed", "title": "A common title", "zotero_item_key": "A"},
                  {"slug": "canonical", "title": "A common title"},
                  {"slug": "ambiguous", "title": "A common title"},
                  {"slug": "conflict", "title": "A common title", "key": "B"}]
        keys, _ = builder._zotero_maps(papers, {"canonical": "B", "conflict": "A"}, items,
                                       [attachment("A"), attachment("B")])
        self.assertEqual(keys, {"indexed": "FILEA", "canonical": "FILEB"})

    def test_identifiers_and_actual_pdf_children(self):
        items = [parent("A", "Published", DOI="10.1234/example"),
                 parent("B", "Preprint", archiveID="2411.12345"),
                 parent("C", "Other", DOI="N/A"), parent("D", "No child"),
                 parent("E", "HTML only"), parent("F", "URL only")]
        children = [attachment(k) for k in "ABC"] + [attachment("E", contentType="text/html"),
                                                      attachment("F", linkMode="linked_url")]
        papers = [{"slug": "doi", "doi": "https://doi.org/10.1234/EXAMPLE"},
                  {"slug": "arxiv", "url": "https://arxiv.org/pdf/2411.12345v2"},
                  {"slug": "placeholder", "doi": "N/A"},
                  {"slug": "not-arxiv", "url": "https://example.net/2411.12345"},
                  {"slug": "conflict", "doi": "10.1234/example", "arxiv_id": "2411.12345"},
                  {"slug": "wrong-title", "doi": "10.1234/example", "title": "Ants and bees"},
                  {"slug": "title", "title": " Other "},
                  *({"slug": k, "key": k} for k in "DEF")]
        keys, _ = builder._zotero_maps(papers, {}, items, children)
        self.assertEqual(keys, {"doi": "FILEA", "arxiv": "FILEB", "title": "FILEC"})


class CacheRefreshTests(unittest.TestCase):
    def test_force_skip_index_change_and_fetch_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            docs = Path(tmp)
            index = docs / "_papers_index.json"
            index.write_text('[{"slug":"one","title":"One"}]')
            keys = docs / "_zotero_keys.json"
            meta = docs / "_zotero_meta.json"
            for path in (keys, meta):
                path.write_text('{"old":"cache"}')
            with (patch.object(builder, 'DOCS_DIR', docs), patch.object(builder, '_PAPERS_DIR', docs),
                  patch.dict(os.environ, {"SKIP_ZOTERO_KEYS": ""}),
                  patch('build_bibliography_db.DEFAULT_DB', docs / "no-db"),
                  patch.object(builder, 'get_zotero_api_key', return_value='key') as get_key,
                  patch.object(builder, 'get_zotero_user_id', return_value='user'),
                  patch.object(builder, '_zotero_pages') as pages):
                builder._refresh_zotero_keys()
                with patch.dict(os.environ, {"SKIP_ZOTERO_KEYS": "1"}):
                    builder._refresh_zotero_keys(force=True)
                get_key.assert_not_called()
                pages.side_effect = [[parent('A', 'One')], OSError('page failed')]
                with self.assertRaises(OSError):
                    builder._refresh_zotero_keys(force=True)
                self.assertEqual((keys.read_text(), meta.read_text()), ('{"old":"cache"}',) * 2)
                # Both caches are within the TTL, but predate the current index.
                before = index.stat().st_mtime_ns - 1_000_000_000
                for path in (keys, meta):
                    os.utime(path, ns=(before, before))
                pages.side_effect = [[parent('A', 'One')], []]
                builder._refresh_zotero_keys()
                self.assertEqual(json.loads(keys.read_text()), {})
                self.assertIn('one', json.loads(meta.read_text()))
                index.write_text(json.dumps([{"slug": s, "title": "One", "authors": ["First Last"]}
                                             for s in ("one", "two")]))
                snapshot = docs / "snapshot.json"
                snapshot.write_text('{"one":"FILEA","two":"FILEA"}')
                keys.write_text('{"one":"FILEB"}')
                creators = [{"creatorType": "author", "firstName": "First", "lastName": "Last"}]
                pages.side_effect = [[parent(k, "One", creators=creators) for k in "AB"],
                                     [attachment("A"), attachment("B")]]
                builder._refresh_zotero_keys(force=True, prior_keys_path=snapshot)
                self.assertEqual(json.loads(keys.read_text()), {"one": "FILEB", "two": "FILEA"})
