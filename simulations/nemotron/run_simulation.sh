#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
BACKEND_DIR="${REPO_ROOT}/backend"
PYTHON_BIN="${BACKEND_DIR}/.venv/bin/python"

PERSONAS_FILE="${SCRIPT_DIR}/personas.json"
SCENARIOS_FILE="${SCRIPT_DIR}/training_scenarios.json"
YAML_FILE="${SCRIPT_DIR}/scenarios.yaml"
CASES_FILE="${BACKEND_DIR}/scenarios/cases.json"
TARGET_FIELDS_FILE="${BACKEND_DIR}/scenarios/target_fields.json"

SCENARIO_COUNT=1
CONCURRENCY=3
REPEATS=3
PERSONAS_PER_SCENARIO=6
MODE="text"
AGENT_NAME="assistant-capstone-2026"
EVAL_CONCURRENCY=4
EVAL_MODEL="${NEMOTRON_EVAL_MODEL:-chatgpt/gpt-6-luna}"
REUSE=0
SKIP_EVAL=0
DRY_RUN=0
CASE_IDS=()
POSITIONAL=()

usage() {
  cat <<'EOF'
Usage:
  run_simulation.sh [SCENARIO_COUNT] [PERSONAS_PER_SCENARIO] [REPEATS]
  run_simulation.sh [options]

Positional Arguments:
  SCENARIO_COUNT             테스트할 시나리오 수 (기본값: 1, 최대: 10)
  PERSONAS_PER_SCENARIO      시나리오당 새로 랜덤 추출할 Nemotron 페르소나 수 (기본값: 6)
  REPEATS                    조합별 반복 횟수 (기본값: 3)

Options:
  -n, --scenarios <N>        테스트할 시나리오 수 (기본값: 1, 최대: 10; 매 실행마다 시나리오 1개 랜덤 추출 → 페르소나 랜덤 추출 반복)
  -p, --personas, --personas-per-scenario <K>  시나리오당 새로 랜덤 추출할 Nemotron 페르소나 수 (기본값: 6)
  -r, --repeats, --samples <R>  조합별 반복 횟수 (기본값: 3)
  -c, --concurrency <C>      LiveKit 시뮬레이션 동시 실행 수 (기본값: 3; LiveKit Cloud 제한 5개 미만 유지)
  --cases <PATH>             사례 JSON 경로 (기본값: backend/scenarios/cases.json)
  --target-fields <PATH>     허용 수집 PDA 항목 JSON 경로 (기본값: backend/scenarios/target_fields.json)
  --case-id <ID>             특정 caseId 지정 (여러 번 사용 가능; 페르소나는 시나리오마다 새로 랜덤 추출)
  --reuse                    매번 새로 추출하지 않고 기존 training_scenarios.json과 personas.json을 재사용
  --replace                  (기본 동작) 매 실행마다 시나리오와 시나리오별 페르소나를 새로 랜덤 추출
  --mode <text|audio>        시뮬레이션 모드 (기본값: text)
  --agent-name <NAME>        LiveKit 에이전트 이름 (기본값: assistant-capstone-2026)
  --eval-model <MODEL>       평가 LiteLLM 모델 (기본값: chatgpt/gpt-6-luna)
  --eval-concurrency <E>     평가 단계 동시 실행 수 (기본값: 4)
  --skip-eval                시뮬레이션 후 5개 지표 평가 생략
  --dry-run                  시나리오/페르소나 준비 및 로그 출력·YAML 검증까지만 실행
  -h, --help                 도움말 출력

Examples:
  ./simulations/nemotron/run_simulation.sh 1 6 3
  ./simulations/nemotron/run_simulation.sh 2 6 3 -c 3
  ./simulations/nemotron/run_simulation.sh 2 3 3 -c 2
  ./simulations/nemotron/run_simulation.sh --scenarios 3 --personas 6 --repeats 3 --concurrency 3
  ./simulations/nemotron/run_simulation.sh 3 6 3 --reuse
  ./simulations/nemotron/run_simulation.sh --case-id PHC-000003 -p 6 -r 3 -c 3
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    -n|--scenarios|--scenario-count)
      SCENARIO_COUNT="${2:?missing value for $1}"
      shift 2
      ;;
    -p|--personas|--personas-per-scenario)
      PERSONAS_PER_SCENARIO="${2:?missing value for $1}"
      shift 2
      ;;
    -c|--concurrency)
      CONCURRENCY="${2:?missing value for $1}"
      shift 2
      ;;
    -r|--repeats|--samples)
      REPEATS="${2:?missing value for $1}"
      shift 2
      ;;
    --cases)
      CASES_FILE="${2:?missing value for $1}"
      shift 2
      ;;
    --target-fields)
      TARGET_FIELDS_FILE="${2:?missing value for $1}"
      shift 2
      ;;
    --case-id)
      CASE_IDS+=("${2:?missing value for $1}")
      shift 2
      ;;
    --reuse)
      REUSE=1
      shift
      ;;
    --replace)
      REUSE=0
      shift
      ;;
    --mode)
      MODE="${2:?missing value for $1}"
      shift 2
      ;;
    --agent-name)
      AGENT_NAME="${2:?missing value for $1}"
      shift 2
      ;;
    --eval-model)
      EVAL_MODEL="${2:?missing value for $1}"
      shift 2
      ;;
    --eval-concurrency)
      EVAL_CONCURRENCY="${2:?missing value for $1}"
      shift 2
      ;;
    --skip-eval)
      SKIP_EVAL=1
      shift
      ;;
    --dry-run)
      DRY_RUN=1
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    --)
      shift
      while [[ $# -gt 0 ]]; do
        POSITIONAL+=("$1")
        shift
      done
      ;;
    -*)
      echo "[ERROR] Unknown option: $1" >&2
      usage >&2
      exit 2
      ;;
    *)
      POSITIONAL+=("$1")
      shift
      ;;
  esac
