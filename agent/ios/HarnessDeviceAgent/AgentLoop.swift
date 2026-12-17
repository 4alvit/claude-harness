import Foundation
import UIKit

/// Foreground polling loop and honest limited action handler for iOS.
/// Apple's sandbox does not allow screen reads or control of other apps.
@MainActor
final class AgentLoop: ObservableObject {
    @Published var status: String = "Not connected"
    @Published var isRunning: Bool = false

    private var task: Task<Void, Never>?
    private var hubURL: String = ""
    private var deviceID: String = ""
    private var deviceToken: String = ""

    private let unsupportedMessage =
        "Unsupported on iOS: Apple's sandbox does not allow one app to read another app's screen " +
        "or control other apps. Pair a Mac running the Harness device agent and use iPhone Mirroring " +
        "for real control, or use supervised XCTest/Appium for automated testing."

    func configure(hubURL: String, deviceID: String, deviceToken: String) {
        self.hubURL = hubURL
        self.deviceID = deviceID
        self.deviceToken = deviceToken
    }

    func start() {
        guard !isRunning else { return }
        guard let client = PairingClient(hubURL: hubURL) else {
            status = "Invalid hub URL."
            return
        }
        isRunning = true
        status = "Pairing poll started (foreground only)"
        task = Task { [weak self] in
            guard let self else { return }
            var backoff: UInt64 = 1
            while !Task.isCancelled {
                do {
                    let command = try await client.pollCommands(token: self.deviceToken, waitSeconds: 25)
                    backoff = 1
                    self.status = "Connected; waiting for commands (foreground only)"
                    if let command {
                        await self.handle(command, client: client)
                    }
                } catch is CancellationError {
                    break
                } catch let error as PairingError {
                    if case .unauthorized = error {
                        self.status = "Hub rejected the device token. Pair again."
                        break
                    }
                    self.status = error.localizedDescription
                    do {
                        try await Task.sleep(nanoseconds: backoff * 1_000_000_000)
                    } catch {
                        break
                    }
                    backoff = min(backoff * 2, 10)
                } catch {
                    self.status = "Hub unreachable; retrying..."
                    do {
                        try await Task.sleep(nanoseconds: backoff * 1_000_000_000)
                    } catch {
                        break
                    }
                    backoff = min(backoff * 2, 10)
                }
            }
            self.isRunning = false
            self.task = nil
        }
    }

    func stop() {
        task?.cancel()
        task = nil
        isRunning = false
        status = "Stopped"
    }

    private func handle(_ command: [String: Any], client: PairingClient) async {
        guard let id = command["id"] as? String, PairingClient.isValidCommandID(id) else {
            self.status = "Hub sent a command with an invalid id."
            return
        }
        let action = command["action"] as? String ?? ""
        let args = command["arguments"] as? [String: Any] ?? [:]
        var ok = false
        var result: [String: Any]?
        var error: String?
        switch action {
        case "info":
            result = deviceInfo()
            ok = true
        case "open_url":
            if let raw = args["url"] as? String,
               raw.count <= 4096,
               !raw.unicodeScalars.contains(where: { $0.value < 33 || $0.value == 127 }),
               let url = URL(string: raw),
               let scheme = url.scheme?.lowercased(),
               scheme == "http" || scheme == "https"
            {
                let opened = await openURL(url)
                if opened {
                    result = [
                        "dispatch_state": "dispatched",
                        "outcome_verified": false,
                        "requires_fresh_observation": true,
                        "method": "uiopenurl",
                        "url": raw,
                    ]
                    ok = true
                } else {
                    error = "iOS did not open the URL."
                }
            } else {
                error = "open_url requires an explicit http:// or https:// URL."
            }
        case "list_windows", "list_apps", "ui_tree", "screenshot",
             "click", "move", "type", "key", "scroll", "drag",
             "set_value", "launch_app", "cursor":
            error = unsupportedMessage
        default:
            error = "Unknown device action"
        }
        do {
            try await client.postResult(
                token: deviceToken, id: id, ok: ok, result: result, error: error
            )
        } catch {
            self.status = "Could not deliver result to the hub"
        }
    }

    private func openURL(_ url: URL) async -> Bool {
        await withCheckedContinuation { continuation in
            UIApplication.shared.open(url, options: [:]) { success in
                continuation.resume(returning: success)
            }
        }
    }

    private func deviceInfo() -> [String: Any] {
        let device = UIDevice.current
        return [
            "platform": "ios",
            "backend": "ios-limited",
            "os": "\(device.systemName) \(device.systemVersion)",
            "model": device.model,
            "app_version": "1.0",
            "permissions": [
                "accessibility": false,
                "screen_recording": false,
                "overlay": false,
            ],
            "capabilities": [
                "background_input": false,
                "virtual_cursor": false,
                "ui_tree": false,
                "screenshot": false,
                "screen_control": false,
                "open_url": true,
            ],
            "limitations": [
                "Apple's sandbox prohibits one app from reading another app's screen or controlling other apps.",
                "This companion pairs, reports status and can open URLs while it is in the foreground.",
                "For real device control use iPhone Mirroring on a Mac running the Harness device agent, or supervised XCTest/Appium.",
            ],
            "virtual_cursor": false,
        ]
    }
}
