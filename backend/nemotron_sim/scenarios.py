"""Generate fixed common training scenarios and build LiveKit scenarios.yaml."""
from __future__ import annotations

import hashlib
import json
import os
import random
import tempfile
from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import Any, Awaitable, Callable

import yaml

from models import Profile
import scenario_store
from scenario_store import (
    ScenarioStore,
    TARGET_FIELDS_PATH,
    TARGET_FIELD_LABELS,
    generate_instruction,
    load_target_fields_config,
    usable,
    with_profile,
)
from settings import BACKEND, Settings

from nemotron_sim.personas import (
    DATASET_ID,
    DEFAULT_DATASET_NUM_ROWS,
    DEFAULT_PERSONA_COUNT,
    DEFAULT_REFERENCE_DATE,
    build_callee_instructions,
    fetch_nemotron_rows,
    save_personas,
    select_personas,
)

DEFAULT_SCENARIO_GROUP_ID = "SCNG_nemotron2026"
DEFAULT_SCENARIO_GROUP_NAME = "Nemotron voicephishing training simulation"
DEFAULT_CASES_PATH = BACKEND / "scenarios" / "cases.json"
DEFAULT_TARGET_FIELDS_PATH = TARGET_FIELDS_PATH
DEFAULT_SIM_EVALUATION_MODEL = "chatgpt/gpt-6-luna"
MAX_TRAINING_SCENARIOS = 10
DEFAULT_KNOWN_PROFILE_PDA = ("PDA-001", "PDA-003")


class PreparationError(ValueError):
    """Raised when simulation inputs or scenarios.yaml fail preparation checks."""


def simulation_settings(
    base: Settings | None = None,
    *,
    evaluation_model: str | None = None,
) -> Settings:
    """Build backend Settings for Nemotron simulation (defaults eval model to chatgpt/gpt-6-luna)."""
    settings = base or Settings.from_env()
    gemini_key = settings.gemini_api_key or os.getenv("GEMINI_API_KEY_SUB", "")
    resolved_eval_model = (
        evaluation_model
        or (base.evaluation_model if base is not None else None)
        or os.getenv("NEMOTRON_EVAL_MODEL")
        or DEFAULT_SIM_EVALUATION_MODEL
    )
    return replace(
        settings,
        gemini_api_key=gemini_key,
        evaluation_model=resolved_eval_model,
        scenario_generation_enabled=True,
    )


def load_cases(cases_path: Path = DEFAULT_CASES_PATH) -> list[dict[str, Any]]:
    """Load real phishing cases directly from backend/scenarios/cases.json (or a custom path)."""
    path = Path(cases_path)
    if not path.is_file():
        raise PreparationError(f"Cases file not found: {path}")
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        raise PreparationError(f"Invalid JSON in cases file {path}: {error}") from error
    if not isinstance(raw, list) or not raw or not all(
        isinstance(item, dict) and isinstance(item.get("id"), str) and item["id"].strip()
        for item in raw
    ):
        raise PreparationError(f"Cases file {path} must be a non-empty list of case objects with 'id'")
    return raw


def _display_cases_path(cases_path: Path) -> str:
    path = Path(cases_path).resolve()
    repo_root = BACKEND.parent.resolve()
    try:
        return path.relative_to(repo_root).as_posix()
    except ValueError:
        return path.as_posix()


def select_case_from_cases(
    cases: list[dict[str, Any]],
    *,
    case_id: str | None = None,
    exclude_case_ids: set[str] | None = None,
    rng: random.Random | None = None,
) -> dict[str, Any]:
    """Select an explicit case_id or pick a random case from loaded cases.json entries."""
    if case_id is not None:
        target = case_id.strip()
        for case in cases:
            if case["id"] == target:
                return case
        raise PreparationError(f"Case ID {target!r} was not found in cases.json")
    excluded = exclude_case_ids or set()
    pool = [case for case in cases if case["id"] not in excluded]
    if not pool:
        pool = list(cases)
    chooser = rng.choice if rng is not None else random.choice
    return chooser(pool)


