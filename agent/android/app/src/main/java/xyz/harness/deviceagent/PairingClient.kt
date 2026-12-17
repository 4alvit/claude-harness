package xyz.harness.deviceagent

import org.json.JSONArray
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL
import java.nio.charset.StandardCharsets

/** A bounded failure reported to the user without response payloads or credentials. */
class HttpFailure(val status: Int, message: String) : IOException(message)

data class HttpReply(val code: Int, val body: String)

data class Registration(
    val deviceCode: String,
    val userCode: String,
    val verificationUrl: String,
    val expiresIn: Int,
    val pollInterval: Int,
)

sealed class TokenResult {
    object Pending : TokenResult()
    data class Approved(val deviceId: String, val deviceToken: String) : TokenResult()
    object Denied : TokenResult()
    object Expired : TokenResult()
}

/**
 * Minimal JSON-over-HTTP helper on top of HttpURLConnection. The agent has no
 * third-party dependencies, and tokens are never written to logs or error text.
 */
object HttpJson {
    private const val MAX_RESPONSE_BYTES = 1_500_000

    fun request(
        method: String,
        url: String,
        body: JSONObject? = null,
        headers: Map<String, String> = emptyMap(),
        connectTimeoutMs: Int = 10_000,
        readTimeoutMs: Int = 30_000,
    ): HttpReply {
        val parsed = URL(url)
        if (parsed.protocol != "http" && parsed.protocol != "https") {
            throw IOException("Hub URL must use http:// or https://")
        }
        val connection = parsed.openConnection() as HttpURLConnection
        try {
            connection.requestMethod = method
            connection.connectTimeout = connectTimeoutMs
            connection.readTimeout = readTimeoutMs
            connection.instanceFollowRedirects = false
            connection.useCaches = false
            connection.setRequestProperty("Accept", "application/json")
            connection.setRequestProperty("User-Agent", "HarnessDeviceAgent/1.0 (Android)")
            for ((key, value) in headers) {
                connection.setRequestProperty(key, value)
            }
            if (body != null) {
                val raw = body.toString().toByteArray(StandardCharsets.UTF_8)
                connection.doOutput = true
                connection.setRequestProperty("Content-Type", "application/json; charset=utf-8")
                connection.setFixedLengthStreamingMode(raw.size)
                connection.outputStream.use { stream -> stream.write(raw) }
            }
            val code = connection.responseCode
            val stream = if (code in 200..299) connection.inputStream else connection.errorStream
            val text = if (stream == null) "" else stream.use { input ->
                val out = ByteArrayOutputStream()
                val buffer = ByteArray(8192)
                var total = 0
                while (true) {
                    val read = input.read(buffer)
                    if (read < 0) break
                    total += read
                    if (total > MAX_RESPONSE_BYTES) throw IOException("Hub response exceeds the size limit")
                    out.write(buffer, 0, read)
                }
                String(out.toByteArray(), Charsets.UTF_8)
            }
            return HttpReply(code, text)
        } finally {
            connection.disconnect()
        }
    }
}

/** Convert Kotlin maps/lists to org.json objects with stable bounded behavior. */
object JsonSupport {
    fun wrap(value: Any?): Any {
        return when (value) {
            null -> JSONObject.NULL
            is JSONObject, is JSONArray -> value
            is Map<*, *> -> JSONObject().also { obj ->
                for ((key, item) in value) obj.put(key.toString(), wrap(item))
            }
            is Iterable<*> -> JSONArray().also { arr ->
                for (item in value) arr.put(wrap(item))
            }
            is Boolean, is Int, is Long, is Double, is Float, is String -> value
            else -> value.toString()
        }
    }

    fun obj(map: Map<String, Any?>): JSONObject = wrap(map) as JSONObject

    fun parse(text: String): JSONObject = JSONObject(text)
}

class PairingClient(private val hubUrl: String) {
    companion object {
        const val MAX_COMMAND_ID_LENGTH = 64

        fun normalizeHubUrl(input: String): String? {
            val trimmed = input.trim().trimEnd('/')
            if (trimmed.length !in 1..2048) return null
            if (!trimmed.startsWith("http://") && !trimmed.startsWith("https://")) return null
            if (trimmed.any { it.code < 33 || it.code == 127 }) return null
            return trimmed
        }

        fun isValidCommandId(id: String): Boolean {
            if (id.isEmpty() || id.indexOf('\u0000') >= 0) return false
            if (id.codePointCount(0, id.length) > MAX_COMMAND_ID_LENGTH) return false
            var index = 0
            while (index < id.length) {
                val codePoint = id.codePointAt(index)
                if (codePoint in 0xD800..0xDFFF) return false
                index += Character.charCount(codePoint)
            }
            return true
        }

        private val DEVICE_CODE = Regex("[0-9a-f]{64}")
        private val DEVICE_ID = Regex("dev_[0-9a-f]{16}")
        private val DEVICE_TOKEN = Regex("hda_[A-Za-z0-9_-]{32,128}")
    }

