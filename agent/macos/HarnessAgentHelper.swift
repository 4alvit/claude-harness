// Harness Device Agent macOS helper.
//
// Persistent line-JSON RPC helper: one JSON request per stdin line, one JSON
// response per stdout line. Stdout is reserved for responses; diagnostics go
// to stderr. It uses Accessibility (AX) for background observation and for
// activating controls without stealing focus; when an AX action is not
// available it posts targeted CoreGraphics events to the target PID with the
// window-under-mouse fields set. The agent's own cursor is an overlay panel
// drawn above normal windows and is never the system pointer.

import AppKit
import ApplicationServices
import CoreGraphics
import Darwin
import Foundation
import ImageIO

struct HelperError: Error {
    let message: String
    init(_ message: String) { self.message = message }
}

let MAX_TEXT = 500
let MAX_NODES_DEFAULT = 300
let MAX_DEPTH_DEFAULT = 8
let MAX_NODES_LIMIT = 600
let MAX_DEPTH_LIMIT = 16
let MAX_SCREENSHOT_BYTES = 6_000_000
let MAIN_THREAD_TIMEOUT: TimeInterval = 10

func fail(_ message: String) -> HelperError { HelperError(message) }

// MARK: - JSON helpers

func jsonLine(_ value: Any) -> Data {
    do {
        let data = try JSONSerialization.data(withJSONObject: value, options: [.sortedKeys])
        return data
    } catch {
        return Data("{\"ok\":false,\"error\":\"Response serialization failed\"}".utf8)
    }
}

func writeLine(_ value: Any) {
    let data = jsonLine(value)
    FileHandle.standardOutput.write(data)
    FileHandle.standardOutput.write(Data([0x0A]))
}

func isBooleanNumber(_ value: Any) -> Bool {
    guard let number = value as? NSNumber else { return false }
    return CFGetTypeID(number) == CFBooleanGetTypeID()
}

func intArg(_ args: [String: Any], _ key: String, required: Bool = false) throws -> Int? {
    guard let raw = args[key] else {
        if required { throw fail("Missing \(key)") }
        return nil
    }
    guard let number = raw as? NSNumber, !isBooleanNumber(raw) else {
        throw fail("\(key) must be an integer")
    }
    return number.intValue
}

func boolArg(_ args: [String: Any], _ key: String) throws -> Bool? {
    guard let raw = args[key] else { return nil }
    guard isBooleanNumber(raw), let number = raw as? NSNumber else {
        throw fail("\(key) must be a boolean")
    }
    return number.boolValue
}

func stringArg(_ args: [String: Any], _ key: String) throws -> String? {
    guard let raw = args[key] else { return nil }
    guard let value = raw as? String else { throw fail("\(key) must be a string") }
    return value
}

func bounded(_ value: String, _ limit: Int = MAX_TEXT) -> String {
    if value.count <= limit { return value }
    let index = value.index(value.startIndex, offsetBy: limit)
    return String(value[..<index])
}

// MARK: - AX helpers

func axCopy(_ element: AXUIElement, _ attribute: String) -> CFTypeRef? {
    var value: CFTypeRef?
    let error = AXUIElementCopyAttributeValue(element, attribute as CFString, &value)
    return error == .success ? value : nil
}

func axString(_ element: AXUIElement, _ attribute: String) -> String? {
    guard let value = axCopy(element, attribute) else { return nil }
    if let string = value as? String { return bounded(string) }
    return nil
}

func axNumber(_ element: AXUIElement, _ attribute: String) -> NSNumber? {
    guard let value = axCopy(element, attribute) else { return nil }
    if let number = value as? NSNumber { return number }
    return nil
}

func axBool(_ element: AXUIElement, _ attribute: String) -> Bool? {
    guard let value = axCopy(element, attribute) else { return nil }
    if let number = value as? NSNumber { return number.boolValue }
    return nil
}

func axPoint(_ element: AXUIElement, _ attribute: String) -> CGPoint? {
    guard let value = axCopy(element, attribute), CFGetTypeID(value) == AXValueGetTypeID() else {
        return nil
    }
    let axValue = value as! AXValue
    var point = CGPoint.zero
    guard AXValueGetValue(axValue, .cgPoint, &point) else { return nil }
    return point
}

func axSize(_ element: AXUIElement, _ attribute: String) -> CGSize? {
    guard let value = axCopy(element, attribute), CFGetTypeID(value) == AXValueGetTypeID() else {
        return nil
    }
    let axValue = value as! AXValue
    var size = CGSize.zero
    guard AXValueGetValue(axValue, .cgSize, &size) else { return nil }
    return size
}

func axChildren(_ element: AXUIElement) -> [AXUIElement] {
    guard let value = axCopy(element, kAXChildrenAttribute as String) else { return [] }
    return (value as? [AXUIElement]) ?? []
}

func axActions(_ element: AXUIElement) -> [String] {
    var names: CFArray?
    let error = AXUIElementCopyActionNames(element, &names)
    guard error == .success, let list = names as? [String] else { return [] }
    return Array(list.prefix(32))
}

func axValueText(_ element: AXUIElement) -> String? {
    guard let value = axCopy(element, kAXValueAttribute as String) else { return nil }
    if let string = value as? String { return bounded(string) }
    if let number = value as? NSNumber { return bounded(number.stringValue) }
    return nil
}

func axWindowBounds(_ element: AXUIElement) -> CGRect? {
    guard let position = axPoint(element, kAXPositionAttribute as String),
          let size = axSize(element, kAXSizeAttribute as String) else { return nil }
    return CGRect(origin: position, size: size)
}

// MARK: - CG window helpers

struct WindowTarget {
    let windowId: UInt32
    let pid: pid_t
    let app: String
    let title: String
    let bounds: CGRect
    let onScreen: Bool
}

func listCGWindows(includeOwn: Bool = false) -> [WindowTarget] {
    let options: CGWindowListOption = [.optionAll, .excludeDesktopElements]
    let all = (CGWindowListCopyWindowInfo(options, kCGNullWindowID) as? [[String: Any]]) ?? []
    let onList = (CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID) as? [[String: Any]]) ?? []
    var onIds = Set<UInt32>()
    for info in onList {
        if let number = info[kCGWindowNumber as String] as? NSNumber {
            onIds.insert(UInt32(truncatingIfNeeded: number.uint64Value))
        }
    }
    var result: [WindowTarget] = []
    let ownPid = getpid()
    for info in all {
        guard let layer = info[kCGWindowLayer as String] as? NSNumber, layer.intValue == 0 else { continue }
        guard let owner = info[kCGWindowOwnerPID as String] as? NSNumber else { continue }
        let pid = pid_t(owner.int32Value)
        if !includeOwn && pid == ownPid { continue }
        guard let number = info[kCGWindowNumber as String] as? NSNumber else { continue }
        guard let boundsDict = info[kCGWindowBounds as String] as? NSDictionary,
              let bounds = CGRect(dictionaryRepresentation: boundsDict as CFDictionary) else { continue }
        if bounds.width < 1 || bounds.height < 1 { continue }
        let windowId = UInt32(truncatingIfNeeded: number.uint64Value)
        let app = (info[kCGWindowOwnerName as String] as? String) ?? ""
        let title = (info[kCGWindowName as String] as? String) ?? ""
        result.append(WindowTarget(windowId: windowId, pid: pid, app: app,
                                   title: title, bounds: bounds, onScreen: onIds.contains(windowId)))
    }
    return result
}