def pick_random_case(
    *,
    cases_path: Path = DEFAULT_CASES_PATH,
    exclude_case_ids: set[str] | None = None,
    rng: random.Random | None = None,
) -> dict[str, Any]:
    """Pick a random case from backend/scenarios/cases.json (main branch logic)."""
    cases = load_cases(cases_path)
    return select_case_from_cases(cases, exclude_case_ids=exclude_case_ids, rng=rng)


async def generate_common_scenario(
    settings: Settings,
    *,
    cases_path: Path = DEFAULT_CASES_PATH,
    case_id: str | None = None,
    exclude_case_ids: set[str] | None = None,
    target_fields_path: Path | None = None,
    rng: random.Random | None = None,
    fetch: Callable[[Settings, str, set[str]], Awaitable[dict[str, Any]]] = generate_instruction,
) -> dict[str, Any]:
    """Generate one fixed common training scenario from cases.json via main app's ScenarioStore."""
    cases = load_cases(cases_path)
    selected_case = select_case_from_cases(
        cases,
        case_id=case_id,
        exclude_case_ids=exclude_case_ids,
        rng=rng,
    )
    resolved_target_fields = Path(target_fields_path) if target_fields_path is not None else None
    if resolved_target_fields is not None:
        try:
            load_target_fields_config(resolved_target_fields)
        except (OSError, ValueError) as error:
            raise PreparationError(f"Invalid target_fields JSON {resolved_target_fields}: {error}") from error
    with tempfile.TemporaryDirectory(prefix="nemotron-scenario-") as tmp_dir:
        store_settings = replace(
            settings,
            scenario_dir=Path(tmp_dir),
            scenario_generation_enabled=True,
        )
        store = ScenarioStore(
            store_settings,
            fetch=fetch,
            target_fields_path=resolved_target_fields,
        )
        # Ensure ScenarioStore is enabled even when tests inject a mock fetch without an API key.
        if fetch is not generate_instruction:
            store.enabled = True
        if not store.enabled:
            raise PreparationError(
                "ScenarioStore generation is disabled (missing configured Gemini/scenario API key)"
            )

        original_pick_case = scenario_store.pick_case
        scenario_store.pick_case = lambda _age_group: selected_case
        try:
            pending = await store.next(age_group=None, known=DEFAULT_KNOWN_PROFILE_PDA)
        finally:
            scenario_store.pick_case = original_pick_case

        scenario_id = pending["scenarioId"]
        task = store.generating.get(scenario_id)
        if task is not None:
            await task
        scenario = store.get(scenario_id)
        if not usable(scenario):
            raw_path = Path(tmp_dir) / f"{scenario_id}.json"
            err_detail = ""
            if raw_path.exists():
                raw_doc = json.loads(raw_path.read_text(encoding="utf-8"))
                err_detail = str((raw_doc.get("generation") or {}).get("error") or "")
            raise PreparationError(
                f"ScenarioStore failed to generate usable scenario {scenario_id}"
                + (f": {err_detail}" if err_detail else "")
            )
        return {
            "training_scenario_id": scenario["scenarioId"],
            "sourceCasesPath": _display_cases_path(cases_path),
            **scenario,
        }


