package xyz.harness.deviceagent

import android.app.Activity
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.provider.Settings
import android.text.InputType
import android.view.Gravity
import android.view.ViewGroup
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import java.io.IOException
import java.util.concurrent.Executors

class MainActivity : Activity() {
    private lateinit var config: ConfigStore
    private lateinit var hubInput: EditText
    private lateinit var nameInput: EditText
    private lateinit var statusView: TextView
    private lateinit var codeView: TextView
    private lateinit var pairButton: Button
    private lateinit var openPairButton: Button

    private val executor = Executors.newSingleThreadExecutor()
    private val mainHandler = Handler(Looper.getMainLooper())
    @Volatile private var cancelled = false
    @Volatile private var verificationUrl: String? = null

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        config = ConfigStore(this)
        if (Build.VERSION.SDK_INT >= 33 &&
            checkSelfPermission("android.permission.POST_NOTIFICATIONS") != PackageManager.PERMISSION_GRANTED
        ) {
            requestPermissions(arrayOf("android.permission.POST_NOTIFICATIONS"), 1)
        }
        setContentView(buildUi())
        loadPreferences()
        if (config.isPaired) {
            statusView.text = "Paired as ${config.deviceId}. Start the foreground service to accept commands."
            startAgentService()
        } else {
            statusView.text = "Not paired. Enter the hub URL and tap Pair."
        }
    }

    private fun buildUi(): ScrollView {
        val density = resources.displayMetrics.density
        fun dp(value: Int): Int = (value * density).toInt()

        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(20), dp(20), dp(20), dp(20))
            layoutParams = ViewGroup.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.MATCH_PARENT,
            )
        }
        val title = TextView(this).apply {
            text = "Harness Device Agent"
            textSize = 24f
            setPadding(0, 0, 0, dp(8))
        }
        val intro = TextView(this).apply {
            text = "Pair this Android device with your Harness hub. " +
                "After pairing, enable the Accessibility service so the hub can inspect and act on this device. " +
                "Background actions are best-effort and only work on apps that expose accessibility nodes."
            setPadding(0, 0, 0, dp(12))
        }
        val hubLabel = TextView(this).apply { text = "Hub URL (http:// or https://)" }
        hubInput = EditText(this).apply {
            hint = "https://hub.example:18789"
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_URI
            setSingleLine(true)
            setText(config.hubUrl)
            layoutParams = LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT,
            )
        }
        val nameLabel = TextView(this).apply { text = "Device name" }
        nameInput = EditText(this).apply {
            hint = "Device name"
            inputType = InputType.TYPE_CLASS_TEXT
            setSingleLine(true)
            setText(config.deviceName.ifEmpty { Build.MODEL })
            layoutParams = LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT,
            )
        }
        pairButton = Button(this).apply {
            text = "Pair"
            setOnClickListener { startPairing() }
        }
        openPairButton = Button(this).apply {
            text = "Open pairing page"
            isEnabled = false
            setOnClickListener { openVerificationPage() }
        }
        codeView = TextView(this).apply {
            text = ""
            textSize = 52f
            gravity = Gravity.CENTER_HORIZONTAL
            setPadding(0, dp(16), 0, dp(4))
            setTextIsSelectable(true)
        }
        val hint = TextView(this).apply {
            text = "Open the pairing page and type the four-letter code shown above."
            gravity = Gravity.CENTER_HORIZONTAL
            setPadding(0, 0, 0, dp(12))
        }
        statusView = TextView(this).apply {
            setPadding(0, dp(8), 0, dp(8))
            setTextIsSelectable(true)
        }
        val accessibilityButton = Button(this).apply {
            text = "Open Accessibility settings"
            setOnClickListener {
                try {
                    startActivity(Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS))
                } catch (error: Exception) {
                    statusView.text = "Could not open Accessibility settings"
                }
            }
        }
        val startButton = Button(this).apply {
            text = "Start agent service"
            setOnClickListener { startAgentService() }
        }
        val stopButton = Button(this).apply {
            text = "Stop agent service"
            setOnClickListener {
                stopService(Intent(this@MainActivity, AgentService::class.java))
                statusView.text = "Agent service stopped."
            }
        }
        val limitation = TextView(this).apply {
            text = "Limits: Android does not allow arbitrary key injection or controlling other apps without " +
                "accessibility. Gestures require a visible foreground window; background actions use node " +
                "actions on apps that expose them. Screenshots require Android 11+. " +
                "The foreground service uses dataSync and may be stopped by Android 15 time limits or battery optimization."
            setPadding(0, dp(16), 0, dp(8))
            textSize = 12f
        }
        root.addView(title)
        root.addView(intro)
        root.addView(hubLabel)
        root.addView(hubInput)
        root.addView(nameLabel)
        root.addView(nameInput)
        root.addView(pairButton)
        root.addView(openPairButton)
        root.addView(codeView)
        root.addView(hint)
        root.addView(statusView)
        root.addView(accessibilityButton)
        root.addView(startButton)
        root.addView(stopButton)
        root.addView(limitation)
        return ScrollView(this).apply { addView(root) }
    }

    private fun loadPreferences() {
        hubInput.setText(config.hubUrl)
        nameInput.setText(config.deviceName.ifEmpty { Build.MODEL })
    }

    override fun onResume() {
        super.onResume()
        if (config.isPaired) {
            val accessibility = if (AgentAccessibilityService.active != null) "enabled" else "not enabled yet"
            statusView.text = "Paired as ${config.deviceId}. Accessibility service: $accessibility."
        }
    }

    private fun startPairing() {
        cancelled = false
        val hubUrl = PairingClient.normalizeHubUrl(hubInput.text.toString())
        if (hubUrl == null) {
            statusView.text = "Enter a valid http:// or https:// hub URL."
            return
        }
        val name = nameInput.text.toString().trim().ifEmpty { Build.MODEL }.take(64)
        pairButton.isEnabled = false
        openPairButton.isEnabled = false
        codeView.text = ""
        verificationUrl = null
        statusView.text = "Contacting hub..."
        config.hubUrl = hubUrl
        config.deviceName = name
        executor.execute {
            try {
                val client = PairingClient(hubUrl)
                val registration = client.register(name, "1.0")
                verificationUrl = registration.verificationUrl
                runOnUiThread {
                    codeView.text = registration.userCode
                    statusView.text = "Open ${registration.verificationUrl} and enter code ${registration.userCode}"
                    openPairButton.isEnabled = true
                    openVerificationPage()
                }
                val deadline = System.currentTimeMillis() + registration.expiresIn * 1000L
                var consecutiveErrors = 0
                while (!cancelled && System.currentTimeMillis() < deadline) {
                    try {
                        Thread.sleep(registration.pollInterval * 1000L)
                    } catch (interrupted: InterruptedException) {
                        return@execute
                    }
                    if (cancelled) return@execute
                    try {
                        when (val result = client.pollToken(registration.deviceCode)) {
                            is TokenResult.Pending -> {
                                consecutiveErrors = 0
                            }
                            is TokenResult.Approved -> {
                                config.savePairing(hubUrl, result.deviceId, result.deviceToken, name)
                                runOnUiThread {
                                    codeView.text = ""
                                    statusView.text = "Paired as ${result.deviceId}. " +
                                        "Enable the Accessibility service, then keep the agent service running."
                                    pairButton.isEnabled = true
                                    openPairButton.isEnabled = false
                                    startAgentService()
                                }
                                return@execute
                            }
                            is TokenResult.Denied -> {
                                runOnUiThread {
                                    statusView.text = "Pairing was denied on the hub. Start pairing again."
                                    pairButton.isEnabled = true
                                }
                                return@execute
                            }
                            is TokenResult.Expired -> {
                                runOnUiThread {
                                    codeView.text = ""
                                    statusView.text = "Pairing code expired. Start pairing again."
                                    pairButton.isEnabled = true
                                }
                                return@execute
                            }
                        }
                    } catch (error: IOException) {
                        consecutiveErrors++
                        if (consecutiveErrors >= 3) {
                            runOnUiThread { statusView.text = "Hub unreachable; retrying while the code is valid..." }
                        }
                    }
                }
                if (!cancelled) {
                    runOnUiThread {
                        codeView.text = ""
                        statusView.text = "Pairing timed out. Start pairing again."
                        pairButton.isEnabled = true
                    }
                }
            } catch (error: Exception) {
                val message = when (error) {
                    is HttpFailure -> error.message ?: "Hub rejected the request"
                    is IOException -> error.message ?: "Network error while contacting the hub"
                    else -> "Pairing failed"
                }
                runOnUiThread {
                    pairButton.isEnabled = true
                    codeView.text = ""
                    statusView.text = message
                }
            }
        }
    }

    private fun openVerificationPage() {
        val url = verificationUrl ?: return
        try {
            startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(url)))
        } catch (error: Exception) {
            statusView.text = "Open this URL in a browser: $url"
        }
    }

    private fun startAgentService() {
        if (!config.isPaired) return
        try {
            val intent = Intent(this, AgentService::class.java)
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                startForegroundService(intent)
            } else {
                startService(intent)
            }
        } catch (error: Exception) {
            statusView.text = "Could not start agent service: ${error.message ?: "unknown error"}"
        }
    }

    override fun onDestroy() {
        cancelled = true
        executor.shutdownNow()
        super.onDestroy()
    }
}
