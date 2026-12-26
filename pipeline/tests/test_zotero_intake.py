"""Temporary Zotero desktop databases, including live WAL entries."""
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

PIPELINE = Path(__file__).resolve().parents[1]
if str(PIPELINE) not in sys.path:
    sys.path.insert(0, str(PIPELINE))

from lib import zotero_intake as intake


SCHEMA = """
CREATE TABLE libraries(libraryID INTEGER, type TEXT);
CREATE TABLE collections(collectionID INTEGER, libraryID INTEGER, key TEXT, collectionName TEXT);
CREATE TABLE collectionItems(collectionID INTEGER, itemID INTEGER);
CREATE TABLE deletedCollections(collectionID INTEGER);
CREATE TABLE items(itemID INTEGER, libraryID INTEGER, key TEXT, itemTypeID INTEGER, dateAdded TEXT, dateModified TEXT);
CREATE TABLE itemTypes(itemTypeID INTEGER, typeName TEXT);
CREATE TABLE deletedItems(itemID INTEGER);
CREATE TABLE itemData(itemID INTEGER, fieldID TEXT, valueID INTEGER);
CREATE TABLE fields(fieldID TEXT, fieldName TEXT);
CREATE TABLE itemDataValues(valueID INTEGER PRIMARY KEY, value TEXT);
CREATE TABLE itemCreators(itemID INTEGER, creatorID INTEGER, creatorTypeID INTEGER, orderIndex INTEGER);
CREATE TABLE creators(creatorID INTEGER, firstName TEXT, lastName TEXT, fieldMode INTEGER);
CREATE TABLE creatorTypes(creatorTypeID INTEGER, creatorType TEXT);
CREATE TABLE itemAttachments(itemID INTEGER, parentItemID INTEGER, contentType TEXT, linkMode INTEGER, path TEXT);
INSERT INTO libraries VALUES (1,'user'),(2,'group');
INSERT INTO collections VALUES (1,1,'AAAA1111','AI'), (2,1,'BBBB2222','Science'), (3,2,'AAAA1111','AI');
INSERT INTO itemTypes VALUES (1,'journalArticle'),(2,'attachment'),(3,'note');
INSERT INTO items VALUES (1,1,'FIRST123',1,'2020-01-01','2025-11-15'),
                         (2,1,'SECOND23',1,'2026-01-03','2026-02-04'),
                         (3,1,'DELETED1',1,'2026-01-01','2026-01-02'),
                         (4,2,'FIRST123',1,'2026-01-01','2026-01-02'),
                         (5,1,'NOTES123',3,'2026-01-01','2026-01-02');
INSERT INTO deletedItems VALUES (3);
INSERT INTO collectionItems VALUES (1,1),(2,1),(2,2),(1,3),(3,4),(1,5);
INSERT INTO creatorTypes VALUES (1,'author'),(2,'editor');
INSERT INTO creators VALUES (1,'Min','Kim',0),(2,'','Lab A',1),(3,'Ignored','Editor',0);
INSERT INTO itemCreators VALUES (1,1,1,2),(1,2,1,1),(1,3,2,0);
"""
PDF = b"%PDF-1.6\nplaceholder\n%%EOF"


class IntakeTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.path, self.linked = root / "zotero.sqlite", root / "linked"
        self.linked.mkdir()
        self.db = sqlite3.connect(self.path)
        self.addCleanup(self.db.close)
        self.db.executescript(SCHEMA)
        self.metadata(1, title="Shared title", DOI="https://doi.org/10.1234/a", date="2020-00-00 2020",
                      abstractNote="An abstract.", proceedingsTitle="Workshop",
                      url="https://arxiv.org/abs/2601.00001v2")
        self.metadata(2, title="Shared title")
        self.db.commit()
        cfg = {"zotero": {"collections": {"ai4s": "AI", "scisci": "BBBB2222"}}}
        self.enterContext(patch.object(intake.config, "load_config", return_value=cfg))
        self.enterContext(patch.object(intake.config, "_fetch_collection_keys",
                                       side_effect=AssertionError("network lookup")))
        self.enterContext(patch.dict(os.environ, {"ZOTERO_SQLITE": str(self.path),
                                                "ZOTERO_DIR": str(self.linked), "ZOTERO_STORAGE_DIR": ""}))

    def metadata(self, ident, **fields):
        for field, value in fields.items():
            self.db.execute("INSERT INTO fields SELECT ?,? WHERE NOT EXISTS "
                            "(SELECT 1 FROM fields WHERE fieldID=?)", (field, field, field))
            row = self.db.execute("INSERT INTO itemDataValues(value) VALUES (?)", (value,))
            self.db.execute("INSERT INTO itemData VALUES (?,?,?)", (ident, field, row.lastrowid))

    def attach(self, ident, parent, raw, mode=2):
        self.db.execute("INSERT INTO items VALUES (?,1,?,2,'2026-01-01','2026-01-02')", (ident, f"PDF{ident:05}"))
        self.db.execute("INSERT INTO itemAttachments VALUES (?,?,'application/pdf',?,?)",
                        (ident, parent, mode, raw))
        self.db.commit()

    def test_baseline_union_identity_and_reassignment_of_an_old_item(self):
        self.assertEqual(intake.baseline(), {"FIRST123", "SECOND23"})
        self.assertEqual(intake.baseline("ai4s"), {"FIRST123"})
        first = intake.baseline()
        self.db.execute("INSERT INTO items VALUES (6,1,'NEWKEY12',1,'2010-01-01','2010-01-01')")
        self.db.execute("INSERT INTO collectionItems VALUES (2,6)")
        self.db.commit()
        new, = intake.discover(exclude_keys=first)
        self.assertEqual((new["key"], new["status"]), ("NEWKEY12", "missing_title"))

    def test_rows_name_the_member_collections_an_item_sits_in(self):
        # The union scan lists each item once; its member collections come
        # along in intake order so registration can give it every topic.
        rows = {row["key"]: row["collections"] for row in intake.discover()}
        self.assertEqual(rows, {"FIRST123": ["ai4s", "scisci"], "SECOND23": ["scisci"]})
        self.assertEqual([row["collections"] for row in intake.discover("ai4s")], [["ai4s"]])

    def test_retry_delayed_attachment_and_local_review_contract(self):
        self.assertEqual(intake.discover("ai4s")[0]["status"], "missing_pdf")
        self.attach(11, 1, "attachments:a.pdf")
        self.attach(12, 1, "attachments:trashed.pdf")
        self.db.execute("INSERT INTO deletedItems VALUES (12)")
        self.db.commit()
        self.assertEqual(intake.discover("ai4s")[0]["status"], "missing_pdf")
        pdf = self.linked / "a.pdf"
        pdf.write_bytes(PDF[:-5])
        self.assertEqual(intake.discover("ai4s", settle_seconds=0)[0]["status"], "unstable_pdf")
        pdf.write_bytes(PDF)
        self.assertEqual(intake.discover("ai4s", settle_seconds=3600)[0]["status"], "unstable_pdf")
        record, = intake.discover("ai4s", settle_seconds=0)
        self.assertEqual(record["status"], "ready")
        self.assertEqual(record["pdf_path"], str(pdf))
        self.assertEqual(record["attachment_key"], "PDF00011")
        self.assertEqual(record["arxiv_id"], "2601.00001")
        self.assertEqual(record["authors"], ["Lab A", "Min Kim"])
        self.assertEqual(record["dateModified"], "2025-11-15")
        self.assertEqual(record["item"], dict(
            key="FIRST123", title="Shared title", date="2020", DOI="10.1234/a",
            creators=[{"name": "Lab A", "creatorType": "author"},
                      {"firstName": "Min", "lastName": "Kim", "creatorType": "author"}],
            abstractNote="An abstract.", url="https://arxiv.org/abs/2601.00001v2", publicationTitle="Workshop"))
        self.attach(13, 1, "attachments:supplement.pdf")
        self.assertEqual(intake.discover("ai4s", settle_seconds=0)[0]["status"], "multiple_pdfs")

    def test_local_storage_absolute_link_and_ignored_remote_link(self):
        folder = self.path.parent / "storage" / "PDF00011"
        folder.mkdir(parents=True)
        (folder / "a.pdf").write_bytes(PDF)
        (self.linked / "b.pdf").write_bytes(PDF)
        self.attach(11, 1, "storage:a.pdf", 0)
        self.attach(12, 2, str(self.linked / "b.pdf"))
        self.attach(13, 2, None, 3)
        rows = intake.discover(settle_seconds=0)
        self.assertEqual([row["pdf_path"] for row in rows],
                         [str(folder / "a.pdf"), str(self.linked / "b.pdf")])
        self.assertEqual(intake.discover(exclude_keys=intake.baseline()), [])

    def test_never_guess_by_basename_or_follow_escaping_links(self):
        target = self.linked.parent / "outside.pdf"
        target.write_bytes(PDF)
        (self.linked / "outside.pdf").write_bytes(PDF)
        (self.linked / "link.pdf").symlink_to(target)
        self.attach(11, 1, "attachments:link.pdf")
        self.attach(12, 2, "attachments:../outside.pdf")
        self.assertEqual([r["status"] for r in intake.discover(settle_seconds=0)], ["unresolved_pdf"] * 2)

    def test_ambiguous_or_deleted_collection_does_not_create_a_false_baseline(self):
        self.db.execute("INSERT INTO collections VALUES (4,1,'OTHER123','AI')")
        self.db.commit()
        with self.assertRaises(ValueError):
            intake.baseline()
        self.db.execute("INSERT INTO deletedCollections VALUES (4),(2)")
        self.db.commit()
        with self.assertRaises(ValueError):
            intake.baseline()

    def test_recreated_collection_with_same_name_requires_a_new_baseline(self):
        keys = intake.collection_keys()
        self.assertEqual(keys, ["AAAA1111", "BBBB2222"])
        old = intake.baseline(expected_collections=keys)
        self.assertEqual(intake.discover(exclude_keys=old, expected_collections=keys), [])
        self.db.execute("UPDATE collections SET key='CHANGED2' WHERE collectionID=1")
        self.db.commit()
        self.assertEqual(intake.collection_keys(), ["BBBB2222", "CHANGED2"])
        for action in (intake.baseline, intake.discover):
            with self.assertRaisesRegex(ValueError, "scope changed"):
                action(expected_collections=keys)

    def test_wal_commit_visible_and_changed_snapshot_retried(self):
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("INSERT INTO deletedItems VALUES (2)")
        self.db.commit()
        self.assertTrue(Path(str(self.path) + "-wal").is_file())
        self.assertEqual(intake.baseline(), {"FIRST123"})
        copy = intake.shutil.copyfile

        def concurrent_write(source, dest):
            copy(source, dest)
            if source == self.path:
                self.db.execute("INSERT INTO deletedItems VALUES (1)")
                self.db.commit()

        with patch.object(intake.shutil, "copyfile", side_effect=concurrent_write), self.assertRaises(OSError):
            intake.baseline()
        self.assertEqual(intake.baseline(), set())