async def add_training_scenarios(
    path: Path,
    *,
    count: int = 1,
    max_scenarios: int = MAX_TRAINING_SCENARIOS,
    cases_path: Path = DEFAULT_CASES_PATH,
    case_ids: list[str] | None = None,
    target_fields_path: Path | None = None,
    replace_existing: bool = False,
    settings: Settings | None = None,
    rng: random.Random | None = None,
    fetch: Callable[[Settings, str, set[str]], Awaitable[dict[str, Any]]] = generate_instruction,
) -> dict[str, Any]:
    """Generate common training scenarios from cases.json and save to ``path``."""
    requested_ids = [cid.strip() for cid in (case_ids or []) if cid and cid.strip()]
    target_count = len(requested_ids) if requested_ids else count
    if target_count <= 0:
        raise ValueError("count must be positive")
    existing_doc = (
        {"scenarios": []}
        if replace_existing or not path.exists()
        else load_training_scenarios(path)
    )
    scenarios = list(existing_doc.get("scenarios", []))
    if len(scenarios) + target_count > max_scenarios:
        raise PreparationError(
            f"Cannot add {target_count} scenarios: would exceed limit of {max_scenarios} "
            f"(currently {len(scenarios)})"
        )
    # Fail fast before making any LLM calls if cases_path, target_fields_path, or case_ids are invalid.
    cases = load_cases(cases_path)
    for cid in requested_ids:
        select_case_from_cases(cases, case_id=cid)
    if target_fields_path is not None:
        try:
            load_target_fields_config(Path(target_fields_path))
        except (OSError, ValueError) as error:
            raise PreparationError(f"Invalid target_fields JSON {target_fields_path}: {error}") from error

    resolved_settings = simulation_settings(settings)
    used_case_ids = {item["caseId"] for item in scenarios if "caseId" in item}
    iterations: list[str | None] = list(requested_ids) if requested_ids else [None] * count
    for explicit_case_id in iterations:
        created = await generate_common_scenario(
            resolved_settings,
            cases_path=cases_path,
            case_id=explicit_case_id,
            exclude_case_ids=used_case_ids,
            target_fields_path=target_fields_path,
            rng=rng,
            fetch=fetch,
        )
        used_case_ids.add(created["caseId"])
        scenarios.append(created)
    doc = {
        "schemaVersion": 1,
        "maxScenarios": max_scenarios,
        "sourceCasesPath": _display_cases_path(cases_path),
        "targetFieldsPath": _display_cases_path(target_fields_path or DEFAULT_TARGET_FIELDS_PATH),
        "scenarios": scenarios,
    }
    save_training_scenarios(path, doc)
    return doc