func resolveApplication(_ name: String) throws -> NSRunningApplication {
    let apps = NSWorkspace.shared.runningApplications
    var exact: [NSRunningApplication] = []
    for app in apps {
        if app.bundleIdentifier == name {
            exact.append(app)
        } else if app.localizedName == name {
            exact.append(app)
        }
    }
    if exact.count == 1 { return exact[0] }
    if exact.count > 1 { throw fail("Ambiguous application target") }
    let lower = name.lowercased()
    let folded = apps.filter {
        let localized = ($0.localizedName ?? "").lowercased()
        let bundle = ($0.bundleIdentifier ?? "").lowercased()
        let pathName = ($0.bundleURL?.deletingPathExtension().lastPathComponent ?? "").lowercased()
        return localized == lower || bundle == lower || pathName == lower
    }
    if folded.count > 1 {
        // Prefer the active or regular-policy match if it is unique.
        let active = folded.filter { $0.isActive }
        if active.count == 1 { return active[0] }
        let regular = folded.filter { $0.activationPolicy == .regular }
        if regular.count == 1 { return regular[0] }
        throw fail("Ambiguous application target")
    }
    if folded.count == 1 { return folded[0] }
    throw fail("Target application is not running")
}

func resolveWindowTarget(_ args: [String: Any]) throws -> WindowTarget? {
    let windowId = try intArg(args, "window_id")
    let appName = try stringArg(args, "app")
    if windowId != nil && appName != nil { throw fail("Specify window_id or app, not both") }
    let windows = listCGWindows()
    if let requested = windowId {
        guard let match = windows.first(where: { $0.windowId == UInt32(requested) }) else {
            throw fail("Target window was not found")
        }
        return match
    }
    if let appName = appName {
        let running = try resolveApplication(appName)
        let own = windows.filter { $0.pid == running.processIdentifier }
        if let onScreen = own.first(where: { $0.onScreen }) { return onScreen }
        if let any = own.first { return any }
        throw fail("Target application has no capturable window")
    }
    return nil
}

func resolveRefWindow(_ ref: String) throws -> UInt32 {
    let parts = ref.split(separator: "/")
    guard let first = parts.first, first.hasPrefix("w"),
          let id = UInt32(first.dropFirst()) else {
        throw fail("Invalid element reference")
    }
    return id
}

func resolveTargetForArguments(_ args: [String: Any], ref: String? = nil) throws -> WindowTarget {
    if let ref = ref {
        let refId = try resolveRefWindow(ref)
        let windows = listCGWindows()
        guard let byRef = windows.first(where: { $0.windowId == refId }) else {
            throw fail("Target window was not found")
        }
        if let appName = try stringArg(args, "app") {
            let running = try resolveApplication(appName)
            guard running.processIdentifier == byRef.pid else {
                throw fail("Element reference does not belong to the requested app")
            }
        }
        if let requested = try intArg(args, "window_id"), UInt32(requested) != refId {
            throw fail("Element reference does not belong to the requested window")
        }
        return byRef
    }
    if let target = try resolveWindowTarget(args) { return target }
    throw fail("window_id or app is required for this operation")
}

func axWindows(pid: pid_t) -> [AXUIElement] {
    let app = AXUIElementCreateApplication(pid)
    AXUIElementSetMessagingTimeout(app, 2.0)
    guard let value = axCopy(app, kAXWindowsAttribute as String) else { return [] }
    return (value as? [AXUIElement]) ?? []
}

func matchAXWindow(_ target: WindowTarget) -> AXUIElement? {
    let windows = axWindows(pid: target.pid)
    if windows.isEmpty { return nil }
    var best: AXUIElement?
    var bestScore = -1.0
    for window in windows {
        let title = axString(window, kAXTitleAttribute as String) ?? ""
        let bounds = axWindowBounds(window)
        var score = 0.0
        if title == target.title { score += 4.0 }
        if let bounds = bounds {
            let originDelta = abs(bounds.minX - target.bounds.minX) + abs(bounds.minY - target.bounds.minY)
            let sizeDelta = abs(bounds.width - target.bounds.width) + abs(bounds.height - target.bounds.height)
            if originDelta < 8 && sizeDelta < 8 { score += 6.0 }
            else if originDelta < 30 && sizeDelta < 30 { score += 2.0 }
        }
        if score > bestScore {
            bestScore = score
            best = window
        }
    }
    if bestScore > 0 { return best }
    if windows.count == 1 { return windows[0] }
    return nil
}

func requireAXWindow(_ target: WindowTarget) throws -> AXUIElement {
    guard let window = matchAXWindow(target) else {
        throw fail("Accessibility window was not found for the target")
    }
    return window
}

func elementForRef(_ ref: String, root: AXUIElement, rootWindowId: UInt32) throws -> AXUIElement {
    let parts = ref.split(separator: "/")
    guard let first = parts.first, first == "w\(rootWindowId)" else {
        throw fail("Element reference does not match the target window")
    }
    var element = root
    for component in parts.dropFirst() {
        guard let index = Int(component), index >= 0 else { throw fail("Invalid element reference") }
        let children = axChildren(element)
        guard index < children.count else { throw fail("Element reference is no longer valid") }
        element = children[index]
    }
    return element
}

func resolveRefElement(_ ref: String, args: [String: Any]) throws -> (AXUIElement, WindowTarget) {
    let target = try resolveTargetForArguments(args, ref: ref)
    let root = try requireAXWindow(target)
    let element = try elementForRef(ref, root: root, rootWindowId: target.windowId)
    return (element, target)
}

// MARK: - Virtual cursor overlay

final class CursorView: NSView {
    override func draw(_ dirtyRect: NSRect) {
        NSColor.clear.setFill()
        dirtyRect.fill()
        let width = bounds.width
        let height = bounds.height
        let arrow = NSBezierPath()
        // Arrow pointing up-left; tip is at (3, height - 3).
        arrow.move(to: NSPoint(x: 3, y: height - 3))
        arrow.line(to: NSPoint(x: 3, y: 5))
        arrow.line(to: NSPoint(x: 10, y: 12))
        arrow.line(to: NSPoint(x: 15, y: 4))
        arrow.line(to: NSPoint(x: 20, y: 6))
        arrow.line(to: NSPoint(x: 15, y: 14))
        arrow.line(to: NSPoint(x: width - 4, y: 14))
        arrow.close()
        NSColor(calibratedRed: 1.0, green: 0.84, blue: 0.05, alpha: 0.96).setFill()
        arrow.fill()
        NSColor(calibratedRed: 0.06, green: 0.25, blue: 0.85, alpha: 1.0).setStroke()
        arrow.lineWidth = 2.0
        arrow.stroke()
        // Small agent badge ring to distinguish the overlay from a real pointer.
        let ring = NSBezierPath(ovalIn: NSRect(x: 19, y: height - 9, width: 8, height: 8))
        NSColor(calibratedRed: 0.06, green: 0.25, blue: 0.85, alpha: 0.95).setFill()
        ring.fill()
    }
}

