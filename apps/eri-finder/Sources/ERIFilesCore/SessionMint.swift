// SPDX-License-Identifier: MPL-2.0
// Short-lived Files sessions for an extension that runs while its app does not (docs/dev/eri-files-ios-provider.md section 3).
// The iOS app's profile holds the person's ERI token; it never goes to the Files host. brain-assist exchanges it for a signed session that
// lives 15 minutes (`POST /v1/files/session`, the same call the app makes). The Mac host stores an `erif_` device token instead, which is
// the Files credential itself and is used as it is. Portable (Foundation only): the logic is tested on Linux.
import Foundation
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif

/// `erif_...`: a device token of the Files server, sent to it as it is. Anything else is an ERI token that only brain-assist may see.
public func isDeviceToken(_ token: String) -> Bool { token.hasPrefix("erif_") }

/// A session brain-assist minted. `expiresAt` is seconds since 1970.
public struct MintedSession: Codable, Equatable, Sendable {
    public var token: String, expiresAt: Double
    public init(token: String, expiresAt: Double) { self.token = token; self.expiresAt = expiresAt }
    /// Still good for at least `margin` seconds: a request that starts now must not reach the server with a token that ends on the way.
    public func isFresh(now: Date = Date(), margin: TimeInterval = 60) -> Bool { !token.isEmpty && expiresAt - margin > now.timeIntervalSince1970 }
}

public enum SessionMint {
    /// The request: `POST <brain>/v1/files/session` with the ERI token as the bearer. nil for an address that is not http(s).
    public static func request(brainURL: String, eriToken: String, timeout: TimeInterval = 8) -> URLRequest? {
        var base = brainURL.trimmingCharacters(in: .whitespaces)
        while base.hasSuffix("/") { base.removeLast() }
        guard let u = URL(string: base + "/v1/files/session"), let scheme = u.scheme?.lowercased(), scheme == "https" || scheme == "http", u.host != nil else { return nil }
        var r = URLRequest(url: u, timeoutInterval: timeout)
        r.httpMethod = "POST"
        r.setValue("Bearer \(eriToken)", forHTTPHeaderField: "Authorization")
        r.setValue("application/json", forHTTPHeaderField: "Accept")
        return r
    }

    /// The answer: `{"token": "...", "expires_in": 900, "expires_at": 1800000900}`. 401 is a revoked or expired ERI token (the person signs
    /// in again in the app); 403 is a server that refuses this device; anything else that is not a session is a transport problem the system
    /// retries. Never carries the token into an error.
    public static func parse(status: Int, body: Data, now: Date = Date()) throws -> MintedSession {
        switch status {
        case 200, 201: break
        case 401: throw BackendErrorCode.unauthorized
        case 403: throw BackendErrorCode.forbidden
        default: throw BackendErrorCode.transport
        }
        guard let o = (try? JSONSerialization.jsonObject(with: body)) as? [String: Any], let t = o["token"] as? String, !t.isEmpty else {
            throw BackendErrorCode.transport
        }
        let inS = (o["expires_in"] as? NSNumber)?.doubleValue ?? 0
        let at = (o["expires_at"] as? NSNumber)?.doubleValue ?? 0
        // the lifetime counts from THIS clock (a phone whose clock is off would otherwise think a new session is already over)
        let end = inS > 0 ? now.timeIntervalSince1970 + inS : at
        guard end > now.timeIntervalSince1970 else { throw BackendErrorCode.transport }
        return MintedSession(token: t, expiresAt: end)
    }
}

/// Holds the session of one ERI token and mints a new one when it is about to end. One mint at a time; a failed mint is not retried for
/// `retryAfter` seconds (the extension asks again on every 401, and brain-assist must not be hammered while it is down).
public final class SessionMinter: @unchecked Sendable {
    public let brainURL: String
    private let eriToken: String
    private let session: URLSession
    private let now: @Sendable () -> Date
    private let lock = NSLock()
    private var held: MintedSession?
    private var failedAt: Date?
    public var retryAfter: TimeInterval = 10

    public init(brainURL: String, eriToken: String, session: URLSession? = nil, now: @escaping @Sendable () -> Date = { Date() }) {
        self.brainURL = brainURL; self.eriToken = eriToken; self.now = now
        if let session { self.session = session } else {
            let c = URLSessionConfiguration.ephemeral
            c.timeoutIntervalForRequest = 8
            c.timeoutIntervalForResource = 15
            self.session = URLSession(configuration: c)
        }
    }

    /// Is this the minter of that token and server? (the host replaced the login: a new minter).
    public func serves(brainURL b: String, eriToken t: String) -> Bool { b == brainURL && t == eriToken }

    /// The session to send now: the held one while fresh, else a new one (blocking: call it off the system's queue).
    public func token() throws -> String {
        lock.lock(); defer { lock.unlock() }
        let t = now()
        if let h = held, h.isFresh(now: t) { return h.token }
        if let f = failedAt, t.timeIntervalSince(f) < retryAfter { throw BackendErrorCode.offline }
        do {
            let s = try mintOnce()
            held = s; failedAt = nil
            return s.token
        } catch {
            failedAt = t
            throw error
        }
    }

    private func mintOnce() throws -> MintedSession {
        guard let req = SessionMint.request(brainURL: brainURL, eriToken: eriToken) else { throw BackendErrorCode.badConfig }
        let sem = DispatchSemaphore(value: 0)
        var out: (Data?, URLResponse?, Error?) = (nil, nil, nil)
        session.dataTask(with: req) { d, r, e in out = (d, r, e); sem.signal() }.resume()
        sem.wait()
        if let e = out.2 { throw HTTPBackend.transportFailure(e) }
        guard let h = out.1 as? HTTPURLResponse else { throw BackendErrorCode.transport }
        return try SessionMint.parse(status: h.statusCode, body: out.0 ?? Data(), now: now())
    }
}

/// Plain `http://` is allowed only to a host on the local network or the VPN (the rule the iOS app applies to its own client): a private
/// IPv4 address, a Tailscale address, `.local`, `.ts.net`, or this device. Anything else must be https.
public func cleartextAllowed(_ url: String) -> Bool {
    guard let u = URL(string: url), u.scheme?.lowercased() == "http", let host = u.host?.lowercased(), !host.isEmpty else { return false }
    if host == "localhost" || host.hasSuffix(".local") || host.hasSuffix(".ts.net") { return true }
    let p = host.split(separator: ".").compactMap { Int($0) }
    guard p.count == 4, host.split(separator: ".").count == 4, p.allSatisfy({ (0...255).contains($0) }) else { return false }
    switch (p[0], p[1]) {
    case (10, _), (127, _), (192, 168): return true
    case (172, 16...31): return true
    case (100, 64...127): return true      // carrier-grade NAT range, used by Tailscale
    case (169, 254): return true
    default: return false
    }
}