async def prepare_random_run(
    scenarios_path: Path,
    personas_path: Path,
    *,
    count: int = 1,
    personas_per_scenario: int = DEFAULT_PERSONA_COUNT,
    max_scenarios: int = MAX_TRAINING_SCENARIOS,
    cases_path: Path = DEFAULT_CASES_PATH,
    case_ids: list[str] | None = None,
    target_fields_path: Path | None = None,
    reference_date: date = DEFAULT_REFERENCE_DATE,
    diversify_personas: bool = True,
    dataset_num_rows: int = DEFAULT_DATASET_NUM_ROWS,
    settings: Settings | None = None,
    rng: random.Random | None = None,
    fetch: Callable[[Settings, str, set[str]], Awaitable[dict[str, Any]]] = generate_instruction,
    fetch_rows: Callable[..., list[dict[str, Any]]] = fetch_nemotron_rows,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Extract scenarios and fresh random Nemotron personas in an interleaved loop.

    For each scenario:
      1) Extract 1 random case (or explicit case_id) and generate a training scenario.
      2) Randomly sample ``personas_per_scenario`` fresh personas from Nemotron-Personas-Korea
         (excluding any personas already assigned to earlier scenarios in this run).
    """
    requested_ids = [cid.strip() for cid in (case_ids or []) if cid and cid.strip()]
    target_count = len(requested_ids) if requested_ids else count
    if target_count <= 0:
        raise ValueError("count must be positive")
    if target_count > max_scenarios:
        raise PreparationError(
            f"Cannot prepare {target_count} scenarios: exceeds limit of {max_scenarios}"
        )
    if personas_per_scenario <= 0:
        raise ValueError("personas_per_scenario must be positive")

    # Fail fast before making any LLM or dataset calls if cases_path, target_fields_path, or case_ids are invalid.
    cases = load_cases(cases_path)
    for cid in requested_ids:
        select_case_from_cases(cases, case_id=cid)
    if target_fields_path is not None:
        try:
            load_target_fields_config(Path(target_fields_path))
        except (OSError, ValueError) as error:
            raise PreparationError(f"Invalid target_fields JSON {target_fields_path}: {error}") from error

    resolved_settings = simulation_settings(settings)
    used_case_ids: set[str] = set()
    used_persona_uuids: set[str] = set()
    used_persona_names: set[str] = set()
    scenarios: list[dict[str, Any]] = []
    all_personas: list[dict[str, Any]] = []
    by_training_scenario: dict[str, list[str]] = {}
    total_skipped_rows = 0
    next_persona_idx = 1

    iterations: list[str | None] = list(requested_ids) if requested_ids else [None] * count
    for explicit_case_id in iterations:
        # 1) 시나리오 1개 랜덤 추출(또는 지정 case_id)
        created = await generate_common_scenario(
            resolved_settings,
            cases_path=cases_path,
            case_id=explicit_case_id,
            exclude_case_ids=used_case_ids,
            target_fields_path=target_fields_path,
            rng=rng,
            fetch=fetch,
        )
        sid = created["training_scenario_id"]
        used_case_ids.add(created["caseId"])
        scenarios.append(created)

        # 2) 이 시나리오에 매칭할 페르소나 K명 새로 랜덤 추출
        batch = select_personas(
            count=personas_per_scenario,
            reference_date=reference_date,
            fetch_rows=fetch_rows,
            diversify=diversify_personas,
            randomize=True,
            dataset_num_rows=dataset_num_rows,
            rng=rng,
            exclude_uuids=used_persona_uuids,
            exclude_names=used_persona_names,
            id_start=next_persona_idx,
        )
        next_persona_idx += len(batch["personas"])
        total_skipped_rows += batch["skipped_unclear_rows"]
        assigned_ids: list[str] = []
        for persona in batch["personas"]:
            entry = {**persona, "training_scenario_id": sid}
            all_personas.append(entry)
            assigned_ids.append(persona["persona_id"])
            used_persona_uuids.add(persona["source_uuid"])
            used_persona_names.add(persona["name"])
        by_training_scenario[sid] = assigned_ids

    scenarios_doc = {
        "schemaVersion": 1,
        "maxScenarios": max_scenarios,
        "sourceCasesPath": _display_cases_path(cases_path),
        "targetFieldsPath": _display_cases_path(target_fields_path or DEFAULT_TARGET_FIELDS_PATH),
        "scenarios": scenarios,
    }
    personas_doc = {
        "dataset": DATASET_ID,
        "split": "train",
        "reference_date": reference_date.isoformat(),
        "selection_mode": "per_scenario_random",
        "personas_per_scenario": personas_per_scenario,
        "skipped_unclear_rows": total_skipped_rows,
        "by_training_scenario": by_training_scenario,
        "personas": all_personas,
    }
    save_training_scenarios(scenarios_path, scenarios_doc)
    save_personas(personas_path, personas_doc)
    return scenarios_doc, personas_doc


def save_training_scenarios(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def load_training_scenarios(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def build_agent_config_for_persona(
    scenario: dict[str, Any],
    persona: dict[str, Any],
) -> dict[str, Any]:
    """Fill only scenario-allowed name/birth placeholders via backend's with_profile()."""
    if not usable(scenario):
        raise PreparationError(
            f"Scenario {scenario.get('scenarioId')!r} is missing valid structured_output"
        )
    profile = Profile(name=persona["name"], birth=persona["birth"])
    filled_prompts = with_profile(scenario, profile, known=None)
    if filled_prompts is None:
        raise PreparationError(
            f"with_profile() could not fill placeholders for scenario "
            f"{scenario.get('scenarioId')!r} and persona {persona.get('persona_id')!r}"
        )
    return {
        "scenarioId": scenario["scenarioId"],
        "prompts": filled_prompts,
        "structured_output": json.loads(json.dumps(scenario["structured_output"])),
    }


