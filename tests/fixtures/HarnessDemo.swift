import AppKit

// A standalone local GUI test. It has no network client and only writes its own
// two JSON evidence files under the path embedded by bin/demo-app.
final class ColorSampleView: NSView {
    var sampleColor: NSColor = .systemBlue

    override func draw(_ dirtyRect: NSRect) {
        super.draw(dirtyRect)
        NSColor.white.setFill()
        bounds.fill()
        sampleColor.setFill()
        NSBezierPath(ovalIn: bounds.insetBy(dx: 10, dy: 10)).fill()
    }
}

final class DemoDelegate: NSObject, NSApplicationDelegate, NSWindowDelegate {
    private var window: NSWindow!
    private var entry: NSTextField!
    private var resultLabel: NSTextField!
    private var attempts = 0
    private let runID = UUID().uuidString
    private let code: String = {
        let alphabet = Array("ABCDEFGHJKLMNPQRSTUVWXYZ23456789")
        return String((0..<6).map { _ in alphabet.randomElement()! })
    }()
    private let sample: (name: String, color: NSColor) = [
        ("red", NSColor(red: 0.90, green: 0.10, blue: 0.10, alpha: 1)),
        ("blue", NSColor(red: 0.08, green: 0.25, blue: 0.95, alpha: 1)),
        ("green", NSColor(red: 0.08, green: 0.68, blue: 0.18, alpha: 1)),
        ("orange", NSColor(red: 1.00, green: 0.48, blue: 0.02, alpha: 1)),
        ("purple", NSColor(red: 0.62, green: 0.14, blue: 0.83, alpha: 1)),
    ].randomElement()!

    private var stateDirectory: URL {
        let path = Bundle.main.object(forInfoDictionaryKey: "HarnessStateDirectory") as! String
        return URL(fileURLWithPath: path, isDirectory: true)
    }

    private func writeEvidence(_ object: [String: Any], filename: String) throws {
        let manager = FileManager.default
        try manager.createDirectory(at: stateDirectory, withIntermediateDirectories: true,
                                    attributes: [.posixPermissions: 0o700])
        let file = stateDirectory.appendingPathComponent(filename)
        let data = try JSONSerialization.data(withJSONObject: object, options: [.prettyPrinted, .sortedKeys])
        try data.write(to: file, options: .atomic)
        try manager.setAttributes([.posixPermissions: 0o600], ofItemAtPath: file.path)
    }

    private func label(_ text: String, frame: NSRect, size: CGFloat = 15) -> NSTextField {
        let field = NSTextField(labelWithString: text)
        field.frame = frame
        field.font = .systemFont(ofSize: size)
        field.textColor = .labelColor
        return field
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        let appMenu = NSMenu()
        let menuRoot = NSMenuItem()
        let menu = NSMenu(title: "Claude Harness Demo")
        menu.addItem(withTitle: "Quit Claude Harness Demo", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        menuRoot.submenu = menu
        appMenu.addItem(menuRoot)
        NSApplication.shared.mainMenu = appMenu

        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 600, height: 460),
                          styleMask: [.titled, .closable, .miniaturizable],
                          backing: .buffered, defer: false)
        window.title = "Claude Harness Demo"
        window.delegate = self
        window.isReleasedWhenClosed = false
        let view = NSView(frame: NSRect(x: 0, y: 0, width: 600, height: 460))
        window.contentView = view
        view.addSubview(label("Local computer-use test", frame: NSRect(x: 28, y: 404, width: 540, height: 30), size: 23))
        view.addSubview(label("No accounts, network requests, or external application changes.",
                              frame: NSRect(x: 28, y: 374, width: 550, height: 24), size: 13))
        let codeLabel = label("CODE: \(code)", frame: NSRect(x: 28, y: 314, width: 380, height: 45), size: 31)
        codeLabel.font = .monospacedSystemFont(ofSize: 31, weight: .semibold)
        codeLabel.setAccessibilityLabel("Visible challenge code")
        view.addSubview(codeLabel)
        let colorView = ColorSampleView(frame: NSRect(x: 456, y: 282, width: 90, height: 90))
        colorView.sampleColor = sample.color
        // Color is deliberately not exposed as an accessibility value. The
        // parent retains the expected answer locally for an independent check.
        colorView.setAccessibilityElement(true)
        colorView.setAccessibilityRole(.image)
        colorView.setAccessibilityLabel("Colored circle sample")
        view.addSubview(colorView)
        view.addSubview(label("Enter the CODE, a space, then the circle color in English.",
                              frame: NSRect(x: 28, y: 256, width: 540, height: 24), size: 14))
        view.addSubview(label("Color choices: red, blue, green, orange, purple.",
                              frame: NSRect(x: 28, y: 228, width: 540, height: 22), size: 13))
        entry = NSTextField(frame: NSRect(x: 28, y: 175, width: 400, height: 34))
        entry.font = .monospacedSystemFont(ofSize: 19, weight: .regular)
        entry.placeholderString = "Code and color"
        entry.setAccessibilityLabel("Code and color")
        view.addSubview(entry)
        let button = NSButton(title: "Record", target: self, action: #selector(record(_:)))
        button.frame = NSRect(x: 442, y: 173, width: 120, height: 38)
        button.bezelStyle = .rounded
        button.setAccessibilityLabel("Record")
        view.addSubview(button)
        resultLabel = label("No result recorded yet.", frame: NSRect(x: 28, y: 116, width: 540, height: 34), size: 16)
        resultLabel.setAccessibilityLabel("Result")
        view.addSubview(resultLabel)
        view.addSubview(label("Record saves only this test result locally. Closing needs no save.",
                              frame: NSRect(x: 28, y: 57, width: 550, height: 24), size: 13))
        do {
            try writeEvidence([
                "run_id": runID, "code": code, "color": sample.name,
                "expected_input": "\(code) \(sample.name)",
                "bundle_id": "org.victron.claude-harness-demo",
                "window_title": "Claude Harness Demo",
                "created_at": ISO8601DateFormatter().string(from: Date()),
            ], filename: "demo-expected.json")
            let previous = stateDirectory.appendingPathComponent("demo-result.json")
            if FileManager.default.fileExists(atPath: previous.path) {
                try FileManager.default.removeItem(at: previous)
            }
        } catch {
            resultLabel.stringValue = "Local evidence error: \(error.localizedDescription)"
        }
        window.center()
        window.makeKeyAndOrderFront(nil)
        window.makeFirstResponder(entry)
        NSApplication.shared.activate(ignoringOtherApps: true)
    }

    @objc private func record(_ sender: Any?) {
        attempts += 1
        let typed = entry.stringValue
        let pieces = typed.split(whereSeparator: { $0.isWhitespace }).map(String.init)
        let codeMatches = pieces.count == 2 && pieces[0].uppercased() == code
        let colorMatches = pieces.count == 2 && pieces[1].lowercased() == sample.name
        do {
            try writeEvidence([
                "run_id": runID, "input": typed, "attempt": attempts,
                "code_matches": codeMatches, "color_matches": colorMatches,
                "success": codeMatches && colorMatches,
                "recorded_at": ISO8601DateFormatter().string(from: Date()),
            ], filename: "demo-result.json")
            resultLabel.stringValue = codeMatches && colorMatches
                ? "Recorded successfully: code and color match."
                : "Recorded: code or color did not match."
        } catch {
            resultLabel.stringValue = "Could not record: \(error.localizedDescription)"
        }
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }
}

let application = NSApplication.shared
let delegate = DemoDelegate()
application.delegate = delegate
application.setActivationPolicy(.regular)
application.run()
