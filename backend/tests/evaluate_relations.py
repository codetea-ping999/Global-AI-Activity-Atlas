"""Run a labeled, synthetic relation-ranking benchmark without provider requests."""

import argparse
import asyncio
import json
import math
import statistics
from datetime import UTC, datetime
from pathlib import Path
from time import perf_counter

from app.related import HOSTS, Artifact, Suggestion, embed, embedding_settings, rank

FIXTURE = Path(__file__).parent / "fixtures" / "relation_labels.json"


def load_labels():
    fixture = json.loads(FIXTURE.read_text())
    artifacts = {}
    groups = {}
    for group in fixture["groups"]:
        slug = group["topic"]
        groups[slug] = []
        for name, kind, title, purpose in group["records"]:
            source = {"research_work": "openalex", "repository": "github"}.get(
                kind, "huggingface"
            )
            if source == "openalex":
                source_id = f"W{len(artifacts) + 1}"
                path = source_id
            elif source == "github":
                source_id = str(len(artifacts) + 1)
                path = f"fixture/{name}"
            else:
                source_id = f"{kind}:fixture/{name}"
                prefix = {"dataset": "datasets/", "space": "spaces/"}.get(kind, "")
                path = f"{prefix}fixture/{name}"
            groups[slug].append(name)
            artifacts[name] = Artifact(
                source=source,
                source_id=source_id,
                kind=kind,
                title=title,
                source_url=f"https://{HOSTS[source]}/{path}",
                observed_at=datetime(2026, 1, 1, tzinfo=UTC),
                purpose=purpose if source != "openalex" else None,
                doi=fixture["dois"].get(name),
            )
    explicit = {
        frozenset((left, right)): kind
        for left, right, kind in fixture["explicit_relations"]
    }
    return artifacts, groups, explicit


def is_traceable(item: Suggestion, anchor: Artifact, candidate: Artifact) -> bool:
    sources = {artifact.source_url: artifact for artifact in (anchor, candidate)}
    if item.source_url != candidate.source_url or {
        entry.source_url for entry in item.evidence
    } != sources.keys():
        return False

    for entry in item.evidence:
        source = sources[entry.source_url]
        expected_values = {
            "catalog_metadata": (source.title, source.text),
            "doi": (source.doi,),
            "purpose": (source.purpose,),
        }
        if (
            not entry.value.strip()
            or entry.value not in expected_values[entry.field]
            or entry.observed_at != source.observed_at
        ):
            return False
    return True


def measure(artifacts, groups, explicit, vectors=None, *, embedding_only=False):
    by_key = {item.key: name for name, item in artifacts.items()}
    totals = {"returned": 0, "false_merges": 0, "traced": 0, "explicit_hits": 0}
    total_hits = 0
    per_topic = {}
    durations = []
    for topic, labels in groups.items():
        hits = 0
        for anchor in labels:
            peers = [name for name in artifacts if name != anchor]
            candidates = [artifacts[name] for name in peers]
            started = perf_counter()
            response = rank(
                artifacts[anchor],
                candidates,
                vectors=[vectors[name] for name in (anchor, *peers)]
                if vectors
                else None,
                embedding_only=embedding_only,
            )
            durations.append((perf_counter() - started) * 1000)
            for item in response.items:
                label = by_key[(item.source, item.source_id)]
                explicit_relation = explicit.get(frozenset((anchor, label)))
                expected = explicit_relation or ("similar_goal" if label in labels else None)
                hits += item.relation == expected
                totals["returned"] += 1
                totals["explicit_hits"] += item.relation == explicit_relation
                totals["false_merges"] += (
                    item.relation == "same_artifact" and expected != item.relation
                )
                totals["traced"] += is_traceable(item, artifacts[anchor], artifacts[label])
        per_topic[topic] = round(hits / (len(labels) * 5), 4)
        total_hits += hits
    samples = len(durations)
    return {
        "queries": samples,
        "labeled_pairs": samples * (samples - 1),
        "precision_at_5": round(total_hits / (samples * 5), 4),
        "coverage_at_5": round(totals["returned"] / (samples * 5), 4),
        "false_merges": totals["false_merges"],
        "traceability": round(totals["traced"] / max(1, totals["returned"]), 4),
        "explicit_relations_retrieved": totals["explicit_hits"],
        "explicit_relations_labeled": len(explicit) * 2,
        "rank_latency_ms": {
            "p50": round(statistics.median(durations), 3),
            "p95": round(sorted(durations)[math.ceil(samples * 0.95) - 1], 3),
        },
        "precision_at_5_by_topic": per_topic,
    }


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--embeddings", action="store_true", help="include local Ollama comparison"
    )
    args = parser.parse_args()
    artifacts, groups, explicit = load_labels()
    results = {"keyword": measure(artifacts, groups, explicit)}
    if args.embeddings:
        settings = embedding_settings()
        if settings is None:
            parser.error("set ATLAS_EMBED_MODEL for the offline embedding comparison")
        started = perf_counter()
        batch = await embed(
            [artifact.text for artifact in artifacts.values()], *settings
        )
        if batch is None:
            parser.error(
                "the configured loopback embedding service returned no usable vectors"
            )
        results["embedding_batch_ms"] = round((perf_counter() - started) * 1000, 3)
        vectors = dict(zip(artifacts, batch, strict=True))
        results["embedding"] = measure(
            artifacts, groups, explicit, vectors, embedding_only=True
        )
        results["hybrid"] = measure(artifacts, groups, explicit, vectors)
    print(json.dumps(results, indent=2))
    metrics = [value for value in results.values() if isinstance(value, dict)]
    return int(
        any(
            entry["false_merges"] > 0
            or entry["traceability"] != 1
            or entry["explicit_relations_retrieved"]
            != entry["explicit_relations_labeled"]
            for entry in metrics
        )
    )


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
