package com.voicephishing.trainer

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.util.Log

// 수신 알림의 거절 버튼: 벨소리·진동과 알림을 끈다.
class CallDeclineReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        Log.i(CallNotifier.TAG, "알림에서 거절")
        CallNotifier.stop(context)
    }
}
