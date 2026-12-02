"""CLI for preparing, running, and evaluating Nemotron training call simulations."""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import re
import shutil
import subprocess
import sys
from datetime import date
from pathlib import Path
from typing import Any

from nemotron_sim.evaluator import evaluate_exported_run
from nemotron_sim.personas import (
    DEFAULT_PERSONA_COUNT,
    DEFAULT_REFERENCE_DATE,
    load_personas,
    save_personas,
    select_personas,
)
from nemotron_sim.scenarios import (
    DEFAULT_CASES_PATH,
    DEFAULT_SIM_EVALUATION_MODEL,
    DEFAULT_TARGET_FIELDS_PATH,
    MAX_TRAINING_SCENARIOS,
    PreparationError,
    add_training_scenarios,
    build_scenarios_yaml_doc,
    load_cases,
    load_scenarios_yaml,
    load_training_scenarios,
    prepare_random_run,
    save_scenarios_yaml,
    simulation_settings,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_INPUTS_DIR = REPO_ROOT / "simulations" / "nemotron"
DEFAULT_OUTPUTS_DIR = REPO_ROOT / "backend" / "data" / "nemotron-sim"
DEFAULT_AGENT_DIR = REPO_ROOT / "my-agent"
DEFAULT_AGENT_NAME = "assistant-capstone-2026"

_RUN_ID_RE = re.compile(r"\b(SR_[A-Za-z0-9]+)\b")


def extract_json_payload(stdout: str) -> dict[str, Any]:
    """Strip any leading LiveKit CLI banner/status lines and parse the JSON payload."""
    idx = stdout.find("{")
    if idx == -1:
        raise ValueError("No JSON object found in lk agent simulate export output")
    return json.loads(stdout[idx:])


def _cmd_select_personas(args: argparse.Namespace) -> int:
    ref_date = date.fromisoformat(args.reference_date)
    data = select_personas(
        count=args.count,
        reference_date=ref_date,
        diversify=not args.no_diversify,
        randomize=args.random,
    )
    save_personas(args.out, data)
    print(json.dumps({
        "saved": str(args.out),
        "selection_mode": data.get("selection_mode"),
        "count": len(data["personas"]),
        "reference_date": data["reference_date"],
        "skipped_unclear_rows": data["skipped_unclear_rows"],
        "personas": [
            {
                "persona_id": p["persona_id"],
                "name": p["name"],
                "age": p["age"],
                "sex": p["sex"],
                "birth": p["birth"],
                "occupation": p["occupation"],
            }
            for p in data["personas"]
        ],
    }, ensure_ascii=False, indent=2))
    return 0


def _cmd_prepare_random(args: argparse.Namespace) -> int:
    ref_date = date.fromisoformat(args.reference_date)
    scenarios_doc, personas_doc = asyncio.run(
        prepare_random_run(
            args.scenarios_out,
            args.personas_out,
            count=args.count,
            personas_per_scenario=args.personas_per_scenario,
            max_scenarios=args.max_scenarios,
            cases_path=args.cases,
            case_ids=args.case_id,
            target_fields_path=args.target_fields,
            reference_date=ref_date,
            diversify_personas=not args.no_diversify,
        )
    )
    personas_by_id = {p["persona_id"]: p for p in personas_doc["personas"]}
    by_scn = personas_doc.get("by_training_scenario") or {}
    print(json.dumps({
        "scenarios_saved": str(args.scenarios_out),
        "personas_saved": str(args.personas_out),
        "target_fields_path": scenarios_doc.get("targetFieldsPath"),
        "selection_mode": personas_doc.get("selection_mode"),
        "total_scenarios": len(scenarios_doc["scenarios"]),
        "personas_per_scenario": args.personas_per_scenario,
        "total_personas": len(personas_doc["personas"]),
        "pairings": [
            {
                "training_scenario_id": s["training_scenario_id"],
                "caseId": s["caseId"],
                "caseType": s["caseType"],
                "persona": s["persona"],
                "target_pda": [f["name"] for f in s["structured_output"]["fields"]],
                "assigned_personas": [
                    {
                        "persona_id": pid,
                        "name": personas_by_id[pid]["name"],
                        "age": personas_by_id[pid]["age"],
                        "sex": personas_by_id[pid]["sex"],
                        "occupation": personas_by_id[pid]["occupation"],
                    }
                    for pid in by_scn.get(s["training_scenario_id"], [])
                ],
            }
            for s in scenarios_doc["scenarios"]
        ],
    }, ensure_ascii=False, indent=2))
    return 0


def _cmd_list_cases(args: argparse.Namespace) -> int:
    cases = load_cases(args.cases)
    if args.case_type:
        cases = [c for c in cases if c.get("caseType") == args.case_type]
    shown = cases[: args.limit] if args.limit and args.limit > 0 else cases
    print(json.dumps({
        "cases_path": str(args.cases),
        "total_matched": len(cases),
        "shown": len(shown),
        "cases": [
            {
                "id": c["id"],
                "caseType": c.get("caseType"),
                "impersonated": c.get("impersonated"),
                "pretext": c.get("pretext"),
            }
            for c in shown
        ],
    }, ensure_ascii=False, indent=2))
    return 0


def _cmd_add_scenarios(args: argparse.Namespace) -> int:
    doc = asyncio.run(
        add_training_scenarios(
            args.out,
            count=args.count,
            max_scenarios=args.max_scenarios,
            cases_path=args.cases,
            case_ids=args.case_id,
            target_fields_path=args.target_fields,
            replace_existing=args.replace,
        )
    )
    print(json.dumps({
        "saved": str(args.out),
        "source_cases_path": doc.get("sourceCasesPath"),
        "target_fields_path": doc.get("targetFieldsPath"),
        "total_scenarios": len(doc["scenarios"]),
        "scenarios": [
            {
                "training_scenario_id": s["training_scenario_id"],
                "caseId": s["caseId"],
                "caseType": s["caseType"],
                "persona": s["persona"],
                "birthUse": s["birthUse"],
                "target_pda": [f["name"] for f in s["structured_output"]["fields"]],
                "model": s["generation"].get("model"),
            }
            for s in doc["scenarios"]
        ],
    }, ensure_ascii=False, indent=2))
    return 0


def _cmd_build_yaml(args: argparse.Namespace) -> int:
    personas_doc = load_personas(args.personas)
    scenarios_doc = load_training_scenarios(args.training_scenarios)
    scenario_filter = set(args.scenario_id) if args.scenario_id else None
    yaml_doc = build_scenarios_yaml_doc(
        personas_doc,
        scenarios_doc,
        scenario_ids=scenario_filter,
    )
    save_scenarios_yaml(args.out, yaml_doc)
    print(json.dumps({
        "saved": str(args.out),
        "group_id": yaml_doc["id"],
        "scenario_combinations": len(yaml_doc["scenarios"]),
        "samples_x3_calls": len(yaml_doc["scenarios"]) * 3,
    }, ensure_ascii=False, indent=2))
    return 0


def _cmd_validate(args: argparse.Namespace) -> int:
    doc = load_scenarios_yaml(args.scenarios)
    print(json.dumps({
        "valid": True,
        "group_id": doc["id"],
        "scenario_combinations": len(doc["scenarios"]),
    }, ensure_ascii=False, indent=2))
    return 0


def _cmd_run(args: argparse.Namespace) -> int:
    # Strict preparation gate before dispatching anything to LiveKit Cloud.
    load_scenarios_yaml(args.scenarios)
    cmd = [
        "lk",
        "agent",
        "simulate",
        args.mode,
        "--yes",
        "--scenarios",
        str(args.scenarios.resolve()),
        "--samples",
        str(args.samples),
        "--concurrency",
        str(args.concurrency),
    ]
    if args.agent_name:
        cmd.extend(["--agent-name", args.agent_name])

    args.out_dir.mkdir(parents=True, exist_ok=True)
    log_proc: subprocess.Popen[str] | None = None
    tmp_log_path = args.out_dir / ".pending_agent_logs.txt"
    log_handle = None
    if not args.no_capture_logs:
        log_handle = tmp_log_path.open("w", encoding="utf-8")
        log_proc = subprocess.Popen(
            ["lk", "agent", "logs"],
            cwd=str(args.agent_dir.resolve()),
            stdout=log_handle,
            stderr=subprocess.STDOUT,
            text=True,
        )

    try:
        print("Running:", " ".join(cmd), file=sys.stderr)
        proc = subprocess.run(
            cmd,
            cwd=str(args.agent_dir.resolve()),
            text=True,
            capture_output=True,
            check=False,
        )
    finally:
        if log_proc is not None:
            # Allow a brief moment for final on_session_end tool summary logs to flush.
            try:
                log_proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                log_proc.terminate()
                try:
                    log_proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    log_proc.kill()
        if log_handle is not None:
            log_handle.close()

    combined = (proc.stdout or "") + "\n" + (proc.stderr or "")
    sys.stderr.write(combined)

    match = _RUN_ID_RE.search(combined)
    if not match:
        print("Could not extract LiveKit simulation run ID (SR_...) from output.", file=sys.stderr)
        return proc.returncode or 1

    run_id = match.group(1)
    run_dir = args.out_dir / run_id
    run_dir.mkdir(parents=True, exist_ok=True)

    # Preserve the exact scenarios.yaml / personas.json / training_scenarios.json snapshot used by this run.
    scenarios_src = args.scenarios.resolve()
    if scenarios_src.is_file():
        shutil.copy2(scenarios_src, run_dir / "scenarios.yaml")
        for sibling_name in ("personas.json", "training_scenarios.json"):
            sibling = scenarios_src.parent / sibling_name
            if sibling.is_file():
                shutil.copy2(sibling, run_dir / sibling_name)

    captured_logs_path: Path | None = None
    if tmp_log_path.exists():
        captured_logs_path = run_dir / "agent_logs.txt"
        tmp_log_path.replace(captured_logs_path)

    export_cmd = ["lk", "agent", "simulate", "export", run_id]
    export_proc = subprocess.run(
        export_cmd,
        cwd=str(args.agent_dir.resolve()),
        text=True,
        capture_output=True,
        check=False,
    )
    if export_proc.returncode != 0:
        sys.stderr.write(export_proc.stderr or "")
        return export_proc.returncode

    export_doc = extract_json_payload(export_proc.stdout)
    export_path = run_dir / "export.json"
    export_path.write_text(
        json.dumps(export_doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps({
        "run_id": run_id,
        "simulate_exit_code": proc.returncode,
        "export_path": str(export_path),
        "agent_logs_path": str(captured_logs_path) if captured_logs_path else None,
        "job_count": len((export_doc.get("run") or {}).get("jobs") or []),
    }, ensure_ascii=False, indent=2))
    return 0


def _cmd_export(args: argparse.Namespace) -> int:
    run_id = args.run_id
    run_dir = args.out_dir / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    export_proc = subprocess.run(
        ["lk", "agent", "simulate", "export", run_id],
        cwd=str(args.agent_dir.resolve()),
        text=True,
        capture_output=True,
        check=False,
    )
    if export_proc.returncode != 0:
        sys.stderr.write((export_proc.stdout or "") + (export_proc.stderr or ""))
        return export_proc.returncode
    export_doc = extract_json_payload(export_proc.stdout)
    export_path = run_dir / "export.json"
    export_path.write_text(
        json.dumps(export_doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps({
        "run_id": run_id,
        "export_path": str(export_path),
        "job_count": len((export_doc.get("run") or {}).get("jobs") or []),
    }, ensure_ascii=False, indent=2))
    return 0


def _cmd_evaluate(args: argparse.Namespace) -> int:
    export_doc = json.loads(args.export.read_text(encoding="utf-8"))
    scenarios_path = args.scenarios
    if scenarios_path is None:
        run_snapshot = args.export.parent / "scenarios.yaml"
        scenarios_path = run_snapshot if run_snapshot.exists() else DEFAULT_INPUTS_DIR / "scenarios.yaml"
    personas_path = args.personas
    if personas_path is None:
        run_snapshot = args.export.parent / "personas.json"
        personas_path = run_snapshot if run_snapshot.exists() else DEFAULT_INPUTS_DIR / "personas.json"
    scenarios_doc = load_scenarios_yaml(scenarios_path)
    personas_doc = load_personas(personas_path)
    tool_logs_path = args.tool_logs
    if tool_logs_path is None:
        candidate = args.export.parent / "agent_logs.txt"
        if candidate.exists():
            tool_logs_path = candidate
    tool_logs_text = tool_logs_path.read_text(encoding="utf-8") if tool_logs_path and tool_logs_path.exists() else ""
    run_id = str((export_doc.get("run") or export_doc).get("id") or args.export.stem)
    out_dir = args.out_dir or (args.export.parent / "evaluated" if args.export.parent.name == run_id else DEFAULT_OUTPUTS_DIR / run_id)

    summary = asyncio.run(
        evaluate_exported_run(
            export_doc,
            scenarios_yaml_doc=scenarios_doc,
            personas_doc=personas_doc,
            output_dir=out_dir,
            tool_logs_text=tool_logs_text,
            settings=simulation_settings(evaluation_model=args.model),
            concurrency=args.concurrency,
        )
    )
    print(json.dumps({
        "run_id": summary["run_id"],
        "output_dir": str(out_dir),
        "overall": summary["overall"],
    }, ensure_ascii=False, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="nemotron_sim",
        description="Nemotron-Personas-Korea voice-phishing training call simulation pipeline",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_personas = sub.add_parser("select-personas", help="Select personas from Nemotron-Personas-Korea")
    p_personas.add_argument("--count", type=int, default=DEFAULT_PERSONA_COUNT)
    p_personas.add_argument("--reference-date", default=DEFAULT_REFERENCE_DATE.isoformat())
    p_personas.add_argument("--no-diversify", action="store_true")
    p_personas.add_argument(
        "--random",
        action="store_true",
        help="Randomly sample personas from across Nemotron-Personas-Korea instead of fixed offset 0",
    )
    p_personas.add_argument("--out", type=Path, default=DEFAULT_INPUTS_DIR / "personas.json")
    p_personas.set_defaults(func=_cmd_select_personas)

    p_prep = sub.add_parser(
        "prepare-random",
        help="Extract random scenario -> random personas per scenario in an interleaved loop",
    )
    p_prep.add_argument("--cases", type=Path, default=DEFAULT_CASES_PATH)
    p_prep.add_argument(
        "--target-fields",
        type=Path,
        default=DEFAULT_TARGET_FIELDS_PATH,
        help="Allowed target PDA fields JSON path (default: backend/scenarios/target_fields.json)",
    )
    p_prep.add_argument(
        "--case-id",
        action="append",
        help="Specific case ID(s) from cases.json (repeatable; fresh random personas are still drawn per scenario)",
    )
    p_prep.add_argument("--count", type=int, default=1)
    p_prep.add_argument("--personas-per-scenario", type=int, default=DEFAULT_PERSONA_COUNT)
    p_prep.add_argument("--max-scenarios", type=int, default=MAX_TRAINING_SCENARIOS)
    p_prep.add_argument("--reference-date", default=DEFAULT_REFERENCE_DATE.isoformat())
    p_prep.add_argument("--no-diversify", action="store_true")
    p_prep.add_argument("--scenarios-out", type=Path, default=DEFAULT_INPUTS_DIR / "training_scenarios.json")
    p_prep.add_argument("--personas-out", type=Path, default=DEFAULT_INPUTS_DIR / "personas.json")
    p_prep.set_defaults(func=_cmd_prepare_random)

    p_cases = sub.add_parser("list-cases", help="List available real cases from backend/scenarios/cases.json")
    p_cases.add_argument("--cases", type=Path, default=DEFAULT_CASES_PATH)
    p_cases.add_argument("--case-type", default=None)
    p_cases.add_argument("--limit", type=int, default=20)
    p_cases.set_defaults(func=_cmd_list_cases)

    p_add = sub.add_parser(
        "add-scenarios",
        help="Extract cases from backend/scenarios/cases.json and generate common scenarios via ScenarioStore",
    )
    p_add.add_argument("--cases", type=Path, default=DEFAULT_CASES_PATH)
    p_add.add_argument(
        "--target-fields",
        type=Path,
        default=DEFAULT_TARGET_FIELDS_PATH,
        help="Allowed target PDA fields JSON path (default: backend/scenarios/target_fields.json)",
    )
    p_add.add_argument(
        "--case-id",
        action="append",
        help="Specific case ID(s) from cases.json to generate (repeatable, e.g. --case-id PHC-000003)",
    )
    p_add.add_argument("--count", type=int, default=1)
    p_add.add_argument(
        "--replace",
        action="store_true",
        help="Replace existing training_scenarios.json instead of appending",
    )
    p_add.add_argument("--max-scenarios", type=int, default=MAX_TRAINING_SCENARIOS)
    p_add.add_argument("--out", type=Path, default=DEFAULT_INPUTS_DIR / "training_scenarios.json")
    p_add.set_defaults(func=_cmd_add_scenarios)

    p_build = sub.add_parser("build-yaml", help="Build LiveKit scenarios.yaml for personas x scenarios")
    p_build.add_argument("--personas", type=Path, default=DEFAULT_INPUTS_DIR / "personas.json")
    p_build.add_argument(
        "--training-scenarios",
        type=Path,
        default=DEFAULT_INPUTS_DIR / "training_scenarios.json",
    )
    p_build.add_argument("--scenario-id", action="append", help="Optional filter for training_scenario_id")
    p_build.add_argument("--out", type=Path, default=DEFAULT_INPUTS_DIR / "scenarios.yaml")
    p_build.set_defaults(func=_cmd_build_yaml)

    p_val = sub.add_parser("validate", help="Validate scenarios.yaml preparation requirements")
    p_val.add_argument("--scenarios", type=Path, default=DEFAULT_INPUTS_DIR / "scenarios.yaml")
    p_val.set_defaults(func=_cmd_validate)

    p_run = sub.add_parser("run", help="Run LiveKit simulation and export run JSON")
    p_run.add_argument("--scenarios", type=Path, default=DEFAULT_INPUTS_DIR / "scenarios.yaml")
    p_run.add_argument("--mode", choices=("text", "audio"), default="text")
    p_run.add_argument("--samples", type=int, default=3)
    p_run.add_argument("--concurrency", type=int, default=3)
    p_run.add_argument("--agent-name", default=DEFAULT_AGENT_NAME)
    p_run.add_argument("--agent-dir", type=Path, default=DEFAULT_AGENT_DIR)
    p_run.add_argument("--out-dir", type=Path, default=DEFAULT_OUTPUTS_DIR / "runs")
    p_run.add_argument("--no-capture-logs", action="store_true")
    p_run.set_defaults(func=_cmd_run)

    p_export = sub.add_parser("export", help="Export a completed LiveKit simulation run by run ID")
    p_export.add_argument("run_id")
    p_export.add_argument("--agent-dir", type=Path, default=DEFAULT_AGENT_DIR)
    p_export.add_argument("--out-dir", type=Path, default=DEFAULT_OUTPUTS_DIR / "runs")
    p_export.set_defaults(func=_cmd_export)

    p_eval = sub.add_parser("evaluate", help="Evaluate an exported LiveKit simulation run")
    p_eval.add_argument("--export", type=Path, required=True)
    p_eval.add_argument("--scenarios", type=Path, default=None)
    p_eval.add_argument("--personas", type=Path, default=None)
    p_eval.add_argument("--tool-logs", type=Path, default=None)
    p_eval.add_argument("--out-dir", type=Path, default=None)
    p_eval.add_argument("--model", default=None, help=f"LiteLLM evaluation model (default: {DEFAULT_SIM_EVALUATION_MODEL})")
    p_eval.add_argument("--concurrency", type=int, default=4)
    p_eval.set_defaults(func=_cmd_evaluate)

    return parser


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except PreparationError as error:
        print(f"PreparationError: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
