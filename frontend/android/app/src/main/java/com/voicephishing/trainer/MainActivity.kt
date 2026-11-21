package com.voicephishing.trainer

import android.content.Intent
import android.os.Build
import android.os.Bundle
import android.util.Log
import android.view.KeyEvent
import android.view.WindowManager
import androidx.activity.OnBackPressedCallback
import androidx.core.view.WindowCompat
import com.getcapacitor.BridgeActivity

class MainActivity : BridgeActivity() {
    // 웹이 위험 신호를 받는 화면(튜토리얼 소리 버튼 단계, 훈련 통화 중)일 때만 true (FakeCallPlugin.setRedFlagListening)
    var redFlagListening = false
    private var volumeUpAt: Long? = null
    private var volumeDownAt: Long? = null
    private var redFlagLockedUntil = 0L

    // 소리 버튼 두 개를 0.5초 안에 함께 누르면 웹에 위험 신호를 보낸다 (웹 키보드 A+D와 같은 기준).
    // 받는 동안은 볼륨 키를 여기서 소비해 볼륨이 바뀌지 않게 하고, 다른 화면에서는 평소대로 둔다.
    override fun dispatchKeyEvent(event: KeyEvent): Boolean {
        val key = event.keyCode
        if (!redFlagListening || (key != KeyEvent.KEYCODE_VOLUME_UP && key != KeyEvent.KEYCODE_VOLUME_DOWN)) {
            return super.dispatchKeyEvent(event)
        }
        if (event.action == KeyEvent.ACTION_DOWN && event.repeatCount == 0) {
            val now = event.eventTime
            if (key == KeyEvent.KEYCODE_VOLUME_UP) volumeUpAt = now else volumeDownAt = now
            val up = volumeUpAt
            val down = volumeDownAt
            if (now >= redFlagLockedUntil && up != null && down != null && Math.abs(up - down) <= SIMULTANEOUS_MS) {
                redFlagLockedUntil = now + COOLDOWN_MS
                volumeUpAt = null
                volumeDownAt = null
                Log.i(CallNotifier.TAG, "소리 버튼 두 개 동시 누름")
                (bridge.getPlugin("FakeCall")?.instance as? FakeCallPlugin)?.notifyRedFlag()
            }
        }
        return true
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        registerPlugin(FakeCallPlugin::class.java)
        super.onCreate(savedInstanceState)
        // Android 15 미만에서도 15 이상처럼 상태바·내비게이션 바 뒤까지 그린다 (기기마다 화면 시작 위치가 달라지지 않게).
        WindowCompat.setDecorFitsSystemWindows(window, false)
        handleCallIntent(intent)

        // 뒤로가기 버튼은 웹 페이지 기록을 따라간다 (통화 중이면 웹의 useBlocker가 중단 확인 창을 띄운다).
        // WebView.canGoBack()은 사용자 터치 없이 추가된 기록(전화가 와서 /training으로 이동 등)을 세지 않아서,
        // react-router가 history.state에 남기는 idx로 돌아갈 페이지가 있는지 웹에서 판단한다.
        // 더 돌아갈 페이지가 없을 때만 원래대로 앱을 나간다.
        onBackPressedDispatcher.addCallback(this, object : OnBackPressedCallback(true) {
            override fun handleOnBackPressed() {
                bridge.webView.evaluateJavascript(BACK_SCRIPT) { handled ->
                    if (handled == "true") return@evaluateJavascript
                    isEnabled = false
                    onBackPressedDispatcher.onBackPressed()
                    isEnabled = true
                }
            }
        })
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        handleCallIntent(intent)
    }

    // 앱 화면이 완전히 닫히면(뒤로가기로 나가기 등) 울리던 모의 전화도 끝낸다.
    override fun onDestroy() {
        if (isFinishing) {
            CallNotifier.stop(this)
            FakeCallState.clear()
        }
        super.onDestroy()
    }

    override fun onResume() {
        super.onResume()
        FakeCallState.appVisible = true
    }

    override fun onPause() {
        FakeCallState.appVisible = false
        super.onPause()
    }

    // 전화 알림으로 열렸을 때만 화면을 켜고 잠금화면 위에 띄운다.
    private fun handleCallIntent(intent: Intent?) {
        if (intent?.getBooleanExtra(CallNotifier.EXTRA_INCOMING_CALL, false) != true) return
        // 같은 인텐트로 다시 처리하지 않게 표시를 지운다.
        intent.removeExtra(CallNotifier.EXTRA_INCOMING_CALL)

        Log.i(CallNotifier.TAG, "전화로 앱 열림")
        showOverLockScreen(true)
        FakeCallState.incoming(
            FakeCallState.Call(
                intent.getStringExtra(CallNotifier.EXTRA_CALLER_NAME) ?: "",
                intent.getStringExtra(CallNotifier.EXTRA_CALLER_NUMBER) ?: "",
            ),
        )
    }

    fun showOverLockScreen(enabled: Boolean) {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O_MR1) {
            setShowWhenLocked(enabled)
            setTurnScreenOn(enabled)
        } else {
            @Suppress("DEPRECATION")
            val flags = WindowManager.LayoutParams.FLAG_SHOW_WHEN_LOCKED or WindowManager.LayoutParams.FLAG_TURN_SCREEN_ON
            if (enabled) window.addFlags(flags) else window.clearFlags(flags)
        }
        Log.i(CallNotifier.TAG, "잠금화면 위 표시: $enabled")
    }

    private companion object {
        const val SIMULTANEOUS_MS = 500L
        const val COOLDOWN_MS = 1000L
        const val BACK_SCRIPT =
            "(function(){var s=window.history.state;if(s&&s.idx>0){window.history.back();return true}return false})()"
    }
}
