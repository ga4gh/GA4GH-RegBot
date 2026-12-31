"""
Retrieval ranking determinism.

Chroma's HNSW index is approximate: the same query embedding against the same collection
returned different tail neighbours across processes, which jittered the candidate-pool
boundary and propagated into the fused top-k. Benchmark numbers moved between identical
runs (recall@8 swung 0.841-0.855), which would make a `--min-recall` CI gate flaky.

These tests pin the two fixes: exact cosine ranking over in-memory embeddings, and
id-based tie-breaking in both dense ranking and reciprocal rank fusion. They stub the
embedding matrix directly, so no model download is needed in CI.
"""

import unittest
from unittest.mock import Mock, patch

from src.regbot.fusion import reciprocal_rank_fusion
from src.regbot.retrieval import HybridRetriever
from src.regbot.types import provision_keys


def _retriever_with_embeddings(ids, vectors):
    r = HybridRetriever("unused")
    import numpy as np

    matrix = np.asarray(vectors, dtype=float)
    norms = np.linalg.norm(matrix, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    r._embeddings = matrix / norms
    r._embedding_ids = list(ids)
    return r


class TestDenseRanking(unittest.TestCase):
    def test_ranks_by_cosine_similarity(self) -> None:
        r = _retriever_with_embeddings(
            ["far", "near", "mid"],
            [[0.0, 1.0], [1.0, 0.0], [1.0, 1.0]],
        )
        self.assertEqual(r._dense_candidates([1.0, 0.0], 3), ["near", "mid", "far"])

    def test_limit_is_respected(self) -> None:
        r = _retriever_with_embeddings(["a", "b", "c"], [[1.0, 0.0], [0.9, 0.1], [0.0, 1.0]])
        self.assertEqual(len(r._dense_candidates([1.0, 0.0], 2)), 2)

    def test_ties_break_on_chunk_id_not_insertion_order(self) -> None:
        # Same vector under three ids inserted in non-alphabetical order.
        r = _retriever_with_embeddings(
            ["zebra", "apple", "mango"],
            [[1.0, 0.0], [1.0, 0.0], [1.0, 0.0]],
        )
        self.assertEqual(r._dense_candidates([1.0, 0.0], 3), ["apple", "mango", "zebra"])

    def test_repeated_calls_are_identical(self) -> None:
        r = _retriever_with_embeddings(
            [f"c{i}" for i in range(20)],
            [[1.0, i / 20.0] for i in range(20)],
        )
        runs = {tuple(r._dense_candidates([1.0, 0.3], 8)) for _ in range(10)}
        self.assertEqual(len(runs), 1)

    def test_unnormalized_query_is_handled(self) -> None:
        r = _retriever_with_embeddings(["a", "b"], [[1.0, 0.0], [0.0, 1.0]])
        self.assertEqual(r._dense_candidates([5.0, 0.0], 1), ["a"])

    def test_no_embeddings_and_no_collection_returns_empty(self) -> None:
        r = HybridRetriever("unused")
        self.assertEqual(r._dense_candidates([1.0, 0.0], 5), [])


class TestScopedBm25(unittest.TestCase):
    def test_scope_recomputes_idf_instead_of_filtering_global_scores(self) -> None:
        from rank_bm25 import BM25Okapi

        r = HybridRetriever("unused")
        r._bm25_ids = ["a", "b", "outside-1", "outside-2", "outside-3"]
        texts = {
            "a": "alpha beta",
            "b": "alpha",
            "outside-1": "beta",
            "outside-2": "beta",
            "outside-3": "beta",
        }
        from src.regbot.text_utils import tokenize

        r._bm25_tokens = {cid: tokenize(text) for cid, text in texts.items()}
        r._bm25 = BM25Okapi([r._bm25_tokens[cid] for cid in r._bm25_ids])

        scoped = r._bm25_candidates("alpha beta", 2, {"a", "b"})
        expected_model = BM25Okapi([r._bm25_tokens["a"], r._bm25_tokens["b"]])
        expected_scores = expected_model.get_scores(tokenize("alpha beta"))
        expected = ["a", "b"] if expected_scores[0] >= expected_scores[1] else ["b", "a"]
        self.assertEqual(scoped, expected)

    def test_empty_scope_returns_no_candidates(self) -> None:
        from rank_bm25 import BM25Okapi
        from src.regbot.text_utils import tokenize

        r = HybridRetriever("unused")
        r._bm25_ids = ["a"]
        r._bm25_tokens = {"a": tokenize("alpha")}
        r._bm25 = BM25Okapi([r._bm25_tokens["a"]])
        self.assertEqual(r._bm25_candidates("alpha", 10, set()), [])


class TestProvisionCap(unittest.TestCase):
    """A result list should name distinct applicable rules, not repeat one of them."""

    def _chunk(self, cid, doc, section):
        return {"id": cid, "text": "x", "metadata": {"document_id": doc, "section": section}}

    def test_provision_keys_group_fragments_of_one_article(self) -> None:
        a = self._chunk("c1", "gdpr", "Article 35 — DPIA")
        b = self._chunk("c2", "gdpr", "Article 35 — DPIA")
        self.assertEqual(provision_keys(a), provision_keys(b))

    def test_fragments_of_different_articles_do_not_collide(self) -> None:
        a = self._chunk("c1", "gdpr", "Article 35 — DPIA")
        b = self._chunk("c2", "gdpr", "Article 36 — Prior consultation")
        self.assertNotEqual(provision_keys(a), provision_keys(b))

    def _crowded_retriever(self):
        r = HybridRetriever("unused")
        r._collection = object()
        r._model = Mock()
        r._model.encode.return_value.tolist.return_value = [[1.0, 0.0]]
        dense_ids = [f"dense-{i:02}" for i in range(12)]
        bm25_ids = [f"lexical-{i:02}" for i in range(48)]
        r._by_id = {cid: self._chunk(cid, "policy", "Article 1") for cid in dense_ids + bm25_ids}
        for i, cid in enumerate(bm25_ids[36:], start=2):
            r._by_id[cid] = self._chunk(cid, "policy", f"Article {i}")
        return r, dense_ids, bm25_ids

    def test_cap_fills_top_k_after_many_fragments_of_one_provision(self) -> None:
        # The default channel pools contain 48 fragments of one provision, then twelve
        # distinct rules. Capping fragments must still allow those later rules through.
        r, dense_ids, bm25_ids = self._crowded_retriever()
        with (
            patch.object(r, "_dense_candidates", return_value=dense_ids),
            patch.object(r, "_bm25_candidates", return_value=bm25_ids),
        ):
            hits = r.retrieve("participant consent", top_k=8, max_per_provision=2)
        self.assertEqual(
            [hit["id"] for hit in hits],
            ["dense-00", "lexical-00"] + bm25_ids[36:42],
        )

    def test_zero_top_k_returns_no_hits_without_encoding(self) -> None:
        r, dense_ids, bm25_ids = self._crowded_retriever()
        with (
            patch.object(r, "_dense_candidates", return_value=dense_ids),
            patch.object(r, "_bm25_candidates", return_value=bm25_ids),
        ):
            hits = r.retrieve("participant consent", top_k=0)
        self.assertEqual(hits, [])
        r._model.encode.assert_not_called()

    def test_disabled_cap_keeps_fused_ranking(self) -> None:
        r, dense_ids, bm25_ids = self._crowded_retriever()
        with (
            patch.object(r, "_dense_candidates", return_value=dense_ids),
            patch.object(r, "_bm25_candidates", return_value=bm25_ids),
        ):
            hits = r.retrieve("participant consent", top_k=8, max_per_provision=0)
        self.assertEqual(
            [hit["id"] for hit in hits],
            [cid for pair in zip(dense_ids[:4], bm25_ids[:4]) for cid in pair],
        )


class TestFusionDeterminism(unittest.TestCase):
    def test_fusion_is_order_independent_for_tied_scores(self) -> None:
        # Same two ranked lists, different iteration order of the inputs.
        a = reciprocal_rank_fusion([["x", "y"], ["y", "x"]], top_n=2)
        b = reciprocal_rank_fusion([["y", "x"], ["x", "y"]], top_n=2)
        self.assertEqual(a, b)

    def test_higher_fused_score_still_wins_over_tie_break(self) -> None:
        # 'zzz' appears first in both lists, so it must outrank 'aaa' despite the id order.
        self.assertEqual(
            reciprocal_rank_fusion([["zzz", "aaa"], ["zzz", "aaa"]], top_n=2),
            ["zzz", "aaa"],
        )

    def test_repeated_fusion_is_stable(self) -> None:
        lists = [["b", "c", "a"], ["a", "b", "c"]]
        runs = {tuple(reciprocal_rank_fusion(lists, top_n=3)) for _ in range(10)}
        self.assertEqual(len(runs), 1)


if __name__ == "__main__":
    unittest.main()
