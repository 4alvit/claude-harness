package xyz.harness.deviceagent

import android.accessibilityservice.AccessibilityService
import android.accessibilityservice.GestureDescription
import android.content.Intent
import android.content.pm.PackageManager
import android.content.pm.ResolveInfo
import android.graphics.Bitmap
import android.graphics.Path
import android.graphics.Rect
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.view.Display
import android.view.accessibility.AccessibilityEvent
import android.view.accessibility.AccessibilityNodeInfo
import android.view.accessibility.AccessibilityWindowInfo
import org.json.JSONArray
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.util.ArrayDeque
import java.util.concurrent.CountDownLatch
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicReference

/** A bounded action failure; the message is safe to return to the paired hub. */
class DeviceActionException(message: String) : Exception(message)

/**
 * Android accessibility backend for the Harness Device Agent.
 *
 * It prefers accessibility node actions (which can work on non-focused windows
 * that expose nodes) and falls back to gestures only when the target window is
 * active/topmost. Arbitrary key injection is not available without root/ADB.
 */
class AgentAccessibilityService : AccessibilityService() {
    companion object {
        @Volatile
        var active: AgentAccessibilityService? = null
            private set
    }

    private lateinit var overlay: CursorOverlay
    private val screenshotExecutor = Executors.newSingleThreadExecutor()
    private val labelCache = HashMap<String, String>()
    private var lastCursorX = 0
    private var lastCursorY = 0

    override fun onCreate() {
        super.onCreate()
        overlay = CursorOverlay(this)
        active = this
    }

    override fun onServiceConnected() {
        super.onServiceConnected()
        active = this
    }

    override fun onDestroy() {
        overlay.destroy()
        screenshotExecutor.shutdownNow()
        if (active === this) active = null
        super.onDestroy()
    }

    override fun onAccessibilityEvent(event: AccessibilityEvent?) {
        // Events are not retained; every command observes fresh state.
    }

    override fun onInterrupt() {
        // No long-running operation is interrupted by the system here.
    }

    /** Execute one validated protocol action. Called on the main looper by AgentService. */
    fun execute(action: String, args: JSONObject): Map<String, Any?> {
        return when (action) {
            "info" -> { checkKeys(args); info() }
            "list_apps" -> { checkKeys(args); listApps() }
            "list_windows" -> listWindows(args)
            "screenshot" -> screenshot(args)
            "ui_tree" -> uiTree(args)
            "click" -> click(args)
            "move" -> move(args)
            "type" -> typeText(args)
            "key" -> key(args)
            "scroll" -> scroll(args)
            "drag" -> drag(args)
            "set_value" -> setValue(args)
            "launch_app" -> launchApp(args)
            "open_url" -> openUrl(args)
            "cursor" -> cursor(args)
            else -> throw DeviceActionException("Unknown device action")
        }
    }

    // -- argument helpers -------------------------------------------------

    private fun checkKeys(args: JSONObject, vararg allowed: String) {
        val keys = args.keys()
        while (keys.hasNext()) {
            val key = keys.next()
            if (key !in allowed) throw DeviceActionException("Unknown argument field: $key")
        }
    }

    private fun requireValue(args: JSONObject, key: String): Any {
        if (!args.has(key) || args.isNull(key)) throw DeviceActionException("Missing argument: $key")
        return args.opt(key)
    }

    private fun intArg(args: JSONObject, key: String, min: Int, max: Int): Int {
        val raw = requireValue(args, key)
        if (raw !is Number) throw DeviceActionException("$key must be an integer")
        if (raw is Double || raw is Float) throw DeviceActionException("$key must be an integer")
        val value = raw.toLong()
        if (value < min || value > max) throw DeviceActionException("$key must be between $min and $max")
        return value.toInt()
    }

    private fun optionalInt(args: JSONObject, key: String, min: Int, max: Int, default: Int): Int {
        if (!args.has(key) || args.isNull(key)) return default
        return intArg(args, key, min, max)
    }

    private fun optionalIntOrNull(args: JSONObject, key: String, min: Int, max: Int): Int? {
        if (!args.has(key) || args.isNull(key)) return null
        return intArg(args, key, min, max)
    }

    private fun stringArg(args: JSONObject, key: String, maxLength: Int, allowEmpty: Boolean = false): String {
        val raw = requireValue(args, key)
        if (raw !is String) throw DeviceActionException("$key must be a string")
        if (!allowEmpty && raw.isEmpty()) throw DeviceActionException("$key must not be empty")
        if (raw.length > maxLength) throw DeviceActionException("$key exceeds the size limit")
        if (raw.contains('\u0000')) throw DeviceActionException("$key contains invalid characters")
        return raw
    }

    private fun optionalString(args: JSONObject, key: String, maxLength: Int): String? {
        if (!args.has(key) || args.isNull(key)) return null
        return stringArg(args, key, maxLength)
    }

    private fun boolArg(args: JSONObject, key: String, default: Boolean): Boolean {
        if (!args.has(key) || args.isNull(key)) return default
        val raw = args.opt(key)
        if (raw !is Boolean) throw DeviceActionException("$key must be a boolean")
        return raw
    }

    private fun pointArg(args: JSONObject, key: String): Pair<Int, Int> {
        val raw = requireValue(args, key)
        if (raw !is JSONArray || raw.length() != 2) throw DeviceActionException("$key must be [x, y]")
        val coordinates = IntArray(2)
        for (index in 0..1) {
            val value = raw.opt(index)
            if (value !is Number) throw DeviceActionException("$key must contain integers")
            if (value is Double || value is Float) throw DeviceActionException("$key must contain integers")
            val number = value.toLong()
            if (number < 0 || number > 32768) throw DeviceActionException("$key coordinates are out of range")
            coordinates[index] = number.toInt()
        }
        return Pair(coordinates[0], coordinates[1])
    }

