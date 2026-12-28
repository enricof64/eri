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
        if allowPlainHTTP || h == "localhost" || h == "::1" || h.hasPrefix("127.") { return nil }
        return "plain http would send the token in the clear"
    }
}

/// How a conflict copy is named: `name (conflict <device> <date>).ext`, the same shape the folder engine uses.
public func conflictName(_ name: String, device: String, date: Date = Date()) -> String {
    let f = DateFormatter(); f.locale = Locale(identifier: "en_US_POSIX"); f.timeZone = TimeZone(identifier: "UTC"); f.dateFormat = "yyyy-MM-dd HHmmss"
    let stamp = f.string(from: date)
    let ext = (name as NSString).pathExtension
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
    private var listings: [String: (at: Date, items: [Item])] = [:]
    public static let listingTTL: TimeInterval = 20

    public init(_ config: ServerConfig, session: URLSession? = nil) throws {
        if config.refusal() != nil { throw BackendErrorCode.badConfig }
        self.config = config
        if let session { self.session = session } else {
            let c = URLSessionConfiguration.ephemeral
            c.timeoutIntervalForRequest = config.requestTimeout
            c.timeoutIntervalForResource = 6 * 3600
            c.waitsForConnectivity = false      // offline is an answer, not a wait: the system retries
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
        r.setValue("Bearer \(config.token)", forHTTPHeaderField: "Authorization")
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
        case (404, _) where message.contains("space"): return .forbidden
        case (404, _): return .notFound
        case (401, _), (403, _): return .forbidden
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
        var req = URLRequest(url: comps.url!)
        req.setValue("Bearer \(config.token)", forHTTPHeaderField: "Authorization")
        let r = try run { done in session.dataTask(with: req, completionHandler: done) }
        try check(r)
        return Self.json(r)["spaces"] as? [[String: Any]] ?? []
    }

    public struct SpaceState: Equatable, Sendable { public let role: Role; public let anchor: Int64; public let root: String }

    public func spaceState() throws -> SpaceState {
        guard let me = try spaces().first(where: { $0["name"] as? String == config.space }), let root = me["root"] as? String
        else { throw BackendErrorCode.forbidden }   // the space is gone for this device: disconnect, delete nothing
        lock.lock(); rootUid = root; lock.unlock()
        let role: Role = (me["manage"] as? Bool == true) ? .owner : ((me["writable"] as? Bool == true) ? .editor : .viewer)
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

    public func item(_ id: String) throws -> Item {
        if id == Item.rootId { return Item(id: Item.rootId, parent: nil, name: "", isDir: true) }
        let r = try call("GET", "/items/\(id)")
        try check(r)
        return try item(from: Self.json(r))
    }

    private func listing(_ id: String) throws -> [Item] {
        lock.lock()
        if let l = listings[id], Date().timeIntervalSince(l.at) < Self.listingTTL { lock.unlock(); return l.items }
        lock.unlock()
        var all: [Item] = [], after: String? = nil
        let parent = try uid(id)
        repeat {
            var q = [("parent", parent), ("limit", "500")]
            if let a = after { q.append(("after", a)) }
            let r = try call("GET", "/tree", query: q)
            try check(r)
            let j = Self.json(r)
            for e in j["items"] as? [[String: Any]] ?? [] { all.append(try item(from: e)) }
            after = j["next"] as? String
        } while after != nil
        all.sort { $0.name.lowercased() < $1.name.lowercased() || ($0.name.lowercased() == $1.name.lowercased() && $0.name < $1.name) }
        lock.lock(); listings[id] = (Date(), all); lock.unlock()
        return all
    }

    private func forgetListings() { lock.lock(); listings.removeAll(); lock.unlock() }

    public func children(_ id: String, offset: Int, limit: Int) throws -> ChildrenPage {
        let all = try listing(id)
        return ChildrenPage(items: Array(all.dropFirst(offset).prefix(limit)), total: all.count)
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
        try? FileManager.default.removeItem(at: destination)
        try FileManager.default.moveItem(at: part, to: destination)
        let etag = (h.value(forHTTPHeaderField: "ETag") ?? "").trimmingCharacters(in: CharacterSet(charactersIn: "\""))
        return FetchResult(hash: "", size: size, etag: etag)
    }

    // MARK: writes

    func pathOf(_ id: String) throws -> [String] {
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
        var h = conditional
        h["X-Op-Id"] = UUID().uuidString.lowercased()
        h["Content-Type"] = "application/octet-stream"
        let r = try call("PUT", "/content", query: [("path", path)], headers: h, file: file)
        try check(r)
        forgetListings()
        return try item(from: Self.json(r))
    }

    public func createFile(parent: String, name: String, from file: URL) throws -> Item {
        try put(path: (try pathOf(parent) + [name]).joined(separator: "/"), file: file, conditional: ["If-None-Match": "*"])
    }

    public func replaceContent(_ id: String, from file: URL, baseEtag: String) throws -> Item {
        try put(path: try pathOf(id).joined(separator: "/"), file: file, conditional: ["If-Match": etagHeader(baseEtag)])
    }

    public func move(_ id: String, toParent: String, name: String) throws -> Item {
        let from = try pathOf(id).joined(separator: "/")
        let to = (try pathOf(toParent) + [name]).joined(separator: "/")
        if from == to { return try item(id) }
        _ = try opsOne(["op": "move", "from": from, "to": to])
        return try item(id)
    }

    public func delete(_ id: String, baseEtag: String?) throws {
        let current = try item(id)
        var op: [String: Any] = ["op": "delete", "path": try pathOf(id).joined(separator: "/")]
        if current.isDir {
            op["base_dir_rev"] = current.dirRev ?? 0
        } else if let e = baseEtag, let rev = Int64(e.split(separator: "-").first ?? "") {
            op["base_content_rev"] = rev
        }
        _ = try opsOne(op)
    }
}
