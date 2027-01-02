// SPDX-License-Identifier: MPL-2.0
// The device token in a keychain both the host app and the extension can reach (docs/dev/eri-files-finder.md section 12). Apple only.
#if canImport(Security)
import Foundation
import Security

public enum KeychainFailure: Error, Equatable, Sendable {
    case status(Int32)      // an OSStatus: never carries the token
    case badData
}

/// `shared`: the data-protection keychain with an access group (`<TeamID>.<bundle prefix>.files`, entitlement `keychain-access-groups`): the
/// signed build. Verified only on paper: it needs a provisioning profile and cannot run ad hoc (`errSecMissingEntitlement`, -34018).
/// `file`: a keychain file of its own that this code creates and unlocks (a test keychain in a test folder, with a random password that
/// stays in that folder): lets the add/read/replace/delete logic run in a session where the login keychain is locked. macOS only: the file
/// keychain API (`SecKeychainCreate` and friends) does not exist on iOS, where only `shared` is compiled.
public final class KeychainTokenStore: TokenStore, @unchecked Sendable {
    public enum Mode: Sendable {
        case shared(accessGroup: String)
        #if os(macOS)
        case file(path: String, password: String)
        #endif
    }
    private let mode: Mode
    private let service: String, account: String

    public init(_ mode: Mode, service: String = "io.github.enricof64.eri.files.device-token", account: String = "device") {
        self.mode = mode; self.service = service; self.account = account
    }

    #if os(macOS)
    private func fileKeychain(create: Bool) throws -> SecKeychain {
        guard case let .file(path, password) = mode else { throw KeychainFailure.badData }
        if !create && !FileManager.default.fileExists(atPath: path) { throw KeychainFailure.status(errSecNoSuchKeychain) }
        var kc: SecKeychain?
        var st = SecKeychainOpen(path, &kc)
        if st == errSecSuccess, let k = kc {
            var info = SecKeychainStatus(0)
            if SecKeychainGetStatus(k, &info) == errSecSuccess, FileManager.default.fileExists(atPath: path) {
                st = SecKeychainUnlock(k, UInt32(password.utf8.count), password, true)
                if st == errSecSuccess { return k }
            }
        }
        guard create else { throw KeychainFailure.status(st) }
        var made: SecKeychain?
        st = SecKeychainCreate(path, UInt32(password.utf8.count), password, false, nil, &made)
        guard st == errSecSuccess, let k = made else { throw KeychainFailure.status(st) }
        return k
    }
    #endif

    private func base(create: Bool) throws -> [String: Any] {
        var q: [String: Any] = [kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: service, kSecAttrAccount as String: account]
        switch mode {
        case let .shared(group):
            q[kSecAttrAccessGroup as String] = group
            q[kSecUseDataProtectionKeychain as String] = true
        #if os(macOS)
        case .file:
            let kc = try fileKeychain(create: create)
            q[kSecMatchSearchList as String] = [kc]
            q[kSecUseKeychain as String] = kc
        #endif
        }
        return q
    }

    public func read() throws -> String? {
        var q: [String: Any]
        do { q = try base(create: false) } catch KeychainFailure.status(errSecNoSuchKeychain) { return nil }
        q[kSecReturnData as String] = true
        q[kSecMatchLimit as String] = kSecMatchLimitOne
        var out: AnyObject?
        let st = SecItemCopyMatching(q as CFDictionary, &out)
        if st == errSecItemNotFound { return nil }
        guard st == errSecSuccess, let d = out as? Data, let s = String(data: d, encoding: .utf8) else { throw KeychainFailure.status(st) }
        return s
    }

    public func write(_ token: String) throws {
        var q = try base(create: true)
        q[kSecValueData as String] = Data(token.utf8)
        if case .shared = mode { q[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlock }
        var st = SecItemAdd(q as CFDictionary, nil)
        if st == errSecDuplicateItem {
            var match = try base(create: true)
            #if os(macOS)
            match[kSecUseKeychain as String] = nil
            #endif
            st = SecItemUpdate(match as CFDictionary, [kSecValueData as String: Data(token.utf8)] as CFDictionary)
        }
        guard st == errSecSuccess else { throw KeychainFailure.status(st) }
    }

    public func delete() throws {
        var q: [String: Any]
        do { q = try base(create: false) } catch KeychainFailure.status(errSecNoSuchKeychain) { return }
        #if os(macOS)
        q[kSecUseKeychain as String] = nil
        #endif
        let st = SecItemDelete(q as CFDictionary)
        guard st == errSecSuccess || st == errSecItemNotFound else { throw KeychainFailure.status(st) }
    }
}
#endif
