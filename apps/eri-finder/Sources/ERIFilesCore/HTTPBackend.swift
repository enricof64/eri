// SPDX-License-Identifier: MPL-2.0
// The real backend of the extension: the `/v1/files` API of eri-files-server over HTTPS with URLSession (docs/dev/eri-files-finder.md
// section 11). Everything here is Foundation only, so it builds and is tested on Linux too (stubbed answers) and on the Mac (a live server).
import Foundation
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif

/// What the extension needs to talk to one space. Read from a file (a test build) or from the shared keychain (a signed build).
public struct ServerConfig: Equatable, Sendable {
    public var server: String           // `https://files.example.org`
    public var space: String            // the space name in the API (`nova-docs`)
    public var token: String            // a device token; never printed, never logged
    public var allowPlainHTTP = false   // a TEST switch: plain `http://` to a host that is not this machine
    public var requestTimeout: Double = 20   // seconds without a byte: a stalled network is an error the system retries, not a hang
    public var deviceName = "Mac"       // the label of a conflict copy
    /// Names of items (files or folders; what is inside a folder inherits) the extension declares "keep downloaded". A stand-in for the
    /// person's choice until the shared container exists: today it comes from the settings file.
    public var keepDownloaded: [String] = []

    public init(server: String, space: String, token: String, allowPlainHTTP: Bool = false, requestTimeout: Double = 20, deviceName: String = "Mac", keepDownloaded: [String] = []) {
        self.keepDownloaded = keepDownloaded
        self.server = server; self.space = space; self.token = token
        self.allowPlainHTTP = allowPlainHTTP; self.requestTimeout = requestTimeout; self.deviceName = deviceName
    }

    /// `{"server":"https://…","space":"…","token":"erif_…","allow_plain_http":false,"request_timeout":20,"device_name":"Mac"}`
    public static func parse(_ data: Data) throws -> ServerConfig {
        guard let o = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              let server = o["server"] as? String, let space = o["space"] as? String, let token = o["token"] as? String
        else { throw BackendErrorCode.badConfig }
        return ServerConfig(server: server, space: space, token: token, allowPlainHTTP: o["allow_plain_http"] as? Bool ?? false,
                            requestTimeout: (o["request_timeout"] as? NSNumber)?.doubleValue ?? 20, deviceName: o["device_name"] as? String ?? "Mac",
                            keepDownloaded: o["keep_downloaded"] as? [String] ?? [])
    }

    /// A plain `http://` address would carry the token in the clear: refused unless it is this machine or the test switch is on.
    public func refusal() -> String? {
        guard let u = URL(string: server), let scheme = u.scheme?.lowercased(), let host = u.host else { return "the server address is not a URL" }
        if scheme == "https" { return nil }
        if scheme != "http" { return "only https is supported" }
        let h = host.lowercased()
        if allowPlainHTTP || h == "localhost" || h == "::1" || h == "[::1]" || Self.isLoopbackV4(h) { return nil }
        return "plain http would send the token in the clear"
    }

    /// `127.a.b.c` as a dotted-quad literal only: a NAME that starts with `127.` (`127.0.0.1.example.org`) is a public host.
    static func isLoopbackV4(_ h: String) -> Bool {
        let p = h.split(separator: ".", omittingEmptySubsequences: false)
        guard p.count == 4, p[0] == "127" else { return false }
        return p.allSatisfy { $0.count >= 1 && $0.count <= 3 && $0.allSatisfy(\.isASCII) && $0.allSatisfy(\.isNumber) && Int($0)! <= 255 }
    }
}

/// How a conflict copy is named: `name (conflict <device> <date>).ext`, the same shape the folder engine uses.
/// A folder (`keepExtension: false`) keeps its whole name as the base: `Photos.2024 (conflict ...)`.
/// The stamp is the person's LOCAL time (`yyyy-MM-dd HHmmss`, digits only, so names still sort by time): an edit made at 00:55 on 2 January
/// must not read as the evening of 1 January. `timeZone` is a parameter only so that tests do not depend on the machine's zone.
public func conflictName(_ name: String, device: String, date: Date = Date(), keepExtension: Bool = true, timeZone: TimeZone = .current) -> String {
    let f = DateFormatter(); f.locale = Locale(identifier: "en_US_POSIX"); f.timeZone = timeZone; f.calendar = Calendar(identifier: .gregorian); f.dateFormat = "yyyy-MM-dd HHmmss"
    let stamp = f.string(from: date)
    let ext = keepExtension ? (name as NSString).pathExtension : ""
    let base = ext.isEmpty ? name : String(name.dropLast(ext.count + 1))
    let dev = device.filter { $0 != "(" && $0 != ")" && $0 != "/" }
    return ext.isEmpty ? "\(base) (conflict \(dev) \(stamp))" : "\(base) (conflict \(dev) \(stamp)).\(ext)"
}

