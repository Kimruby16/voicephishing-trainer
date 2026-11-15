package com.voicephishing.trainer

import android.Manifest
import android.app.Activity
import android.content.pm.ApplicationInfo
import android.app.AlarmManager
import android.app.NotificationManager
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.provider.Settings
import androidx.core.app.NotificationManagerCompat
import androidx.activity.result.ActivityResult
import com.getcapacitor.JSObject
import com.getcapacitor.PermissionState
import com.getcapacitor.Plugin
import com.getcapacitor.PluginCall
import com.getcapacitor.PluginMethod
import com.getcapacitor.annotation.CapacitorPlugin
import com.getcapacitor.annotation.Permission
import com.getcapacitor.annotation.PermissionCallback
import com.getcapacitor.annotation.ActivityCallback

// 웹(src/lib/native.ts) ↔ Kotlin 연결
@CapacitorPlugin(
    name = "FakeCall",
    permissions = [Permission(alias = "notifications", strings = [Manifest.permission.POST_NOTIFICATIONS])],
)
class FakeCallPlugin : Plugin() {
    override fun load() {
        FakeCallState.listener = { call -> notifyListeners("incomingCall", call.toJS(), true) }
        VolumeChordState.listener = { pressedAt ->
            notifyListeners("volumeChord", JSObject().put("pressedAtUnixMs", pressedAt))
        }
    }

    override fun handleOnDestroy() {
        VolumeChordState.enabled = false
        VolumeChordState.listener = null
        super.handleOnDestroy()
    }

    @PluginMethod
    fun setVolumeDetection(call: PluginCall) {
        val enabled = call.getBoolean("enabled", false)!!
        activity.runOnUiThread { VolumeChordState.enabled = enabled; call.resolve() }
    }

    @PluginMethod
    fun getClientInfo(call: PluginCall) {
        @Suppress("DEPRECATION")
        val info = context.packageManager.getPackageInfo(context.packageName, 0)
        val dev = context.applicationInfo.flags and ApplicationInfo.FLAG_DEBUGGABLE != 0
        call.resolve(JSObject().put("appVersion", info.versionName ?: "")
            .put("buildType", if (dev) "dev" else "release").put("platform", "android"))
    }

    @PluginMethod
    fun saveTrainingJson(call: PluginCall) {
        val name = call.getString("fileName") ?: ""
        if (!name.matches(Regex("[a-fA-F0-9-]{36}\\.json")) || call.getString("json") == null) {
            call.reject("올바른 통화 JSON 파일이 아닙니다.")
            return
        }
        val intent = Intent(Intent.ACTION_CREATE_DOCUMENT).apply {
            addCategory(Intent.CATEGORY_OPENABLE)
            type = "application/json"
            putExtra(Intent.EXTRA_TITLE, name)
        }
        startActivityForResult(call, intent, "trainingJsonCreated")
    }

    @ActivityCallback
    private fun trainingJsonCreated(call: PluginCall?, result: ActivityResult) {
        if (call == null) return
        if (result.resultCode != Activity.RESULT_OK) { call.resolve(JSObject().put("saved", false)); return }
        val uri = result.data?.data
        if (uri == null) { call.reject("파일 위치를 선택하지 못했습니다."); return }
        try {
            val output = context.contentResolver.openOutputStream(uri, "wt")
                ?: throw IllegalStateException("Cannot open destination")
            output.use { it.write(call.getString("json")!!.toByteArray(Charsets.UTF_8)) }
            call.resolve(JSObject().put("saved", true))
        } catch (_: Exception) { call.reject("JSON 파일을 저장하지 못했습니다.") }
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
    fun openFullScreenIntentSettings(call: PluginCall) {
        val intent = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.UPSIDE_DOWN_CAKE) {
            Intent(Settings.ACTION_MANAGE_APP_USE_FULL_SCREEN_INTENT, Uri.parse("package:${context.packageName}"))
        } else {
            Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS).putExtra(Settings.EXTRA_APP_PACKAGE, context.packageName)
        }
        activity.startActivity(intent)
        call.resolve()
    }

    private fun FakeCallState.Call.toJS() = JSObject()
        .put("id", id)
        .put("callerName", callerName)
        .put("callerNumber", callerNumber)
}