    private fun targetArguments(args: JSONObject): Pair<Int?, String?> {
        val windowId = optionalIntOrNull(args, "window_id", 1, Int.MAX_VALUE)
        val app = optionalString(args, "app", 128)
        if (windowId != null && app != null) throw DeviceActionException("Specify window_id or app, not both")
        return Pair(windowId, app)
    }

    // -- observation ------------------------------------------------------

    private fun info(): Map<String, Any?> {
        val metrics = resources.displayMetrics
        val cursor = overlay.position()
        return linkedMapOf(
            "platform" to "android",
            "backend" to "android-accessibility",
            "os" to "Android ${Build.VERSION.RELEASE}",
            "sdk" to Build.VERSION.SDK_INT,
            "model" to Build.MODEL,
            "app_version" to "1.0",
            "display" to linkedMapOf(
                "width" to metrics.widthPixels,
                "height" to metrics.heightPixels,
                "scale" to metrics.density,
            ),
            "permissions" to linkedMapOf(
                "accessibility" to true,
                "screen_recording" to false,
                "overlay" to true,
            ),
            "capabilities" to linkedMapOf(
                "background_input" to "node_actions_best_effort",
                "virtual_cursor" to true,
                "ui_tree" to true,
                "screenshot" to (Build.VERSION.SDK_INT >= 30),
                "node_actions" to true,
                "gestures" to true,
                "arbitrary_keys" to false,
            ),
            "virtual_cursor" to overlay.visible,
            "cursor" to linkedMapOf(
                "x" to cursor.first,
                "y" to cursor.second,
                "visible" to overlay.visible,
            ),
            "limitations" to listOf(
                "Gestures and drags reach the topmost visible window only.",
                "Background actions work only through accessibility node actions exposed by the app.",
                "Arbitrary hardware key injection needs root or ADB and is not supported.",
                "Screenshots require Android 11 (API 30) or newer.",
                "Some WebViews and custom-drawn apps expose few or no accessibility nodes.",
            ),
        )
    }

    @Suppress("DEPRECATION")
    private fun queryLauncherActivities(intent: Intent): List<ResolveInfo> =
        if (Build.VERSION.SDK_INT >= 33) {
            packageManager.queryIntentActivities(intent, PackageManager.ResolveInfoFlags.of(0))
        } else {
            packageManager.queryIntentActivities(intent, 0)
        }

    private fun listApps(): Map<String, Any?> {
        val intent = Intent(Intent.ACTION_MAIN, null).addCategory(Intent.CATEGORY_LAUNCHER)
        val resolved = try {
            queryLauncherActivities(intent)
        } catch (error: Exception) {
            throw DeviceActionException("Could not read installed applications")
        }
        val seen = HashSet<String>()
        val apps = ArrayList<Map<String, Any?>>()
        for (entry in resolved) {
            val pkg = entry.activityInfo?.packageName ?: continue
            if (pkg.isEmpty() || !seen.add(pkg)) continue
            val label = try {
                entry.loadLabel(packageManager).toString().take(200)
            } catch (error: Exception) {
                pkg
            }
            apps.add(linkedMapOf("name" to label, "app" to pkg, "package" to pkg))
            if (apps.size >= 200) break
        }
        return linkedMapOf("apps" to apps)
    }

    private fun allWindows(): List<AccessibilityWindowInfo> {
        return try {
            windows ?: emptyList()
        } catch (error: Exception) {
            emptyList()
        }
    }

    private fun windowPackage(window: AccessibilityWindowInfo): String {
        val root = try {
            window.root
        } catch (error: Exception) {
            null
        }
        return root?.packageName?.toString() ?: ""
    }

    private fun packageLabel(pkg: String): String {
        if (pkg.isEmpty()) return ""
        labelCache[pkg]?.let { return it }
        val label = try {
            val info = packageManager.getApplicationInfo(pkg, 0)
            packageManager.getApplicationLabel(info).toString()
        } catch (error: Exception) {
            pkg
        }
        labelCache[pkg] = label
        return label
    }

    private fun windowMatchesApp(window: AccessibilityWindowInfo, app: String): Boolean {
        val pkg = windowPackage(window)
        if (pkg.isEmpty()) return false
        return pkg.equals(app, ignoreCase = true) || packageLabel(pkg).equals(app, ignoreCase = true)
    }

    private fun windowTypeName(window: AccessibilityWindowInfo): String {
        return when (window.type) {
            AccessibilityWindowInfo.TYPE_APPLICATION -> "application"
            AccessibilityWindowInfo.TYPE_INPUT_METHOD -> "input_method"
            AccessibilityWindowInfo.TYPE_SYSTEM -> "system"
            AccessibilityWindowInfo.TYPE_ACCESSIBILITY_OVERLAY -> "accessibility_overlay"
            AccessibilityWindowInfo.TYPE_SPLIT_SCREEN_DIVIDER -> "split_screen_divider"
            else -> "unknown"
        }
    }

    private fun findTargetWindow(windowId: Int?, app: String?): AccessibilityWindowInfo {
        val windows = allWindows()
        if (windowId != null) {
            return windows.firstOrNull { it.id == windowId && it.id > 0 }
                ?: throw DeviceActionException("Target window is no longer present; observe again")
        }
        if (app != null) {
            return windows.firstOrNull { windowMatchesApp(it, app) }
                ?: throw DeviceActionException("No visible window belongs to the requested app; observe again")
        }
        return windows.firstOrNull { it.isActive }
            ?: windows.firstOrNull { it.isFocused }
            ?: windows.firstOrNull()
            ?: throw DeviceActionException("No accessibility window is available")
    }