done

if [[ ${#POSITIONAL[@]} -ge 1 ]]; then
  SCENARIO_COUNT="${POSITIONAL[0]}"
fi
if [[ ${#POSITIONAL[@]} -ge 2 ]]; then
  PERSONAS_PER_SCENARIO="${POSITIONAL[1]}"
fi
if [[ ${#POSITIONAL[@]} -ge 3 ]]; then
  REPEATS="${POSITIONAL[2]}"
fi
if [[ ${#POSITIONAL[@]} -gt 3 ]]; then
  echo "[ERROR] Too many positional arguments (expected at most 3: SCENARIO_COUNT PERSONAS_PER_SCENARIO REPEATS)" >&2
  exit 2
fi

if [[ ${#CASE_IDS[@]} -gt 0 ]]; then
  SCENARIO_COUNT="${#CASE_IDS[@]}"
fi

is_positive_int() {
  [[ "$1" =~ ^[1-9][0-9]*$ ]]
}

if ! is_positive_int "${SCENARIO_COUNT}" || [[ "${SCENARIO_COUNT}" -gt 10 ]]; then
  echo "[ERROR] 시나리오 수는 1~10 사이의 정수여야 합니다: ${SCENARIO_COUNT}" >&2
  exit 2
fi
if ! is_positive_int "${PERSONAS_PER_SCENARIO}"; then
  echo "[ERROR] 시나리오당 페르소나 수는 1 이상의 정수여야 합니다: ${PERSONAS_PER_SCENARIO}" >&2
  exit 2
fi
if ! is_positive_int "${CONCURRENCY}"; then
  echo "[ERROR] concurrency는 1 이상의 정수여야 합니다: ${CONCURRENCY}" >&2
  exit 2
fi
if ! is_positive_int "${REPEATS}"; then
  echo "[ERROR] 반복 횟수는 1 이상의 정수여야 합니다: ${REPEATS}" >&2
  exit 2
fi
if [[ ! -x "${PYTHON_BIN}" ]]; then
  echo "[ERROR] Backend virtualenv Python을 찾을 수 없습니다: ${PYTHON_BIN}" >&2
  exit 1
fi

if [[ "${CASES_FILE}" != /* ]]; then
  CASES_FILE="$(cd "$(dirname "${CASES_FILE}")" && pwd)/$(basename "${CASES_FILE}")"
fi
if [[ "${TARGET_FIELDS_FILE}" != /* ]]; then
  TARGET_FIELDS_FILE="$(cd "$(dirname "${TARGET_FIELDS_FILE}")" && pwd)/$(basename "${TARGET_FIELDS_FILE}")"
fi

log() {
  printf '[%s] %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*"
}

cd "${BACKEND_DIR}"

# 1~2) 시나리오 & 페르소나 준비
# 기본 동작(REUSE=0): 시나리오 1개 랜덤 추출 → Nemotron 페르소나 K명 랜덤 추출을 시나리오 수만큼 반복
if [[ "${REUSE}" -eq 0 ]]; then
  PREP_CMD=(
    "${PYTHON_BIN}" -m nemotron_sim prepare-random
    --cases "${CASES_FILE}"
    --target-fields "${TARGET_FIELDS_FILE}"
    --count "${SCENARIO_COUNT}"
    --personas-per-scenario "${PERSONAS_PER_SCENARIO}"
    --scenarios-out "${SCENARIOS_FILE}"
    --personas-out "${PERSONAS_FILE}"
  )
  if [[ ${#CASE_IDS[@]} -gt 0 ]]; then
    for cid in "${CASE_IDS[@]}"; do
      PREP_CMD+=(--case-id "${cid}")
    done
    log "지정된 caseId(${CASE_IDS[*]})별로 시나리오 생성 → 페르소나 ${PERSONAS_PER_SCENARIO}명 랜덤 추출을 진행합니다..."
  else
    log "시나리오 ${SCENARIO_COUNT}개 각각에 대해 (시나리오 랜덤 추출 → Nemotron 페르소나 ${PERSONAS_PER_SCENARIO}명 랜덤 추출)을 진행합니다..."
  fi
  "${PREP_CMD[@]}"
else
  if [[ ! -f "${PERSONAS_FILE}" ]]; then
    log "페르소나 파일이 없어 Nemotron-Personas-Korea에서 ${PERSONAS_PER_SCENARIO}명을 랜덤 선택합니다..."
    "${PYTHON_BIN}" -m nemotron_sim select-personas --count "${PERSONAS_PER_SCENARIO}" --random --out "${PERSONAS_FILE}"
  fi

  EXISTING_COUNT=0
  if [[ -f "${SCENARIOS_FILE}" ]]; then
    EXISTING_COUNT="$("${PYTHON_BIN}" -c "import json, sys; print(len(json.load(open(sys.argv[1])).get('scenarios') or []))" "${SCENARIOS_FILE}")"
  fi

  if [[ ${#CASE_IDS[@]} -gt 0 ]]; then
    ADD_CMD=("${PYTHON_BIN}" -m nemotron_sim add-scenarios --cases "${CASES_FILE}" --target-fields "${TARGET_FIELDS_FILE}" --out "${SCENARIOS_FILE}")
    for cid in "${CASE_IDS[@]}"; do
      ADD_CMD+=(--case-id "${cid}")
    done
    log "지정된 caseId(${CASE_IDS[*]})로 시나리오를 추가 생성합니다(--reuse)..."
    "${ADD_CMD[@]}"
  elif [[ "${EXISTING_COUNT}" -lt "${SCENARIO_COUNT}" ]]; then
    NEEDED=$((SCENARIO_COUNT - EXISTING_COUNT))
    log "기존 시나리오 ${EXISTING_COUNT}개 → ${SCENARIO_COUNT}개 필요(--reuse). ${CASES_FILE}에서 ${NEEDED}개를 추가 랜덤 추출합니다..."
    "${PYTHON_BIN}" -m nemotron_sim add-scenarios \
      --cases "${CASES_FILE}" \
      --target-fields "${TARGET_FIELDS_FILE}" \
      --count "${NEEDED}" \
      --out "${SCENARIOS_FILE}"
  else
    log "기존 시나리오 ${EXISTING_COUNT}개 중 상위 ${SCENARIO_COUNT}개와 기존 페르소나를 재사용합니다(--reuse)..."
  fi
fi

# 3) 이번 실행에 사용할 시나리오 ID 목록 추출 (최근 지정 caseId 또는 상위 SCENARIO_COUNT개)
SELECTED_SCENARIO_IDS=()
while IFS= read -r sid; do
  [[ -n "${sid}" ]] && SELECTED_SCENARIO_IDS+=("${sid}")
done < <("${PYTHON_BIN}" - "${SCENARIOS_FILE}" "${SCENARIO_COUNT}" "${#CASE_IDS[@]}" <<'PY'
import json, sys
doc = json.load(open(sys.argv[1], encoding="utf-8"))
count = int(sys.argv[2])
explicit_count = int(sys.argv[3])
scenarios = doc.get("scenarios") or []
selected = scenarios[-explicit_count:] if explicit_count > 0 else scenarios[:count]
for item in selected:
    print(item.get("training_scenario_id") or item.get("scenarioId"))
PY
)

if [[ ${#SELECTED_SCENARIO_IDS[@]} -ne "${SCENARIO_COUNT}" ]]; then
  echo "[ERROR] 선택된 시나리오 수(${#SELECTED_SCENARIO_IDS[@]})가 요청(${SCENARIO_COUNT})과 다릅니다." >&2
  exit 1
fi

# 4) scenarios.yaml 생성 및 검증
BUILD_CMD=(
  "${PYTHON_BIN}" -m nemotron_sim build-yaml
  --personas "${PERSONAS_FILE}"
  --training-scenarios "${SCENARIOS_FILE}"
  --out "${YAML_FILE}"
)
for sid in "${SELECTED_SCENARIO_IDS[@]}"; do
  BUILD_CMD+=(--scenario-id "${sid}")
done

"${BUILD_CMD[@]}" >/dev/null
"${PYTHON_BIN}" -m nemotron_sim validate --scenarios "${YAML_FILE}" >/dev/null

# 5) 선택된 시나리오 ID 및 페르소나 ID 로그 출력
log "================ Nemotron 시뮬레이션 실행 설정 ================"
"${PYTHON_BIN}" - "${SCENARIOS_FILE}" "${PERSONAS_FILE}" "${YAML_FILE}" "${CONCURRENCY}" "${REPEATS}" "${MODE}" "${AGENT_NAME}" "${SELECTED_SCENARIO_IDS[@]}" <<'PY'
import json, sys, yaml

scenarios_doc = json.load(open(sys.argv[1], encoding="utf-8"))
personas_doc = json.load(open(sys.argv[2], encoding="utf-8"))
yaml_doc = yaml.safe_load(open(sys.argv[3], encoding="utf-8"))
concurrency = int(sys.argv[4])
repeats = int(sys.argv[5])
mode = sys.argv[6]
agent_name = sys.argv[7]

scenarios_by_id = {
    (s.get("training_scenario_id") or s.get("scenarioId")): s
    for s in (scenarios_doc.get("scenarios") or [])
}
ordered_scenarios = [scenarios_by_id[sid] for sid in sys.argv[8:] if sid in scenarios_by_id]
personas = personas_doc.get("personas") or []
personas_by_id = {p["persona_id"]: p for p in personas}
by_scn = personas_doc.get("by_training_scenario") or {}
combos = yaml_doc.get("scenarios") or []

print(f"모드: {mode} | 에이전트: {agent_name} | 페르소나 추출: {personas_doc.get('selection_mode', 'fixed')}")
print(
    f"규모: 시나리오 {len(ordered_scenarios)}개 / 총 조합 {len(combos)}개 × 반복 {repeats}회 "
    f"= 총 {len(combos) * repeats}통 (concurrency={concurrency})"
)
print("")
print("[시나리오별 매칭된 랜덤 페르소나]")
for idx, s in enumerate(ordered_scenarios, start=1):
    sid = s.get("training_scenario_id") or s.get("scenarioId")
    fields = [f["name"] for f in (s.get("structured_output") or {}).get("fields") or []]
    print(
        f"  {idx}. {sid} | caseId={s.get('caseId')} | type={s.get('caseType')} "
        f"| persona={s.get('persona')} | target_pda={','.join(fields)}"
    )
    assigned = [personas_by_id[pid] for pid in by_scn[sid] if pid in personas_by_id] if sid in by_scn else personas
    for p in assigned:
        print(
            f"     - {p['persona_id']} ({p['name']}, {p['age']}세 {p['sex']}, {p['birth']}, {p['occupation']})"
        )

print("")
print("[LiveKit 시나리오 조합 ID]")
for entry in combos:
    ud = entry.get("userdata") or {}
    print(
        f"  - {entry['id']} => {ud.get('training_scenario_id')} × {ud.get('persona_id')} ({entry.get('label')})"
    )
PY
log "==============================================================="

if [[ "${DRY_RUN}" -eq 1 ]]; then
  log "--dry-run 모드이므로 여기서 종료합니다. (YAML: ${YAML_FILE})"
  exit 0
fi

# 6) LiveKit 시뮬레이션 실행 + export + agent logs 캡처
RUN_OUT_FILE="$(mktemp)"
trap 'rm -f "${RUN_OUT_FILE}"' EXIT

log "LiveKit 시뮬레이션 시작..."
"${PYTHON_BIN}" -m nemotron_sim run \
  --scenarios "${YAML_FILE}" \
  --mode "${MODE}" \
  --samples "${REPEATS}" \
  --concurrency "${CONCURRENCY}" \
  --agent-name "${AGENT_NAME}" | tee "${RUN_OUT_FILE}"

RUN_ID="$("${PYTHON_BIN}" -c "import json, sys; print(json.load(open(sys.argv[1]))['run_id'])" "${RUN_OUT_FILE}")"
EXPORT_PATH="$("${PYTHON_BIN}" -c "import json, sys; print(json.load(open(sys.argv[1]))['export_path'])" "${RUN_OUT_FILE}")"
AGENT_LOGS_PATH="$("${PYTHON_BIN}" -c "import json, sys; print(json.load(open(sys.argv[1])).get('agent_logs_path') or '')" "${RUN_OUT_FILE}")"

log "시뮬레이션 완료: run_id=${RUN_ID}"
log "Export JSON: ${EXPORT_PATH}"
if [[ -n "${AGENT_LOGS_PATH}" ]]; then
  log "Agent Logs:  ${AGENT_LOGS_PATH}"
fi

# 7) 5개 지표 평가 실행
if [[ "${SKIP_EVAL}" -eq 0 ]]; then
  log "5개 지표 평가 시작 (model=${EVAL_MODEL}, concurrency=${EVAL_CONCURRENCY})..."
  EVAL_CMD=(
    "${PYTHON_BIN}" -m nemotron_sim evaluate
    --export "${EXPORT_PATH}"
    --scenarios "${YAML_FILE}"
    --personas "${PERSONAS_FILE}"
    --model "${EVAL_MODEL}"
    --concurrency "${EVAL_CONCURRENCY}"
  )
  if [[ -n "${AGENT_LOGS_PATH}" && -f "${AGENT_LOGS_PATH}" ]]; then
    EVAL_CMD+=(--tool-logs "${AGENT_LOGS_PATH}")
  fi
  "${EVAL_CMD[@]}"
  EVAL_DIR="$(dirname "${EXPORT_PATH}")/evaluated"
  log "평가 완료: ${EVAL_DIR}/report.md"
  log "요약 JSON: ${EVAL_DIR}/summary.json"
fi
