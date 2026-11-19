import { useEffect, useRef, useState } from "react";
import { useNavigate, useSearchParams } from "react-router";
import Button from "../components/ui/Button.tsx";
import Modal from "../components/ui/Modal.tsx";
import TutorialIntro from "../components/training/TutorialIntro.tsx";
import ConsentSheet from "../components/training/ConsentSheet.tsx";
import TutorialHeader from "../components/training/TutorialHeader.tsx";
import TutorialScreen from "../components/training/TutorialScreen.tsx";
import TutorialGuide from "../components/training/TutorialGuide.tsx";
import IncomingCall from "../components/training/IncomingCall.tsx";
import InCall from "../components/training/InCall.tsx";
import guide from "../components/training/TutorialGuide.module.scss";
import { formatBirth } from "../lib/birth.ts";
import { useCallTimer } from "../hooks/useCallTimer.ts";
import { useRedFlagKeys } from "../hooks/useRedFlagKeys.ts";
import {
  loadAgeConfirmed,
  loadRandomCall,
  saveAgeConfirmed,
  saveProfile,
  saveProfileConsent,
  saveRandomCall,
  saveTutorialDone,
} from "../lib/settingsStorage.ts";
import {
  hasMicrophone,
  hasNotification,
  needsFullScreenSetting,
  openFullScreenIntentSettings,
  requestMicrophone,
  requestNotification,
} from "../lib/permissions.ts";
import { mockScenario } from "../mocks/scenario.ts";
import styles from "./TutorialPage.module.scss";

type Step =
  | "intro"
  | "start"
  | "incoming"
  | "incomingHint"
  | "callListen"
  | "callRedFlag"
  | "volume"
  | "wellDone"
  | "safety"
  | "profile"
  | "choice"
  | "fullScreen"
  | "completeOn"
  | "completeOff";

// 안심 화면 다음에 차례로 띄우는 권한 창
type PermissionAsk = "microphone" | "notification";

const ORDER: Step[] = [
  "intro",
  "start",
  "incoming",
  "incomingHint",
  "callListen",
  "callRedFlag",
  "volume",
  "wellDone",
  "safety",
  "profile",
  "choice",
];

// 화면 순서 번호. 진행바는 이 번호 ÷ 이 사용자가 보게 될 전체 화면 수로 찬다.
// 완료 화면은 항상 마지막 칸이라 번호 대신 전체 수를 쓴다.
const PROGRESS: Record<Step, number> = {
  intro: 0,
  start: 1,
  incoming: 2,
  incomingHint: 3,
  callListen: 4,
  callRedFlag: 5,
  volume: 6,
  wellDone: 7,
  safety: 8,
  profile: 9,
  choice: 10,
  fullScreen: 11,
  completeOn: 12,
  completeOff: 12,
};

// 잠시 보여준 뒤 다음 단계로 자동으로 넘어가는 화면
const AUTO_NEXT: Partial<Record<Step, { next: Step; ms: number }>> = {
  incoming: { next: "incomingHint", ms: 1500 },
  // 통화 음성에서 "지금 바로 안전계좌로…"가 14.6초에 시작한다.
  callListen: { next: "callRedFlag", ms: 14600 },
  callRedFlag: { next: "volume", ms: 4000 },
  wellDone: { next: "safety", ms: 2500 },
};

const PRESSED_MS = 600;

const safetyItems = [
  "실제 돈이 이동하지 않아요",
  "실제 문자나 기관의 연락이 아니에요",
  "원하면 언제든 훈련을 끝낼 수 있어요",
  "개인정보나 계좌번호는 말하지 않아도 돼요",
  "AI가 만든 가상의 목소리로 걸려 오는 전화예요",
];

const fullScreenSteps = [
  '"설정으로 이동" 버튼을 누르면 설정이 열려요',
  "표시된 스위치를 켜주세요",
];

function CheckCircle({ checked }: { checked: boolean }) {
  return checked ? (
    <span className={styles.safetyCheck}>
      <img src="/assets/icons/safety-check.svg" alt="" />
    </span>
  ) : (
    <span className={styles.emptyCheck} />
  );
}