    private fun rectMap(rect: Rect): Map<String, Int> = linkedMapOf(
        "x" to rect.left,
        "y" to rect.top,
        "width" to rect.width(),
        "height" to rect.height(),
    )

    private fun listWindows(args: JSONObject): Map<String, Any?> {
        checkKeys(args, "app", "pid")
        val app = optionalString(args, "app", 128)
        if (args.has("pid") && !args.isNull("pid")) {
            intArg(args, "pid", 1, Int.MAX_VALUE)
            throw DeviceActionException("pid filtering is not supported on Android; filter by app instead")
        }
        val rows = ArrayList<Map<String, Any?>>()
        for (window in allWindows()) {
            if (window.id <= 0) continue
            if (app != null && !windowMatchesApp(window, app)) continue
            val bounds = Rect()
            window.getBoundsInScreen(bounds)
            val pkg = windowPackage(window)
            val root = try {
                window.root
            } catch (error: Exception) {
                null
            }
            val title = (window.title?.toString()
                ?: root?.text?.toString()
                ?: root?.contentDescription?.toString()
                ?: "").take(200)
            val row = linkedMapOf<String, Any?>(
                "window_id" to window.id,
                "app" to if (pkg.isNotEmpty()) pkg else packageLabel(pkg),
                "package" to pkg,
                "label" to packageLabel(pkg),
                "title" to title,
                "bounds" to rectMap(bounds),
                "active" to window.isActive,
                "focused" to window.isFocused,
                "on_screen" to true,
                "type" to windowTypeName(window),
            )
            rows.add(row)
            if (rows.size >= 200) break
        }
        return linkedMapOf("windows" to rows)
    }

    private fun uiTree(args: JSONObject): Map<String, Any?> {
        checkKeys(args, "window_id", "app", "max_nodes", "max_depth")
        val (windowId, app) = targetArguments(args)
        val maxNodes = optionalInt(args, "max_nodes", 1, 600, 300)
        val maxDepth = optionalInt(args, "max_depth", 0, 16, 8)
        val window = findTargetWindow(windowId, app)
        val root = window.root ?: throw DeviceActionException("Target window has no accessible root node")
        val collector = TreeCollector(maxNodes, maxDepth)
        collector.visit(root, "w${window.id}", null, 0)
        val pkg = windowPackage(window)
        val bounds = Rect()
        window.getBoundsInScreen(bounds)
        return linkedMapOf(
            "window_id" to window.id,
            "app" to if (pkg.isNotEmpty()) pkg else packageLabel(pkg),
            "package" to pkg,
            "window_bounds" to rectMap(bounds),
            "coordinate_space" to "screen_pixels",
            "untrusted_content" to true,
            "truncated" to collector.truncated,
            "nodes" to collector.nodes,
        )
    }

    private inner class TreeCollector(private val maxNodes: Int, private val maxDepth: Int) {
        val nodes = ArrayList<Map<String, Any?>>()
        var truncated = false

        fun visit(node: AccessibilityNodeInfo, ref: String, parentRef: String?, depth: Int) {
            if (nodes.size >= maxNodes) {
                truncated = true
                return
            }
            nodes.add(nodeMap(node, ref, parentRef))
            val children = try {
                node.childCount
            } catch (error: Exception) {
                0
            }
            if (depth >= maxDepth) {
                if (children > 0) truncated = true
                return
            }
            for (index in 0 until children) {
                if (nodes.size >= maxNodes) {
                    truncated = true
                    break
                }
                val child = try {
                    node.getChild(index)
                } catch (error: Exception) {
                    null
                } ?: continue
                visit(child, "$ref/$index", ref, depth + 1)
            }
        }
    }

    private fun safeText(value: CharSequence?, limit: Int = 500): String? {
        if (value == null) return null
        val text = value.toString()
        return if (text.length > limit) text.substring(0, limit) else text
    }

    private fun nodeMap(node: AccessibilityNodeInfo, ref: String, parentRef: String?): Map<String, Any?> {
        val bounds = Rect()
        try {
            node.getBoundsInScreen(bounds)
        } catch (error: Exception) {
            bounds.setEmpty()
        }
        val password = try {
            node.isPassword
        } catch (error: Exception) {
            false
        }
        val text = if (password) null else safeText(node.text)
        val content = if (password) null else safeText(node.contentDescription)
        val actions = ArrayList<String>()
        fun flag(predicate: () -> Boolean, name: String) {
            try {
                if (predicate()) actions.add(name)
            } catch (error: Exception) {
                // Ignore an unstable node property.
            }
        }
        flag({ node.isClickable }, "click")
        flag({ node.isLongClickable }, "long_click")
        flag({ node.isScrollable }, "scroll")
        flag({ node.isEditable }, "set_text")
        flag({ node.isFocusable }, "focus")
        flag({ node.isCheckable }, "toggle")
        val out = linkedMapOf<String, Any?>()
        out["ref"] = ref
        if (parentRef != null) out["parent_ref"] = parentRef
        out["role"] = node.className?.toString() ?: "View"
        out["title"] = text ?: content
        out["description"] = content
        out["value"] = text
        out["secure"] = password
        out["identifier"] = node.viewIdResourceName
        out["enabled"] = try { node.isEnabled } catch (error: Exception) { false }
        out["focused"] = try { node.isFocused } catch (error: Exception) { false }
        out["clickable"] = try { node.isClickable } catch (error: Exception) { false }
        out["editable"] = try { node.isEditable } catch (error: Exception) { false }
        out["bounds"] = rectMap(bounds)
        out["actions"] = actions
        return out
    }

