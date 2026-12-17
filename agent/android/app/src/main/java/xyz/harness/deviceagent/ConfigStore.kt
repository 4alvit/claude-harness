package xyz.harness.deviceagent

import android.content.Context

/**
 * Private app preferences. The device token lives in this app's private
 * storage and is never written to logs, notifications or the UI.
 */
class ConfigStore(context: Context) {
    private val prefs = context.applicationContext
        .getSharedPreferences("harness_device_agent", Context.MODE_PRIVATE)

    var hubUrl: String
        get() = prefs.getString("hub_url", "") ?: ""
        set(value) = prefs.edit().putString("hub_url", value).apply()

    var deviceId: String
        get() = prefs.getString("device_id", "") ?: ""
        set(value) = prefs.edit().putString("device_id", value).apply()

    var deviceToken: String
        get() = prefs.getString("device_token", "") ?: ""
        set(value) = prefs.edit().putString("device_token", value).apply()

    var deviceName: String
        get() = prefs.getString("device_name", "") ?: ""
        set(value) = prefs.edit().putString("device_name", value).apply()

    val isPaired: Boolean
        get() = hubUrl.isNotEmpty() && deviceId.isNotEmpty() && deviceToken.isNotEmpty()

    fun savePairing(hubUrl: String, deviceId: String, deviceToken: String, name: String) {
        prefs.edit()
            .putString("hub_url", hubUrl)
            .putString("device_id", deviceId)
            .putString("device_token", deviceToken)
            .putString("device_name", name)
            .apply()
    }

    fun clearPairing() {
        prefs.edit()
            .remove("hub_url")
            .remove("device_id")
            .remove("device_token")
            .apply()
    }
}