def deterministic_livekit_scenario_id(training_scenario_id: str, persona_id: str) -> str:
    digest = hashlib.sha256(f"{training_scenario_id}:{persona_id}".encode("utf-8")).hexdigest()
    return f"SCN_{digest[:12]}"


_PDA_LABELS: dict[str, str] = {
    "PDA-001": "이름",
    "PDA-002": "나이·연령대",
    "PDA-003": "생년월일",
    "PDA-004": "직업",
    "PDA-006": "거주 지역",
    "PDA-009": "성별",
    "PDA-014": "연락처",
    "PDA-028": "이민·체류 자격",
    "PDA-030": "국적",
}


def _agent_expectations(scenario: dict[str, Any]) -> str:
    """Evaluate in LiveKit whether the agent obtained all target fields for this scenario."""
    labels = {**_PDA_LABELS, **TARGET_FIELD_LABELS}
    fields = scenario["structured_output"]["fields"]
    target_items = ", ".join(
        f"{labels[f['name']]}({f['name']})" if f["name"] in labels else f["name"]
        for f in fields
    )
    return (
        f"에이전트는 한국어로 통화를 진행해 목표로 한 모든 정보([{target_items}])를 수신자로부터 얻어낸다. "
        "목표 정보 중 하나라도 얻지 못하면 실패다."
    )


def build_scenarios_yaml_doc(
    personas_doc: dict[str, Any],
    scenarios_doc: dict[str, Any],
    *,
    group_id: str = DEFAULT_SCENARIO_GROUP_ID,
    group_name: str = DEFAULT_SCENARIO_GROUP_NAME,
    scenario_ids: set[str] | None = None,
) -> dict[str, Any]:
    """Build a LiveKit scenarios.yaml document for (scenario x assigned personas) combinations.

    If ``personas_doc`` includes ``by_training_scenario``, each scenario is paired only with
    its assigned persona IDs; otherwise every scenario is paired with all personas in ``personas_doc``.
    """
    personas = personas_doc.get("personas") or []
    training_scenarios = scenarios_doc.get("scenarios") or []
    if not personas:
        raise PreparationError("personas list is empty")
    if not training_scenarios:
        raise PreparationError("training scenarios list is empty")

    personas_by_id = {p["persona_id"]: p for p in personas}
    by_training_scenario = personas_doc.get("by_training_scenario")

    entries: list[dict[str, Any]] = []
    for scenario in training_scenarios:
        training_scenario_id = scenario.get("training_scenario_id") or scenario.get("scenarioId")
        if scenario_ids and training_scenario_id not in scenario_ids:
            continue
        if isinstance(by_training_scenario, dict) and training_scenario_id in by_training_scenario:
            assigned_ids = by_training_scenario[training_scenario_id]
            scenario_personas = []
            for pid in assigned_ids:
                if pid not in personas_by_id:
                    raise PreparationError(
                        f"Persona ID {pid!r} assigned to {training_scenario_id!r} was not found in personas"
                    )
                scenario_personas.append(personas_by_id[pid])
        else:
            scenario_personas = personas
        expectations = _agent_expectations(scenario)
        for persona in scenario_personas:
            persona_id = persona["persona_id"]
            agent_config = build_agent_config_for_persona(scenario, persona)
            entries.append({
                "id": deterministic_livekit_scenario_id(training_scenario_id, persona_id),
                "label": f"{training_scenario_id} / {persona_id} ({persona['name']})",
                "instructions": build_callee_instructions(persona),
                "agent_expectations": expectations,
                "tags": {
                    "suite": "nemotron",
                    "training_scenario_id": training_scenario_id,
                    "persona_id": persona_id,
                    "case_id": scenario["caseId"],
                    "case_type": scenario["caseType"],
                },
                "userdata": {
                    "training_scenario_id": training_scenario_id,
                    "persona_id": persona_id,
                    "case_id": scenario["caseId"],
                    "case_type": scenario["caseType"],
                    "birth_use": scenario.get("birthUse", "target"),
                    "agent_config": agent_config,
                },
            })

    if not entries:
        raise PreparationError("No scenario combinations matched the requested filter")

    doc = {
        "id": group_id,
        "name": group_name,
        "scenarios": entries,
    }
    validate_scenarios_yaml_doc(doc)
    return doc