    // -- element references and geometry ----------------------------------

    private data class ParsedRef(val windowId: Int, val path: List<Int>)

    private fun parseRef(ref: String): ParsedRef {
        val match = Regex("w([0-9]{1,6})((?:/[0-9]{1,4})*)").matchEntire(ref)
            ?: throw DeviceActionException("Invalid element ref")
        val windowId = match.groupValues[1].toIntOrNull()
            ?: throw DeviceActionException("Invalid element ref")
        if (windowId <= 0) throw DeviceActionException("Invalid element ref")
        val rest = match.groupValues[2]
        val path = if (rest.isEmpty()) {
            emptyList()
        } else {
            rest.trimStart('/').split('/').map {
                it.toIntOrNull() ?: throw DeviceActionException("Invalid element ref")
            }
        }
        return ParsedRef(windowId, path)
    }

    private fun windowFromRef(parsed: ParsedRef, requestedWindowId: Int?, requestedApp: String?): AccessibilityWindowInfo {
        if (requestedWindowId != null && requestedWindowId != parsed.windowId) {
            throw DeviceActionException("ref belongs to a different window")
        }
        if (requestedApp != null) {
            val window = findTargetWindow(null, requestedApp)
            if (window.id != parsed.windowId) throw DeviceActionException("ref belongs to a different window")
            return window
        }
        return findTargetWindow(parsed.windowId, null)
    }

    private fun resolveNode(window: AccessibilityWindowInfo, parsed: ParsedRef): AccessibilityNodeInfo {
        if (parsed.windowId != window.id) throw DeviceActionException("Element ref is stale; observe again")
        var node = window.root ?: throw DeviceActionException("Target window has no accessible root node")
        for (index in parsed.path) {
            val count = try {
                node.childCount
            } catch (error: Exception) {
                0
            }
            if (index < 0 || index >= count) throw DeviceActionException("Element ref is stale; observe again")
            node = try {
                node.getChild(index)
            } catch (error: Exception) {
                null
            } ?: throw DeviceActionException("Element ref is stale; observe again")
        }
        return node
    }

    private fun containsPoint(node: AccessibilityNodeInfo, x: Int, y: Int): Boolean {
        val rect = Rect()
        try {
            node.getBoundsInScreen(rect)
        } catch (error: Exception) {
            return false
        }
        return rect.contains(x, y)
    }

    private fun findDeepestNode(
        node: AccessibilityNodeInfo,
        x: Int,
        y: Int,
        predicate: (AccessibilityNodeInfo) -> Boolean,
        depth: Int,
        budget: IntArray,
    ): AccessibilityNodeInfo? {
        if (depth > 40 || budget[0] <= 0) return null
        if (!containsPoint(node, x, y)) return null
        budget[0]--
        val children = try {
            node.childCount
        } catch (error: Exception) {
            0
        }
        for (index in 0 until children) {
            val child = try {
                node.getChild(index)
            } catch (error: Exception) {
                null
            } ?: continue
            val found = findDeepestNode(child, x, y, predicate, depth + 1, budget)
            if (found != null) return found
        }
        return if (predicate(node)) node else null
    }

    private fun displaySize(): Pair<Int, Int> {
        val metrics = resources.displayMetrics
        return Pair(metrics.widthPixels, metrics.heightPixels)
    }

    private fun pointFor(window: AccessibilityWindowInfo?, x: Int, y: Int): Pair<Int, Int> {
        if (window != null) {
            val bounds = Rect()
            window.getBoundsInScreen(bounds)
            if (x < 0 || y < 0 || x >= bounds.width() || y >= bounds.height()) {
                throw DeviceActionException("Coordinates are outside the target window bounds")
            }
            return Pair(bounds.left + x, bounds.top + y)
        }
        val (width, height) = displaySize()
        if (x < 0 || y < 0 || x >= width || y >= height) {
            throw DeviceActionException("Coordinates are outside the display bounds")
        }
        return Pair(x, y)
    }

    private fun pointMap(x: Int, y: Int): Map<String, Int> = linkedMapOf("x" to x, "y" to y)

    private fun dispatchReceipt(method: String, extra: Map<String, Any?> = emptyMap()): Map<String, Any?> {
        val out = LinkedHashMap<String, Any?>()
        out["dispatch_state"] = "dispatched"
        out["outcome_verified"] = false
        out["requires_fresh_observation"] = true
        out["method"] = method
        for ((key, value) in extra) out[key] = value
        return out
    }

    // -- virtual cursor ---------------------------------------------------

    private fun showCursor(screenX: Int, screenY: Int): Boolean {
        val shown = overlay.showAt(screenX, screenY)
        if (shown) {
            lastCursorX = screenX
            lastCursorY = screenY
        }
        return shown
    }

    private fun cursorMap(screenX: Int, screenY: Int, visible: Boolean): Map<String, Any?> =
        linkedMapOf("x" to screenX, "y" to screenY, "visible" to visible, "coordinate_space" to "screen_pixels")

    private fun cursor(args: JSONObject): Map<String, Any?> {
        checkKeys(args, "visible")
        val visible = boolArg(args, "visible", false)
        if (visible) {
            if (!overlay.visible) {
                val (width, height) = displaySize()
                val x = if (lastCursorX > 0 || lastCursorY > 0) lastCursorX else width / 2
                val y = if (lastCursorX > 0 || lastCursorY > 0) lastCursorY else height / 2
                if (!showCursor(x, y)) throw DeviceActionException("Virtual cursor overlay could not be shown")
            }
            return dispatchReceipt("overlay_cursor", mapOf("cursor" to cursorMap(lastCursorX, lastCursorY, true)))
        }
        overlay.hide()
        return dispatchReceipt("overlay_cursor", mapOf("cursor" to linkedMapOf("visible" to false)))
    }