// 처음 실행하면 인트로부터, 설정에서 다시 보면 2번(시작) 화면부터 7번(잘하셨어요)까지만 보여준다.
function TutorialPage() {
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const replay = searchParams.has("replay");
  const [step, setStep] = useState<Step>(replay ? "start" : "intro");
  // 1회 재생 WebP는 같은 주소로 다시 띄우면 처음부터 재생되지 않아서, 단계에 들어올 때마다 주소를 바꾼다.
  const [visit, setVisit] = useState({ step, count: 0 });
  if (visit.step !== step) setVisit({ step, count: visit.count + 1 });
  const [connectedAt, setConnectedAt] = useState<number | null>(null);
  const [pressed, setPressed] = useState(false);
  const [ageOpen, setAgeOpen] = useState(false);
  const [ageChecked, setAgeChecked] = useState(false);
  const [consentOpen, setConsentOpen] = useState(false);
  const [agreed, setAgreed] = useState(false);
  const [name, setName] = useState("");
  const [birth, setBirth] = useState("");
  const [permissionAsk, setPermissionAsk] = useState<PermissionAsk | null>(
    null,
  );
  // 전체 화면 알림이 이미 켜져 있으면 11번(설정 안내) 화면을 보지 않는다.
  const [fullScreenNeeded, setFullScreenNeeded] = useState(true);
  const seconds = useCallTimer(connectedAt);
  const audioRef = useRef<HTMLAudioElement>(null);

  useEffect(() => {
    if (replay) return;
    void needsFullScreenSetting().then(setFullScreenNeeded);
  }, [replay]);

  // 다시 보기: 1~7번 + 완료 = 8칸 / 처음: 11번을 볼 수도 있으면 12칸, 아니면 11칸
  const total = replay ? 8 : fullScreenNeeded ? 12 : 11;

  useEffect(() => {
    const auto = AUTO_NEXT[step];
    if (!auto) return;
    // 다시 보기는 소리 버튼 누르는 법까지만: 잘하셨어요 다음 바로 완료 화면
    const next =
      replay && step === "wellDone"
        ? loadRandomCall()
          ? "completeOn"
          : "completeOff"
        : auto.next;
    const timer = setTimeout(() => setStep(next), auto.ms);
    return () => clearTimeout(timer);
  }, [step, replay]);

  // 통화 화면(듣기·위험 신호)을 벗어나면 통화 음성을 멈춘다.
  useEffect(() => {
    if (step !== "callListen" && step !== "callRedFlag") audioRef.current?.pause();
  }, [step]);

  // 소리 버튼 두 개 누르기: 누른 그림을 잠깐 보여준 뒤 다음으로
  useEffect(() => {
    if (!pressed) return;
    const timer = setTimeout(() => {
      setPressed(false);
      setStep("wellDone");
    }, PRESSED_MS);
    return () => clearTimeout(timer);
  }, [pressed]);

  // 설정에서 전체 화면 알림을 켜고 앱으로 돌아오면 완료로 넘어간다.
  useEffect(() => {
    if (step !== "fullScreen") return;
    const handleVisibility = async () => {
      if (document.visibilityState !== "visible") return;
      if (!(await needsFullScreenSetting())) setStep("completeOn");
    };
    document.addEventListener("visibilitychange", handleVisibility);
    return () =>
      document.removeEventListener("visibilitychange", handleVisibility);
  }, [step]);

  const pressVolume = () => setPressed(true);
  useRedFlagKeys(step === "volume" && !pressed, pressVolume);

  const isComplete = step === "completeOn" || step === "completeOff";

  const back = () => {
    if (step === "start" && replay) {
      navigate(-1);
      return;
    }
    if (isComplete && replay) {
      setStep("volume");
      return;
    }
    if (isComplete || step === "fullScreen") {
      setStep("choice");
      return;
    }
    // 위험 신호 화면에서 듣기 화면으로 돌아가면 음성도 처음부터 다시 튼다.
    if (step === "callRedFlag" && audioRef.current) {
      audioRef.current.currentTime = 0;
      void audioRef.current.play().catch(() => {});
    }
    const previous =
      step === "incomingHint" ? "start" : ORDER[ORDER.indexOf(step) - 1];
    if (previous) setStep(previous);
  };

  // 휴대폰 앱은 누르지 않은 소리 재생을 막을 수 있어서, 받기 버튼을 누를 때 재생을 시작한다.
  const accept = () => {
    if (audioRef.current) {
      audioRef.current.currentTime = 0;
      void audioRef.current.play().catch(() => {});
    }
    setConnectedAt(Date.now());
    setStep("callListen");
  };

  // 시작 화면 버튼: 만 18세 이상 확인을 한 번도 안 했으면 확인 창부터 띄운다.
  const startTutorial = () => {
    if (loadAgeConfirmed()) setStep("start");
    else setAgeOpen(true);
  };

  const confirmAge = () => {
    saveAgeConfirmed();
    setAgeOpen(false);
    setStep("start");
  };

  const agree = () => {
    saveProfileConsent();
    setAgreed(true);
    setConsentOpen(false);
  };

  const canSubmitProfile = agreed && name.trim() !== "" && birth.length === 10;

  const submitProfile = () => {
    saveProfile({ name: name.trim(), birth });
    setStep("choice");
  };

  // 안심 화면 다음: 아직 없는 권한만 마이크 → 알림 순서로 묻는다. 거부해도 다음 단계로 간다.
  const askNotificationOrNext = async () => {
    if (await hasNotification()) {
      setPermissionAsk(null);
      setStep("profile");
    } else {
      setPermissionAsk("notification");
    }
  };

  const confirmSafety = async () => {
    if (await hasMicrophone()) await askNotificationOrNext();
    else setPermissionAsk("microphone");
  };

  const allowMicrophone = async () => {
    await requestMicrophone();
    await askNotificationOrNext();
  };

  const closeNotificationAsk = () => {
    setPermissionAsk(null);
    setStep("profile");
  };

  const allowNotification = async () => {
    await requestNotification();
    closeNotificationAsk();
  };

  // 네: 잠금화면에 전화 화면을 띄우는 전체 화면 알림이 꺼져 있으면 설정 안내로 간다.
  const choose = async (randomCall: boolean) => {
    saveRandomCall(randomCall);
    if (!randomCall) setStep("completeOff");
    else if (await needsFullScreenSetting()) setStep("fullScreen");
    else setStep("completeOn");
  };

  const finish = () => {
    saveTutorialDone();
    navigate("/", { replace: true });
  };

  const header = step !== "intro" && (
    <TutorialHeader progress={isComplete ? total : PROGRESS[step]} total={total} onBack={back} />
  );

  const callerProps = {
    callerName: mockScenario.callerName,
    callerNumber: mockScenario.callerNumber,
  };

  return (
    <div className={styles.tutorial}>
      {header}
      <audio ref={audioRef} src="/assets/audio/tutorial-call.mp3" preload="auto" />

      {step === "intro" && <TutorialIntro onStart={startTutorial} />}

      {ageOpen && (
        <Modal
          title={
            <>
              만 <em>18세 이상</em>이신가요?
            </>
          }
          description="AI 훈련은 만 18세 이상만 이용할 수 있어요"
          actions={
            <Button
              size="medium"
              className={styles.ageButton}
              disabled={!ageChecked}
              onClick={confirmAge}
            >
              확인
            </Button>
          }
        >
          <button
            type="button"
            role="checkbox"
            aria-checked={ageChecked}
            className={styles.ageCheck}
            onClick={() => setAgeChecked(!ageChecked)}
          >
            <CheckCircle checked={ageChecked} />만 18세 이상입니다
          </button>
        </Modal>
      )}

      {step === "start" && (
        <TutorialScreen
          titleTop={330}
          title={
            <>
              보이스피싱 훈련 전,
              <br />
              <em>1분 안에</em>
              <br />
              훈련 방법을 익혀봐요!
            </>
          }
          sub="실제 전화처럼 한 번 연습해 볼게요"
          subClassName={styles.muted}
          footer={
            <Button onClick={() => setStep("incoming")}>
              훈련 방법 익히기 시작
            </Button>
          }
        />
      )}

      {(step === "incoming" || step === "incomingHint") && (
        <>
          <IncomingCall
            status=""
            {...callerProps}
            onAccept={accept}
            onDecline={() => {}}
          />
          {step === "incomingHint" && (
            <TutorialGuide top={340} highlightAccept>
              <p className={guide.text}>
                전화가 온 것 같은데
                <br />
                <em>받아볼까요?</em>
              </p>
            </TutorialGuide>
          )}
        </>
      )}

      {(step === "callListen" || step === "callRedFlag") && (
        <>
          <InCall
            {...callerProps}
            seconds={seconds}
            redFlagCount={0}
            showStatus={false}
            onEnd={() => {}}
          />
          {step === "callListen" ? (
            <TutorialGuide top={300}>
              <img
                className={guide.icon}
                src="/assets/icons/result-speaker.svg"
                alt=""
              />
              <p className={guide.text}>
                뭐라고 하는지
                <br />
                <em>들어볼까요?</em>
              </p>
              <p className={styles.audioSource}>
                금융감독원에 신고된 실제 사례를
                <br />
                바탕으로 AI 목소리로 만들었어요
              </p>
            </TutorialGuide>
          ) : (
            <TutorialGuide top={280}>
              <p className={guide.quote}>
                {'"지금 바로 안전계좌로\n돈을 입금하셔야 합니다"'}
              </p>
              <p className={guide.text}>
                돈을 입금하라니!
                <br />
                <em>보이스피싱범 같아요!</em>
              </p>
            </TutorialGuide>
          )}
        </>
      )}

      {step === "volume" && (
        <TutorialScreen
          titleTop={230}
          title={
            <>
              보이스피싱범 같을 땐
              <br />
              <em>소리 버튼 두 개</em>를
              <br />
              <em>한 번에</em> 눌러 주세요!
            </>
          }
        >
          {/* 키보드 A+D가 소리 버튼 두 개 역할. 키보드가 없을 때를 위해 그림을 눌러도 넘어간다. */}
          <div
            className={styles.volume}
            onClick={pressVolume}
            role="img"
            aria-label="휴대폰 옆 소리 버튼 두 개를 함께 누르는 손"
          >
            {pressed ? (
              <img src="/assets/images/volume-press-pressed.webp" alt="" />
            ) : (
              <picture>
                <source
                  media="(prefers-reduced-motion: reduce)"
                  srcSet="/assets/images/volume-press-still.webp"
                />
                <img src="/assets/images/volume-press.webp" alt="" />
              </picture>
            )}
          </div>
        </TutorialScreen>
      )}

      {step === "wellDone" && (
        <TutorialScreen
          titleTop={280}
          title={<em className={styles.wellDoneTitle}>잘하셨어요!</em>}
          sub={"훈련에서도 수상한 문장이 들리면\n똑같이 눌러 주세요"}
          subClassName={styles.wellDoneSub}
        >
          <picture className={styles.picture}>
            <source
              media="(prefers-reduced-motion: reduce)"
              srcSet="/assets/images/check-badge-still.webp"
            />
            <img
              className={styles.check}
              src={`/assets/images/check-badge.webp?play=${visit.count}`}
              alt=""
            />
          </picture>
        </TutorialScreen>
      )}

      {step === "safety" && (
        <TutorialScreen
          titleTop={170}
          title={
            <>
              훈련용 전화는
              <br />
              <em>안심하고 받으세요</em>
            </>
          }
          footer={<Button onClick={confirmSafety}>확인했어요</Button>}
        >
          <ul className={styles.safetyList}>
            {safetyItems.map((item) => (
              <li key={item} className={styles.safetyItem}>
                <span className={styles.safetyCheck}>
                  <img src="/assets/icons/safety-check.svg" alt="" />
                </span>
                {item}
              </li>
            ))}
          </ul>
        </TutorialScreen>
      )}

      {permissionAsk === "microphone" && (
        <Modal
          title={
            <>
              <em>마이크</em>를 허용해주세요
            </>
          }
          description="훈련 전화에서 직접 대답할 때만 써요"
          actions={
            <>
              <Button
                variant="secondary"
                size="medium"
                className={styles.permissionButton}
                onClick={askNotificationOrNext}
              >
                건너뛰기
              </Button>
              <Button
                size="medium"
                className={`${styles.permissionButton} ${styles.permissionButtonPrimary}`}
                onClick={allowMicrophone}
              >
                허용하기
              </Button>
            </>
          }
        />
      )}

      {permissionAsk === "notification" && (
        <Modal
          title={
            <>
              <em>알림</em>을 허용해주세요
            </>
          }
          description="잊지 않고 훈련하실 수 있게 알려드릴게요"
          actions={
            <>
              <Button
                variant="secondary"
                size="medium"
                className={styles.permissionButton}
                onClick={closeNotificationAsk}
              >
                건너뛰기
              </Button>
              <Button
                size="medium"
                className={`${styles.permissionButton} ${styles.permissionButtonPrimary}`}
                onClick={allowNotification}
              >
                허용하기
              </Button>
            </>
          }
        />
      )}

      {step === "profile" && (
        <TutorialScreen
          titleTop={187}
          title={
            <>
              더 실감 나는 훈련을 위해
              <br />
              <em>이름과 생년월일</em>을
              <br />
              알려주세요
            </>
          }
          footer={
            <div className={styles.pair}>
              <Button
                variant="secondary"
                className={styles.pairButton}
                onClick={() => setStep("choice")}
              >
                건너뛰기
              </Button>
              <Button
                className={styles.pairButton}
                disabled={!canSubmitProfile}
                onClick={submitProfile}
              >
                다음
              </Button>
            </div>
          }
        >
          <div className={styles.profile}>
            <button
              type="button"
              className={styles.consentRow}
              onClick={() => setConsentOpen(true)}
            >
              <CheckCircle checked={agreed} />
              <span className={styles.consentText}>
                [선택] 개인정보 수집·이용 동의
              </span>
              <span className={styles.consentRead}>읽기</span>
            </button>

            <label className={styles.field}>
              <span className={styles.fieldLabel}>이름</span>
              {agreed ? (
                <input
                  className={styles.input}
                  value={name}
                  onChange={(event) => setName(event.target.value)}
                  placeholder="예: 홍길동"
                  autoComplete="name"
                />
              ) : (
                <button
                  type="button"
                  className={styles.lockedInput}
                  onClick={() => setConsentOpen(true)}
                >
                  예: 홍길동
                </button>
              )}
            </label>

            <label className={styles.field}>
              <span className={styles.fieldLabel}>생년월일</span>
              {agreed ? (
                <input
                  className={styles.input}
                  value={birth}
                  onChange={(event) =>
                    setBirth(formatBirth(event.target.value))
                  }
                  placeholder="예: 1965.03.12"
                  inputMode="numeric"
                  autoComplete="bday"
                />
              ) : (
                <button
                  type="button"
                  className={styles.lockedInput}
                  onClick={() => setConsentOpen(true)}
                >
                  예: 1965.03.12
                </button>
              )}
            </label>
          </div>
        </TutorialScreen>
      )}

      {consentOpen && (
        <ConsentSheet onAgree={agree} onClose={() => setConsentOpen(false)} />
      )}

      {step === "choice" && (
        <TutorialScreen
          titleTop={280}
          title={
            <>
              실제와 같은 훈련을 위해
              <br />
              <em>언제든지 전화</em>가{" "}
              <span className={styles.noWrap}>오게 할까요?</span>
            </>
          }
          sub="나중에 홈에서 언제든 바꿀 수 있어요"
        >
          <div className={styles.choices}>
            <Button className={styles.yes} onClick={() => choose(true)}>
              네, 유사하게 훈련할래요!
            </Button>
            <button
              type="button"
              className={styles.no}
              onClick={() => choose(false)}
            >
              아니요, 이대로도 충분해요
            </button>
          </div>
        </TutorialScreen>
      )}

      {step === "fullScreen" && (
        <TutorialScreen
          titleTop={205}
          title={
            <>
              잠금화면에도
              <br />
              <em>전화 화면</em>이 뜨게 해주세요
            </>
          }
          sub="이 설정은 앱 설정에서만 켤 수 있어요"
          subClassName={styles.muted}
          footer={
            <div className={styles.pair}>
              <Button
                variant="secondary"
                className={styles.pairButton}
                onClick={() => setStep("completeOn")}
              >
                건너뛰기
              </Button>
              <Button
                className={styles.pairButton}
                onClick={() => void openFullScreenIntentSettings()}
              >
                설정으로 이동
              </Button>
            </div>
          }
        >
          <ol className={`${styles.safetyList} ${styles.stepList}`}>
            {fullScreenSteps.map((item, index) => (
              <li key={item} className={styles.safetyItem}>
                <span className={styles.stepNumber}>{index + 1}</span>
                {item}
              </li>
            ))}
          </ol>
          <div className={styles.settingPreview} aria-hidden="true">
            전체 화면 알림 허용
            <span className={styles.switchOff} />
          </div>
          <p className={styles.previewCaption}>설정에서 이 스위치를 켜주세요</p>
        </TutorialScreen>
      )}

      {isComplete && (
        <TutorialScreen
          titleTop={240}
          title={
            <>
              훈련 방법을
              <br />
              <em>전부 익혔어요!</em>
            </>
          }
          sub={
            step === "completeOn"
              ? "이제부터 아무 때나 훈련 전화가 와요"
              : "홈 화면에서 언제든 훈련할 수 있어요"
          }
          subClassName={
            step === "completeOff"
              ? `${styles.completeSub} ${styles.muted}`
              : styles.completeSub
          }
          footer={<Button onClick={finish}>홈으로</Button>}
        >
          <picture className={styles.picture}>
            <source
              media="(prefers-reduced-motion: reduce)"
              srcSet="/assets/images/stop-call-still.webp"
            />
            <img
              className={styles.stopCall}
              src={`/assets/images/stop-call.webp?play=${visit.count}`}
              alt=""
            />
          </picture>
        </TutorialScreen>
      )}
    </div>
  );
}

export default TutorialPage;
