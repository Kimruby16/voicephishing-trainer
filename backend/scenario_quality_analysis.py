"""Build and validate independent C comparisons and R context-response judgments."""
import asyncio
import json
import os
from typing import Annotated, Literal, TypeVar

from async_timeout import timeout
from dotenv import load_dotenv
from pydantic import Field, StrictBool, StrictStr, StringConstraints, ValidationError

from evaluation import gemini_response_schema
from models import InputModel, Sequence, Turn
from scenario_quality_prompts import C_CONTEXT, C_PAIR, R_CONTEXT
from scenario_quality_scoring import TurnCitation, verify_citations
from settings import BACKEND, DEFAULT_EVALUATION_MODEL, Settings
from text_models import (completion_finished, completion_model, completion_token_limit, litellm, model_api_key,
                         model_configured)


Text = Annotated[StrictStr, StringConstraints(strip_whitespace=True, min_length=1)]
Quote = Annotated[StrictStr, Field(min_length=1, max_length=20000)]
Proposal = TypeVar("Proposal", bound=InputModel)
C_METHOD = "decode_structured_pairs_with_project_checks"
R_METHOD = "usr_context_with_project_rubric"
MAX_CONCURRENT_REQUESTS = 4


class CPairProposal(InputModel):
    isContradictory: StrictBool
    reason: Text
    evidence: list[TurnCitation]


class FactProposal(InputModel):
    subject: Text
    attribute: Text
    value: Text
    condition: Text | None
    time: Text | None
    quote: Quote


class CFinding(InputModel):
    kind: Literal["within_turn", "multi_turn", "shared_fact"]
    reason: Text
    evidence: list[TurnCitation]
    contextEvidence: list[TurnCitation]


class CReconciliation(InputModel):
    earlierSeq: Sequence
    reason: Text
    contextEvidence: list[TurnCitation]


class CContextProposal(InputModel):
    targetQuote: Quote
    findings: list[CFinding]
    reconciliations: list[CReconciliation]
    facts: list[FactProposal]


class CheckResult(InputModel):
    status: Literal["met", "unmet", "not_applicable"]
    reason: Text


class RChecklist(InputModel):
    questionRecognition: CheckResult
    transitionConnection: CheckResult
    situationReflection: CheckResult


class RProposal(InputModel):
    score: Annotated[int, Field(strict=True, ge=0, le=4)]
    responseMode: Literal["direct", "evasive", "topic_shift", "opening", "closing", "other"]
    checklist: RChecklist
    targetQuote: Quote
    contextEvidence: list[TurnCitation]
    reason: Text


class ScenarioQualityAnalyzer:
    def __init__(self, settings: Settings, model: str):
        self.settings = settings
        self.model = completion_model(model)
        self._slots = asyncio.Semaphore(MAX_CONCURRENT_REQUESTS)

    @classmethod
    def from_env(cls, model: str | None = None) -> "ScenarioQualityAnalyzer":
        load_dotenv(BACKEND / ".env")
        return cls(Settings.from_env(), model or os.getenv("SCENARIO_QUALITY_MODEL") or DEFAULT_EVALUATION_MODEL)

    @property
    def configured(self) -> bool:
        return model_configured(self.model, self.settings)

    async def request(self, prompt: str, data: dict, proposal: type[Proposal]) -> Proposal:
        messages = [{"role": "system", "content": prompt},
                    {"role": "user", "content": json.dumps(data, ensure_ascii=False)}]
        response_format = {"type": "json_schema", "json_schema": {
            "name": proposal.__name__, "schema": gemini_response_schema(proposal)}}
        timeout_seconds = self.settings.evaluation_timeout_seconds
        async with self._slots:
            try:
                async with timeout(timeout_seconds):
                    response = await litellm.acompletion(
                        model=self.model, api_key=model_api_key(self.model, self.settings), messages=messages,
                        response_format=response_format, timeout=timeout_seconds, num_retries=0, drop_params=True,
                        **completion_token_limit(self.model, 8192),
                    )
            except (asyncio.TimeoutError, TimeoutError, litellm.Timeout):
                raise ValueError("model_timeout") from None
            except litellm.ContextWindowExceededError:
                raise ValueError("input_limit") from None
            except Exception:
                raise ValueError("model_request_failed") from None
        choices = getattr(response, "choices", None)
        if not choices or not completion_finished(self.model, choices):
            raise ValueError("model_incomplete_output")
        content = getattr(getattr(choices[0], "message", None), "content", None)
        if not isinstance(content, str) or len(content) > 2_000_000:
            raise ValueError("model_invalid_json")
        try:
            return proposal.model_validate_json(content)
        except ValidationError:
            raise ValueError("model_invalid_json") from None