    // -- control actions --------------------------------------------------

    private fun click(args: JSONObject): Map<String, Any?> {
        checkKeys(args, "x", "y", "window_id", "app", "ref", "button", "count", "activate")
        val button = optionalString(args, "button", 16) ?: "left"
        if (button !in setOf("left", "right", "middle")) {
            throw DeviceActionException("button must be left, right or middle")
        }
        val count = optionalInt(args, "count", 1, 3, 1)
        if (boolArg(args, "activate", false)) {
            throw DeviceActionException("activate is not supported on Android; use node actions or open the app explicitly")
        }
        val (windowId, app) = targetArguments(args)
        val ref = optionalString(args, "ref", 128)
        if (ref != null) {
            if (args.has("x") || args.has("y")) throw DeviceActionException("Specify ref or x/y coordinates, not both")
            if (button == "middle") throw DeviceActionException("Middle click is not supported on Android")
            val parsed = parseRef(ref)
            val window = windowFromRef(parsed, windowId, app)
            val node = resolveNode(window, parsed)
            val action = if (button == "right") AccessibilityNodeInfo.ACTION_LONG_CLICK else AccessibilityNodeInfo.ACTION_CLICK
            var performed = 0
            for (index in 0 until count) {
                val ok = try {
                    node.performAction(action)
                } catch (error: Exception) {
                    false
                }
                if (!ok) break
                performed++
            }
            if (performed == 0) {
                throw DeviceActionException("The accessibility node rejected the click action; observe again")
            }
            val bounds = Rect()
            try {
                node.getBoundsInScreen(bounds)
            } catch (error: Exception) {
                bounds.setEmpty()
            }
            showCursor(bounds.centerX(), bounds.centerY())
            return dispatchReceipt(
                "node_action",
                linkedMapOf("ref" to ref, "window_id" to window.id, "button" to button, "count" to performed),
            )
        }
        val x = intArg(args, "x", 0, 32768)
        val y = intArg(args, "y", 0, 32768)
        val targetWindow = if (windowId != null || app != null) findTargetWindow(windowId, app) else null
        val (screenX, screenY) = pointFor(targetWindow, x, y)
        showCursor(screenX, screenY)
        val window = targetWindow ?: findTargetWindow(null, null)
        val root = try {
            window.root
        } catch (error: Exception) {
            null
        }
        if (root != null) {
            val node = findDeepestNode(
                root,
                screenX,
                screenY,
                { node -> node.isEnabled && node.isClickable },
                0,
                intArrayOf(2500),
            )
            if (node != null) {
                val action = if (button == "right") AccessibilityNodeInfo.ACTION_LONG_CLICK else AccessibilityNodeInfo.ACTION_CLICK
                var performed = 0
                for (index in 0 until count) {
                    val ok = try {
                        node.performAction(action)
                    } catch (error: Exception) {
                        false
                    }
                    if (!ok) break
                    performed++
                }
                if (performed > 0) {
                    return dispatchReceipt(
                        "node_action",
                        linkedMapOf(
                            "window_id" to window.id,
                            "point" to pointMap(screenX, screenY),
                            "button" to button,
                            "count" to performed,
                        ),
                    )
                }
            }
        }
        val inBackground = targetWindow != null && !targetWindow.isActive && !targetWindow.isFocused
        if (inBackground) {
            throw DeviceActionException(
                "No accessible clickable element at that point in the background window; " +
                    "use an element ref or bring the app forward",
            )
        }
        if (button == "middle") throw DeviceActionException("Middle click is not supported on Android")
        val accepted = if (button == "right") {
            dispatchLongPress(screenX, screenY)
        } else {
            dispatchTap(screenX, screenY, count)
        }
        if (!accepted) throw DeviceActionException("Android rejected the gesture; no click was dispatched")
        return dispatchReceipt(
            "gesture",
            linkedMapOf(
                "window_id" to window.id,
                "point" to pointMap(screenX, screenY),
                "button" to button,
                "count" to count,
            ),
        )
    }

    private fun move(args: JSONObject): Map<String, Any?> {
        checkKeys(args, "x", "y", "window_id", "app")
        val x = intArg(args, "x", 0, 32768)
        val y = intArg(args, "y", 0, 32768)
        val (windowId, app) = targetArguments(args)
        val window = if (windowId != null || app != null) findTargetWindow(windowId, app) else null
        val (screenX, screenY) = pointFor(window, x, y)
        if (!showCursor(screenX, screenY)) throw DeviceActionException("Virtual cursor overlay could not be shown")
        val extra = linkedMapOf<String, Any?>("cursor" to cursorMap(screenX, screenY, true))
        if (window != null) extra["window_id"] = window.id
        return dispatchReceipt("overlay_cursor", extra)
    }

    private fun findEditableNode(root: AccessibilityNodeInfo): AccessibilityNodeInfo? {
        val queue = ArrayDeque<AccessibilityNodeInfo>()
        queue.add(root)
        var visited = 0
        var editableCount = 0
        var firstEditable: AccessibilityNodeInfo? = null
        while (queue.isNotEmpty() && visited < 2500) {
            val node = queue.removeFirst()
            visited++
            val editable = try {
                node.isEditable && node.isEnabled
            } catch (error: Exception) {
                false
            }
            if (editable) {
                val focused = try {
                    node.isFocused
                } catch (error: Exception) {
                    false
                }
                if (focused) return node
                editableCount++
                if (firstEditable == null) firstEditable = node
            }
            val children = try {
                node.childCount
            } catch (error: Exception) {
                0
            }
            for (index in 0 until children) {
                val child = try {
                    node.getChild(index)
                } catch (error: Exception) {
                    null
                } ?: continue
                queue.add(child)
            }
        }
        if (editableCount == 1) return firstEditable
        if (editableCount > 1) {
            throw DeviceActionException("Multiple editable fields found; observe ui_tree and pass a ref")
        }
        return null
    }

