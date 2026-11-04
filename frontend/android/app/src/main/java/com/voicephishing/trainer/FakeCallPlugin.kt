package com.voicephishing.trainer

import android.Manifest
import android.app.AlarmManager
import android.app.NotificationManager
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.provider.Settings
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
    permissions = [Permission(alias = "notifications", strings = [Manifest.permission.POST_NOTIFICATIONS])],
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
