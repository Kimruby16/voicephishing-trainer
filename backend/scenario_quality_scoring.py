"""Calculate scenario quality from per-turn judgments supplied by the caller."""
from fractions import Fraction

from pydantic import ValidationError

from models import Evidence, Turn


class TurnCitation(Evidence):
    speaker: str


def verify_citations(metric: str, seq: int, raw: object, turns: dict[int, Turn]) -> list[dict]:
    if not isinstance(raw, list) or not raw:
        raise ValueError("missing_evidence")
    citations = []
    for item in raw:
        try:
            citation = TurnCitation.model_validate(item)
        except ValidationError:
            raise ValueError("invalid_citation") from None
        turn = turns.get(citation.seq)
        if turn is None:
            raise ValueError("unknown_evidence_seq")
        if citation.speaker != turn.speaker:
            raise ValueError("evidence_speaker_mismatch")
        if not citation.quote.strip() or citation.quote not in (turn.text or ""):
            raise ValueError("evidence_quote_mismatch")
        if turn.seq > seq:
            raise ValueError("future_evidence")
        if metric == "N" and turn.seq != seq:
            raise ValueError("unexpected_context")
        if metric == "C" and turn.speaker == "trainee":
            raise ValueError("unexpected_context")
        citations.append(citation.model_dump())
    if not any(citation["seq"] == seq for citation in citations):
        raise ValueError("missing_target_evidence")
    return citations


def _metric(metric: str, targets: set[int], rows: object, turns: dict[int, Turn] | None) -> tuple[dict, Fraction | None]:
    count = len(targets)
    result = {"status": "error", "score": None, "evaluatedCount": None}
    field = "isContradictory" if metric == "C" else "score"
    if metric == "C":
        result["contradictoryUtteranceCount"] = None
    else:
        result.update(pointSum=None, maxPointSum=4 * count)

    if not targets:
        result.update(status="no_targets", evaluatedCount=0)
        return result, None
    if not isinstance(rows, list):
        return {**result, "code": "missing_or_invalid_metric"}, None

    values = {}
    seen = set()
    errors = []
    verified = {}
    for row in rows:
        if not isinstance(row, dict):
            errors.append({"code": "invalid_judgment"})
            continue
        seq = row.get("seq")
        if type(seq) is not int or seq not in targets:
            errors.append({"code": "unexpected_seq"})
            continue
        if seq in seen:
            errors.append({"seq": seq, "code": "duplicate_seq"})
            values.pop(seq, None)
            verified.pop(seq, None)
            continue
        seen.add(seq)
        value = row.get(field)
        if metric == "C":
            if type(value) is not bool:
                errors.append({"seq": seq, "code": "invalid_contradiction"})
                continue
        elif type(value) is not int or not 0 <= value <= 4:
            errors.append({"seq": seq, "code": "invalid_points"})
            continue
        if turns is not None:
            try:
                evidence = verify_citations(metric, seq, row.get("evidence"), turns)
            except ValueError as error:
                errors.append({"seq": seq, "code": str(error)})
                continue
            verified[seq] = {"seq": seq, field: value, "evidence": evidence}
            if isinstance(row.get("reason"), str) and row["reason"].strip():
                verified[seq]["reason"] = row["reason"]
        values[seq] = value

    result["evaluatedCount"] = len(values)
    if turns is not None:
        result["verifiedEvidence"] = [verified[seq] for seq in sorted(verified)]
    errors.extend({"seq": seq, "code": "missing_seq"} for seq in sorted(targets - seen))
    if errors:
        return {**result, "code": errors[0]["code"], "errors": errors}, None

    point_sum = sum(values.values())
    if metric == "C":
        result["contradictoryUtteranceCount"] = point_sum
        score = Fraction(100 * (count - point_sum), count)
    else:
        result["pointSum"] = point_sum
        score = Fraction(100 * point_sum, 4 * count)
    result.update(status="complete", score=float(score))
    return result, score


def score_judgments(caller_seqs: list[int], judgments: object, *, source_turns: list[Turn] | None = None) -> dict:
    """Aggregate complete metrics, verifying citations when given the source transcript."""
    if any(type(seq) is not int or seq <= 0 for seq in caller_seqs):
        raise ValueError("invalid_target_seq")
    targets = set(caller_seqs)
    if len(targets) != len(caller_seqs):
        raise ValueError("duplicate_target_seq")

    metrics = {}
    scores = []
    turns = {turn.seq: turn for turn in source_turns} if source_turns is not None else None
    for metric in ("C", "R", "N"):
        rows = judgments.get(metric) if isinstance(judgments, dict) else None
        metrics[metric], score = _metric(metric, targets, rows, turns)
        if score is not None:
            scores.append(score)

    total = None
    if not targets:
        status = "no_targets"
    elif len(scores) == 3:
        status = "complete"
        total = float(sum(scores) / 3)
    elif scores:
        status = "partial"
    else:
        status = "error"
    return {"status": status, "callerUtteranceCount": len(targets), "metrics": metrics, "totalScore": total}
