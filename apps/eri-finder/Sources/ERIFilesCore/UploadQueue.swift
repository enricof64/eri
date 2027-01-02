// SPDX-License-Identifier: MPL-2.0
// Resumable upload with the server's `/uploads` (POST to open, HEAD for the offset, PATCH in pieces with `Upload-Offset`, POST commit),
// as a state machine over an `UploadTransport`, so the logic is tested on Linux without a server. The session (upload id, operation id,
// hash) is written BEFORE the first byte moves, keyed by path, size, hash and mode: after a kill the retry finds it, asks the server how
// much it holds and sends only the rest. The server verifies the hash at commit; the same key scheme as `HTTPBackend`'s sessions.
import Foundation

public struct UploadSessionRecord: Codable, Equatable, Sendable {
    public var id: String
    public var opId: String
    public var path: String
    public var size: Int64
    public var hash: String
    public init(id: String, opId: String, path: String, size: Int64, hash: String) { self.id = id; self.opId = opId; self.path = path; self.size = size; self.hash = hash }
}

public protocol UploadSessionStore: AnyObject, Sendable {
    func load(_ key: String) -> UploadSessionRecord?
    func save(_ record: UploadSessionRecord, key: String)
    func discard(_ key: String)
}

/// One JSON file per session in a folder the extension owns.
public final class FileUploadSessionStore: UploadSessionStore, @unchecked Sendable {
    private let dir: URL
    public init(directory: URL) { dir = directory }
    private func url(_ key: String) -> URL { dir.appendingPathComponent(key + ".json") }
    public func load(_ key: String) -> UploadSessionRecord? {
        guard let d = try? Data(contentsOf: url(key)) else { return nil }
        return try? JSONDecoder().decode(UploadSessionRecord.self, from: d)
    }
    public func save(_ record: UploadSessionRecord, key: String) {
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        try? JSONEncoder().encode(record).write(to: url(key), options: .atomic)
    }
    public func discard(_ key: String) { try? FileManager.default.removeItem(at: url(key)) }
    /// Forget sessions nobody came back to (the server drops its own after a while).
    public func prune(olderThan age: TimeInterval = 7 * 86400, now: Date = Date()) {
        guard let names = try? FileManager.default.contentsOfDirectory(atPath: dir.path) else { return }
        for n in names {
            let u = dir.appendingPathComponent(n)
            if let m = (try? FileManager.default.attributesOfItem(atPath: u.path)[.modificationDate]) as? Date, now.timeIntervalSince(m) > age { try? FileManager.default.removeItem(at: u) }
        }
    }
}

public final class MemoryUploadSessionStore: UploadSessionStore, @unchecked Sendable {
    private let lock = NSLock()
    private var rows: [String: UploadSessionRecord] = [:]
    public init() {}
    public func load(_ key: String) -> UploadSessionRecord? { lock.lock(); defer { lock.unlock() }; return rows[key] }
    public func save(_ record: UploadSessionRecord, key: String) { lock.lock(); rows[key] = record; lock.unlock() }
    public func discard(_ key: String) { lock.lock(); rows[key] = nil; lock.unlock() }
    public var count: Int { lock.lock(); defer { lock.unlock() }; return rows.count }
}

/// The server held a different amount than the client believed (HTTP 409 on a piece): believe the server.
public struct UploadOffsetMismatch: Error, Equatable, Sendable {
    public let current: Int64
    public init(current: Int64) { self.current = current }
}

/// The four calls. Every one blocks, like `Backend`. Failures are `BackendErrorCode`.
public protocol UploadTransport: AnyObject, Sendable {
    /// `POST /uploads`: the upload id.
    func open(path: String, size: Int64, hash: String, opId: String, createOnly: Bool, baseRev: Int64?) throws -> String
    /// `HEAD /uploads/{id}`: how many bytes the server holds, or nil when it no longer knows the session (404 or 410).
    func offset(_ id: String) throws -> Int64?
    /// `PATCH` one piece at `offset`: the new offset. Throws `UploadOffsetMismatch` on a 409.
    func send(_ id: String, at offset: Int64, piece: Data) throws -> Int64
    /// `POST /uploads/{id}/commit`: the item as it now is.
    func commit(_ id: String) throws -> Item
}

public enum UploadState: String, Equatable, Sendable { case queued, uploading, paused, failed, done }

public struct UploadProgress: Equatable, Sendable {
    public let state: UploadState
    public let bytesSent: Int64
    public let total: Int64
}

/// Which failures leave the session alone (the system retries later and resumes) and which end it (the server refused for good).
public func keepsUploadSession(after code: BackendErrorCode) -> Bool {
    switch code {
    case .offline, .transport, .io, .noSpace, .unauthorized, .internal, .changed: return true
    default: return false      // stale, nameExists, invalidName, forbidden, notFound, integrity, badArgument...: start over or give up
    }
}