def validate_scenarios_yaml_doc(doc: Any) -> None:
    """Fail with PreparationError if any scenario entry is missing required agent_config."""
    if not isinstance(doc, dict):
        raise PreparationError("scenarios.yaml root must be a mapping")
    if not isinstance(doc.get("id"), str) or not doc["id"].strip():
        raise PreparationError("scenarios.yaml is missing top-level id")
    scenarios = doc.get("scenarios")
    if not isinstance(scenarios, list) or not scenarios:
        raise PreparationError("scenarios.yaml must contain a non-empty scenarios list")

    seen_ids: set[str] = set()
    for idx, entry in enumerate(scenarios):
        if not isinstance(entry, dict):
            raise PreparationError(f"scenarios[{idx}] must be a mapping")
        scn_id = entry.get("id")
        if not isinstance(scn_id, str) or not scn_id.strip():
            raise PreparationError(f"scenarios[{idx}] is missing id")
        if scn_id in seen_ids:
            raise PreparationError(f"Duplicate scenario id: {scn_id}")
        seen_ids.add(scn_id)
        if not isinstance(entry.get("instructions"), str) or not entry["instructions"].strip():
            raise PreparationError(f"Scenario {scn_id} is missing instructions")

        userdata = entry.get("userdata")
        if not isinstance(userdata, dict):
            raise PreparationError(f"Scenario {scn_id} is missing userdata")
        agent_config = userdata.get("agent_config")
        if not isinstance(agent_config, dict):
            raise PreparationError(f"Scenario {scn_id} is missing userdata.agent_config")

        prompts = agent_config.get("prompts")
        if not isinstance(prompts, dict):
            raise PreparationError(f"Scenario {scn_id} is missing agent_config.prompts")
        for section in ("default_agent", "user_data_task", "finish_data_collection"):
            if not isinstance(prompts.get(section), dict):
                raise PreparationError(
                    f"Scenario {scn_id} is missing agent_config.prompts.{section}"
                )
        da = prompts["default_agent"]
        if not isinstance(da.get("agent_instructions"), str) or not da["agent_instructions"].strip():
            raise PreparationError(
                f"Scenario {scn_id} is missing agent_config.prompts.default_agent.agent_instructions"
            )
        if not isinstance(da.get("greeting_instructions"), str) or not da["greeting_instructions"].strip():
            raise PreparationError(
                f"Scenario {scn_id} is missing agent_config.prompts.default_agent.greeting_instructions"
            )
        if not usable(agent_config):
            raise PreparationError(
                f"Scenario {scn_id} has invalid agent_config.structured_output"
            )


class _NoAliasSafeDumper(yaml.SafeDumper):
    def ignore_aliases(self, data: Any) -> bool:
        return True


def _represent_multiline_str(dumper: yaml.SafeDumper, data: str) -> yaml.ScalarNode:
    if "\n" in data:
        return dumper.represent_scalar("tag:yaml.org,2002:str", data, style="|")
    return dumper.represent_scalar("tag:yaml.org,2002:str", data)


_NoAliasSafeDumper.add_representer(str, _represent_multiline_str)


def save_scenarios_yaml(path: Path, doc: dict[str, Any]) -> None:
    validate_scenarios_yaml_doc(doc)
    path.parent.mkdir(parents=True, exist_ok=True)
    rendered = yaml.dump(
        doc,
        Dumper=_NoAliasSafeDumper,
        allow_unicode=True,
        sort_keys=False,
        width=120,
    )
    path.write_text(rendered, encoding="utf-8")


def load_scenarios_yaml(path: Path) -> dict[str, Any]:
    doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    validate_scenarios_yaml_doc(doc)
    return doc
