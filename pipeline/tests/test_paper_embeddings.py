import sys
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config_loader
from lib import paper_embeddings, specter2_embed


class PerTopicEmbeddingModelTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(setattr, config_loader, "_config_cache", config_loader._config_cache)

    def _config(self, models):
        config_loader._config_cache = {"embedding_models": models}

    def test_unlisted_topics_keep_specter2_and_its_tag(self):
        self._config({"scisci": "specter3-base"})
        self.assertEqual(paper_embeddings.model_for_topic("ai4s"), "specter2")
        self.assertEqual(paper_embeddings.embed_tag("ai4s"), specter2_embed.EMBED_TAG)
        self.assertEqual(paper_embeddings.embed_dim("ai4s"), 768)
        with patch.object(specter2_embed, "embed_texts", return_value=np.zeros((2, 768), np.float32)) as s2:
            self.assertEqual(paper_embeddings.embed_texts("ai4s", ["a", "b"]).shape, (2, 768))
        s2.assert_called_once_with(["a", "b"])

    def test_specter3_topic_has_its_own_tag_and_never_touches_specter2(self):
        self._config({"scisci": "specter3-base"})
        self.assertEqual(paper_embeddings.model_for_topic("scisci"), "specter3-base")
        self.assertEqual(paper_embeddings.embed_tag("scisci"), "specter3-base_last_token")
        self.assertNotEqual(paper_embeddings.embed_tag("scisci"), paper_embeddings.embed_tag("ai4s"))
        self.assertEqual(paper_embeddings.embed_dim("scisci"), 1024)

        class Encoder:
            max_seq_length = None
            calls = []

            def encode(self, batch, **kwargs):
                self.calls.append((batch, kwargs))
                return np.ones((len(batch), 1024))
        encoder = Encoder()
        with patch.object(paper_embeddings, "_load_specter3", return_value=encoder) as load, \
                patch.object(specter2_embed, "embed_texts") as s2:
            vectors = paper_embeddings.embed_texts("scisci", ["Title: x", ""])
            self.assertEqual(paper_embeddings.embed_texts("scisci", []).shape, (0, 1024))
        load.assert_called_once_with("specter3-base")
        s2.assert_not_called()
        self.assertEqual(vectors.shape, (2, 1024))
        self.assertEqual(vectors.dtype, np.float32)
        batch, kwargs = encoder.calls[0]
        self.assertEqual(batch, ["Title: x", " "], "empty text embeds as a blank, not an error")
        self.assertTrue(kwargs["normalize_embeddings"])

    def test_unknown_model_name_is_rejected(self):
        self._config({"scisci": "specter9"})
        with self.assertRaises(ValueError):
            paper_embeddings.model_for_topic("scisci")


if __name__ == "__main__":
    unittest.main()
