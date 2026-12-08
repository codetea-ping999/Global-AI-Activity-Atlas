"""Guard relation evidence and identity against the labeled offline corpus."""

import unittest
from datetime import timedelta
from unittest.mock import patch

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

    def test_precision_counts_explicit_cross_topic_relations_per_query(self) -> None:
        artifacts, _, _ = load_labels()
        groups = {"implementation": ["rag-code", "forecast-model"], "paper": ["rag-paper"]}
        names = [name for labels in groups.values() for name in labels]
        explicit = {frozenset(("rag-code", "rag-paper")): "complementary"}

        result = measure({name: artifacts[name] for name in names}, groups, explicit)

        self.assertEqual(result["precision_at_5"], 0.1333)
        self.assertEqual(
            result["precision_at_5_by_topic"], {"implementation": 0.1, "paper": 0.2}
        )
        self.assertEqual(result["explicit_relations_retrieved"], 2)

    def test_explicit_similar_goal_labels_count_as_retrieved(self) -> None:
        artifacts, _, _ = load_labels()
        names = ("asr-paper", "asr-model")
        groups = {"english": [names[0]], "japanese": [names[1]]}
        explicit = {frozenset(names): "similar_goal"}
        vectors = {name: [1.0, 0.0] for name in names}

        result = measure({name: artifacts[name] for name in names}, groups, explicit, vectors)

        self.assertEqual(result["precision_at_5"], 0.2)
        self.assertEqual(result["explicit_relations_retrieved"], 2)

    def test_traceability_rejects_evidence_that_disagrees_with_fixture(self) -> None:
        artifacts, _, _ = load_labels()
        names = ("rag-paper", "rag-duplicate")
        artifacts = {name: artifacts[name] for name in names}
        groups = {"rag": names}
        explicit = {frozenset(names): "same_artifact"}

        for mismatch in ("source_url", "value", "observed_at"):
            with self.subTest(mismatch=mismatch):

                def rank_with_incorrect_evidence(anchor, candidates, *, mismatch=mismatch, **kwargs):
                    response = rank(anchor, candidates, **kwargs)
                    item = response.items[0]
                    evidence = item.evidence[1]
                    if mismatch == "source_url":
                        item.source_url = "https://openalex.org/W999"
                        evidence.source_url = item.source_url
                    elif mismatch == "value":
                        evidence.value = "https://doi.org/10.1000/unrelated"
                    else:
                        evidence.observed_at += timedelta(days=1)
                    return response

                with patch("evaluate_relations.rank", side_effect=rank_with_incorrect_evidence):
                    self.assertEqual(measure(artifacts, groups, explicit)["traceability"], 0)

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