final class CursorOverlay {
    private var panel: NSPanel?
    private let size = NSSize(width: 30, height: 32)
    private(set) var visible = false
    private var globalPosition = CGPoint.zero

    private func primaryHeight() -> CGFloat {
        NSScreen.screens.first?.frame.height ?? 0
    }

    private func appKitOrigin(for global: CGPoint) -> NSPoint {
        // Global CG coordinates use a top-left origin; AppKit uses bottom-left.
        let y = primaryHeight() - global.y
        return NSPoint(x: global.x - 3, y: y - (size.height - 3))
    }

    private func ensurePanel() -> NSPanel {
        if let panel = panel { return panel }
        let created = NSPanel(contentRect: NSRect(origin: .zero, size: size),
                              styleMask: [.borderless, .nonactivatingPanel],
                              backing: .buffered, defer: false)
        created.isOpaque = false
        created.backgroundColor = .clear
        created.hasShadow = false
        created.ignoresMouseEvents = true
        created.level = .screenSaver
        created.collectionBehavior = [.canJoinAllSpaces, .stationary, .ignoresCycle]
        created.hidesOnDeactivate = false
        created.isReleasedWhenClosed = false
        created.contentView = CursorView(frame: NSRect(origin: .zero, size: size))
        panel = created
        return created
    }

    func show(at global: CGPoint) {
        globalPosition = global
        onMainSync {
            let created = self.ensurePanel()
            created.setFrameOrigin(self.appKitOrigin(for: global))
            created.orderFrontRegardless()
            self.visible = true
        }
    }

    func showCurrent() {
        show(at: globalPosition)
    }

    func hide() {
        onMainSync {
            self.panel?.orderOut(nil)
            self.visible = false
        }
    }
}

let cursorOverlay = CursorOverlay()

func onMainSync(_ body: @escaping () -> Void) {
    if Thread.isMainThread { body() } else { DispatchQueue.main.sync(execute: body) }
}

// MARK: - Permissions and info

func screenRecordingGranted() -> Bool {
    if #available(macOS 10.15, *) {
        return CGPreflightScreenCaptureAccess()
    }
    return true
}

func actionInfo(_ args: [String: Any]) throws -> [String: Any] {
    let screen = NSScreen.main ?? NSScreen.screens.first
    let frame = screen?.frame ?? .zero
    let scale = Double(screen?.backingScaleFactor ?? 1.0)
    return [
        "platform": "macos",
        "backend": "macos-helper",
        "os_version": ProcessInfo.processInfo.operatingSystemVersionString,
        "display": [
            "width": Int(round(frame.width)),
            "height": Int(round(frame.height)),
            "scale": scale,
        ],
        "permissions": [
            "accessibility": AXIsProcessTrusted(),
            "screen_recording": screenRecordingGranted(),
        ],
        "capabilities": [
            "background_input": true,
            "virtual_cursor": true,
            "ui_tree": true,
            "screenshot": true,
            "foreground_activation": true,
            "clipboard": false,
        ],
        "virtual_cursor": cursorOverlay.visible,
    ]
}

func actionRequestPermissions(_ args: [String: Any]) throws -> [String: Any] {
    let promptKey = kAXTrustedCheckOptionPrompt.takeUnretainedValue() as String
    let options = [promptKey: true] as CFDictionary
    let accessibility = AXIsProcessTrustedWithOptions(options)
    var screen = screenRecordingGranted()
    if !screen {
        if #available(macOS 10.15, *) {
            screen = CGRequestScreenCaptureAccess()
        }
    }
    return [
        "platform": "macos",
        "accessibility": accessibility,
        "screen_recording": screen,
        "note": "macOS may require restarting the helper after granting Screen Recording; grant access to HarnessAgentHelper in System Settings.",
    ]
}

func actionListApps(_ args: [String: Any]) throws -> [String: Any] {
    var apps: [[String: Any]] = []
    for app in NSWorkspace.shared.runningApplications {
        guard app.activationPolicy != .prohibited else { continue }
        var row: [String: Any] = [
            "name": app.localizedName ?? "",
            "pid": Int(app.processIdentifier),
            "active": app.isActive,
            "hidden": app.isHidden,
        ]
        if let bundle = app.bundleIdentifier { row["bundle_id"] = bundle }
        if let url = app.bundleURL { row["path"] = url.path }
        apps.append(row)
        if apps.count >= 400 { break }
    }
    return ["apps": apps, "truncated": NSWorkspace.shared.runningApplications.count > 400]
}

func actionListWindows(_ args: [String: Any]) throws -> [String: Any] {
    let appFilter = try stringArg(args, "app")?.lowercased()
    let pidFilter = try intArg(args, "pid")
    let matches = listCGWindows().filter { window in
        if let appFilter = appFilter, window.app.lowercased() != appFilter { return false }
        if let pidFilter = pidFilter, Int(window.pid) != pidFilter { return false }
        return true
    }
    let rows: [[String: Any]] = matches.prefix(500).map { window in
        [
            "window_id": Int(window.windowId),
            "app": window.app,
            "pid": Int(window.pid),
            "title": window.title,
            "x": Int(round(window.bounds.minX)),
            "y": Int(round(window.bounds.minY)),
            "width": Int(round(window.bounds.width)),
            "height": Int(round(window.bounds.height)),
            "on_screen": window.onScreen,
        ]
    }
    return ["windows": rows, "truncated": matches.count > 500]
}

// MARK: - UI tree

struct TreeBuilder {
    let maxNodes: Int
    let maxDepth: Int
    var nodes: [[String: Any]] = []
    var truncated = false

    mutating func add(_ element: AXUIElement, ref: String, parentRef: String?, depth: Int) {
        if nodes.count >= maxNodes {
            truncated = true
            return
        }
        let role = axString(element, kAXRoleAttribute as String)
        let subrole = axString(element, kAXSubroleAttribute as String)
        var node: [String: Any] = [
            "ref": ref,
            "role": role ?? "",
            "actions": axActions(element),
        ]
        if let parentRef = parentRef { node["parent_ref"] = parentRef }
        if let subrole = subrole { node["subrole"] = subrole }
        if let title = axString(element, kAXTitleAttribute as String), !title.isEmpty {
            node["title"] = title
        }
        if let description = axString(element, kAXDescriptionAttribute as String), !description.isEmpty {
            node["description"] = description
        }
        if let identifier = axString(element, kAXIdentifierAttribute as String), !identifier.isEmpty {
            node["identifier"] = identifier
        }
        let secure = subrole == "AXSecureTextField"
        if !secure, let value = axValueText(element) {
            node["value"] = value
        } else if secure {
            node["value_redacted"] = true
        }
        if let enabled = axBool(element, kAXEnabledAttribute as String) { node["enabled"] = enabled }
        if let focused = axBool(element, kAXFocusedAttribute as String) { node["focused"] = focused }
        if let selected = axBool(element, kAXSelectedAttribute as String) { node["selected"] = selected }
        if let position = axPoint(element, kAXPositionAttribute as String),
           let size = axSize(element, kAXSizeAttribute as String) {
            node["bounds"] = [
                "x": Int(round(position.x)),
                "y": Int(round(position.y)),
                "width": Int(round(size.width)),
                "height": Int(round(size.height)),
            ]
        }
        nodes.append(node)
        guard depth < maxDepth else {
            if !axChildren(element).isEmpty { truncated = true }
            return
        }
        let children = axChildren(element)
        if children.isEmpty { return }
        for (index, child) in children.enumerated() {
            if nodes.count >= maxNodes {
                truncated = true
                break
            }
            add(child, ref: "\(ref)/\(index)", parentRef: ref, depth: depth + 1)
        }
    }
}