    private fun applyText(node: AccessibilityNodeInfo, text: String, replace: Boolean): Int {
        val existing = try {
            node.text?.toString() ?: ""
        } catch (error: Exception) {
            ""
        }
        val value = if (replace) text else existing + text
        try {
            if (node.isFocusable) node.performAction(AccessibilityNodeInfo.ACTION_FOCUS)
        } catch (error: Exception) {
            // ACTION_SET_TEXT can still succeed without a separate focus action.
        }
        val bundle = Bundle().apply {
            putCharSequence(AccessibilityNodeInfo.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE, value)
        }
        val ok = try {
            node.performAction(AccessibilityNodeInfo.ACTION_SET_TEXT, bundle)
        } catch (error: Exception) {
            false
        }
        if (!ok) throw DeviceActionException("The accessibility node rejected text entry; observe again")
        return value.length
    }

    private fun typeText(args: JSONObject): Map<String, Any?> {
        checkKeys(args, "text", "window_id", "app", "ref", "replace")
        val text = stringArg(args, "text", 4096, allowEmpty = true)
        val replace = boolArg(args, "replace", false)
        val (windowId, app) = targetArguments(args)
        val ref = optionalString(args, "ref", 128)
        if (ref != null) {
            val parsed = parseRef(ref)
            val window = windowFromRef(parsed, windowId, app)
            val node = resolveNode(window, parsed)
            val length = applyText(node, text, replace)
            return dispatchReceipt(
                "node_set_text",
                linkedMapOf("ref" to ref, "window_id" to window.id, "replaced" to replace, "length" to length),
            )
        }
        val window = if (windowId != null || app != null) findTargetWindow(windowId, app) else findTargetWindow(null, null)
        val root = window.root ?: throw DeviceActionException("Target window has no accessible root node")
        val node = findEditableNode(root)
            ?: throw DeviceActionException("No editable field found; observe ui_tree and pass a ref")
        val length = applyText(node, text, replace)
        return dispatchReceipt(
            "node_set_text",
            linkedMapOf("window_id" to window.id, "replaced" to replace, "length" to length),
        )
    }

    private fun setValue(args: JSONObject): Map<String, Any?> {
        checkKeys(args, "ref", "value", "window_id", "app")
        val ref = stringArg(args, "ref", 128)
        val value = stringArg(args, "value", 10000, allowEmpty = true)
        val (windowId, app) = targetArguments(args)
        val parsed = parseRef(ref)
        val window = windowFromRef(parsed, windowId, app)
        val node = resolveNode(window, parsed)
        val length = applyText(node, value, replace = true)
        return dispatchReceipt(
            "node_set_text",
            linkedMapOf("ref" to ref, "window_id" to window.id, "replaced" to true, "length" to length),
        )
    }

    private fun key(args: JSONObject): Map<String, Any?> {
        checkKeys(args, "keys", "window_id", "app")
        val keys = stringArg(args, "keys", 128).trim()
        val (windowId, app) = targetArguments(args)
        if (windowId != null || app != null) {
            val window = findTargetWindow(windowId, app)
            if (!window.isActive && !window.isFocused) {
                throw DeviceActionException("Global key actions apply to the active window only; open the target app first")
            }
        }
        val lower = keys.lowercase()
        val globalAction = when (lower) {
            "back" -> AccessibilityService.GLOBAL_ACTION_BACK
            "home" -> AccessibilityService.GLOBAL_ACTION_HOME
            "recents", "recent_apps" -> AccessibilityService.GLOBAL_ACTION_RECENTS
            "notifications" -> AccessibilityService.GLOBAL_ACTION_NOTIFICATIONS
            "quicksettings", "quick_settings" -> AccessibilityService.GLOBAL_ACTION_QUICK_SETTINGS
            else -> null
        }
        if (globalAction == null) {
            if (lower.contains("+")) {
                throw DeviceActionException("Key combinations are not supported on Android accessibility")
            }
            throw DeviceActionException(
                "Android accessibility cannot inject arbitrary hardware keys without root or ADB; " +
                    "supported keys: back, home, recents, notifications, quicksettings",
            )
        }
        val ok = try {
            performGlobalAction(globalAction)
        } catch (error: Exception) {
            false
        }
        if (!ok) throw DeviceActionException("Android rejected the global action")
        return dispatchReceipt("global_action", mapOf("key" to lower))
    }

    private fun dispatchSwipe(fromX: Int, fromY: Int, toX: Int, toY: Int, durationMs: Int): Boolean {
        val path = Path().apply {
            moveTo(fromX.toFloat(), fromY.toFloat())
            lineTo(toX.toFloat(), toY.toFloat())
        }
        val stroke = GestureDescription.StrokeDescription(path, 0L, durationMs.coerceIn(100, 5000).toLong())
        val gesture = GestureDescription.Builder().addStroke(stroke).build()
        return try {
            dispatchGesture(gesture, null, null)
        } catch (error: Exception) {
            false
        }
    }

