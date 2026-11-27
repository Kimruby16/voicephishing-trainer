package com.voicephishing.trainer

import android.Manifest
import android.app.AlarmManager
import android.app.NotificationManager
import android.content.Intent
import android.media.AudioManager
import android.net.Uri
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.provider.Settings
import android.util.Log
import androidx.core.app.NotificationManagerCompat
import com.getcapacitor.JSObject
import com.getcapacitor.PermissionState
import com.getcapacitor.Plugin
import com.getcapacitor.PluginCall
import com.getcapacitor.PluginMethod
import com.getcapacitor.annotation.CapacitorPlugin
import com.getcapacitor.annotation.Permission
import com.getcapacitor.annotation.PermissionCallback

// 웹(src/lib/native.ts) ↔ Kotlin 연결
@CapacitorPlugin(
    name = "FakeCall",
    permissions = [
        Permission(alias = "notifications", strings = [Manifest.permission.POST_NOTIFICATIONS]),
        Permission(alias = "microphone", strings = [Manifest.permission.RECORD_AUDIO]),
    ],
)
class FakeCallPlugin : Plugin() {
    override fun load() {
        FakeCallState.listener = { call -> notifyListeners("incomingCall", call.toJS(), true) }
    }

    @PluginMethod
    fun scheduleCall(call: PluginCall) {
        val exact = CallAlarmReceiver.schedule(
            context,
            call.getInt("seconds", 30)!!,
            call.getString("callerName", "")!!,
            call.getString("callerNumber", "")!!,
        )
        call.resolve(JSObject().put("exact", exact))
    }

    @PluginMethod
    fun cancelCall(call: PluginCall) {
        CallAlarmReceiver.cancel(context)
        call.resolve()
    }

    @PluginMethod
    fun setBusy(call: PluginCall) {
        FakeCallState.busy = call.getBoolean("busy", false)!!
        call.resolve()
    }

    @PluginMethod
    fun stopRinging(call: PluginCall) {
        CallNotifier.stop(context)
        FakeCallState.clear()
        call.resolve()
    }

    @PluginMethod
    fun releaseLockScreen(call: PluginCall) {
        val activity = activity as? MainActivity
        activity?.runOnUiThread { activity.showOverLockScreen(false) }
        call.resolve()
    }

    @PluginMethod
    fun getLaunchState(call: PluginCall) {
        val pending = FakeCallState.pendingCall
        val result = pending?.toJS() ?: JSObject()
        call.resolve(result.put("incoming", pending != null))
    }

    @PluginMethod
    fun checkStatus(call: PluginCall) {
        val notifications = NotificationManagerCompat.from(context).areNotificationsEnabled()
        val fullScreenIntent = Build.VERSION.SDK_INT < Build.VERSION_CODES.UPSIDE_DOWN_CAKE ||
            context.getSystemService(NotificationManager::class.java).canUseFullScreenIntent()
        val exactAlarm = Build.VERSION.SDK_INT < Build.VERSION_CODES.S ||
            context.getSystemService(AlarmManager::class.java).canScheduleExactAlarms()
        call.resolve(
            JSObject()
                .put("notifications", notifications)
                .put("fullScreenIntent", fullScreenIntent)
                .put("exactAlarm", exactAlarm)
                .put("microphone", getPermissionState("microphone") == PermissionState.GRANTED)
                .put("sdk", Build.VERSION.SDK_INT),
        )
    }

    @PluginMethod
    fun requestNotificationPermission(call: PluginCall) {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU ||
            getPermissionState("notifications") == PermissionState.GRANTED
        ) {
            call.resolve(JSObject().put("granted", NotificationManagerCompat.from(context).areNotificationsEnabled()))
            return
        }
        requestPermissionForAlias("notifications", call, "notificationPermissionCallback")
    }

    @PermissionCallback
    private fun notificationPermissionCallback(call: PluginCall) {
        call.resolve(JSObject().put("granted", getPermissionState("notifications") == PermissionState.GRANTED))
    }

    @PluginMethod
    fun requestMicrophonePermission(call: PluginCall) {
        if (getPermissionState("microphone") == PermissionState.GRANTED) {
            call.resolve(JSObject().put("granted", true))
            return
        }
        requestPermissionForAlias("microphone", call, "microphonePermissionCallback")
    }

    @PermissionCallback
    private fun microphonePermissionCallback(call: PluginCall) {
        call.resolve(JSObject().put("granted", getPermissionState("microphone") == PermissionState.GRANTED))
    }

    // 두 번 거부해서 시스템 팝업이 더 안 뜰 때 직접 켜러 가는 앱 정보 화면
    @PluginMethod
    fun openAppSettings(call: PluginCall) {
        activity.startActivity(
            Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.parse("package:${context.packageName}")),
        )
        call.resolve()
    }

    @PluginMethod
    fun openFullScreenIntentSettings(call: PluginCall) {
        val intent = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.UPSIDE_DOWN_CAKE) {
            Intent(Settings.ACTION_MANAGE_APP_USE_FULL_SCREEN_INTENT, Uri.parse("package:${context.packageName}"))
        } else {
            Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS).putExtra(Settings.EXTRA_APP_PACKAGE, context.packageName)
        }
        activity.startActivity(intent)
        call.resolve()
    }

    // 소리 버튼 두 개 동시 누름(위험 신호)을 받을지. 받는 동안은 볼륨이 바뀌지 않는다 (MainActivity.dispatchKeyEvent)
    @PluginMethod
    fun setRedFlagListening(call: PluginCall) {
        val listening = call.getBoolean("listening", false)!!
        val activity = activity as? MainActivity
        activity?.runOnUiThread { activity.redFlagListening = listening }
        call.resolve()
    }

    fun notifyRedFlag() = notifyListeners("redFlag", JSObject())

    // 훈련 통화 중에 실제 전화가 왔는지 0.5초마다 오디오 모드로 확인한다 (전화 권한이 필요 없다).
    // 훈련 통화는 IN_COMMUNICATION이고, 실제 전화는 울릴 때 RINGTONE, 받으면 IN_CALL이 된다.
    private val realCallHandler = Handler(Looper.getMainLooper())
    private val checkRealCall = object : Runnable {
        override fun run() {
            val mode = context.getSystemService(AudioManager::class.java).mode
            if (mode == AudioManager.MODE_RINGTONE || mode == AudioManager.MODE_IN_CALL) {
                Log.i(CallNotifier.TAG, "[실제 전화] 감지 mode=$mode")
                notifyListeners("realCall", JSObject())
                return
            }
            realCallHandler.postDelayed(this, REAL_CALL_CHECK_MS)
        }
    }

    @PluginMethod
    fun setRealCallListening(call: PluginCall) {
        val listening = call.getBoolean("listening", false)!!
        realCallHandler.post {
            realCallHandler.removeCallbacks(checkRealCall)
            if (listening) checkRealCall.run()
        }
        call.resolve()
    }

    override fun handleOnDestroy() {
        realCallHandler.removeCallbacks(checkRealCall)
    }

    // 개발자 앱(dev flavor)인지. 웹은 시작할 때 한 번 물어서 개발자 화면을 열지 정한다 (src/lib/devMode.ts)
    @PluginMethod
    fun getBuildInfo(call: PluginCall) {
        call.resolve(JSObject().put("dev", BuildConfig.FLAVOR == "dev"))
    }

    private fun FakeCallState.Call.toJS() = JSObject()
        .put("id", id)
        .put("callerName", callerName)
        .put("callerNumber", callerNumber)

    private companion object {
        const val REAL_CALL_CHECK_MS = 500L
    }
}