func actionUITree(_ args: [String: Any]) throws -> [String: Any] {
    let target: WindowTarget
    if let explicit = try resolveWindowTarget(args) {
        target = explicit
    } else {
        // Default to the frontmost application's frontmost window.
        guard let front = NSWorkspace.shared.frontmostApplication else {
            throw fail("No frontmost application is available")
        }
        let windows = listCGWindows().filter { $0.pid == front.processIdentifier }
        guard let chosen = windows.first(where: { $0.onScreen }) ?? windows.first else {
            throw fail("Frontmost application has no visible window")
        }
        target = chosen
    }
    let maxNodes = min(max(try intArg(args, "max_nodes") ?? MAX_NODES_DEFAULT, 1), MAX_NODES_LIMIT)
    let maxDepth = min(max(try intArg(args, "max_depth") ?? MAX_DEPTH_DEFAULT, 0), MAX_DEPTH_LIMIT)
    let root = try requireAXWindow(target)
    var builder = TreeBuilder(maxNodes: maxNodes, maxDepth: maxDepth)
    builder.add(root, ref: "w\(target.windowId)", parentRef: nil, depth: 0)
    return [
        "window_id": Int(target.windowId),
        "app": target.app,
        "pid": Int(target.pid),
        "coordinate_space": "window_points",
        "untrusted_content": true,
        "truncated": builder.truncated,
        "nodes": builder.nodes,
    ]
}

// MARK: - Screenshot

func runProcess(_ path: String, _ arguments: [String], timeout: TimeInterval = 10) throws -> Int32 {
    let process = Process()
    process.executableURL = URL(fileURLWithPath: path)
    process.arguments = arguments
    process.standardOutput = FileHandle.nullDevice
    process.standardError = FileHandle.nullDevice
    let semaphore = DispatchSemaphore(value: 0)
    process.terminationHandler = { _ in semaphore.signal() }
    do {
        try process.run()
    } catch {
        throw fail("Cannot start system helper utility")
    }
    if semaphore.wait(timeout: .now() + timeout) == .timedOut {
        process.terminate()
        _ = semaphore.wait(timeout: .now() + 1)
        throw fail("System helper utility timed out")
    }
    return process.terminationStatus
}

func encodePNG(_ image: CGImage, width: Int, height: Int) throws -> Data {
    let colorSpace = CGColorSpaceCreateDeviceRGB()
    guard let context = CGContext(data: nil, width: width, height: height,
                                  bitsPerComponent: 8, bytesPerRow: 0,
                                  space: colorSpace,
                                  bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue) else {
        throw fail("Cannot allocate image buffer")
    }
    context.interpolationQuality = .high
    context.draw(image, in: CGRect(x: 0, y: 0, width: width, height: height))
    guard let scaled = context.makeImage() else { throw fail("Cannot scale screenshot") }
    let data = NSMutableData()
    guard let destination = CGImageDestinationCreateWithData(data, "public.png" as CFString, 1, nil) else {
        throw fail("Cannot encode screenshot")
    }
    CGImageDestinationAddImage(destination, scaled, nil)
    guard CGImageDestinationFinalize(destination) else { throw fail("Cannot encode screenshot") }
    if data.length > MAX_SCREENSHOT_BYTES { throw fail("Screenshot exceeds the size limit") }
    return data as Data
}

func actionScreenshot(_ args: [String: Any]) throws -> [String: Any] {
    guard screenRecordingGranted() else {
        throw fail("Screen Recording permission is required; grant it to Harness Device Agent in System Settings > Privacy & Security > Screen Recording")
    }
    let target = try resolveWindowTarget(args)
    let path = FileManager.default.temporaryDirectory
        .appendingPathComponent("harness-agent-\(UUID().uuidString).png").path
    defer { try? FileManager.default.removeItem(atPath: path) }
    var arguments = ["-x", "-t", "png"]
    var pointWidth: CGFloat
    var pointHeight: CGFloat
    if let target = target {
        arguments.append("-o")
        arguments.append("-l\(target.windowId)")
        pointWidth = target.bounds.width
        pointHeight = target.bounds.height
    } else {
        let frame = (NSScreen.main ?? NSScreen.screens.first)?.frame ?? CGRect(x: 0, y: 0, width: 0, height: 0)
        pointWidth = frame.width
        pointHeight = frame.height
    }
    arguments.append(path)
    let status = try runProcess("/usr/sbin/screencapture", arguments, timeout: 12)
    guard status == 0 else {
        throw fail("Screen capture failed; verify Screen Recording permission and the target window")
    }
    guard let attributes = try? FileManager.default.attributesOfItem(atPath: path),
          let size = attributes[.size] as? NSNumber, size.intValue > 0 else {
        throw fail("Screen capture produced no image")
    }
    if size.intValue > MAX_SCREENSHOT_BYTES * 4 {
        throw fail("Screenshot exceeds the size limit")
    }
    guard let raw = try? Data(contentsOf: URL(fileURLWithPath: path)),
          let source = CGImageSourceCreateWithData(raw as CFData, nil),
          let image = CGImageSourceCreateImageAtIndex(source, 0, nil) else {
        throw fail("Screen capture produced an unreadable image")
    }
    let width = max(1, Int(round(pointWidth)))
    let height = max(1, Int(round(pointHeight)))
    let png = try encodePNG(image, width: width, height: height)
    var result: [String: Any] = [
        "png_base64": png.base64EncodedString(),
        "width": width,
        "height": height,
        "coordinate_space": target == nil ? "screen_points" : "window_points",
        "untrusted_content": true,
        "source_width": image.width,
        "source_height": image.height,
    ]
    if let target = target {
        result["window_id"] = Int(target.windowId)
        result["app"] = target.app
    }
    return result
}

// MARK: - Input

func globalPoint(_ x: Int, _ y: Int, target: WindowTarget?) -> CGPoint {
    if let target = target {
        return CGPoint(x: target.bounds.minX + CGFloat(x), y: target.bounds.minY + CGFloat(y))
    }
    return CGPoint(x: CGFloat(x), y: CGFloat(y))
}

func frontmostPid() -> pid_t? {
    NSWorkspace.shared.frontmostApplication?.processIdentifier
}

typealias CGEventSetWindowLocationFn = @convention(c) (OpaquePointer, CGPoint) -> Void

