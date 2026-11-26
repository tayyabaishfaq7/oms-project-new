"""
ACCURACY SCORE shown under every assistant answer.

HONEST DEFINITION: a language model cannot know its own accuracy, so we do NOT ask it. Instead the server measures how well the
answer is GROUNDED in real database results, using facts it can check in code:

  * Did the assistant use database tools at all? (an answer from 'memory' is not trustworthy)
  * Did any tool fail, return nothing, or hit the row limit (so the answer may be incomplete)?
  * Does every number in the answer actually appear in the tool results? (numbers the model invented or calculated itself
    are counted as 'not directly verified')
  * Did the assistant run out of steps, need a reminder, or run on a small local model?

The percentage is therefore an ESTIMATE OF HOW WELL THE ANSWER IS BACKED BY DATA, never a guarantee, and it never reaches 100.
"""
import json
import re
from typing import Any

_NUMBER = re.compile(r"\d+(?:\.\d+)?")
_DATE_OR_TIME = re.compile(r"\d{4}-\d{2}-\d{2}|\d{1,2}:\d{2}(?::\d{2})?")


def _numbers(text: str) -> set[str]:
    """Every number in a text, without the zeros after the point (3.0 == 3), ignoring dates and clock times."""
    text = _DATE_OR_TIME.sub(" ", text)
    return {n.rstrip("0").rstrip(".") if "." in n else n for n in _NUMBER.findall(text)}


def _known_numbers(outputs: list[dict]) -> set[str]:
    known: set[str] = set()
    for out in outputs:
        known |= _numbers(json.dumps(out, default=str))
        rows = out.get("rows")
        if isinstance(rows, list):
            known.add(str(len(rows)))                       # 'there are 12 rows' is a fact the server knows
    return known


def score_answer(*, answer: str, outputs: list[dict], tools_used: list[str], step_limit_hit: bool = False,
                 nudged: bool = False, small_model: bool = False) -> dict:
    """Returns {"percent": int|None, "level": "high|medium|low|n/a", "reasons": [str, ...]}."""
    if not tools_used:
        if not _numbers(answer):
            # A question back to the user or general guidance: no data claims were made, so there is nothing to score.
            return {"percent": None, "level": "n/a", "reasons": ["This reply makes no data claims (it asks for details or gives guidance)."]}
        return {"percent": 25, "level": "low", "reasons": ["The answer contains figures but no database tool was used, so they are not verified."]}

    percent, reasons = 95, ["Based on live database tools with the access rules enforced by the server."]
    errors = sum(1 for o in outputs if o.get("error"))
    if errors:
        percent -= min(40, 15 * errors)
        reasons.append(f"{errors} tool call(s) failed or were rejected; part of the answer may be missing.")
    if any(o.get("truncated") for o in outputs):
        percent -= 10
        reasons.append("A result hit the row limit, so the list may be incomplete.")
    data_outputs = [o for o in outputs if not o.get("error") and ("count" in o or "rows" in o)]
    if data_outputs and all(o.get("count", 0) == 0 for o in data_outputs):
        percent -= 10
        reasons.append("No matching records were found; the answer rests on the absence of data.")

    answer_numbers = _numbers(answer)
    if answer_numbers:
        unverified = answer_numbers - _known_numbers(outputs)
        if unverified:
            share = len(unverified) / len(answer_numbers)
            percent -= round(30 * share)
            reasons.append(f"{len(unverified)} of {len(answer_numbers)} figure(s) in the answer were calculated by the assistant "
                           f"and do not appear directly in the data.")
        else:
            reasons.append("Every figure in the answer appears in the data returned by the tools.")
    if step_limit_hit:
        percent -= 20
        reasons.append("The assistant ran out of steps before finishing.")
    if nudged:
        percent -= 5
        reasons.append("The assistant first tried to answer without data and had to be corrected.")
    if small_model:
        percent -= 5
        reasons.append("A small local model was used, which makes more mistakes.")

    percent = max(5, min(99, percent))
    level = "high" if percent >= 90 else "medium" if percent >= 70 else "low"
    return {"percent": percent, "level": level, "reasons": reasons}
