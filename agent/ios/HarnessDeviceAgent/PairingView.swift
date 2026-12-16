import SwiftUI
import UIKit

struct PairingView: View {
    @State private var hubURL: String = DeviceSettings.hubURL
    @State private var deviceName: String = DeviceSettings.deviceName.isEmpty
        ? UIDevice.current.name
        : DeviceSettings.deviceName
    @State private var userCode: String = ""
    @State private var verificationURL: URL?
    @State private var message: String = ""
    @State private var errorMessage: String = ""
    @State private var pairing: Bool = false
    @State private var pairTask: Task<Void, Never>?
    @StateObject private var agent = AgentLoop()

    var body: some View {
        NavigationStack {
            Form {
                Section("Pair with Harness hub") {
                    TextField("Hub URL (https://...)", text: $hubURL)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                        .keyboardType(.URL)
                    TextField("Device name", text: $deviceName)
                    Button(pairing ? "Pairing..." : "Pair device") {
                        startPairing()
                    }
                    .disabled(pairing)
                }
                if !userCode.isEmpty {
                    Section("Verification code") {
                        Text(userCode)
                            .font(.system(size: 48, weight: .bold, design: .monospaced))
                            .frame(maxWidth: .infinity, alignment: .center)
                        Text("Open the pairing page in a browser and enter this four-letter code. Check the device name before you approve.")
                            .font(.footnote)
                        if let url = verificationURL {
                            Button("Open pairing page") {
                                UIApplication.shared.open(url)
                            }
                        }
                    }
                }
                if !message.isEmpty {
                    Section {
                        Text(message)
                    }
                }
                if !errorMessage.isEmpty {
                    Section {
                        Text(errorMessage).foregroundStyle(.red)
                    }
                }
                Section("Companion status") {
                    Text(agent.status)
                    if DeviceSettings.isPaired {
                        Button(agent.isRunning ? "Stop agent" : "Start agent") {
                            if agent.isRunning {
                                agent.stop()
                            } else {
                                startSavedAgent()
                            }
                        }
                    } else {
                        Text("Not paired.")
                    }
                    Button("Forget pairing") {
                        forgetPairing()
                    }
                }
                Section("iOS limits") {
                    Text("Apple's sandbox does not allow this app to read another app's screen or control other apps. This companion can pair, report status and open URLs while it is in the foreground. For real device control, pair a Mac running the Harness device agent and use iPhone Mirroring, or use supervised XCTest/Appium.")
                        .font(.footnote)
                }
            }
            .navigationTitle("Harness Device Agent")
            .onAppear {
                resumeAgentIfPaired()
            }
        }
    }

    private func startPairing() {
        errorMessage = ""
        message = ""
        userCode = ""
        verificationURL = nil
        let urlText = hubURL.trimmingCharacters(in: .whitespacesAndNewlines)
        guard let client = PairingClient(hubURL: urlText) else {
            errorMessage = "Enter a valid http:// or https:// hub URL."
            return
        }
        let trimmedName = deviceName.trimmingCharacters(in: .whitespacesAndNewlines)
        let name = String((trimmedName.isEmpty ? UIDevice.current.name : trimmedName).prefix(64))
        if name.isEmpty {
            errorMessage = "Enter a device name."
            return
        }
        pairing = true
        pairTask?.cancel()
        pairTask = Task {
            do {
                let registration = try await client.register(name: name, version: "1.0")
                await MainActor.run {
                    userCode = registration.userCode
                    verificationURL = registration.verificationURL
                    message = "Open \(registration.verificationURL.absoluteString) and enter code \(registration.userCode)."
                    UIApplication.shared.open(registration.verificationURL)
                }
                let deadline = Date().addingTimeInterval(TimeInterval(registration.expiresIn))
                while !Task.isCancelled && Date() < deadline {
                    try await Task.sleep(nanoseconds: UInt64(registration.pollInterval) * 1_000_000_000)
                    if Task.isCancelled { break }
                    switch try await client.pollToken(deviceCode: registration.deviceCode) {
                    case .pending:
                        continue
                    case .approved(let deviceId, let deviceToken):
                        DeviceSettings.hubURL = urlText
                        DeviceSettings.deviceID = deviceId
                        DeviceSettings.deviceName = name
                        guard KeychainStore.saveToken(deviceToken) else {
                            await MainActor.run {
                                errorMessage = "Could not store the device token in the Keychain."
                                pairing = false
                                userCode = ""
                            }
                            return
                        }
                        await MainActor.run {
                            pairing = false
                            userCode = ""
                            verificationURL = nil
                            message = "Paired as \(deviceId). Keep this app in the foreground to receive commands."
                            agent.configure(hubURL: urlText, deviceID: deviceId, deviceToken: deviceToken)
                            agent.start()
                        }
                        return
                    case .denied:
                        await MainActor.run {
                            errorMessage = "Pairing was denied on the hub."
                            pairing = false
                            userCode = ""
                        }
                        return
                    case .expired:
                        await MainActor.run {
                            errorMessage = "Pairing code expired. Start pairing again."
                            pairing = false
                            userCode = ""
                        }
                        return
                    }
                }
                await MainActor.run {
                    if !Task.isCancelled {
                        errorMessage = "Pairing timed out. Start pairing again."
                    }
                    pairing = false
                    userCode = ""
                }
            } catch {
                await MainActor.run {
                    errorMessage = error.localizedDescription
                    pairing = false
                    userCode = ""
                }
            }
        }
    }

    private func resumeAgentIfPaired() {
        guard DeviceSettings.isPaired, let token = DeviceSettings.token, !agent.isRunning else {
            return
        }
        agent.configure(hubURL: DeviceSettings.hubURL, deviceID: DeviceSettings.deviceID, deviceToken: token)
        agent.start()
    }

    private func startSavedAgent() {
        guard DeviceSettings.isPaired, let token = DeviceSettings.token else {
            errorMessage = "Pair this device first."
            return
        }
        agent.configure(hubURL: DeviceSettings.hubURL, deviceID: DeviceSettings.deviceID, deviceToken: token)
        agent.start()
    }

    private func forgetPairing() {
        pairTask?.cancel()
        pairTask = nil
        pairing = false
        agent.stop()
        DeviceSettings.clear()
        userCode = ""
        verificationURL = nil
        message = ""
        errorMessage = ""
    }
}
