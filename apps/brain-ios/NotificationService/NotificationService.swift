// SPDX-License-Identifier: MPL-2.0
import Foundation
import Security
import UserNotifications

// Notification Service Extension (SPEC §792): runs when a push arrives, even with the app closed. It
//  1. confirms the delivery to the server (`POST /v1/app/notifications/ack`, platform ios, shown_at = now): the exact iOS measure;
//  2. takes off the lock screen what was read on another device (the unread list of the server decides) and
//  3. sets the icon badge from the server's own count for this app.
// It reads the login the four apps leave in the shared Keychain group (`shared.login.v1`, SPEC 770: server URL + token of the
// active profile), so it needs no App Group and no code from the app. Never writes anything; every network call is bounded and any
// failure just lets the notification through unchanged. Built and signed by apps/brain-ios/scripts/testflight.sh.
final class NotificationService: UNNotificationServiceExtension {
    private static let listLimit = 100
    private var contentHandler: ((UNNotificationContent) -> Void)?
    private var best: UNMutableNotificationContent?
    private var finished = false
    private let lock = NSLock()

    override func didReceive(_ request: UNNotificationRequest, withContentHandler contentHandler: @escaping (UNNotificationContent) -> Void) {
        self.contentHandler = contentHandler
        best = request.content.mutableCopy() as? UNMutableNotificationContent
        let info = request.content.userInfo
        guard let nid = Self.nid(info), let login = Self.loginOffer() else { finish(); return }
        let app = Self.appName()
        let session = Self.session()
        let group = DispatchGroup()
        var unreadIds: Set<String>?
        var truncated = false
        var badge: Int?

        group.enter()
        post(session, login, "/v1/app/notifications/ack",
             ["ids": [nid], "platform": "ios", "shown_at": Date().timeIntervalSince1970]) { _ in group.leave() }

        group.enter()
        get(session, login, "/v1/app/notifications?unread=true&limit=\(Self.listLimit)&all_spaces=true") { json in
            if let rows = json?["results"] as? [[String: Any]] {
                unreadIds = Set(rows.compactMap { $0["id"] as? String })
                truncated = rows.count >= Self.listLimit   // the list may be cut: an id missing from it proves nothing
            }
            group.leave()
        }

        group.enter()
        get(session, login, "/v1/app/notifications/unread-count?app=\(app)") { json in
            if let n = json?["unread"] as? Int { badge = n }
            group.leave()
        }

        group.notify(queue: .global()) { [weak self] in
            guard let self = self else { return }
            // The login in the shared Keychain is the ACTIVE profile's, but a push can come from the server of another profile. This push
            // is unread on its own server by definition, so only when its id is in the list we fetched is that list (and the badge count)
            // of the server that sent it. Otherwise nothing is removed and the badge is left alone: never act on another server's answer.
            let sameServer = unreadIds?.contains(nid) ?? false
            if sameServer, !truncated, let unread = unreadIds { self.removeReadElsewhere(unread: unread, keeping: nid) }
            if sameServer, let n = badge { self.best?.badge = NSNumber(value: max(n, 1)) }
            self.finish()
        }
    }

    override func serviceExtensionTimeWillExpire() {
        finish()   // the system gives about 30 s; whatever is done by now goes out
    }

    private func finish() {
        lock.lock(); defer { lock.unlock() }
        if finished { return }
        finished = true
        if let h = contentHandler, let c = best { h(c) }
    }

    /// Delivered notifications of this app whose archive id is no longer unread: read on another device.
    private func removeReadElsewhere(unread: Set<String>, keeping current: String) {
        let center = UNUserNotificationCenter.current()
        let sem = DispatchSemaphore(value: 0)
        center.getDeliveredNotifications { delivered in
            let gone = delivered.compactMap { n -> String? in
                guard let id = Self.nid(n.request.content.userInfo), id != current, !unread.contains(id) else { return nil }
                return n.request.identifier
            }
            if !gone.isEmpty { center.removeDeliveredNotifications(withIdentifiers: gone) }
            sem.signal()
        }
        _ = sem.wait(timeout: .now() + 5)
    }

    // ── helpers ─────────────────────────────────────────────────────────────

    /// The archive id the server put in the push (`eri.nid`): letters, digits, `_` and `-` only.
    static func nid(_ userInfo: [AnyHashable: Any]) -> String? {
        guard let eri = userInfo["eri"] as? [String: Any], let n = eri["nid"] as? String,
              !n.isEmpty, n.count <= 64,
              n.unicodeScalars.allSatisfy({ $0.value < 128 && (CharacterSet.alphanumerics.contains($0) || $0 == "_" || $0 == "-") })
        else { return nil }
        return n
    }

    /// `brain`, `chat`, `notes`, `tasks` from this extension's bundle id (`io.github.enricof64.eri.<app>.ios.nse`).
    static func appName() -> String {
        let id = Bundle.main.bundleIdentifier ?? ""
        for a in ["brain", "chat", "notes", "tasks"] where id.contains(".\(a).ios") { return a }
        return "brain"
    }

    static func session() -> URLSession {
        let c = URLSessionConfiguration.ephemeral
        c.timeoutIntervalForRequest = 8
        c.timeoutIntervalForResource = 15
        c.waitsForConnectivity = false
        return URLSession(configuration: c)
    }

    /// The login the apps publish in the shared Keychain group (service `io.github.enricof64.eri`, account `shared.login.v1`):
    /// `{name, server_url, token, from}`. Searches the groups this extension is entitled to (the shared one only).
    static func loginOffer() -> (server: String, token: String)? {
        let query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: "io.github.enricof64.eri",
            kSecAttrAccount as String: "shared.login.v1",
            kSecReturnData as String: true,
            kSecMatchLimit as String: kSecMatchLimitOne,
        ]
        var out: CFTypeRef?
        guard SecItemCopyMatching(query as CFDictionary, &out) == errSecSuccess, let data = out as? Data,
              let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              let server = obj["server_url"] as? String, let token = obj["token"] as? String,
              !server.isEmpty, !token.isEmpty, server.hasPrefix("http")
        else { return nil }
        return (server.hasSuffix("/") ? String(server.dropLast()) : server, token)
    }

    private func request(_ login: (server: String, token: String), _ path: String, method: String) -> URLRequest? {
        guard let url = URL(string: login.server + path) else { return nil }
        var r = URLRequest(url: url)
        r.httpMethod = method
        r.setValue("Bearer \(login.token)", forHTTPHeaderField: "Authorization")
        r.setValue("application/json", forHTTPHeaderField: "Content-Type")
        return r
    }

    private func get(_ s: URLSession, _ login: (server: String, token: String), _ path: String, done: @escaping ([String: Any]?) -> Void) {
        guard let r = request(login, path, method: "GET") else { done(nil); return }
        s.dataTask(with: r) { data, resp, _ in
            guard (resp as? HTTPURLResponse)?.statusCode == 200, let d = data else { done(nil); return }
            done(try? JSONSerialization.jsonObject(with: d) as? [String: Any])
        }.resume()
    }

    private func post(_ s: URLSession, _ login: (server: String, token: String), _ path: String, _ body: [String: Any], done: @escaping (Bool) -> Void) {
        guard var r = request(login, path, method: "POST") else { done(false); return }
        r.httpBody = try? JSONSerialization.data(withJSONObject: body)
        s.dataTask(with: r) { _, resp, _ in done((resp as? HTTPURLResponse)?.statusCode == 200) }.resume()
    }
}
