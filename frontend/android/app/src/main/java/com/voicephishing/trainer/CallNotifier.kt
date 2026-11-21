package com.voicephishing.trainer

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.media.AudioAttributes
import android.media.Ringtone
import android.media.RingtoneManager
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.os.VibrationEffect
import android.os.Vibrator
import android.os.VibratorManager
import android.util.Log
import android.view.View
import android.widget.RemoteViews
import androidx.core.app.NotificationCompat

// 모의 전화의 벨소리·진동·수신 화면 띄우기
object CallNotifier {
    const val TAG = "FakeCall"
    const val EXTRA_INCOMING_CALL = "incoming_call"
    const val EXTRA_CALLER_NAME = "caller_name"
    const val EXTRA_CALLER_NUMBER = "caller_number"

    private const val CHANNEL_ID = "mock_call_v1"
    private const val NOTIFICATION_ID = 1001
    private const val TIMEOUT_MS = 60_000L
    private val VIBRATION_PATTERN = longArrayOf(0, 1000, 1000)

    private val ringtoneAudio = AudioAttributes.Builder()
        .setUsage(AudioAttributes.USAGE_NOTIFICATION_RINGTONE)
        .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION)
        .build()

    private val handler = Handler(Looper.getMainLooper())
    private var ringtone: Ringtone? = null
    private var vibrator: Vibrator? = null

    // 앱이 꺼져 있거나 뒤에 있을 때: 전화형 알림 + Full-screen Intent로 화면을 켜고 수신 화면을 띄운다.
    fun show(context: Context, callerName: String, callerNumber: String) {
        ensureChannel(context)

        val intent = Intent(context, MainActivity::class.java).apply {
            flags = Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP
            putExtra(EXTRA_INCOMING_CALL, true)
            putExtra(EXTRA_CALLER_NAME, callerName)
            putExtra(EXTRA_CALLER_NUMBER, callerNumber)
        }
        val pending = PendingIntent.getActivity(
            context,
            0,
            intent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )

        val decline = PendingIntent.getBroadcast(
            context,
            0,
            Intent(context, CallDeclineReceiver::class.java),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )
        // 모르는 번호는 이름 자리에 번호가 오고 번호 줄은 비어 있다.
        val numberLine = if (callerNumber.isBlank()) "" else "Mobile $callerNumber"
        // 내려올 때는 발신자 정보만 (알림 높이 제한), 아래로 펼치면 받기(초록)·거절(빨강) 줄까지 보인다.
        val collapsed = RemoteViews(context.packageName, R.layout.notification_incoming_call).apply {
            setTextViewText(R.id.caller_name, callerName)
            setTextViewText(R.id.caller_number, numberLine)
            setViewVisibility(R.id.actions, View.GONE)
        }
        val expanded = RemoteViews(context.packageName, R.layout.notification_incoming_call).apply {
            setTextViewText(R.id.caller_name, callerName)
            setTextViewText(R.id.caller_number, numberLine)
            setOnClickPendingIntent(R.id.accept, pending)
            setOnClickPendingIntent(R.id.decline, decline)
        }

        val notification = NotificationCompat.Builder(context, CHANNEL_ID)
            .setSmallIcon(android.R.drawable.sym_call_incoming)
            .setStyle(NotificationCompat.DecoratedCustomViewStyle())
            .setCustomContentView(collapsed)
            .setCustomHeadsUpContentView(collapsed)
            .setCustomBigContentView(expanded)
            .setContentTitle(callerName)
            .setContentText(if (callerNumber.isBlank()) "전화가 왔어요" else "$callerNumber · 전화가 왔어요")
            .setCategory(NotificationCompat.CATEGORY_CALL)
            .setPriority(NotificationCompat.PRIORITY_MAX)
            .setVisibility(NotificationCompat.VISIBILITY_PUBLIC)
            .setOngoing(true)
            .setAutoCancel(false)
            .setTimeoutAfter(TIMEOUT_MS)
            .setContentIntent(pending)
            .setFullScreenIntent(pending, true)
            .build()
        // 받거나 거절할 때까지 벨소리·진동을 반복한다.
        notification.flags = notification.flags or Notification.FLAG_INSISTENT

        manager(context).notify(NOTIFICATION_ID, notification)
        Log.i(TAG, "알림 표시: $callerName $callerNumber")
    }

    // 앱을 보고 있을 때: OS가 전체 화면 대신 상단 알림만 띄우므로, 알림 없이 벨소리·진동을 직접 울린다.
    fun ringInApp(context: Context) {
        stopInApp()

        ringtone = RingtoneManager.getRingtone(context, RingtoneManager.getDefaultUri(RingtoneManager.TYPE_RINGTONE))
            ?.apply {
                audioAttributes = ringtoneAudio
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) isLooping = true
                play()
            }

        val vib = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
            context.getSystemService(VibratorManager::class.java).defaultVibrator
        } else {
            @Suppress("DEPRECATION")
            context.getSystemService(Vibrator::class.java)
        }
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            vib.vibrate(VibrationEffect.createWaveform(VIBRATION_PATTERN, 0))
        } else {
            @Suppress("DEPRECATION")
            vib.vibrate(VIBRATION_PATTERN, 0)
        }
        vibrator = vib

        // 받거나 거절하지 않으면 알림과 같은 시간 뒤에 멈춘다.
        handler.postDelayed({ stopInApp() }, TIMEOUT_MS)
        Log.i(TAG, "앱 안에서 벨소리·진동 시작")
    }

    fun stop(context: Context) {
        manager(context).cancel(NOTIFICATION_ID)
        stopInApp()
        Log.i(TAG, "벨소리 중지")
    }

    private fun stopInApp() {
        handler.removeCallbacksAndMessages(null)
        ringtone?.stop()
        ringtone = null
        vibrator?.cancel()
        vibrator = null
    }

    private fun ensureChannel(context: Context) {
        val manager = manager(context)
        if (manager.getNotificationChannel(CHANNEL_ID) != null) return

        val channel = NotificationChannel(CHANNEL_ID, "모의 전화", NotificationManager.IMPORTANCE_HIGH).apply {
            description = "보이스피싱 모의훈련 전화"
            setSound(RingtoneManager.getDefaultUri(RingtoneManager.TYPE_RINGTONE), ringtoneAudio)
            enableVibration(true)
            vibrationPattern = VIBRATION_PATTERN
            lockscreenVisibility = Notification.VISIBILITY_PUBLIC
        }
        manager.createNotificationChannel(channel)
        Log.i(TAG, "알림 채널 생성")
    }

    private fun manager(context: Context) = context.getSystemService(NotificationManager::class.java)
}