/// The sync anchor packs the server cursor: epoch in the high bits, sequence in the low 40. (The design said "a local counter"; the server
/// journal is already monotonic per epoch and a new epoch makes every old anchor expire, which is exactly what is wanted.)
public enum ServerCursor {
    static let bits: Int64 = 40
    public static func pack(epoch: Int64, seq: Int64) -> Int64 { (epoch << bits) | (seq & ((1 << bits) - 1)) }
    public static func unpack(_ a: Int64) -> (epoch: Int64, seq: Int64) { (a >> bits, a & ((1 << bits) - 1)) }
}

public final class HTTPBackend: WritableBackend, @unchecked Sendable {
    public let config: ServerConfig
    private let session: URLSession
    private let lock = NSLock()
    private var rootUid: String?
    private struct Listing { var at: Date; var items: [Item]; var next: String? }
    private var listings: [String: Listing] = [:]
    public static let listingTTL: TimeInterval = 20
    /// A file this size or bigger goes up through the resumable upload API, in pieces (the folder engine's rule: 8 MiB, 4 MiB pieces).
    public var resumableThreshold: Int64 = 8 << 20
    public var pieceSize = 4 << 20
    /// Where the open upload sessions are remembered, so that a retry after the extension was stopped continues instead of starting over.
    private let stateDir: URL?

    /// The token in use. It starts as `config.token`; a 401 asks `tokenSource` for the stored one, so a token the person replaced (signed
    /// in again, rotated) is taken by a long-lived process without a restart. Never logged.
    private var token: String
    /// Where the current token is stored (the shared keychain in a signed build). nil: the token never changes in this process.
    public var tokenSource: (@Sendable () -> String?)?

    private func currentToken() -> String { lock.lock(); defer { lock.unlock() }; return token }

    /// After a 401: is a DIFFERENT token stored now? Then it is used from here on and the caller tries once more. The same token, or
    /// none: the answer stands (`unauthorized`, the person signs in again).
    func reloadTokenAfter401() -> Bool {
        guard let src = tokenSource, let fresh = src(), !fresh.isEmpty else { return false }
        lock.lock(); defer { lock.unlock() }
        if fresh == token { return false }
        token = fresh
        return true
    }

    public init(_ config: ServerConfig, session: URLSession? = nil, stateDir: URL? = nil) throws {
        if config.refusal() != nil { throw BackendErrorCode.badConfig }
        self.config = config
        self.token = config.token
        self.stateDir = stateDir
        if let session { self.session = session } else {
            let c = URLSessionConfiguration.ephemeral
            c.timeoutIntervalForRequest = config.requestTimeout
            c.timeoutIntervalForResource = 6 * 3600
            #if !canImport(FoundationNetworking)
            c.waitsForConnectivity = false      // offline is an answer, not a wait: the system retries (the default off Apple platforms)
            #endif
            c.httpMaximumConnectionsPerHost = 4
            self.session = URLSession(configuration: c)
        }
    }

    // MARK: transport

    struct Reply { let status: Int; let headers: [String: String]; let body: Data }

    static func transportFailure(_ e: Error) -> BackendErrorCode {
        guard let u = e as? URLError else { return .transport }
        switch u.code {
        case .notConnectedToInternet, .cannotConnectToHost, .cannotFindHost, .networkConnectionLost, .timedOut, .dnsLookupFailed,
             .internationalRoamingOff, .dataNotAllowed, .resourceUnavailable: return .offline
        default: return .transport
        }
    }

    private func request(_ method: String, _ path: String, query: [(String, String)] = [], headers: [String: String] = [:]) -> URLRequest {
        var comps = URLComponents(string: config.server.hasSuffix("/") ? String(config.server.dropLast()) : config.server)!
        comps.percentEncodedPath += "/v1/files/" + config.space + path
        if !query.isEmpty {
            var allowed = CharacterSet.alphanumerics; allowed.insert(charactersIn: "-._~")
            comps.percentEncodedQuery = query.map { "\($0.0)=\($0.1.addingPercentEncoding(withAllowedCharacters: allowed) ?? "")" }.joined(separator: "&")
        }
        var r = URLRequest(url: comps.url!)
        r.httpMethod = method
        r.setValue("Bearer \(currentToken())", forHTTPHeaderField: "Authorization")
        for (k, v) in headers { r.setValue(v, forHTTPHeaderField: k) }
        return r
    }