public final class ResumableUploader: @unchecked Sendable {
    private let transport: UploadTransport
    private let store: UploadSessionStore
    public let pieceSize: Int

    public init(transport: UploadTransport, store: UploadSessionStore, pieceSize: Int = 4 * 1024 * 1024) {
        self.transport = transport; self.store = store; self.pieceSize = max(1, pieceSize)
    }

    public static func sessionKey(path: String, size: Int64, hash: String, createOnly: Bool, baseRev: Int64?) -> String {
        let mode = createOnly ? "create" : "rev\(baseRev ?? -1)"
        return String(Blake3.hex(of: Data("\(path)\u{0}\(size)\u{0}\(hash)\u{0}\(mode)".utf8)).prefix(32))
    }

    /// Send `file` to `path`. Resumes a session found in the store; opens one (and writes it) before the first byte otherwise.
    /// `isCancelled` is asked between pieces: a cancel throws `CancellationError` and KEEPS the session, so a later call resumes.
    @discardableResult
    public func upload(file: URL, path: String, createOnly: Bool, baseRev: Int64? = nil,
                       progress: ((UploadProgress) -> Void)? = nil, isCancelled: (() -> Bool)? = nil) throws -> Item {
        let size = (try FileManager.default.attributesOfItem(atPath: file.path)[.size] as? NSNumber)?.int64Value ?? -1
        guard size >= 0, let hash = try? Blake3.hex(ofFile: file), hash.count == 64 else { throw BackendErrorCode.io }
        let key = Self.sessionKey(path: path, size: size, hash: hash, createOnly: createOnly, baseRev: baseRev)
        progress?(UploadProgress(state: .queued, bytesSent: 0, total: size))
        var sent: Int64 = 0
        do {
            var record = store.load(key).flatMap { $0.size == size && $0.hash == hash ? $0 : nil }
            var offset: Int64 = 0
            if let r = record {
                if let o = try transport.offset(r.id), o <= size { offset = o; sent = o } else { store.discard(key); record = nil }
            }
            if record == nil {
                let op = UUID().uuidString.lowercased()
                let id = try transport.open(path: path, size: size, hash: hash, opId: op, createOnly: createOnly, baseRev: baseRev)
                record = UploadSessionRecord(id: id, opId: op, path: path, size: size, hash: hash)
                store.save(record!, key: key)        // before the first byte
            }
            let id = record!.id
            let fh = try FileHandle(forReadingFrom: file)
            defer { try? fh.close() }
            while offset < size {
                if isCancelled?() == true { progress?(UploadProgress(state: .paused, bytesSent: offset, total: size)); throw CancellationError() }
                try fh.seek(toOffset: UInt64(offset))
                let piece = try fh.read(upToCount: Int(min(Int64(pieceSize), size - offset))) ?? Data()
                if piece.isEmpty { throw BackendErrorCode.io }
                progress?(UploadProgress(state: .uploading, bytesSent: offset, total: size))
                do {
                    let next = try transport.send(id, at: offset, piece: piece)
                    guard next > offset, next <= size else { throw BackendErrorCode.transport }
                    offset = next; sent = next
                } catch let m as UploadOffsetMismatch {
                    guard m.current != offset, m.current >= 0, m.current <= size else { throw BackendErrorCode.transport }
                    offset = m.current; sent = m.current
                }
            }
            progress?(UploadProgress(state: .uploading, bytesSent: size, total: size))
            let item = try transport.commit(id)
            store.discard(key)
            progress?(UploadProgress(state: .done, bytesSent: size, total: size))
            return item
        } catch let code as BackendErrorCode {
            if !keepsUploadSession(after: code) { store.discard(key) }
            progress?(UploadProgress(state: keepsUploadSession(after: code) ? .paused : .failed, bytesSent: sent, total: size))
            throw code
        }
    }
}

/// The last progress of each upload by path, so a decoration can ask "is this one going up?" (`ItemSyncInfo`).
public final class UploadTracker: @unchecked Sendable {
    private let lock = NSLock()
    private var byPath: [String: UploadProgress] = [:]
    public init() {}
    public func record(_ path: String, _ p: UploadProgress) {
        lock.lock(); defer { lock.unlock() }
        if p.state == .done { byPath[path] = nil } else { byPath[path] = p }
    }
    public func progress(_ path: String) -> UploadProgress? { lock.lock(); defer { lock.unlock() }; return byPath[path] }
    public func syncInfo(path: String) -> ItemSyncInfo {
        guard let p = progress(path) else { return ItemSyncInfo() }
        switch p.state {
        case .queued, .uploading: return ItemSyncInfo(uploading: true, bytesDone: p.bytesSent, bytesTotal: p.total)
        case .paused: return ItemSyncInfo(uploading: true, bytesDone: p.bytesSent, bytesTotal: p.total, pendingOperations: 1)
        case .failed: return ItemSyncInfo(failure: .cannotSynchronize)
        case .done: return ItemSyncInfo()
        }
    }
}