    private fun dispatchTap(x: Int, y: Int, count: Int): Boolean {
        val path = Path().apply { moveTo(x.toFloat(), y.toFloat()) }
        val stroke = GestureDescription.StrokeDescription(path, 0L, 60L)
        val gesture = GestureDescription.Builder().addStroke(stroke).build()
        val accepted = try {
            dispatchGesture(gesture, null, null)
        } catch (error: Exception) {
            false
        }
        if (!accepted) return false
        if (count > 1) {
            val handler = Handler(Looper.getMainLooper())
            for (index in 1 until count) {
                handler.postDelayed({
                    try {
                        dispatchGesture(gesture, null, null)
                    } catch (error: Exception) {
                        // Later taps are best-effort; the receipt reports the outcome as unverified.
                    }
                }, 140L * index)
            }
        }
        return true
    }

    private fun dispatchLongPress(x: Int, y: Int): Boolean {
        val path = Path().apply { moveTo(x.toFloat(), y.toFloat()) }
        val stroke = GestureDescription.StrokeDescription(path, 0L, 700L)
        val gesture = GestureDescription.Builder().addStroke(stroke).build()
        return try {
            dispatchGesture(gesture, null, null)
        } catch (error: Exception) {
            false
        }
    }

    private fun scroll(args: JSONObject): Map<String, Any?> {
        checkKeys(args, "x", "y", "window_id", "app", "delta_x", "delta_y")
        val x = intArg(args, "x", 0, 32768)
        val y = intArg(args, "y", 0, 32768)
        val dx = optionalInt(args, "delta_x", -5000, 5000, 0)
        val dy = optionalInt(args, "delta_y", -5000, 5000, 0)
        if (dx == 0 && dy == 0) throw DeviceActionException("delta_x or delta_y must be nonzero")
        val (windowId, app) = targetArguments(args)
        val targetWindow = if (windowId != null || app != null) findTargetWindow(windowId, app) else null
        val (screenX, screenY) = pointFor(targetWindow, x, y)
        showCursor(screenX, screenY)
        val window = targetWindow ?: findTargetWindow(null, null)
        val root = try {
            window.root
        } catch (error: Exception) {
            null
        }
        if (root != null) {
            val node = findDeepestNode(root, screenX, screenY, { it.isEnabled && it.isScrollable }, 0, intArrayOf(2500))
            if (node != null) {
                val action = when {
                    dy > 0 -> AccessibilityNodeInfo.ACTION_SCROLL_BACKWARD
                    dy < 0 -> AccessibilityNodeInfo.ACTION_SCROLL_FORWARD
                    dx > 0 -> AccessibilityNodeInfo.AccessibilityAction.ACTION_SCROLL_RIGHT.id
                    else -> AccessibilityNodeInfo.AccessibilityAction.ACTION_SCROLL_LEFT.id
                }
                val ok = try {
                    node.performAction(action)
                } catch (error: Exception) {
                    false
                }
                if (ok) {
                    return dispatchReceipt(
                        "node_scroll",
                        linkedMapOf("window_id" to window.id, "point" to pointMap(screenX, screenY)),
                    )
                }
            }
        }
        val inBackground = targetWindow != null && !targetWindow.isActive && !targetWindow.isFocused
        if (inBackground) {
            throw DeviceActionException("No scrollable element at that point in the background window; bring the app forward")
        }
        val (width, height) = displaySize()
        val distance = 220
        val endX = (screenX - sign(dx) * distance).coerceIn(0, width - 1)
        val endY = (screenY + sign(dy) * distance).coerceIn(0, height - 1)
        if (endX == screenX && endY == screenY) throw DeviceActionException("Scroll point is at the display edge; observe again")
        if (!dispatchSwipe(screenX, screenY, endX, endY, 320)) {
            throw DeviceActionException("Android rejected the scroll gesture; no scroll was dispatched")
        }
        return dispatchReceipt(
            "gesture",
            linkedMapOf("window_id" to window.id, "point" to pointMap(screenX, screenY)),
        )
    }

    private fun sign(value: Int): Int = when {
        value > 0 -> 1
        value < 0 -> -1
        else -> 0
    }

    private fun drag(args: JSONObject): Map<String, Any?> {
        checkKeys(args, "from", "to", "window_id", "app", "duration_ms")
        val from = pointArg(args, "from")
        val to = pointArg(args, "to")
        val duration = optionalInt(args, "duration_ms", 100, 5000, 400)
        val (windowId, app) = targetArguments(args)
        val window = if (windowId != null || app != null) findTargetWindow(windowId, app) else null
        if (window != null && !window.isActive && !window.isFocused) {
            throw DeviceActionException("Drag gestures cannot target a background window on Android; bring the app forward first")
        }
        val (fromX, fromY) = pointFor(window, from.first, from.second)
        val (toX, toY) = pointFor(window, to.first, to.second)
        if (!dispatchSwipe(fromX, fromY, toX, toY, duration)) {
            throw DeviceActionException("Android rejected the drag gesture; no drag was dispatched")
        }
        showCursor(toX, toY)
        val extra = linkedMapOf<String, Any?>(
            "from" to pointMap(fromX, fromY),
            "to" to pointMap(toX, toY),
            "duration_ms" to duration,
        )
        if (window != null) extra["window_id"] = window.id
        return dispatchReceipt("gesture", extra)
    }

    private fun launchApp(args: JSONObject): Map<String, Any?> {
        checkKeys(args, "target")
        val target = stringArg(args, "target", 512).trim()
        if (!Regex("[A-Za-z][A-Za-z0-9_]*(?:\\.[A-Za-z][A-Za-z0-9_]*)+").matches(target)) {
            throw DeviceActionException("launch_app on Android requires an explicit package name")
        }
        val intent = try {
            packageManager.getLaunchIntentForPackage(target)
        } catch (error: Exception) {
            null
        } ?: throw DeviceActionException("Package has no launchable activity or is not installed")
        intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        try {
            startActivity(intent)
        } catch (error: Exception) {
            throw DeviceActionException("Could not launch the requested package")
        }
        return dispatchReceipt("start_activity", mapOf("package" to target))
    }

