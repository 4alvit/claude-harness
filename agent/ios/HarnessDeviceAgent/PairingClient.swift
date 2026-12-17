import Foundation

enum PairingError: LocalizedError {
    case invalidHubURL
    case invalidResponse(String)
    case http(Int)
    case unauthorized

    var errorDescription: String? {
        switch self {
        case .invalidHubURL:
            return "Enter a valid http:// or https:// hub URL."
        case .invalidResponse(let detail):
            return "Hub returned an invalid response: \(detail)."
        case .http(let code):
            return "Hub request failed (HTTP \(code))."
        case .unauthorized:
            return "The hub rejected this device token. Pair again."
        }
    }
}

struct Registration {
    let deviceCode: String
    let userCode: String
    let verificationURL: URL
    let expiresIn: Int
    let pollInterval: Int
}

enum TokenState {
    case pending
    case approved(deviceId: String, deviceToken: String)
    case denied
    case expired
}

private func matchesPattern(_ text: String, _ pattern: String) -> Bool {
    return text.range(of: pattern, options: .regularExpression) != nil
}

/// Minimal HTTP client for the Harness Device Hub wire protocol.
/// It never logs or prints tokens and never follows redirects.
final class PairingClient {
    static let maxCommandIDLength = 64

    static func isValidCommandID(_ id: String) -> Bool {
        let scalars = id.unicodeScalars
        guard !scalars.isEmpty, scalars.count <= maxCommandIDLength else { return false }
        return !scalars.contains(where: { $0.value == 0 })
    }

    private let baseURL: URL
    private let session: URLSession

    init?(hubURL: String) {
        var text = hubURL.trimmingCharacters(in: .whitespacesAndNewlines)
        while text.hasSuffix("/") {
            text.removeLast()
        }
        guard text.count <= 2048,
              !text.unicodeScalars.contains(where: { $0.value < 33 || $0.value == 127 }),
              let url = URL(string: text),
              let scheme = url.scheme?.lowercased(),
              scheme == "http" || scheme == "https",
              url.host != nil
        else {
            return nil
        }
        self.baseURL = url
        let configuration = URLSessionConfiguration.ephemeral
        configuration.timeoutIntervalForRequest = 30
        configuration.timeoutIntervalForResource = 60
        configuration.requestCachePolicy = .reloadIgnoringLocalCacheData
        configuration.httpShouldSetCookies = false
        self.session = URLSession(configuration: configuration)
    }

    private func request(
        method: String,
        path: String,
        body: [String: Any]?,
        token: String?,
        timeout: TimeInterval? = nil
    ) async throws -> (Int, Data) {
        guard let url = URL(string: baseURL.absoluteString + path) else {
            throw PairingError.invalidHubURL
        }
        var request = URLRequest(url: url, timeoutInterval: timeout ?? 30)
        request.httpMethod = method
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        request.setValue("HarnessDeviceAgent/1.0 (iOS)", forHTTPHeaderField: "User-Agent")
        if let token {
            request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        }
        if let body {
            request.setValue("application/json; charset=utf-8", forHTTPHeaderField: "Content-Type")
            request.httpBody = try JSONSerialization.data(withJSONObject: body, options: [])
        }
        let (data, response) = try await session.data(for: request)
        guard data.count <= 1_500_000 else {
            throw PairingError.invalidResponse("response exceeds the size limit")
        }
        let status = (response as? HTTPURLResponse)?.statusCode ?? 0
        return (status, data)
    }

    func register(name: String, version: String) async throws -> Registration {
        let body: [String: Any] = [
            "name": String(name.prefix(64)),
            "platform": "ios",
            "version": String(version.prefix(32)),
        ]
        let (status, data) = try await request(
            method: "POST", path: "/api/agent/register", body: body, token: nil
        )
        guard status == 200 else { throw PairingError.http(status) }
        guard let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else {
            throw PairingError.invalidResponse("registration JSON")
        }
        guard let deviceCode = json["device_code"] as? String,
              matchesPattern(deviceCode, "^[0-9a-f]{64}$"),
              let userCode = json["user_code"] as? String,
              userCode.unicodeScalars.count == 4,
              userCode.unicodeScalars.allSatisfy({
                  $0.value >= 65 && $0.value <= 90 && $0.value != 73 && $0.value != 79
              }),
              let verificationText = json["verification_url"] as? String,
              let verificationURL = URL(string: verificationText),
              let scheme = verificationURL.scheme?.lowercased(),
              scheme == "http" || scheme == "https",
              verificationURL.host != nil
        else {
            throw PairingError.invalidResponse("registration fields")
        }
        let expires = json["expires_in"] as? Int ?? 600
        let interval = json["poll_interval"] as? Int ?? 2
        return Registration(
            deviceCode: deviceCode,
            userCode: userCode,
            verificationURL: verificationURL,
            expiresIn: max(30, min(3600, expires)),
            pollInterval: max(1, min(30, interval))
        )
    }

    func pollToken(deviceCode: String) async throws -> TokenState {
        let (status, data) = try await request(
            method: "POST",
            path: "/api/agent/token",
            body: ["device_code": deviceCode],
            token: nil
        )
        if status == 404 { return .expired }
        if status == 429 { return .pending }
        guard status == 200 else { throw PairingError.http(status) }
        guard let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              let state = json["status"] as? String
        else {
            throw PairingError.invalidResponse("pairing JSON")
        }
        switch state {
        case "pending":
            return .pending
        case "approved":
            guard let deviceId = json["device_id"] as? String,
                  let deviceToken = json["device_token"] as? String,
                  matchesPattern(deviceId, "^dev_[0-9a-f]{16}$"),
                  matchesPattern(deviceToken, "^hda_[A-Za-z0-9_-]{32,128}$")
            else {
                throw PairingError.invalidResponse("device credentials")
            }
            return .approved(deviceId: deviceId, deviceToken: deviceToken)
        case "denied":
            return .denied
        case "expired":
            return .expired
        default:
            throw PairingError.invalidResponse("unknown pairing status")
        }
    }

    func pollCommands(token: String, waitSeconds: Int = 25) async throws -> [String: Any]? {
        let wait = max(0, min(25, waitSeconds))
        let (status, data) = try await request(
            method: "GET",
            path: "/api/agent/poll?wait=\(wait)",
            body: nil,
            token: token,
            timeout: TimeInterval(wait + 15)
        )
        if status == 401 || status == 403 { throw PairingError.unauthorized }
        guard status == 200 else { throw PairingError.http(status) }
        if data.isEmpty { return nil }
        guard let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else {
            throw PairingError.invalidResponse("poll JSON")
        }
        guard let rawCommand = json["command"] else { return nil }
        if rawCommand is NSNull { return nil }
        guard let command = rawCommand as? [String: Any],
              let id = command["id"] as? String,
              PairingClient.isValidCommandID(id)
        else {
            throw PairingError.invalidResponse("command id")
        }
        return command
    }

    func postResult(
        token: String,
        id: String,
        ok: Bool,
        result: [String: Any]?,
        error: String?
    ) async throws {
        var body: [String: Any] = ["id": id, "ok": ok]
        if ok {
            body["result"] = result ?? [:]
            body["error"] = NSNull()
        } else {
            body["result"] = NSNull()
            body["error"] = String((error ?? "Device action failed").prefix(2048))
        }
        let (status, _) = try await request(
            method: "POST", path: "/api/agent/result", body: body, token: token
        )
        if status == 401 || status == 403 { throw PairingError.unauthorized }
        guard status == 200 else { throw PairingError.http(status) }
    }
}