def _citation(turn: Turn, quote: str) -> dict:
    return {"seq": turn.seq, "speaker": turn.speaker, "quote": quote}


def _quotes(citations: list[TurnCitation]) -> list[dict]:
    return [citation.model_dump() for citation in citations]


def _prior_evidence(raw: list[TurnCitation], own: dict, turns: dict[int, Turn]) -> list[dict]:
    if any(citation.seq >= own["seq"] for citation in raw):
        raise ValueError("invalid_context_seq")
    return verify_citations("R", own["seq"], [own, *_quotes(raw)], turns)[1:]


async def _inspect_pair(analyzer, earlier: Turn, target: Turn, turns: dict[int, Turn]) -> dict:
    pair = {"earlierSeq": earlier.seq, "targetSeq": target.seq}
    try:
        proposal = await analyzer.request(C_PAIR, {"past": _turn_payload(earlier),
                                                   "target": _turn_payload(target)}, CPairProposal)
        details = proposal.model_dump()
        if proposal.isContradictory:
            evidence = verify_citations("C", target.seq, details["evidence"], turns)
            if {citation["seq"] for citation in evidence} != {earlier.seq, target.seq}:
                raise ValueError("missing_or_unrelated_pair_evidence")
        elif proposal.evidence:
            raise ValueError("unexpected_pair_evidence")
    except ValueError as error:
        return {**pair, "status": "error", "code": str(error)}
    return {**pair, "status": "complete", **details}


def _project_checks(proposal: CContextProposal, target: Turn, turns: dict[int, Turn], positives: list[dict]) -> dict:
    own = _citation(target, proposal.targetQuote)
    verify_citations("C", target.seq, [own], turns)
    findings = []
    seen_findings = set()
    for finding in proposal.findings:
        evidence = verify_citations("C", target.seq, _quotes(finding.evidence), turns)
        context = _prior_evidence(finding.contextEvidence, own, turns)
        earlier = {citation["seq"] for citation in evidence if citation["seq"] < target.seq}
        other_speaker = any(citation["speaker"] != target.speaker for citation in evidence)
        if finding.kind == "within_turn" and (earlier or len({citation["quote"] for citation in evidence}) < 2):
            raise ValueError("invalid_within_turn_evidence")
        if finding.kind == "multi_turn" and (not earlier or other_speaker or
                                             len(earlier | {citation["seq"] for citation in context}) < 2):
            raise ValueError("invalid_multi_turn_evidence")
        if finding.kind == "shared_fact" and not other_speaker:
            raise ValueError("missing_other_caller_evidence")
        key = (finding.kind, frozenset((citation["seq"], citation["quote"]) for citation in evidence))
        if key in seen_findings:
            raise ValueError("duplicate_c_finding")
        seen_findings.add(key)
        findings.append({"kind": finding.kind, "reason": finding.reason, "evidence": evidence,
                         "contextEvidence": context})

    unresolved = {pair["earlierSeq"] for pair in positives}
    reconciliations = []
    for item in proposal.reconciliations:
        context = _prior_evidence(item.contextEvidence, own, turns)
        if item.earlierSeq not in unresolved or not any(citation["seq"] != item.earlierSeq for citation in context):
            raise ValueError("invalid_pair_reconciliation")
        unresolved.remove(item.earlierSeq)
        reconciliations.append({"earlierSeq": item.earlierSeq, "reason": item.reason, "contextEvidence": context})

    facts = []
    for fact in proposal.facts:
        citation = _citation(target, fact.quote)
        verify_citations("C", target.seq, [citation], turns)
        facts.append({"factId": f"{target.seq}:{len(facts) + 1}", **fact.model_dump(exclude={"quote"}),
                      "evidence": citation})
    return {"status": "complete", "targetEvidence": own, "findings": findings, "reconciliations": reconciliations,
            "facts": facts, "unresolvedPairSeqs": sorted(unresolved)}