    private fun openUrl(args: JSONObject): Map<String, Any?> {
        checkKeys(args, "url", "app")
        val url = stringArg(args, "url", 4096)
        if (!url.startsWith("https://") && !url.startsWith("http://")) {
            throw DeviceActionException("url must use http:// or https://")
        }
        if (url.any { it.code < 33 || it.code == 127 }) {
            throw DeviceActionException("url contains invalid characters")
        }
        val app = optionalString(args, "app", 128)
        if (app != null && !Regex("[A-Za-z][A-Za-z0-9_]*(?:\\.[A-Za-z][A-Za-z0-9_]*)+").matches(app)) {
            throw DeviceActionException("app must be an explicit package name")
        }
        val intent = Intent(Intent.ACTION_VIEW, Uri.parse(url))
        if (app != null) intent.setPackage(app)
        intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        try {
            startActivity(intent)
        } catch (error: Exception) {
            throw DeviceActionException("Could not open the URL on this device")
        }
        val extra = linkedMapOf<String, Any?>()
        if (app != null) extra["package"] = app
        return dispatchReceipt("start_activity", extra)
    }

    // -- screenshot -------------------------------------------------------

    private fun screenshot(args: JSONObject): Map<String, Any?> {
        checkKeys(args, "window_id", "app")
        val (windowId, app) = targetArguments(args)
        if (windowId != null || app != null) {
            // Validate the target so stale targets report an explicit error, but capture the full display.
            findTargetWindow(windowId, app)
        }
        return captureScreenshot()
    }

    private fun captureScreenshot(): Map<String, Any?> {
        if (Build.VERSION.SDK_INT < 30) {
            throw DeviceActionException("Screenshots require Android 11 (API 30) or newer")
        }
        val latch = CountDownLatch(1)
        val holder = AtomicReference<Map<String, Any?>?>(null)
        val failure = AtomicReference<String?>(null)
        try {
            super.takeScreenshot(
                Display.DEFAULT_DISPLAY,
                screenshotExecutor,
                object : AccessibilityService.TakeScreenshotCallback {
                    override fun onSuccess(screenshot: AccessibilityService.ScreenshotResult) {
                        try {
                            holder.set(encodeScreenshot(screenshot))
                        } catch (error: Exception) {
                            failure.set(error.message?.take(2048) ?: "Screenshot encoding failed")
                        } finally {
                            latch.countDown()
                        }
                    }

                    override fun onFailure(errorCode: Int) {
                        failure.set("Android rejected the screenshot request (code $errorCode)")
                        latch.countDown()
                    }
                },
            )
        } catch (error: Exception) {
            throw DeviceActionException("Screenshot request could not be started")
        }
        val finished = try {
            latch.await(10, TimeUnit.SECONDS)
        } catch (interrupted: InterruptedException) {
            Thread.currentThread().interrupt()
            throw DeviceActionException("Screenshot was interrupted")
        }
        if (!finished) throw DeviceActionException("Screenshot timed out")
        failure.get()?.let { throw DeviceActionException(it) }
        return holder.get() ?: throw DeviceActionException("Screenshot failed")
    }

    private fun compressPng(bitmap: Bitmap): ByteArray {
        val output = ByteArrayOutputStream()
        if (!bitmap.compress(Bitmap.CompressFormat.PNG, 100, output)) {
            throw DeviceActionException("Could not encode the screenshot PNG")
        }
        return output.toByteArray()
    }

    private fun encodeScreenshot(screenshot: AccessibilityService.ScreenshotResult): Map<String, Any?> {
        val hardware = screenshot.hardwareBuffer
        var current: Bitmap = try {
            val wrapped = Bitmap.wrapHardwareBuffer(hardware, screenshot.colorSpace)
                ?: throw DeviceActionException("Could not read the screenshot buffer")
            wrapped.copy(Bitmap.Config.ARGB_8888, false)
                ?: throw DeviceActionException("Could not copy the screenshot buffer")
        } finally {
            hardware.close()
        }
        val maxSide = 2048
        if (maxOf(current.width, current.height) > maxSide) {
            val ratio = maxSide.toFloat() / maxOf(current.width, current.height).toFloat()
            val width = (current.width * ratio).toInt().coerceAtLeast(1)
            val height = (current.height * ratio).toInt().coerceAtLeast(1)
            val scaled = Bitmap.createScaledBitmap(current, width, height, true)
            if (scaled !== current) {
                current.recycle()
                current = scaled
            }
        }
        var data = compressPng(current)
        if (data.size > 5_500_000 && maxOf(current.width, current.height) > 1280) {
            val ratio = 1280f / maxOf(current.width, current.height).toFloat()
            val width = (current.width * ratio).toInt().coerceAtLeast(1)
            val height = (current.height * ratio).toInt().coerceAtLeast(1)
            val smaller = Bitmap.createScaledBitmap(current, width, height, true)
            if (smaller !== current) {
                current.recycle()
                current = smaller
            }
            data = compressPng(current)
        }
        if (data.size > 6_000_000) {
            throw DeviceActionException("Screenshot exceeds the size limit even after downscaling")
        }
        val encoded = android.util.Base64.encodeToString(data, android.util.Base64.NO_WRAP)
        return linkedMapOf(
            "png_base64" to encoded,
            "width" to current.width,
            "height" to current.height,
            "coordinate_space" to "screen_pixels",
            "capture_scope" to "full_display",
            "window_isolated" to false,
            "may_include_system_bars" to true,
            "untrusted_content" to true,
        )
    }
}
