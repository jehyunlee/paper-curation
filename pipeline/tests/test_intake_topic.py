"""Intake defaults select a collection without changing explicit topic aliases."""
import contextlib
import io
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

PIPELINE = Path(__file__).resolve().parents[1]
if str(PIPELINE) not in sys.path:
    sys.path.insert(0, str(PIPELINE))

import config_loader
import run_full
import run_update_force


class IntakeTopicTests(unittest.TestCase):
    def setUp(self):
        self.config = {"zotero": {"intake_topic": "ai4s+scisci", "collections": {
            "ai4s": "AI for Science", "scisci": "Science of Science",
            "ai4s+scisci": "AI4S+SciSci"}}}
        self.config_patch = patch.object(config_loader, "_config_cache", self.config)
        self.config_patch.start()
        self.addCleanup(self.config_patch.stop)

    def test_default_union_selection_needs_no_credentials_or_network(self):
        with patch.object(config_loader, "get_zotero_api_key", side_effect=AssertionError), \
             patch.object(config_loader, "_fetch_collection_keys", side_effect=AssertionError), \
             patch("urllib.request.urlopen", side_effect=AssertionError):
            args = run_update_force._parse_args(["--mode", "curate"])
        self.assertEqual(args.topic, "ai4s+scisci")

    def test_user_config_can_choose_another_default_alias(self):
        self.config["zotero"]["intake_topic"] = "my_topic"
        self.assertEqual(run_update_force._parse_args([]).topic, "my_topic")

    def test_explicit_ai4s_and_scisci_do_not_read_or_inherit_default(self):
        with patch.object(run_update_force, "get_intake_topic", side_effect=AssertionError):
            for topic in ("ai4s", "scisci", "ai4s+scisci"):
                self.assertEqual(run_update_force._parse_args(["--topic", topic]).topic, topic)

    def test_existing_collection_aliases_stay_separate(self):
        names = {"AI for Science": "AAAAAAAA", "Science of Science": "SSSSSSSS",
                 "AI4S+SciSci": "UUUUUUUU"}
        with patch.object(config_loader, "_fetch_collection_keys", return_value=names):
            self.assertEqual(config_loader.get_collections(), {
                "ai4s": "AAAAAAAA", "scisci": "SSSSSSSS", "ai4s+scisci": "UUUUUUUU"})

    def test_missing_setting_uses_union_and_invalid_setting_fails_before_work(self):
        del self.config["zotero"]["intake_topic"]
        self.assertEqual(run_update_force._parse_args([]).topic, "ai4s+scisci")
        for invalid in (None, "", "   ", [], 7):
            with self.subTest(invalid=invalid):
                self.config["zotero"]["intake_topic"] = invalid
                with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as exc:
                    run_update_force._parse_args([])
                self.assertEqual(exc.exception.code, 2)

    def test_full_workflow_still_requires_explicit_topic_and_propagates_union(self):
        parser = run_full.build_parser()
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            parser.parse_args(["--mode", "curate", "--source", "zotero"])
        args = parser.parse_args(["--topic", "ai4s+scisci", "--mode", "curate",
                                  "--source", "zotero"])
        command = run_full.build_update_force_cmd(args, run_full.resolve_images_default(args))
        self.assertEqual(command[command.index("--topic") + 1], "ai4s+scisci")
        self.assertIn("curate", command)

    def test_union_resolves_live_members_and_single_aliases_stay_single(self):
        with patch.object(config_loader, 'get_collections', return_value={
                'ai4s': 'AAAAAAAA', 'scisci': 'SSSSSSSS', 'ai4s+scisci': 'UUUUUUUU'}):
            self.assertEqual(config_loader.get_intake_collection_keys('ai4s+scisci'), ['AAAAAAAA', 'SSSSSSSS'])
            self.assertEqual(config_loader.get_intake_collection_keys('ai4s'), ['AAAAAAAA'])
            self.assertEqual(config_loader.get_intake_collection_keys('scisci'), ['SSSSSSSS'])
        with patch.object(config_loader, 'get_collections', return_value={'ai4s+scisci': 'UUUUUUUU'}):
            with self.assertRaises(ValueError):
                config_loader.get_intake_collection_keys('ai4s+scisci')

    def test_union_fetch_reads_both_members_and_deduplicates_freshest_key(self):
        pages = {
            'AAAAAAAA': [dict(key='COMMON01', version=1, title='Old', itemType='journalArticle'),
                         dict(key='AI4SONLY', version=1, title='AI paper', itemType='journalArticle')],
            'SSSSSSSS': [dict(key='COMMON01', version=2, title='New', itemType='journalArticle'),
                         dict(key='SCIONLY1', version=1, title='SciSci paper', itemType='journalArticle')],
        }
        seen = []
        def response(req, **kwargs):
            key = req.full_url.split('/collections/')[1].split('/')[0]
            seen.append(key)
            return io.StringIO(json.dumps([{'data': row} for row in pages[key]]))
        with patch.object(run_update_force, 'get_zotero_user_id', return_value='1'), \
             patch.object(run_update_force, 'get_zotero_api_key', return_value='test'), \
             patch('urllib.request.urlopen', side_effect=response):
            rows = run_update_force.fetch_zotero_items(['AAAAAAAA', 'SSSSSSSS', 'AAAAAAAA'])
        self.assertEqual(seen, ['AAAAAAAA', 'SSSSSSSS'])
        self.assertEqual(len(rows), 3)
        self.assertEqual(next(row for row in rows if row['key'] == 'COMMON01')['version'], 2)

    def test_union_full_workflow_does_not_run_destructive_single_collection_sync(self):
        parser = run_full.build_parser()
        args = parser.parse_args(['--topic', 'ai4s+scisci', '--mode', 'curate', '--source', 'zotero'])
        self.assertFalse(run_full.resolve_source_routing(args)['sync'])
        args.topic = 'ai4s'
        self.assertTrue(run_full.resolve_source_routing(args)['sync'])
        args.topic, args.with_sync = 'ai4s+scisci', True
        with self.assertRaises(ValueError):
            run_full.resolve_source_routing(args)


if __name__ == "__main__":
    unittest.main()