let privateWindowLocationSetter: CGEventSetWindowLocationFn? = {
    guard let handle = dlopen("/System/Library/PrivateFrameworks/SkyLight.framework/SkyLight", RTLD_NOW),
          let symbol = dlsym(handle, "CGEventSetWindowLocation") else { return nil }
    return unsafeBitCast(symbol, to: CGEventSetWindowLocationFn.self)
}()

func eventWindow(_ event: CGEvent, windowId: UInt32?) {
    guard let windowId = windowId, windowId != 0 else { return }
    event.setIntegerValueField(.mouseEventWindowUnderMousePointer, value: Int64(windowId))
    event.setIntegerValueField(.mouseEventWindowUnderMousePointerThatCanHandleThisEvent, value: Int64(windowId))
}

func stampBackgroundMouseEvent(_ event: CGEvent, pid: pid_t, windowId: UInt32?,
                               windowOrigin: CGPoint?, phase: Int64, clickState: Int64,
                               buttonNumber: Int64, subtype: Int64, group: Int64) {
    event.setIntegerValueField(CGEventField(rawValue: 0)!, value: phase)
    event.setIntegerValueField(.mouseEventClickState, value: clickState)
    event.setIntegerValueField(.mouseEventButtonNumber, value: buttonNumber)
    event.setIntegerValueField(CGEventField(rawValue: 7)!, value: subtype)
    event.setIntegerValueField(.eventTargetUnixProcessID, value: Int64(pid))
    guard let windowId = windowId, windowId != 0 else { return }
    let wid = Int64(windowId)
    // Field 51 routes the event to one exact window without activating its app.
    event.setIntegerValueField(CGEventField(rawValue: 51)!, value: wid)
    event.setIntegerValueField(CGEventField(rawValue: 58)!, value: group)
    event.setIntegerValueField(.mouseEventWindowUnderMousePointer, value: wid)
    event.setIntegerValueField(.mouseEventWindowUnderMousePointerThatCanHandleThisEvent, value: wid)
    if let windowOrigin = windowOrigin, let setter = privateWindowLocationSetter {
        let local = CGPoint(x: event.location.x - windowOrigin.x, y: event.location.y - windowOrigin.y)
        setter(unsafeBitCast(event, to: OpaquePointer.self), local)
    }
}

func postMouse(_ type: CGEventType, at point: CGPoint, button: CGMouseButton,
               clickState: Int, pid: pid_t, windowId: UInt32?, windowOrigin: CGPoint?,
               phase: Int64, subtype: Int64, group: Int64, activate: Bool) {
    guard let event = CGEvent(mouseEventSource: CGEventSource(stateID: .hidSystemState),
                              mouseType: type, mouseCursorPosition: point, mouseButton: button) else { return }
    event.location = point
    let buttonNumber: Int64 = button == .right ? 1 : (button == .center ? 2 : 0)
    event.setIntegerValueField(.mouseEventClickState, value: Int64(clickState))
    event.setIntegerValueField(.mouseEventButtonNumber, value: buttonNumber)
    if activate {
        eventWindow(event, windowId: windowId)
        event.post(tap: .cghidEventTap)
    } else {
        stampBackgroundMouseEvent(event, pid: pid, windowId: windowId, windowOrigin: windowOrigin,
                                  phase: phase, clickState: Int64(clickState),
                                  buttonNumber: buttonNumber, subtype: subtype, group: group)
        event.postToPid(pid)
    }
}

func activateApplication(pid: pid_t) {
    guard let app = NSRunningApplication(processIdentifier: pid) else { return }
    if #available(macOS 14.0, *) {
        app.activate()
    } else {
        app.activate(options: [.activateIgnoringOtherApps])
    }
}

func findActionableElement(root: AXUIElement, at point: CGPoint, action: String,
                           limitNodes: Int = 400, limitDepth: Int = 12) -> AXUIElement? {
    var visited = 0
    var best: AXUIElement?
    var bestArea = CGFloat.greatestFiniteMagnitude
    func visit(_ element: AXUIElement, depth: Int) {
        if visited >= limitNodes || depth > limitDepth { return }
        visited += 1
        if let bounds = axWindowBounds(element), bounds.contains(point) {
            let actions = axActions(element)
            if actions.contains(action), bounds.width * bounds.height < bestArea {
                bestArea = bounds.width * bounds.height
                best = element
            }
        }
        if depth == limitDepth { return }
        for child in axChildren(element) {
            visit(child, depth: depth + 1)
            if visited >= limitNodes { break }
        }
    }
    visit(root, depth: 0)
    return best
}

func actionClick(_ args: [String: Any]) throws -> [String: Any] {
    let ref = try stringArg(args, "ref")
    let buttonName = (try stringArg(args, "button")) ?? "left"
    guard ["left", "right", "middle"].contains(buttonName) else {
        throw fail("button must be left, right or middle")
    }
    let count = try intArg(args, "count") ?? 1
    let activate = (try boolArg(args, "activate")) ?? false
    guard count >= 1 && count <= 3 else { throw fail("count must be between 1 and 3") }
    let button: CGMouseButton = buttonName == "right" ? .right : (buttonName == "middle" ? .center : .left)

    // Ref path: AX action first, never foreground unless explicitly requested.
    if let ref = ref {
        let (element, target) = try resolveRefElement(ref, args: args)
        let axAction: String? = buttonName == "left" ? kAXPressAction as String
            : (buttonName == "right" ? kAXShowMenuAction as String : nil)
        if let axAction = axAction, axActions(element).contains(axAction) {
            let error = AXUIElementPerformAction(element, axAction as CFString)
            if error == .success {
                if let bounds = axWindowBounds(element) {
                    cursorOverlay.show(at: CGPoint(x: bounds.midX, y: bounds.midY))
                }
                return [
                    "method": buttonName == "right" ? "ax_show_menu" : "ax_press",
                    "element_ref": ref,
                    "window_id": Int(target.windowId),
                    "pid": Int(target.pid),
                    "coordinate_space": "window_points",
                ]
            }
        }
        guard let bounds = axWindowBounds(element) else {
            throw fail("Element has no actionable bounds")
        }
        let point = CGPoint(x: bounds.midX, y: bounds.midY)
        return try postCoordinateClick(point: point, target: target, buttonName: buttonName,
                                       button: button, count: count, activate: activate,
                                       axWindow: try? requireAXWindow(target))
    }

    // Coordinate path.
    guard let localX = try intArg(args, "x", required: true),
          let localY = try intArg(args, "y", required: true) else {
        throw fail("x and y are required without ref")
    }
    var target = try resolveWindowTarget(args)
    if target == nil {
        // Global screen coordinates: target the frontmost app and its window under the point.
        let point = CGPoint(x: CGFloat(localX), y: CGFloat(localY))
        let front = NSWorkspace.shared.frontmostApplication
        let frontPid = front?.processIdentifier ?? -1
        let under = listCGWindows().first {
            $0.onScreen && $0.pid == frontPid && $0.bounds.contains(point)
        }
        if frontPid > 0 {
            target = WindowTarget(windowId: under?.windowId ?? 0, pid: frontPid,
                                  app: under?.app ?? (front?.localizedName ?? ""),
                                  title: under?.title ?? "",
                                  bounds: under?.bounds ?? .zero, onScreen: true)
        } else {
            target = WindowTarget(windowId: 0, pid: 0, app: "", title: "",
                                  bounds: .zero, onScreen: false)
        }
    }
    let chosen = target!
    let point = globalPoint(localX, localY, target: chosen.windowId == 0 ? nil : chosen)
    let axWindow = chosen.windowId != 0 ? try? requireAXWindow(chosen) : nil
    return try postCoordinateClick(point: point, target: chosen, buttonName: buttonName,
                                   button: button, count: count, activate: activate,
                                   axWindow: axWindow)
}