    private func run(_ make: (@escaping (Data?, URLResponse?, Error?) -> Void) -> URLSessionTask) throws -> Reply {
        let sem = DispatchSemaphore(value: 0)
        var out: (Data?, URLResponse?, Error?) = (nil, nil, nil)
        let task = make { d, r, e in out = (d, r, e); sem.signal() }
        task.resume()
        sem.wait()
        if let e = out.2 { throw Self.transportFailure(e) }
        guard let h = out.1 as? HTTPURLResponse else { throw BackendErrorCode.transport }
        var hs: [String: String] = [:]
        for (k, v) in h.allHeaderFields { hs[String(describing: k).lowercased()] = String(describing: v) }
        return Reply(status: h.statusCode, headers: hs, body: out.0 ?? Data())
    }

    func call(_ method: String, _ path: String, query: [(String, String)] = [], headers: [String: String] = [:], json: Any? = nil, file: URL? = nil) throws -> Reply {
        let r = try callOnce(method, path, query: query, headers: headers, json: json, file: file)
        if r.status == 401 && reloadTokenAfter401() { return try callOnce(method, path, query: query, headers: headers, json: json, file: file) }
        return r
    }

    private func callOnce(_ method: String, _ path: String, query: [(String, String)], headers: [String: String], json: Any?, file: URL?) throws -> Reply {
        var req = request(method, path, query: query, headers: headers)
        if let json {
            req.httpBody = try JSONSerialization.data(withJSONObject: json)
            req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        }
        if let file {
            return try run { done in session.uploadTask(with: req, fromFile: file, completionHandler: done) }
        }
        return try run { done in session.dataTask(with: req, completionHandler: done) }
    }

    static func json(_ r: Reply) -> [String: Any] { (try? JSONSerialization.jsonObject(with: r.body)) as? [String: Any] ?? [:] }

    /// A refusal of the server as a backend code.
    static func refusal(status: Int, error: [String: Any]?) -> BackendErrorCode {
        let code = error?["code"] as? String ?? "", message = error?["message"] as? String ?? ""
        switch (status, code) {
        case (412, _): return .stale
        case (409, "name_exists"): return .nameExists
        case (409, _), (428, _): return .changed
        case (400, "invalid_name"): return .invalidName
        case (507, _), (413, _): return .noSpace
        case (404, _) where message.contains("space"): return .unauthorized   // the space is gone for this device
        case (404, _): return .notFound
        case (401, _): return .unauthorized          // revoked or expired token: the domain is disconnected, nothing is deleted
        case (403, _): return .forbidden             // this one operation is refused (a viewer writing): that item fails, the domain stays
        case (429, _), (500..., _): return .transport
        default: return .internal
        }
    }

    private func check(_ r: Reply) throws {
        guard r.status == 200 || r.status == 201 || r.status == 204 else {
            throw Self.refusal(status: r.status, error: Self.json(r)["error"] as? [String: Any])
        }
    }

    // MARK: ids and items

    /// The space as `/v1/files/spaces` reports it (not under the space path).
    func spaces() throws -> [[String: Any]] {
        var comps = URLComponents(string: config.server.hasSuffix("/") ? String(config.server.dropLast()) : config.server)!
        comps.percentEncodedPath += "/v1/files/spaces"
        // only epoch, head, root and role are read here: `heads=1` spares the server its usage sums on every poll (an older server ignores it)
        comps.percentEncodedQuery = "heads=1"
        var req = URLRequest(url: comps.url!)
        req.setValue("Bearer \(currentToken())", forHTTPHeaderField: "Authorization")
        var r = try run { done in session.dataTask(with: req, completionHandler: done) }
        if r.status == 401 && reloadTokenAfter401() {
            req.setValue("Bearer \(currentToken())", forHTTPHeaderField: "Authorization")
            r = try run { done in session.dataTask(with: req, completionHandler: done) }
        }
        try check(r)
        return Self.json(r)["spaces"] as? [[String: Any]] ?? []
    }

