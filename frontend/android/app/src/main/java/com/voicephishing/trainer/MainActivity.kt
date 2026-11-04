package com.voicephishing.trainer

import android.content.Intent
import android.os.Build
import android.os.Bundle
import android.util.Log
import android.view.WindowManager
import com.getcapacitor.BridgeActivity

class MainActivity : BridgeActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        registerPlugin(FakeCallPlugin::class.java)
        super.onCreate(savedInstanceState)
        handleCallIntent(intent)
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        handleCallIntent(intent)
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
}
