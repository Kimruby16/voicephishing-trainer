import Button from '../ui/Button.tsx'
import styles from './ConsentSheet.module.scss'

type ConsentSheetProps = {
  // 없으면 이미 동의한 사람이 다시 보는 보기 전용: 동의 버튼 대신 닫기만 보여준다.
  onAgree?: () => void
  onClose: () => void
}

// 이름·생년월일, 통화에서 알아낸 정보 [선택] 수집·이용 동의서. 흰 바탕 계약서 모양으로 아래에서 올라온다.
// 문구와 근거: etc/additional-development/personal-info/consent-screen.md
function ConsentSheet({ onAgree, onClose }: ConsentSheetProps) {
  return (
    <div className={styles.dim}>
      <div className={styles.sheet} role="dialog" aria-modal="true" aria-labelledby="consent-title">
        <div className={styles.header}>
          <div className={styles.heading}>
            <span className={styles.tag}>선택</span>
            <h2 id="consent-title" className={styles.title}>
              개인정보 수집·이용 동의서
            </h2>
          </div>
          <button type="button" className={styles.close} onClick={onClose} aria-label="닫기">
            <svg viewBox="0 0 18 18" fill="none" aria-hidden="true">
              <path d="m2 2 14 14M16 2 2 16" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" />
            </svg>
          </button>
        </div>

        <div className={styles.body}>
          <p className={styles.lead}>
            더 실감 나는 훈련을 위해 아래와 같이 개인정보를 수집·이용하고자 합니다. 내용을 읽고 동의 여부를
            결정해 주세요.
          </p>
          <table className={styles.table}>
            <tbody>
              <tr>
                <th scope="row">수집 항목</th>
                <td className={styles.strong}>
                  이름, 생년월일, 훈련 통화에서 상대방이 알아낸 정보(나이, 직업, 가족 관계, 사는 지역, 성별, 휴대폰
                  기종, 전화번호, 통신사, 기기 정보, 스마트폰·앱 사용, 체류 신분, 국적)
                </td>
              </tr>
              <tr>
                <th scope="row">수집 목적</th>
                <td>
                  훈련 전화에서 상대방이 이용자의 이름을 부르고 생년월일을 먼저 말하거나 물어보게 하고, 지난
                  통화에서 알아낸 정보를 이미 아는 것처럼 말하게 하여, 실제 보이스피싱과 같은 상황에서 연습하기
                  위함
                </td>
              </tr>
              <tr>
                <th scope="row">
                  보유 및<br />
                  이용 기간
                </th>
                <td>
                  <strong className={styles.period}>앱 삭제 또는 설정에서 삭제할 때까지</strong>
                  <br />
                  <span className={styles.note}>
                    (휴대폰에 보관. 서버의 훈련 기록에는 통화 내용과 알아낸 항목의 종류만 남으며, 삭제를 요청하면
                    파기)
                  </span>
                </td>
              </tr>
            </tbody>
          </table>
          <p className={styles.refuse}>
            ※ 귀하는 개인정보 수집·이용에 동의하지 않을 수 있습니다. 동의하지 않아도{' '}
            <strong>모든 훈련을 이용할 수 있으며</strong>, 상대방이 이름을 부르지 않는 일반 훈련으로 진행됩니다.
          </p>
          <p className={styles.notice}>
            훈련 전화를 만들 때 이름, 생년월일, 알아낸 정보가 서버를 거쳐 Google(Gemini)과 LiveKit에 전달되며, 해외
            서버에 일시적으로 저장될 수 있습니다. 통화 내용에 이 정보가 나오면 그대로 서버의 훈련 기록에 저장됩니다.
          </p>
        </div>

        <div className={styles.footer}>
          {onAgree ? (
            <>
              <p className={styles.question}>위 내용에 동의하십니까?</p>
              <div className={styles.actions}>
                <Button size="medium" className={styles.disagree} onClick={onClose}>
                  동의하지 않음
                </Button>
                <Button size="medium" className={styles.agree} onClick={onAgree}>
                  동의함
                </Button>
              </div>
            </>
          ) : (
            <div className={styles.actions}>
              <Button size="medium" className={styles.agree} onClick={onClose}>
                닫기
              </Button>
            </div>
          )}
        </div>
      </div>
    </div>
  )
}

export default ConsentSheet
