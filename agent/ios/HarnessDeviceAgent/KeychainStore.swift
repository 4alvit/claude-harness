import Foundation
import Security

/// Stores only the device token in the Keychain. Hub URL and device ID are not secrets.
enum KeychainStore {
    private static let service = "xyz.harness.deviceagent"
    private static let account = "device_token"

    static func saveToken(_ token: String) -> Bool {
        guard let data = token.data(using: .utf8) else { return false }
        let query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account,
        ]
        SecItemDelete(query as CFDictionary)
        var attributes = query
        attributes[kSecValueData as String] = data
        attributes[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
        return SecItemAdd(attributes as CFDictionary, nil) == errSecSuccess
    }

    static func loadToken() -> String? {
        let query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account,
            kSecReturnData as String: true,
            kSecMatchLimit as String: kSecMatchLimitOne,
        ]
        var result: AnyObject?
        let status = SecItemCopyMatching(query as CFDictionary, &result)
        guard status == errSecSuccess, let data = result as? Data else { return nil }
        return String(data: data, encoding: .utf8)
    }

    static func deleteToken() {
        let query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account,
        ]
        SecItemDelete(query as CFDictionary)
    }
}

enum DeviceSettings {
    private static let defaults = UserDefaults.standard

    static var hubURL: String {
        get { defaults.string(forKey: "hub_url") ?? "" }
        set { defaults.set(newValue, forKey: "hub_url") }
    }

    static var deviceID: String {
        get { defaults.string(forKey: "device_id") ?? "" }
        set { defaults.set(newValue, forKey: "device_id") }
    }

    static var deviceName: String {
        get { defaults.string(forKey: "device_name") ?? "" }
        set { defaults.set(newValue, forKey: "device_name") }
    }

    static var token: String? {
        KeychainStore.loadToken()
    }

    static var isPaired: Bool {
        !hubURL.isEmpty && !deviceID.isEmpty && (token ?? "").count > 0
    }

    static func clear() {
        defaults.removeObject(forKey: "hub_url")
        defaults.removeObject(forKey: "device_id")
        defaults.removeObject(forKey: "device_name")
        KeychainStore.deleteToken()
    }
}
