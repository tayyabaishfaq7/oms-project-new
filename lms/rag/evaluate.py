"""Small, deterministic retrieval metrics for evaluating a local library knowledge index."""
from collections.abc import Iterable
from dataclasses import dataclass

from lms.rag.retriever import retrieve


@dataclass(frozen=True)
class EvaluationQuery:
    query: str
    relevant_document_ids: frozenset[int]


def evaluate_retrieval(cases: Iterable[EvaluationQuery], library_id: int | None = None,
                       top_k: int = 5) -> dict[str, float | int]:
    """Report recall@k and reciprocal rank over explicit document relevance labels."""
    total = recall_sum = reciprocal_rank_sum = 0.0
    for case in cases:
        if not case.relevant_document_ids:
            continue
        total += 1
        results = retrieve(case.query, library_id=library_id, top_k=top_k, min_score=0.0)
        found = [result.doc_id for result in results]
        relevant = set(found) & set(case.relevant_document_ids)
        recall_sum += len(relevant) / len(case.relevant_document_ids)
        reciprocal_rank_sum += next((1 / rank for rank, doc_id in enumerate(found, 1)
                                     if doc_id in case.relevant_document_ids), 0.0)
    if not total:
        return {"queries": 0, "recall_at_k": 0.0, "mrr": 0.0}
    return {"queries": int(total), "recall_at_k": round(recall_sum / total, 4),
            "mrr": round(reciprocal_rank_sum / total, 4)}