func postCoordinateClick(point: CGPoint, target: WindowTarget, buttonName: String,
                         button: CGMouseButton, count: Int, activate: Bool,
                         axWindow: AXUIElement?) throws -> [String: Any] {
    if buttonName != "middle", let axWindow = axWindow {
        let axAction = buttonName == "right" ? kAXShowMenuAction as String : kAXPressAction as String
        if let element = findActionableElement(root: axWindow, at: point, action: axAction) {
            let error = AXUIElementPerformAction(element, axAction as CFString)
            if error == .success {
                cursorOverlay.show(at: point)
                return [
                    "method": buttonName == "right" ? "ax_show_menu" : "ax_press",
                    "window_id": Int(target.windowId),
                    "pid": Int(target.pid),
                    "coordinate_space": target.windowId == 0 ? "screen_points" : "window_points",
                ]
            }
        }
    }
    guard target.pid > 0 else { throw fail("No target application for the click") }
    if activate {
        activateApplication(pid: target.pid)
        usleep(120_000)
    }
    let downType: CGEventType = buttonName == "right" ? .rightMouseDown
        : (buttonName == "middle" ? .otherMouseDown : .leftMouseDown)
    let upType: CGEventType = buttonName == "right" ? .rightMouseUp
        : (buttonName == "middle" ? .otherMouseUp : .leftMouseUp)
    let windowId: UInt32? = target.windowId == 0 ? nil : target.windowId
    let windowOrigin: CGPoint? = target.windowId == 0 ? nil : target.bounds.origin
    let group = Int64(DispatchTime.now().uptimeNanoseconds % 1_000_000_000)
    if !activate {
        // A leading move primes the target window before the click arrives.
        postMouse(.mouseMoved, at: point, button: .left, clickState: 0,
                  pid: target.pid, windowId: windowId, windowOrigin: windowOrigin,
                  phase: 2, subtype: 0, group: group, activate: false)
        usleep(18_000)
    }
    for index in 1...count {
        postMouse(downType, at: point, button: button, clickState: index,
                  pid: target.pid, windowId: windowId, windowOrigin: windowOrigin,
                  phase: 3, subtype: 3, group: group, activate: activate)
        usleep(25_000)
        postMouse(upType, at: point, button: button, clickState: index,
                  pid: target.pid, windowId: windowId, windowOrigin: windowOrigin,
                  phase: 3, subtype: 3, group: group, activate: activate)
        if index < count { usleep(80_000) }
    }
    cursorOverlay.show(at: point)
    return [
        "method": activate ? "foreground_cg_event" : "pid_cg_event",
        "window_id": target.windowId == 0 ? NSNull() : Int(target.windowId),
        "pid": Int(target.pid),
        "coordinate_space": target.windowId == 0 ? "screen_points" : "window_points",
    ]
}

func actionMove(_ args: [String: Any]) throws -> [String: Any] {
    guard let x = try intArg(args, "x", required: true),
          let y = try intArg(args, "y", required: true) else {
        throw fail("x and y are required")
    }
    let target = try resolveWindowTarget(args)
    let point = globalPoint(x, y, target: target)
    cursorOverlay.show(at: point)
    return [
        "cursor": [
            "x": x,
            "y": y,
            "visible": true,
            "coordinate_space": target == nil ? "screen_points" : "window_points",
        ],
    ]
}

func postUnicodeText(_ text: String, pid: pid_t) {
    let source = CGEventSource(stateID: .hidSystemState)
    let scalars = Array(text.utf16)
    var index = 0
    while index < scalars.count {
        let current = scalars[index]
        if current == 10 || current == 13 {
            if current == 13 && index + 1 < scalars.count && scalars[index + 1] == 10 {
                index += 1
            }
            if let down = CGEvent(keyboardEventSource: source, virtualKey: 36, keyDown: true) {
                down.postToPid(pid)
            }
            if let up = CGEvent(keyboardEventSource: source, virtualKey: 36, keyDown: false) {
                up.postToPid(pid)
            }
            index += 1
            continue
        }
        var end = min(index + 16, scalars.count)
        // Never split a UTF-16 surrogate pair across two keyboard events.
        if end < scalars.count, end > index,
           scalars[end - 1] >= 0xD800, scalars[end - 1] <= 0xDBFF {
            end -= 1
        }
        let chunk = Array(scalars[index..<end])
        if let down = CGEvent(keyboardEventSource: source, virtualKey: 0, keyDown: true) {
            chunk.withUnsafeBufferPointer { buffer in
                if let base = buffer.baseAddress {
                    down.keyboardSetUnicodeString(stringLength: chunk.count, unicodeString: base)
                }
            }
            down.postToPid(pid)
        }
        if let up = CGEvent(keyboardEventSource: source, virtualKey: 0, keyDown: false) {
            chunk.withUnsafeBufferPointer { buffer in
                if let base = buffer.baseAddress {
                    up.keyboardSetUnicodeString(stringLength: chunk.count, unicodeString: base)
                }
            }
            up.postToPid(pid)
        }
        index = end
        usleep(2_000)
    }
}

func actionType(_ args: [String: Any]) throws -> [String: Any] {
    guard let text = try stringArg(args, "text") else { throw fail("text is required") }
    let replace = (try boolArg(args, "replace")) ?? false
    let ref = try stringArg(args, "ref")
    if replace && ref == nil { throw fail("replace requires an element ref") }
    if let ref = ref {
        let (element, target) = try resolveRefElement(ref, args: args)
        if replace {
            let error = AXUIElementSetAttributeValue(element, kAXValueAttribute as CFString, text as CFString)
            guard error == .success else { throw fail("Element does not accept direct text replacement") }
            return [
                "method": "ax_set_value",
                "element_ref": ref,
                "window_id": Int(target.windowId),
                "pid": Int(target.pid),
                "coordinate_space": "window_points",
            ]
        }
        _ = AXUIElementSetAttributeValue(element, kAXFocusedAttribute as CFString, kCFBooleanTrue)
        cursorOverlay.show(at: CGPoint(x: target.bounds.midX, y: target.bounds.midY))
        postUnicodeText(text, pid: target.pid)
        return [
            "method": "pid_keyboard_event",
            "element_ref": ref,
            "window_id": Int(target.windowId),
            "pid": Int(target.pid),
            "coordinate_space": "window_points",
        ]
    }
    let target = try resolveWindowTarget(args)
    let pid: pid_t
    if let target = target {
        pid = target.pid
    } else if let front = frontmostPid() {
        pid = front
    } else {
        throw fail("No target application is available for typing")
    }
    postUnicodeText(text, pid: pid)
    var result: [String: Any] = ["method": "pid_keyboard_event", "pid": Int(pid)]
    if let target = target {
        result["window_id"] = Int(target.windowId)
        result["coordinate_space"] = "window_points"
        cursorOverlay.show(at: CGPoint(x: target.bounds.midX, y: target.bounds.midY))
    } else {
        result["coordinate_space"] = "screen_points"
    }
    return result
}