    public struct SpaceState: Equatable, Sendable { public let role: Role; public let anchor: Int64; public let root: String }

    static func role(of me: [String: Any]) -> Role { (me["manage"] as? Bool == true) ? .owner : ((me["writable"] as? Bool == true) ? .editor : .viewer) }

    /// One request, every space: the head of each. What the host's poller asks.
    public func heads() throws -> [SpaceHead] {
        try spaces().compactMap { me in
            // a space shared with this person as some FOLDERS only has no root, no epoch and no head here: a domain for it could never list
            // (`spaceState` needs the root) and would say "sign in again" for ever. Not offered until folder grants are supported.
            guard let name = me["name"] as? String, me["root"] is String else { return nil }
            let epoch = (me["epoch"] as? NSNumber)?.int64Value ?? 0, head = (me["head"] as? NSNumber)?.int64Value ?? 0
            return SpaceHead(name: name, anchor: ServerCursor.pack(epoch: epoch, seq: head), role: Self.role(of: me))
        }
    }

    public func spaceState() throws -> SpaceState {
        guard let me = try spaces().first(where: { $0["name"] as? String == config.space }), let root = me["root"] as? String
        else { throw BackendErrorCode.unauthorized }   // the space is gone for this device: disconnect, delete nothing
        lock.lock(); rootUid = root; lock.unlock()
        let role = Self.role(of: me)
        let epoch = (me["epoch"] as? NSNumber)?.int64Value ?? 0, head = (me["head"] as? NSNumber)?.int64Value ?? 0
        return SpaceState(role: role, anchor: ServerCursor.pack(epoch: epoch, seq: head), root: root)
    }

    private func root() throws -> String {
        lock.lock(); let r = rootUid; lock.unlock()
        if let r { return r }
        return try spaceState().root
    }

    private func uid(_ id: String) throws -> String { id == Item.rootId ? try root() : id }

    func item(from j: [String: Any]) throws -> Item {
        guard let id = j["id"] as? String, let name = j["name"] as? String, let isDir = j["is_dir"] as? Bool else { throw BackendErrorCode.internal }
        let root = try self.root()
        let parent = (j["parent"] as? String).map { $0 == root ? Item.rootId : $0 }
        let place = (j["place_rev"] as? NSNumber)?.int64Value ?? 0
        let mtime = (j["mtime"] as? NSNumber).map { Date(timeIntervalSince1970: $0.doubleValue) }
        return Item(id: id == root ? Item.rootId : id, parent: parent, name: name, isDir: isDir, size: (j["size"] as? NSNumber)?.int64Value ?? 0,
                    hash: j["hash"] as? String, contentVersion: isDir ? "dir" : (j["etag"] as? String ?? "0"), metadataVersion: String(place),
                    dirRev: (j["dir_rev"] as? NSNumber)?.int64Value, modified: mtime)
    }

    public func item(_ id: String) throws -> Item { try itemAndPath(id).item }

    /// One `GET /items/{id}`: the item and its path in the space (the server sends `path`, so a write never walks up the folders).
    func itemAndPath(_ id: String) throws -> (item: Item, path: [String]?) {
        if id == Item.rootId { return (Item(id: Item.rootId, parent: nil, name: "", isDir: true), []) }
        let r = try call("GET", "/items/\(id)")
        try check(r)
        let j = Self.json(r)
        return (try item(from: j), (j["path"] as? String).map { $0.split(separator: "/").map(String.init) })
    }

    /// Set when the server has no `POST /lookup` (an older one): the items are then asked one by one.
    private var lookupMissing = false
    public static let lookupBatch = 500

    /// The current state of many items: `POST /lookup`, 500 ids a request. Unknown or vanished ids are simply absent from the answer.
    public func items(_ ids: [String]) throws -> [String: Item] {
        lock.lock(); let missing = lookupMissing; lock.unlock()
        if missing { return try itemsOneByOne(ids) }
        var out: [String: Item] = [:]
        var start = 0
        while start < ids.count {
            let part = Array(ids[start..<min(ids.count, start + Self.lookupBatch)])
            let r = try call("POST", "/lookup", json: ["ids": part])
            let j = Self.json(r)
            if (r.status == 404 || r.status == 405) && j["error"] == nil {   // the route does not exist here (not a JSON refusal of ours)
                lock.lock(); lookupMissing = true; lock.unlock()
                return try itemsOneByOne(ids)
            }
            try check(r)
            for e in j["items"] as? [[String: Any]] ?? [] { let i = try item(from: e); out[i.id] = i }
            start += part.count
        }
        return out
    }