    /** Parse a poll body and reject malformed command ids instead of dropping them. */
    fun parseCommand(body: String): JSONObject? {
        val json = try {
            JsonSupport.parse(body)
        } catch (error: Exception) {
            throw IOException("Hub returned invalid poll JSON")
        }
        val rawCommand = json.opt("command")
        if (rawCommand == null || rawCommand == JSONObject.NULL) return null
        if (rawCommand !is JSONObject) {
            throw IOException("Hub returned an invalid command")
        }
        val id = rawCommand.opt("id") as? String
        if (id == null || !isValidCommandId(id)) {
            throw IOException("Hub returned a command with an invalid id")
        }
        return rawCommand
    }

    fun register(name: String, version: String): Registration {
        val body = JsonSupport.obj(
            mapOf(
                "name" to name.take(64),
                "platform" to "android",
                "version" to version.take(32),
            ),
        )
        val reply = HttpJson.request("POST", "$hubUrl/api/agent/register", body)
        if (reply.code != 200) throw HttpFailure(reply.code, "Registration failed (HTTP ${reply.code})")
        val json = try {
            JsonSupport.parse(reply.body)
        } catch (error: Exception) {
            throw IOException("Hub returned invalid registration JSON")
        }
        val deviceCode = json.optString("device_code", "")
        val userCode = json.optString("user_code", "")
        val verificationUrl = json.optString("verification_url", "")
        val validCode = userCode.length == 4 && userCode.all { it in 'A'..'Z' && it != 'I' && it != 'O' }
        if (!DEVICE_CODE.matches(deviceCode) || !validCode ||
            (!verificationUrl.startsWith("http://") && !verificationUrl.startsWith("https://"))
        ) {
            throw IOException("Hub returned an invalid registration response")
        }
        return Registration(
            deviceCode = deviceCode,
            userCode = userCode,
            verificationUrl = verificationUrl,
            expiresIn = json.optInt("expires_in", 600).coerceIn(30, 3600),
            pollInterval = json.optInt("poll_interval", 2).coerceIn(1, 30),
        )
    }

    fun pollToken(deviceCode: String): TokenResult {
        val reply = HttpJson.request(
            "POST",
            "$hubUrl/api/agent/token",
            JsonSupport.obj(mapOf("device_code" to deviceCode)),
        )
        if (reply.code == 404) return TokenResult.Expired
        if (reply.code == 429) return TokenResult.Pending
        if (reply.code != 200) throw HttpFailure(reply.code, "Pairing status check failed (HTTP ${reply.code})")
        val json = try {
            JsonSupport.parse(reply.body)
        } catch (error: Exception) {
            throw IOException("Hub returned invalid pairing JSON")
        }
        return when (json.optString("status", "")) {
            "pending" -> TokenResult.Pending
            "approved" -> {
                val deviceId = json.optString("device_id", "")
                val deviceToken = json.optString("device_token", "")
                if (!DEVICE_ID.matches(deviceId) || !DEVICE_TOKEN.matches(deviceToken)) {
                    throw IOException("Hub returned invalid device credentials")
                }
                TokenResult.Approved(deviceId, deviceToken)
            }
            "denied" -> TokenResult.Denied
            "expired" -> TokenResult.Expired
            else -> throw IOException("Hub returned an unknown pairing status")
        }
    }

    fun pollCommands(token: String, waitSeconds: Int = 25): HttpReply {
        val wait = waitSeconds.coerceIn(0, 25)
        return HttpJson.request(
            "GET",
            "$hubUrl/api/agent/poll?wait=$wait",
            headers = mapOf("Authorization" to "Bearer $token"),
            connectTimeoutMs = 10_000,
            readTimeoutMs = (wait + 15) * 1000,
        )
    }

    fun postResult(token: String, payload: JSONObject): HttpReply {
        return HttpJson.request(
            "POST",
            "$hubUrl/api/agent/result",
            payload,
            headers = mapOf("Authorization" to "Bearer $token"),
            connectTimeoutMs = 10_000,
            readTimeoutMs = 25_000,
        )
    }
}
