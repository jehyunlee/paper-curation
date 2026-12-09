import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import generate_timelines as gt
from lib import interaction_map as imap


class MapGroundingTest(unittest.TestCase):
    def test_one_way_needs_exclusive_matching_typed_support(self):
        for ab, ba, proposed, expected in [(0, 0, 'a->b', 'both'), (0, 1, 'a->b', 'both'),
                                            (2, 1, 'a->b', 'both'), (1, 0, 'a->b', 'a->b'),
                                            (0, 2, 'b->a', 'b->a'), (1, 0, 'both', 'both')]:
            with self.subTest(ab=ab, ba=ba, proposed=proposed):
                edge = dict(a='A', b='B', links=5, affinity=1, flow_ab=ab, flow_ba=ba)
                data = dict(categories=[dict(name='A'), dict(name='B')], edges=[edge], input_hash='h')
                labels = dict(categories={'A': 'x', 'B': 'y'}, edges=[dict(
                    pair=1, direction=proposed, label='shared task', description_ko='model prose')])
                spec = imap.apply_labels(data, labels)
                self.assertEqual(spec['edges'][0]['direction'], expected)
                self.assertTrue(imap.current_spec(spec))
                self.assertFalse(imap.current_spec(spec | {'version': 1}))
                if proposed != expected:
                    self.assertNotIn('model prose', imap.interaction_list_html(spec))
                    spec['edges'][0]['direction'] = proposed
                    self.assertFalse(imap.current_spec(spec))

    def test_venue_prompt_and_counts_use_paper_evidence(self):
        papers = [{'title': 'A named evaluation', 'sub_category': 'Methods', 'essence': 'task'}]
        response = {'current_state_summary': '측정 방법을 연구한다.', 'sub_themes': [
            {'name': 'Methods', 'description_ko': '측정 방법', 'paper_count': 999}]}
        with patch.object(gt, 'opus_streaming_call', return_value=json.dumps(response)) as call:
            _, _, summary = gt.build_category_narrative(papers, 'venue', 'Group', interaction_map=True)
        prompt = call.call_args.args[0]
        self.assertIn('A named evaluation', prompt)
        self.assertNotIn('KEY MILESTONES', prompt)
        self.assertEqual((summary['paper_count'], summary['sub_themes'][0]['paper_count']), (1, 1))
        with patch.object(gt, 'opus_streaming_call', return_value='{}'):
            with self.assertRaises(ValueError):
                gt.build_category_narrative(papers, 'venue', 'Group', interaction_map=True)

    def test_partial_refresh_cannot_replace_previous_narrative(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            papers = [{'slug': c, 'topics': ['venue'], 'classifications': {
                'venue': {'primary_category': c, 'sub_category': 'Methods'}}} for c in ['A', 'B']]
            (root / '_papers_index.json').write_text(json.dumps(papers))
            cache = root / '_category_narratives.json'
            cache.write_text('[{"category":"A"}]')
            with patch.object(gt, 'PAPERS_DIR', tmp), patch.object(gt, 'get_topic_dir', return_value=root), \
                 patch.object(gt, '__file__', str(root / 'generator.py')), \
                 patch.object(gt, 'build_category_narrative', return_value=('m', 'c', {
                     'category': 'A', 'paper_count': 1})), patch.object(gt, 'render_interaction_map') as render:
                with self.assertRaisesRegex(RuntimeError, 'incomplete venue category'):
                    gt._run_timeline(topic='venue', interaction_map=True, narrative_only=True, categories=['A'])
            self.assertEqual(json.loads(cache.read_text()), [{'category': 'A'}])
            render.assert_not_called()