    private func fetchPage(_ parent: String, after: String?) throws -> (items: [Item], next: String?) {
        var q = [("parent", parent), ("limit", "500")]
        if let a = after { q.append(("after", a)) }
        let r = try call("GET", "/tree", query: q)
        try check(r)
        let j = Self.json(r)
        var out: [Item] = []
        for e in j["items"] as? [[String: Any]] ?? [] { out.append(try item(from: e)) }
        return (out, j["next"] as? String)
    }

    private func forgetListings() { lock.lock(); listings.removeAll(); lock.unlock() }

    /// The server's own order (by name) and its own cursor: a page is fetched only when the system asks for it, so a folder of many thousands of
    /// entries costs one request per 500 and never a whole-folder fetch. `total` is exact once the last page is in, and one more than what is
    /// known while pages remain (the enumerator then asks again).
    public func children(_ id: String, offset: Int, limit: Int) throws -> ChildrenPage {
        let want = limit >= Int.max - offset ? Int.max : offset + limit
        lock.lock()
        var l = listings[id]
        lock.unlock()
        if offset == 0 || l == nil || Date().timeIntervalSince(l!.at) >= Self.listingTTL { l = nil }
        let parent = try uid(id)
        var cur = l ?? Listing(at: Date(), items: [], next: nil)
        if l == nil {
            let p = try fetchPage(parent, after: nil)
            cur.items = p.items; cur.next = p.next
        }
        while cur.items.count < want, let n = cur.next {
            let p = try fetchPage(parent, after: n)
            cur.items += p.items; cur.next = p.next
            if p.items.isEmpty { cur.next = nil }
        }
        lock.lock(); listings[id] = cur; lock.unlock()
        return ChildrenPage(items: Array(cur.items.dropFirst(offset).prefix(limit)), total: cur.items.count + (cur.next == nil ? 0 : 1))
    }

    // MARK: changes

    public func currentAnchor() throws -> Int64 { try spaceState().anchor }

    public func changesSince(_ anchor: Int64) throws -> ChangeSet {
        let (epoch, seq) = ServerCursor.unpack(anchor)
        var cursor = seq, order: [String] = [], last: [String: ChangeKind] = [:], more = false, pages = 0, serverEpoch = epoch
        repeat {
            let r = try call("GET", "/changes", query: [("cursor", "\(epoch).\(cursor)"), ("limit", "500")])
            if r.status == 410 { return .expired }
            try check(r)
            let j = Self.json(r)
            serverEpoch = (j["epoch"] as? NSNumber)?.int64Value ?? epoch
            if serverEpoch != epoch { return .expired }
            for c in j["changes"] as? [[String: Any]] ?? [] {
                guard let id = c["id"] as? String else { continue }
                let root = try self.root()
                if id == root { continue }
                let op = c["op"] as? String ?? ""
                if last[id] == nil { order.append(id) }
                last[id] = (op == "delete" || op == "trash") ? .delete : .upsert
            }
            if let cur = (j["cursor"] as? String)?.split(separator: ".").last.flatMap({ Int64($0) }) { cursor = cur }
            more = j["more"] as? Bool ?? false
            pages += 1
        } while more && pages < 20
        forgetListings()
        return .changes(order.map { Change(id: $0, kind: last[$0]!) }, anchor: ServerCursor.pack(epoch: serverEpoch, seq: cursor), more: more)
    }

    // MARK: content

    public func fetch(_ id: String, to destination: URL) throws -> FetchResult { try fetch(id, to: destination, progress: nil) }

    public func fetch(_ id: String, to destination: URL, progress: Progress?) throws -> FetchResult {
        do { return try fetchOnce(id, to: destination, progress: progress) }
        catch BackendErrorCode.unauthorized where reloadTokenAfter401() { return try fetchOnce(id, to: destination, progress: progress) }
    }

