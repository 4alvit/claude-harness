package xyz.harness.deviceagent

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import org.json.JSONObject
import java.io.IOException
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean

/**
 * Foreground polling loop that receives hub commands and posts results.
 * It never retries a dispatched action; only the transport is retried.
 */
class AgentService : Service() {
    companion object {
        const val CHANNEL_ID = "harness_device_agent"
        const val NOTIFICATION_ID = 4211
        const val ACTION_STOP = "xyz.harness.deviceagent.STOP"
        private val ALLOWED_ACTIONS = setOf(
            "info", "list_apps", "list_windows", "screenshot", "ui_tree",
            "click", "move", "type", "key", "scroll", "drag", "set_value",
            "launch_app", "open_url", "cursor",
        )
    }

    private val running = AtomicBoolean(false)
    @Volatile private var stopped = false
    @Volatile private var worker: Thread? = null

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        ensureChannel()
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_STOP) {
            stopSelf()
            return Service.START_NOT_STICKY
        }
        val notification = buildNotification("Polling for harness commands")
        if (Build.VERSION.SDK_INT >= 29) {
            startForeground(
                NOTIFICATION_ID,
                notification,
                ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC,
            )
        } else {
            startForeground(NOTIFICATION_ID, notification)
        }
        if (running.compareAndSet(false, true)) {
            stopped = false
            worker = Thread({ pollLoop() }, "harness-agent-poll").also {
                it.isDaemon = true
                it.start()
            }
        }
        return Service.START_STICKY
    }

    override fun onDestroy() {
        stopped = true
        running.set(false)
        worker?.interrupt()
        worker = null
        stopForeground(Service.STOP_FOREGROUND_REMOVE)
        super.onDestroy()
    }

    private fun ensureChannel() {
        val manager = getSystemService(NotificationManager::class.java)
        if (manager.getNotificationChannel(CHANNEL_ID) == null) {
            val channel = NotificationChannel(
                CHANNEL_ID,
                "Harness Device Agent",
                NotificationManager.IMPORTANCE_LOW,
            )
            channel.description = "Connection to the paired Harness hub"
            manager.createNotificationChannel(channel)
        }
    }

    private fun buildNotification(text: String): Notification {
        val pending = PendingIntent.getActivity(
            this,
            0,
            Intent(this, MainActivity::class.java),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )
        return Notification.Builder(this, CHANNEL_ID)
            .setContentTitle("Harness Device Agent")
            .setContentText(text)
            .setSmallIcon(android.R.drawable.stat_notify_sync)
            .setContentIntent(pending)
            .setOngoing(true)
            .build()
    }

    private fun pollLoop() {
        val config = ConfigStore(this)
        while (!stopped) {
            if (!config.isPaired) break
            val hub = config.hubUrl
            val token = config.deviceToken
            try {
                val client = PairingClient(hub)
                val reply = client.pollCommands(token, 25)
                if (reply.code == 401 || reply.code == 403) {
                    config.clearPairing()
                    break
                }
                if (reply.code != 200) {
                    if (!backoff()) break
                    continue
                }
                val json = try {
                    JsonSupport.parse(reply.body)
                } catch (error: Exception) {
                    if (!backoff()) break
                    continue
                }
                val command = json.optJSONObject("command") ?: continue
                val id = command.optString("id", "")
                val action = command.optString("action", "")
                val args = command.optJSONObject("arguments") ?: JSONObject()
                val timeoutMs = command.optLong("timeout_ms", 30_000L).coerceIn(100L, 120_000L)
                if (id.isEmpty() || id.length > 64) continue
                val outcome = dispatch(action, args, timeoutMs)
                val payload = JSONObject()
                payload.put("id", id)
                payload.put("ok", outcome.first)
                if (outcome.first) {
                    payload.put("result", JsonSupport.wrap(outcome.second ?: emptyMap<String, Any?>()))
                    payload.put("error", JSONObject.NULL)
                } else {
                    payload.put("result", JSONObject.NULL)
                    payload.put("error", outcome.third?.take(2048) ?: "Device action failed")
                }
                try {
                    client.postResult(token, payload)
                } catch (error: IOException) {
                    // Delivery failed. The hub will time out the command; never retry the action itself.
                }
            } catch (interrupted: InterruptedException) {
                break
            } catch (error: IOException) {
                if (!backoff()) break
            } catch (error: Exception) {
                if (!backoff()) break
            }
        }
        running.compareAndSet(true, false)
        if (!stopped) stopSelf()
    }

    private fun backoff(): Boolean {
        try {
            Thread.sleep(2000)
        } catch (interrupted: InterruptedException) {
            return false
        }
        return !stopped
    }

    private fun dispatch(
        action: String,
        args: JSONObject,
        timeoutMs: Long,
    ): Triple<Boolean, Map<String, Any?>?, String?> {
        if (action !in ALLOWED_ACTIONS) return Triple(false, null, "Unknown device action")
        val service = AgentAccessibilityService.active
            ?: return Triple(false, null, "Accessibility service is not enabled; enable it in Android Settings > Accessibility")
        val latch = CountDownLatch(1)
        var ok = false
        var result: Map<String, Any?>? = null
        var error: String? = null
        val posted = Handler(Looper.getMainLooper()).post {
            try {
                result = service.execute(action, args)
                ok = true
            } catch (failure: DeviceActionException) {
                error = failure.message?.take(2048) ?: "Device action failed"
            } catch (failure: SecurityException) {
                error = "Android rejected the accessibility operation"
            } catch (failure: Exception) {
                error = "Device action failed"
            } finally {
                latch.countDown()
            }
        }
        if (!posted) return Triple(false, null, "Device main thread is unavailable")
        val completed = try {
            latch.await(timeoutMs + 3000, TimeUnit.MILLISECONDS)
        } catch (interrupted: InterruptedException) {
            Thread.currentThread().interrupt()
            return Triple(false, null, "Device command was interrupted; outcome may be unknown and was not retried")
        }
        if (!completed) {
            return Triple(false, null, "Device action timed out; outcome may be unknown and was not retried")
        }
        return Triple(ok, result, error)
    }
}