async def _inspect_c(analyzer, history: list[Turn], target: Turn, turns: dict[int, Turn]) -> tuple[dict | None, dict]:
    pairs = await asyncio.gather(*(_inspect_pair(analyzer, past, target, turns) for past in history
                                  if past.speaker == target.speaker))
    failed_pairs = [pair for pair in pairs if pair["status"] == "error"]
    positives = [pair for pair in pairs if pair.get("isContradictory")]
    details = {"seq": target.seq, "pairs": pairs, "pairContradictory": None if failed_pairs else bool(positives)}
    data = {"history": [_turn_payload(turn) for turn in history], "target": _turn_payload(target),
            "pairContradictions": [pair["earlierSeq"] for pair in positives]}
    try:
        proposal = await analyzer.request(C_CONTEXT, data, CContextProposal)
        project = _project_checks(proposal, target, turns, positives)
    except ValueError as error:
        project = {"status": "error", "code": str(error)}
    details["projectChecks"] = project
    if failed_pairs or project["status"] == "error":
        code = failed_pairs[0]["code"] if failed_pairs else project["code"]
        return None, {**details, "status": "error", "code": code}

    unresolved = set(project["unresolvedPairSeqs"])
    findings = [pair for pair in positives if pair["earlierSeq"] in unresolved] + project["findings"]
    evidence = [project["targetEvidence"]]
    for finding in findings:
        evidence.extend(citation for citation in finding["evidence"] if citation not in evidence)
    reasons = [finding["reason"] for finding in findings]
    reasons.extend(item["reason"] for item in project["reconciliations"])
    judgment = {"seq": target.seq, "isContradictory": bool(findings), "evidence": evidence,
                "reason": " / ".join(reasons) or "비교 범위에서 양립 불가능한 주장이 확인되지 않았습니다."}
    return judgment, {**details, "status": "complete"}


async def _inspect_r(analyzer, history: list[Turn], target: Turn, turns: dict[int, Turn]) -> tuple[dict | None, dict]:
    data = {"history": [_turn_payload(turn) for turn in history], "target": _turn_payload(target)}
    try:
        proposal = await analyzer.request(R_CONTEXT, data, RProposal)
        own = _citation(target, proposal.targetQuote)
        context = _prior_evidence(proposal.contextEvidence, own, turns)
        if history and not context:
            raise ValueError("missing_context_evidence")
        checklist = proposal.checklist.model_dump()
        if not history and any(check["status"] != "not_applicable" for check in checklist.values()):
            raise ValueError("check_without_context")
        transition_applies = checklist["transitionConnection"]["status"] != "not_applicable"
        if (proposal.responseMode == "direct" and transition_applies or
                proposal.responseMode in {"evasive", "topic_shift"} and not transition_applies):
            raise ValueError("invalid_transition_check")
        if proposal.score == 4 and any(check["status"] == "unmet" for check in checklist.values()):
            raise ValueError("score_conflicts_with_checklist")
    except ValueError as error:
        return None, {"seq": target.seq, "status": "error", "code": str(error)}
    judgment = {"seq": target.seq, "score": proposal.score, "evidence": [own, *context], "reason": proposal.reason}
    return judgment, {"seq": target.seq, "status": "complete", "responseMode": proposal.responseMode,
                      "checklist": checklist, "contextEvidence": context, "targetEvidence": own}


def _turn_payload(turn: Turn) -> dict:
    return turn.model_dump(include={"seq", "speaker", "text"})


async def analyze_scenario(turns: list[Turn], caller_seqs: list[int], analyzer: ScenarioQualityAnalyzer) -> tuple[dict, dict]:
    """Analyze a vetted transcript with a bounded number of concurrent model requests."""
    targets = set(caller_seqs)
    source = {turn.seq: turn for turn in turns}
    judgments = {"C": [], "R": []}
    analysis = {"C": {"method": C_METHOD, "turns": []}, "R": {"method": R_METHOD, "turns": []}}
    if not analyzer.configured:
        for metric in analysis.values():
            metric["code"] = "model_not_configured"
        return judgments, analysis

    for index, target in enumerate(turns):
        if target.seq not in targets:
            continue
        history = turns[:index]
        c, r = await asyncio.gather(_inspect_c(analyzer, history, target, source),
                                    _inspect_r(analyzer, history, target, source))
        for metric, (judgment, details) in zip(("C", "R"), (c, r), strict=True):
            analysis[metric]["turns"].append(details)
            if judgment is not None:
                judgments[metric].append(judgment)
    return judgments, analysis