let keyCodes: [String: CGKeyCode] = [
    "a": 0, "s": 1, "d": 2, "f": 3, "h": 4, "g": 5, "z": 6, "x": 7, "c": 8, "v": 9,
    "b": 11, "q": 12, "w": 13, "e": 14, "r": 15, "y": 16, "t": 17, "1": 18, "2": 19,
    "3": 20, "4": 21, "6": 22, "5": 23, "=": 24, "9": 25, "7": 26, "-": 27, "8": 28,
    "0": 29, "]": 30, "o": 31, "u": 32, "[": 33, "i": 34, "p": 35, "return": 36,
    "enter": 36, "l": 37, "j": 38, "'": 39, "k": 40, ";": 41, "\\": 42, ",": 43,
    "/": 44, "n": 45, "m": 46, ".": 47, "tab": 48, "space": 49, "`": 50,
    "delete": 51, "backspace": 51, "escape": 53, "esc": 53,
    "forwarddelete": 117, "home": 115, "end": 119, "pageup": 116, "pagedown": 121,
    "left": 123, "right": 124, "down": 125, "up": 126,
    "f1": 122, "f2": 120, "f3": 99, "f4": 118, "f5": 96, "f6": 97, "f7": 98,
    "f8": 100, "f9": 101, "f10": 109, "f11": 103, "f12": 111,
]

func actionKey(_ args: [String: Any]) throws -> [String: Any] {
    guard let combo = try stringArg(args, "keys") else { throw fail("keys is required") }
    let tokens = combo.split(separator: "+").map { $0.trimmingCharacters(in: .whitespaces) }
    guard !tokens.isEmpty else { throw fail("keys is required") }
    var flags: CGEventFlags = []
    var keyToken: String?
    for raw in tokens {
        let token = raw.lowercased()
        switch token {
        case "cmd", "command", "meta", "super": flags.insert(.maskCommand)
        case "ctrl", "control": flags.insert(.maskControl)
        case "alt", "opt", "option": flags.insert(.maskAlternate)
        case "shift": flags.insert(.maskShift)
        case "fn": flags.insert(.maskSecondaryFn)
        case "": throw fail("Invalid key combination")
        default:
            if keyToken != nil { throw fail("Only one non-modifier key is supported per call") }
            keyToken = raw
        }
    }
    guard let rawKey = keyToken else { throw fail("Missing key name") }
    if rawKey.count == 1, let scalar = rawKey.unicodeScalars.first,
       CharacterSet.uppercaseLetters.contains(scalar) {
        flags.insert(.maskShift)
    }
    let token = rawKey.lowercased()
    guard let code = keyCodes[token] else { throw fail("Unsupported key name") }
    let target = try resolveWindowTarget(args)
    let pid: pid_t
    if let target = target {
        pid = target.pid
    } else if let front = frontmostPid() {
        pid = front
    } else {
        throw fail("No target application is available for keyboard input")
    }
    let source = CGEventSource(stateID: .hidSystemState)
    if let down = CGEvent(keyboardEventSource: source, virtualKey: code, keyDown: true) {
        down.flags = flags
        down.postToPid(pid)
    }
    usleep(15_000)
    if let up = CGEvent(keyboardEventSource: source, virtualKey: code, keyDown: false) {
        up.flags = flags
        up.postToPid(pid)
    }
    var result: [String: Any] = ["method": "pid_key_event", "pid": Int(pid)]
    if let target = target { result["window_id"] = Int(target.windowId) }
    return result
}

func actionScroll(_ args: [String: Any]) throws -> [String: Any] {
    guard let x = try intArg(args, "x", required: true),
          let y = try intArg(args, "y", required: true) else {
        throw fail("x and y are required")
    }
    let deltaX = try intArg(args, "delta_x") ?? 0
    let deltaY = try intArg(args, "delta_y") ?? 0
    if deltaX == 0 && deltaY == 0 { throw fail("delta_x or delta_y must be nonzero") }
    let target = try resolveWindowTarget(args)
    let point = globalPoint(x, y, target: target)
    let pid: pid_t
    if let target = target {
        pid = target.pid
    } else if let front = frontmostPid() {
        pid = front
    } else {
        throw fail("No target application is available for scrolling")
    }
    let windowId: UInt32? = target?.windowId
    let windowOrigin: CGPoint? = target?.bounds.origin
    let group = Int64(DispatchTime.now().uptimeNanoseconds % 1_000_000_000)
    let source = CGEventSource(stateID: .hidSystemState)
    if let windowId = windowId, windowId != 0,
       let prime = CGEvent(mouseEventSource: source, mouseType: .mouseMoved,
                           mouseCursorPosition: point, mouseButton: .left) {
        prime.location = point
        stampBackgroundMouseEvent(prime, pid: pid, windowId: windowId, windowOrigin: windowOrigin,
                                  phase: 2, clickState: 0, buttonNumber: 0, subtype: 0, group: group)
        prime.postToPid(pid)
        usleep(18_000)
    }
    guard let event = CGEvent(scrollWheelEvent2Source: source,
                              units: .pixel, wheelCount: 2,
                              wheel1: Int32(deltaY), wheel2: Int32(deltaX), wheel3: 0) else {
        throw fail("Cannot create scroll event")
    }
    event.location = point
    stampBackgroundMouseEvent(event, pid: pid, windowId: windowId, windowOrigin: windowOrigin,
                              phase: 3, clickState: 0, buttonNumber: 0, subtype: 0, group: group)
    event.postToPid(pid)
    cursorOverlay.show(at: point)
    var result: [String: Any] = ["method": "pid_scroll_event", "pid": Int(pid)]
    if let target = target { result["window_id"] = Int(target.windowId) }
    return result
}

