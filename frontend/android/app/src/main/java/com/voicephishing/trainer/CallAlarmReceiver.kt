package com.voicephishing.trainer

import android.app.AlarmManager
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.os.Build
import android.util.Log

// 예약한 시간에 깨어나서 모의 전화를 띄운다. (3단계에서 백엔드 푸시가 같은 일을 하게 된다)
class CallAlarmReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val call = FakeCallState.Call(
            intent.getStringExtra(CallNotifier.EXTRA_CALLER_NAME) ?: "",
            intent.getStringExtra(CallNotifier.EXTRA_CALLER_NUMBER) ?: "",
        )
        Log.i(CallNotifier.TAG, "알람 수신 (앱 화면 보임: ${FakeCallState.appVisible}, 훈련 중: ${FakeCallState.busy})")

        if (FakeCallState.busy) return

        if (FakeCallState.appVisible) {
            CallNotifier.ringInApp(context)
            FakeCallState.incoming(call)
        } else {
            CallNotifier.show(context, call.callerName, call.callerNumber)
        }
    }

    companion object {
        // 정확한 알람을 쓸 수 있으면 true를 돌려준다.
        fun schedule(context: Context, seconds: Int, callerName: String, callerNumber: String): Boolean {
            val alarm = context.getSystemService(AlarmManager::class.java)
            val intent = Intent(context, CallAlarmReceiver::class.java).apply {
                putExtra(CallNotifier.EXTRA_CALLER_NAME, callerName)
                putExtra(CallNotifier.EXTRA_CALLER_NUMBER, callerNumber)
            }
            val triggerAt = System.currentTimeMillis() + seconds * 1000L

            val exact = Build.VERSION.SDK_INT < Build.VERSION_CODES.S || alarm.canScheduleExactAlarms()
            if (exact) {
                alarm.setExactAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, triggerAt, pendingIntent(context, intent))
            } else {
                alarm.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, triggerAt, pendingIntent(context, intent))
            }
            Log.i(CallNotifier.TAG, "알람 예약: ${seconds}초 뒤, exact=$exact")
            return exact
        }

        fun cancel(context: Context) {
            val intent = Intent(context, CallAlarmReceiver::class.java)
            context.getSystemService(AlarmManager::class.java).cancel(pendingIntent(context, intent))
            Log.i(CallNotifier.TAG, "알람 취소")
        }

        private fun pendingIntent(context: Context, intent: Intent) = PendingIntent.getBroadcast(
            context,
            0,
            intent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )
    }
}
