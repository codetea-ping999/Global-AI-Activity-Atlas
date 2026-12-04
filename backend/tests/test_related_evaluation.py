"""Guard relation evidence and identity against the labeled offline corpus."""

import unittest

from evaluate_relations import load_labels, measure

from app.related import rank


class RelatedEvaluationTests(unittest.TestCase):
    def test_keyword_fixture_relations_are_traced_and_identity_guarded(self) -> None:
        artifacts, groups, explicit = load_labels()
        result = measure(artifacts, groups, explicit)
        self.assertEqual(result["queries"], 30)
        self.assertEqual(result["labeled_pairs"], 870)
        self.assertEqual(result["false_merges"], 0)
        self.assertEqual(result["traceability"], 1.0)
        self.assertEqual(
            result["explicit_relations_retrieved"], result["explicit_relations_labeled"]
        )

    def test_identical_embeddings_cannot_imply_the_same_artifact(self) -> None:
        artifacts, _, _ = load_labels()
        result = rank(
            artifacts["asr-paper"],
            [artifacts["asr-model"]],
            vectors=[[1.0, 0], [1.0, 0]],
        )
        self.assertEqual(result.ranking, "hybrid")
        self.assertEqual(len(result.items), 1)
        self.assertEqual(result.items[0].relation, "similar_goal")
        self.assertEqual(result.items[0].reason, "embedding_similarity")
        self.assertEqual(result.items[0].review_status, "candidate")
        self.assertEqual(len(result.items[0].evidence), 2)