func actionDrag(_ args: [String: Any]) throws -> [String: Any] {
    guard let fromRaw = args["from"] as? [NSNumber], fromRaw.count == 2,
          let toRaw = args["to"] as? [NSNumber], toRaw.count == 2 else {
        throw fail("from and to must be two coordinates")
    }
    let fromLocal = (fromRaw[0].intValue, fromRaw[1].intValue)
    let toLocal = (toRaw[0].intValue, toRaw[1].intValue)
    let durationMs = min(max(try intArg(args, "duration_ms") ?? 400, 100), 5000)
    let target = try resolveWindowTarget(args)
    let fromPoint = globalPoint(fromLocal.0, fromLocal.1, target: target)
    let toPoint = globalPoint(toLocal.0, toLocal.1, target: target)
    let pid: pid_t
    if let target = target {
        pid = target.pid
    } else if let front = frontmostPid() {
        pid = front
    } else {
        throw fail("No target application is available for dragging")
    }
    let source = CGEventSource(stateID: .hidSystemState)
    let windowId: UInt32? = target?.windowId
    let windowOrigin: CGPoint? = target?.bounds.origin
    let group = Int64(DispatchTime.now().uptimeNanoseconds % 1_000_000_000)
    let steps = 12
    func sendMouse(_ type: CGEventType, at point: CGPoint, clickState: Int64) {
        guard let event = CGEvent(mouseEventSource: source, mouseType: type,
                                  mouseCursorPosition: point, mouseButton: .left) else { return }
        event.location = point
        stampBackgroundMouseEvent(event, pid: pid, windowId: windowId, windowOrigin: windowOrigin,
                                  phase: 3, clickState: clickState, buttonNumber: 0,
                                  subtype: 3, group: group)
        event.postToPid(pid)
    }
    if let windowId = windowId, windowId != 0,
       let prime = CGEvent(mouseEventSource: source, mouseType: .mouseMoved,
                           mouseCursorPosition: fromPoint, mouseButton: .left) {
        prime.location = fromPoint
        stampBackgroundMouseEvent(prime, pid: pid, windowId: windowId, windowOrigin: windowOrigin,
                                  phase: 2, clickState: 0, buttonNumber: 0, subtype: 0, group: group)
        prime.postToPid(pid)
        usleep(18_000)
    }
    sendMouse(.leftMouseDown, at: fromPoint, clickState: 1)
    for index in 1...steps {
        let ratio = CGFloat(index) / CGFloat(steps)
        let point = CGPoint(x: fromPoint.x + (toPoint.x - fromPoint.x) * ratio,
                            y: fromPoint.y + (toPoint.y - fromPoint.y) * ratio)
        sendMouse(.leftMouseDragged, at: point, clickState: 1)
        usleep(UInt32(durationMs / steps) * 1000)
    }
    sendMouse(.leftMouseUp, at: toPoint, clickState: 1)
    cursorOverlay.show(at: toPoint)
    var result: [String: Any] = ["method": "pid_drag_event", "pid": Int(pid)]
    if let target = target { result["window_id"] = Int(target.windowId) }
    return result
}

func actionSetValue(_ args: [String: Any]) throws -> [String: Any] {
    guard let ref = try stringArg(args, "ref") else { throw fail("ref is required") }
    guard let value = try stringArg(args, "value") else { throw fail("value is required") }
    let (element, target) = try resolveRefElement(ref, args: args)
    let error = AXUIElementSetAttributeValue(element, kAXValueAttribute as CFString, value as CFString)
    guard error == .success else { throw fail("Element does not accept AXValue") }
    return [
        "method": "ax_set_value",
        "element_ref": ref,
        "window_id": Int(target.windowId),
        "pid": Int(target.pid),
        "coordinate_space": "window_points",
    ]
}

func actionLaunchApp(_ args: [String: Any]) throws -> [String: Any] {
    guard let target = try stringArg(args, "target") else { throw fail("target is required") }
    var arguments = ["-g"]
    if target.hasPrefix("/") && FileManager.default.fileExists(atPath: target) {
        arguments.append(target)
    } else if target.contains(".") && !target.contains("/") {
        arguments.append(contentsOf: ["-b", target])
    } else {
        arguments.append(contentsOf: ["-a", target])
    }
    let status = try runProcess("/usr/bin/open", arguments, timeout: 10)
    guard status == 0 else { throw fail("Application launch request was rejected") }
    return ["method": "open", "target": target]
}

func actionOpenUrl(_ args: [String: Any]) throws -> [String: Any] {
    guard let url = try stringArg(args, "url") else { throw fail("url is required") }
    let app = try stringArg(args, "app")
    var arguments = ["-g"]
    if let app = app { arguments.append(contentsOf: ["-a", app]) }
    arguments.append(url)
    let status = try runProcess("/usr/bin/open", arguments, timeout: 10)
    guard status == 0 else { throw fail("URL open request was rejected") }
    var result: [String: Any] = ["method": "open", "url": url]
    if let app = app { result["app"] = app }
    return result
}

func actionCursor(_ args: [String: Any]) throws -> [String: Any] {
    guard let visible = try boolArg(args, "visible") else { throw fail("visible is required") }
    if visible {
        cursorOverlay.showCurrent()
    } else {
        cursorOverlay.hide()
    }
    return ["cursor": ["visible": cursorOverlay.visible]]
}

func dispatch(action: String, arguments: [String: Any]) throws -> Any {
    switch action {
    case "info": return try actionInfo(arguments)
    case "request_permissions": return try actionRequestPermissions(arguments)
    case "list_apps": return try actionListApps(arguments)
    case "list_windows": return try actionListWindows(arguments)
    case "ui_tree": return try actionUITree(arguments)
    case "screenshot": return try actionScreenshot(arguments)
    case "click": return try actionClick(arguments)
    case "move": return try actionMove(arguments)
    case "type": return try actionType(arguments)
    case "key": return try actionKey(arguments)
    case "scroll": return try actionScroll(arguments)
    case "drag": return try actionDrag(arguments)
    case "set_value": return try actionSetValue(arguments)
    case "launch_app": return try actionLaunchApp(arguments)
    case "open_url": return try actionOpenUrl(arguments)
    case "cursor": return try actionCursor(arguments)
    default: throw fail("Unknown action")
    }
}

func processRequest(_ raw: Data) -> [String: Any] {
    let request: Any
    do {
        request = try JSONSerialization.jsonObject(with: raw, options: [])
    } catch {
        return ["id": NSNull(), "ok": false, "result": NSNull(), "error": "Invalid JSON request"]
    }
    guard let object = request as? [String: Any], let action = object["action"] as? String else {
        let id = (request as? [String: Any])?["id"] ?? NSNull()
        return ["id": id, "ok": false, "result": NSNull(), "error": "Invalid request object"]
    }
    let identifier: Any = object["id"] ?? NSNull()
    let arguments = (object["arguments"] as? [String: Any]) ?? [:]
    do {
        let result = try dispatch(action: action, arguments: arguments)
        return ["id": identifier, "ok": true, "result": result, "error": NSNull()]
    } catch let error as HelperError {
        return ["id": identifier, "ok": false, "result": NSNull(), "error": bounded(error.message, 500)]
    } catch {
        return ["id": identifier, "ok": false, "result": NSNull(), "error": "Backend operation failed"]
    }
}

// MARK: - Main loop

let app = NSApplication.shared
app.setActivationPolicy(.accessory)

let inputQueue = DispatchQueue(label: "xyz.harness.device-agent.stdin")
let outputLock = NSLock()

inputQueue.async {
    while true {
        guard let line = readLine(strippingNewline: true) else {
            DispatchQueue.main.async { exit(0) }
            return
        }
        if line.isEmpty { continue }
        if line.utf8.count > 1_000_000 {
            outputLock.lock()
            writeLine(["id": NSNull(), "ok": false, "result": NSNull(),
                       "error": "Request exceeds the size limit"])
            outputLock.unlock()
            continue
        }
        let response = processRequest(Data(line.utf8))
        outputLock.lock()
        writeLine(response)
        outputLock.unlock()
    }
}

app.run()
