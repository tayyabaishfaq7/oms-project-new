"""Server-side estimate of how much an assistant answer is supported by retrieved evidence."""
import re


_STOP_WORDS = {
    "about", "after", "also", "and", "are", "because", "before", "been", "being", "but", "can",
    "could", "does", "for", "from", "have", "into", "its", "more", "most", "not", "our", "please",
    "should", "that", "the", "their", "there", "these", "they", "this", "those", "through", "was",
    "were", "what", "when", "where", "which", "will", "with", "would", "your",
}


def score_answer(answer: str, evidence: list[str]) -> float:
    """Return a deterministic 0..1 lexical grounding score, independent of any model-supplied score."""
    facts = set()
    for passage in evidence:
        facts.update(
            word for word in re.findall(r"[\w'-]+", passage.casefold())
            if len(word) > 2 and word not in _STOP_WORDS
        )
    claims = {
        word for word in re.findall(r"[\w'-]+", answer.casefold())
        if len(word) > 2 and word not in _STOP_WORDS
    }
    if not facts or not claims:
        return 0.0
    return round(len(facts & claims) / len(claims), 4)