    private func fetchOnce(_ id: String, to destination: URL, progress: Progress?) throws -> FetchResult {
        let req = request("GET", "/items/\(try uid(id))/content")
        let sem = DispatchSemaphore(value: 0)
        var out: (URL?, URLResponse?, Error?) = (nil, nil, nil)
        let task = session.downloadTask(with: req) { u, r, e in
            // the temporary file dies when this closure returns: move it now
            if let u, e == nil {
                let keep = destination.deletingLastPathComponent().appendingPathComponent(".eri-part-" + UUID().uuidString)
                do { try FileManager.default.moveItem(at: u, to: keep); out = (keep, r, nil) } catch { out = (nil, r, error) }
            } else { out = (nil, r, e) }
            sem.signal()
        }
        if let progress {
            progress.addChild(task.progress, withPendingUnitCount: progress.totalUnitCount > 0 ? progress.totalUnitCount : 1)
            progress.cancellationHandler = { task.cancel() }
        }
        task.resume()
        sem.wait()
        if let e = out.2 { throw Self.transportFailure(e) }
        guard let h = out.1 as? HTTPURLResponse, let part = out.0 else { throw BackendErrorCode.transport }
        guard h.statusCode == 200 else {
            let body = (try? Data(contentsOf: part)) ?? Data()
            try? FileManager.default.removeItem(at: part)
            throw Self.refusal(status: h.statusCode, error: ((try? JSONSerialization.jsonObject(with: body)) as? [String: Any])?["error"] as? [String: Any])
        }
        let size = ((try? FileManager.default.attributesOfItem(atPath: part.path)[.size]) as? NSNumber)?.int64Value ?? -1
        if let want = h.value(forHTTPHeaderField: "Content-Length").flatMap({ Int64($0) }), want != size {
            try? FileManager.default.removeItem(at: part)
            throw BackendErrorCode.transport    // a cut transfer is never installed
        }
        let etag = (h.value(forHTTPHeaderField: "ETag") ?? "").trimmingCharacters(in: CharacterSet(charactersIn: "\""))
        // The bytes are checked against the hash the server holds for THIS version: an item whose etag moved on meanwhile is not compared (the
        // bytes are a valid older version, not a corrupt one), and a folder or an item without a hash is not either.
        var verified = ""
        let current = id == Item.rootId ? nil : try? item(id)
        if let current, !current.isDir, let want = current.hash, !want.isEmpty,
           !etag.isEmpty, current.contentVersion == etag {
            do {
                let got = try Blake3.hex(ofFile: part)
                if got != want.lowercased() { try? FileManager.default.removeItem(at: part); throw BackendErrorCode.integrity }
                verified = got
            } catch let e as BackendErrorCode { throw e } catch { try? FileManager.default.removeItem(at: part); throw BackendErrorCode.io }
        }
        try? FileManager.default.removeItem(at: destination)
        try FileManager.default.moveItem(at: part, to: destination)
        return FetchResult(hash: verified, size: size, etag: etag, item: current)
    }

    // MARK: resumable uploads

    private struct UploadSession: Codable { var id: String; var opId: String; var path: String; var size: Int64; var hash: String }

    private func sessionURL(_ key: String) -> URL? { stateDir?.appendingPathComponent("uploads", isDirectory: true).appendingPathComponent(key + ".json") }

    private static func sessionKey(path: String, size: Int64, hash: String, mode: String) -> String {
        Blake3.hex(of: Data("\(path)\u{0}\(size)\u{0}\(hash)\u{0}\(mode)".utf8)).prefix(32).description
    }

    /// Forget sessions nobody came back to (the server drops its own after a while).
    public func pruneUploadSessions(olderThan age: TimeInterval = 7 * 86400) {
        guard let dir = stateDir?.appendingPathComponent("uploads", isDirectory: true),
              let names = try? FileManager.default.contentsOfDirectory(atPath: dir.path) else { return }
        for n in names {
            let u = dir.appendingPathComponent(n)
            if let m = (try? FileManager.default.attributesOfItem(atPath: u.path)[.modificationDate]) as? Date, Date().timeIntervalSince(m) > age { try? FileManager.default.removeItem(at: u) }
        }
    }

