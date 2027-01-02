// SPDX-License-Identifier: MPL-2.0
import Foundation

/// The secret half of the connection lives in a keychain; this is what a person can read: the part that is stored beside it.
/// A signed build keeps it in the App Group container (host and extension both read it); a test build keeps one JSON file with the token too
/// (`ServerConfig.parse`).
public struct SharedSettings: Codable, Equatable, Sendable {
    public var server: String
    public var space: String?               // nil: each domain is the space of its own name
    public var deviceName: String
    public var keepDownloaded: [String]
    public var allowPlainHTTP: Bool
    public var guardLimit: Int
    /// The ERI server (brain-assist) that exchanges the stored token for a short-lived Files session (`POST /v1/files/session`). nil: the
    /// stored token IS the Files credential (an `erif_` device token, what the Mac host stores). Set by the iOS host, whose profile holds
    /// the person's ERI token: the extension then mints its own sessions (`SessionMinter`), because the app is not running to renew them.
    public var sessionURL: String?
    public init(server: String, space: String? = nil, deviceName: String = "Mac", keepDownloaded: [String] = [], allowPlainHTTP: Bool = false, guardLimit: Int = 25,
                sessionURL: String? = nil) {
        self.server = server; self.space = space; self.deviceName = deviceName; self.keepDownloaded = keepDownloaded
        self.allowPlainHTTP = allowPlainHTTP; self.guardLimit = guardLimit; self.sessionURL = sessionURL
    }
    enum CodingKeys: String, CodingKey {
        case server, space, deviceName = "device_name", keepDownloaded = "keep_downloaded", allowPlainHTTP = "allow_plain_http", guardLimit = "guard_limit"
        case sessionURL = "session_url"
    }
    public func config(token: String, space domain: String) -> ServerConfig {
        ServerConfig(server: server, space: space ?? domain, token: token, allowPlainHTTP: allowPlainHTTP, deviceName: deviceName, keepDownloaded: keepDownloaded)
    }
}

/// Where the token is kept. A signed build uses the data-protection keychain with a shared access group (`KeychainTokenStore`); a test build,
/// a keychain file of its own. The token is only ever passed as a value: never logged, never in an error.
public protocol TokenStore: Sendable {
    func read() throws -> String?
    func write(_ token: String) throws
    func delete() throws
}

public final class MemoryTokenStore: TokenStore, @unchecked Sendable {
    private var value: String?
    private let lock = NSLock()
    public init(_ v: String? = nil) { value = v }
    public func read() throws -> String? { lock.lock(); defer { lock.unlock() }; return value }
    public func write(_ token: String) throws { lock.lock(); value = token; lock.unlock() }
    public func delete() throws { lock.lock(); value = nil; lock.unlock() }
}

/// The small files the host and the extension leave for each other (status, the person's "allow deletions"). One directory: the App Group
/// container in a signed build, a test folder otherwise.
public struct StateDir: Sendable {
    public let url: URL
    public init(_ url: URL) { self.url = url }
    public func read<T: Decodable>(_ name: String, as: T.Type) -> T? {
        guard let d = try? Data(contentsOf: url.appendingPathComponent(name)) else { return nil }
        return try? JSONDecoder().decode(T.self, from: d)
    }
    public func write<T: Encodable>(_ name: String, _ v: T) {
        let enc = JSONEncoder(); enc.outputFormatting = [.sortedKeys]
        guard let d = try? enc.encode(v) else { return }
        try? FileManager.default.createDirectory(at: url, withIntermediateDirectories: true)
        try? d.write(to: url.appendingPathComponent(name), options: .atomic)
    }
    public func remove(_ name: String) { try? FileManager.default.removeItem(at: url.appendingPathComponent(name)) }
}

/// The extension tells the host a deletion run was stopped; the person's answer comes back as an allowance with an end time.
public struct GuardTrip: Codable, Equatable, Sendable {
    public var since: Double, refused: Int, space: String
    public init(since: Double, refused: Int, space: String) { self.since = since; self.refused = refused; self.space = space }
}
public struct GuardAllow: Codable, Equatable, Sendable {
    public var until: Double
    public init(until: Double) { self.until = until }
}

/// The last thing that went wrong in the extension, for the host's menu and for support: an operation and a code, never a name or a token.
public struct ExtensionNote: Codable, Equatable, Sendable {
    public var op: String, code: String, at: Double
    public init(op: String, code: String, at: Double = Date().timeIntervalSince1970) { self.op = op; self.code = code; self.at = at }
}

/// The last role the server gave this device in a space, kept so that the first listing after the extension restarted needs no network.
public struct RoleNote: Codable, Equatable, Sendable {
    public var role: String
    public init(role: String) { self.role = role }
}