    /// `POST /uploads`, `PATCH` in pieces with `Upload-Offset`, `POST commit`. The session (upload id, operation id, hash) is written to disk
    /// BEFORE the first byte moves, keyed by path, size and content hash: when the process dies in the middle, the system's retry finds it, asks
    /// the server how much it holds (`HEAD`) and sends the rest. The server verifies the hash at commit. A refusal discards the session.
    func resumableUpload(path: String, file: URL, size: Int64, createOnly: Bool, baseRev: Int64?) throws -> Item {
        let hash = (try? Blake3.hex(ofFile: file)) ?? ""
        guard hash.count == 64 else { throw BackendErrorCode.io }
        let mode = createOnly ? "create" : "rev\(baseRev ?? -1)"
        let key = Self.sessionKey(path: path, size: size, hash: hash, mode: mode)
        let fm = FileManager.default
        var session: UploadSession?
        if let u = sessionURL(key), let d = try? Data(contentsOf: u), let s = try? JSONDecoder().decode(UploadSession.self, from: d), s.size == size, s.hash == hash { session = s }
        var offset: Int64 = 0
        if let s = session {
            let r = try call("HEAD", "/uploads/\(s.id)")
            if r.status == 204 || r.status == 200, let o = r.headers["upload-offset"].flatMap({ Int64($0) }), o <= size { offset = o }
            else if r.status == 404 || r.status == 410 { session = nil }
            else { try check(r) }
        }
        if session == nil {
            var body: [String: Any] = ["path": path, "size": size, "hash": hash]
            let op = UUID().uuidString.lowercased()
            body["op_id"] = op
            if createOnly { body["create_only"] = true } else if let b = baseRev { body["base_content_rev"] = b }
            let r = try call("POST", "/uploads", json: body)
            try check(r)
            guard let id = Self.json(r)["id"] as? String else { throw BackendErrorCode.internal }
            session = UploadSession(id: id, opId: op, path: path, size: size, hash: hash)
            if let u = sessionURL(key) {
                try? fm.createDirectory(at: u.deletingLastPathComponent(), withIntermediateDirectories: true)
                try? JSONEncoder().encode(session).write(to: u, options: .atomic)
            }
        }
        let s = session!
        let fh = try FileHandle(forReadingFrom: file)
        defer { try? fh.close() }
        func discard() { if let u = sessionURL(key) { try? fm.removeItem(at: u) } }
        while offset < size {
            // one autorelease pool per piece: the 4 MiB pieces are freed as we go, not when the whole file is sent (see `inAutoreleasePool`)
            try inAutoreleasePool {
                try fh.seek(toOffset: UInt64(offset))
                let piece = try fh.read(upToCount: min(pieceSize, Int(size - offset))) ?? Data()
                if piece.isEmpty { throw BackendErrorCode.io }
                var req = request("PATCH", "/uploads/\(s.id)", headers: ["Upload-Offset": String(offset), "Content-Type": "application/offset+octet-stream"])
                req.httpBody = nil
                let r = try run { done in session_upload(req, piece, done) }
                if r.status == 409, let o = (Self.json(r)["error"] as? [String: Any]).flatMap({ ($0["current"] as? [String: Any])?["offset"] as? NSNumber })?.int64Value, o != offset {
                    offset = o; return    // the server holds a different amount than we thought: believe it
                }
                guard r.status == 204 || r.status == 200 else { if [400, 404, 410, 412].contains(r.status) { discard() }; try check(r); throw BackendErrorCode.internal }
                guard let o = r.headers["upload-offset"].flatMap({ Int64($0) }), o > offset else { throw BackendErrorCode.transport }
                offset = o
            }
        }
        let r = try call("POST", "/uploads/\(s.id)/commit")
        if r.status != 200 && r.status != 201 { if [400, 404, 409, 410, 412].contains(r.status) { discard() }; try check(r); throw BackendErrorCode.internal }
        discard()
        forgetListings()
        return try item(from: Self.json(r))
    }

    private func session_upload(_ req: URLRequest, _ piece: Data, _ done: @escaping (Data?, URLResponse?, Error?) -> Void) -> URLSessionTask {
        session.uploadTask(with: req, from: piece, completionHandler: done)
    }

    // MARK: writes

    /// The path of an item in the space: one request (the server's `path`), or a walk up the folders from a server that does not send it.
    public func pathOf(_ id: String) throws -> [String] {
        if id == Item.rootId { return [] }
        if let p = try itemAndPath(id).path { return p }
        var parts: [String] = [], cur = id, hops = 0
        while cur != Item.rootId {
            let i = try item(cur)
            parts.insert(i.name, at: 0)
            guard let p = i.parent else { break }
            cur = p; hops += 1
            if hops > 64 { throw BackendErrorCode.internal }
        }
        return parts
    }

    private func etagHeader(_ e: String) -> String { "\"\(e)\"" }

    private func opsOne(_ op: [String: Any]) throws -> Item? {
        var o = op; o["op_id"] = UUID().uuidString.lowercased()
        let r = try call("POST", "/ops", json: ["ops": [o]])
        try check(r)
        guard let res = (Self.json(r)["results"] as? [[String: Any]])?.first else { throw BackendErrorCode.internal }
        forgetListings()
        if res["ok"] as? Bool == true { return (res["item"] as? [String: Any]).flatMap { try? item(from: $0) } }
        throw Self.refusal(status: (res["status"] as? Int) ?? 500, error: res["error"] as? [String: Any])
    }

    public func createFolder(parent: String, name: String) throws -> Item {
        let path = (try pathOf(parent) + [name]).joined(separator: "/")
        guard let i = try opsOne(["op": "mkdir", "path": path]) else { throw BackendErrorCode.internal }
        return i
    }

    private func put(path: String, file: URL, conditional: [String: String]) throws -> Item {
        let size = ((try? FileManager.default.attributesOfItem(atPath: file.path)[.size]) as? NSNumber)?.int64Value ?? 0
        if size >= resumableThreshold, stateDir != nil {
            var rev: Int64?
            if let m = conditional["If-Match"] { rev = Int64(m.trimmingCharacters(in: CharacterSet(charactersIn: "\"")).split(separator: "-").first ?? "") }
            return try resumableUpload(path: path, file: file, size: size, createOnly: conditional["If-None-Match"] != nil, baseRev: rev)
        }
        var h = conditional
        h["X-Op-Id"] = UUID().uuidString.lowercased()
        h["Content-Type"] = "application/octet-stream"
        let r = try call("PUT", "/content", query: [("path", path)], headers: h, file: file)
        try check(r)
        forgetListings()
        return try item(from: Self.json(r))
    }

    public func createFile(parent: String, name: String, from file: URL) throws -> Item {
        do { return try put(path: (try pathOf(parent) + [name]).joined(separator: "/"), file: file, conditional: ["If-None-Match": "*"]) }
        // `If-None-Match: *` on a name that exists answers 412 (`stale_revision`, with the item that is there), not 409: for a CREATE that
        // means "the name is taken", and only that code makes the extension answer the system's collision error (so the local file is renamed
        // "Name 2.txt" and uploaded) instead of leaving a sync that is stuck and retried for ever.
        catch BackendErrorCode.stale { throw BackendErrorCode.nameExists }
    }

    public func replaceContent(_ id: String, from file: URL, baseEtag: String) throws -> Item {
        try put(path: try pathOf(id).joined(separator: "/"), file: file, conditional: ["If-Match": etagHeader(baseEtag)])
    }

    public func move(_ id: String, toParent: String, name: String) throws -> Item {
        let from = try pathOf(id).joined(separator: "/")
        let to = (try pathOf(toParent) + [name]).joined(separator: "/")
        if from == to { return try item(id) }
        // `expected_item`: the server refuses (409 item_mismatch) when the path now holds another item than this one
        // the result of the operation carries the moved item: no second request
        if let moved = try opsOne(["op": "move", "from": from, "to": to, "expected_item": try uid(id)]) { return moved }
        return try item(id)
    }

    public func delete(_ id: String, baseEtag: String?) throws {
        let (current, path) = try itemAndPath(id)
        var op: [String: Any] = ["op": "delete", "path": try (path ?? pathOf(id)).joined(separator: "/"), "expected_item": try uid(id)]
        if current.isDir {
            op["base_dir_rev"] = current.dirRev ?? 0
        } else if let e = baseEtag, let rev = Int64(e.split(separator: "-").first ?? "") {
            op["base_content_rev"] = rev
        }
        _ = try opsOne(op)
    }
}

// MARK: the server trash (docs/dev/eri-files-ios-provider.md section 6)

extension HTTPBackend: TrashBackend {
    public func trashPage(offset: Int, limit: Int) throws -> TrashPage {
        let r = try call("GET", "/trash", query: [("limit", String(limit)), ("offset", String(offset))])
        try check(r)
        return try TrashWire.parse(r.body)
    }

    /// Puts an entry back (the server's own `restore` operation, so it lands where the server decides: its former place) and answers the
    /// restored item when the server describes it.
    @discardableResult
    public func restoreTrashItem(_ id: Int64) throws -> Item? { try opsOne(["op": "restore", "trash_id": id]) }

    public func restoreTrash(_ id: Int64) throws { _ = try restoreTrashItem(id) }

    public func purgeTrash(_ id: Int64) throws {
        let r = try call("DELETE", "/trash/\(id)")
        try check(r)
        forgetListings()
    }
}
