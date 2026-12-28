// SPDX-License-Identifier: MPL-2.0
import Foundation

/// An in-memory space for tests and for the first run of the extension without a server. Invented data only.
public final class FakeBackend: WritableBackend, @unchecked Sendable {
    private let lock = NSLock()
    private var items: [String: Item] = [:]
    private var log: [(anchor: Int64, id: String, kind: ChangeKind)] = []
    private var anchor: Int64 = 0
    private var oldestAnswerable: Int64 = 0
    private var content: [String: Data] = [:]
    public var failNext: BackendErrorCode?

    public init() {}

    public func put(_ item: Item, content data: Data? = nil) {
        lock.lock(); defer { lock.unlock() }
        items[item.id] = item
        if let data { content[item.id] = data }
        anchor += 1; log.append((anchor, item.id, .upsert))
    }
    public func remove(_ id: String) {
        lock.lock(); defer { lock.unlock() }
        items[id] = nil; content[id] = nil
        anchor += 1; log.append((anchor, id, .delete))
    }
    /// The engine forgets its log up to now: an older anchor can no longer be answered.
    public func compactLog() {
        lock.lock(); defer { lock.unlock() }
        oldestAnswerable = anchor; log.removeAll()
    }

    private func check() throws { if let f = failNext { failNext = nil; throw f } }

    public func item(_ id: String) throws -> Item {
        lock.lock(); defer { lock.unlock() }
        try check()
        if id == Item.rootId { return Item(id: Item.rootId, parent: nil, name: "", isDir: true) }
        guard let i = items[id] else { throw BackendErrorCode.notFound }
        return i
    }
    public func children(_ id: String, offset: Int, limit: Int) throws -> ChildrenPage {
        lock.lock(); defer { lock.unlock() }
        try check()
        if id != Item.rootId { guard let d = items[id] else { throw BackendErrorCode.notFound }; if !d.isDir { throw BackendErrorCode.notFound } }
        let all = items.values.filter { $0.parent == id }.sorted { $0.name.lowercased() < $1.name.lowercased() }
        let slice = all.dropFirst(offset).prefix(limit)
        return ChildrenPage(items: Array(slice), total: all.count)
    }
    public func currentAnchor() throws -> Int64 { lock.lock(); defer { lock.unlock() }; try check(); return anchor }
    public func changesSince(_ a: Int64) throws -> ChangeSet {
        lock.lock(); defer { lock.unlock() }
        try check()
        if a < oldestAnswerable || a > anchor { return .expired }
        var last: [String: ChangeKind] = [:]
        var order: [String] = []
        for e in log where e.anchor > a { if last[e.id] == nil { order.append(e.id) }; last[e.id] = e.kind }
        return .changes(order.map { Change(id: $0, kind: last[$0]!) }, anchor: anchor)
    }
    public func fetch(_ id: String, to destination: URL) throws -> FetchResult {
        lock.lock(); defer { lock.unlock() }
        try check()
        guard let i = items[id] else { throw BackendErrorCode.notFound }
        if i.isDir { throw BackendErrorCode.notAFile }
        let data = content[id] ?? Data()
        try data.write(to: destination, options: .atomic)
        return FetchResult(hash: i.hash ?? "", size: Int64(data.count), etag: i.contentVersion)
    }

    // MARK: WritableBackend (versions are revision numbers; a conditional write on an old one is `stale`)

    private var serial = 0
    private func nextId() -> String { serial += 1; return "n\(serial)" }
    private func bump(_ i: Item, name: String? = nil, parent: String? = nil, size: Int64? = nil, hash: String? = nil, content: Bool) -> Item {
        let cv = content ? String((Int(i.contentVersion) ?? 1) + 1) : i.contentVersion
        return Item(id: i.id, parent: parent ?? i.parent, name: name ?? i.name, isDir: i.isDir, size: size ?? i.size, hash: hash ?? i.hash,
                    contentVersion: cv, metadataVersion: String((Int(i.metadataVersion) ?? 1) + 1))
    }
    private func exists(_ parent: String, _ name: String, except: String? = nil) -> Bool {
        items.values.contains { $0.parent == parent && $0.name == name && $0.id != except }
    }

    public func createFolder(parent: String, name: String) throws -> Item {
        lock.lock(); defer { lock.unlock() }
        try check()
        if exists(parent, name) { throw BackendErrorCode.nameExists }
        let it = Item(id: nextId(), parent: parent, name: name, isDir: true)
        items[it.id] = it; anchor += 1; log.append((anchor, it.id, .upsert))
        return it
    }
    public func createFile(parent: String, name: String, from file: URL) throws -> Item {
        lock.lock(); defer { lock.unlock() }
        try check()
        if exists(parent, name) { throw BackendErrorCode.nameExists }
        let data = try Data(contentsOf: file)
        let it = Item(id: nextId(), parent: parent, name: name, isDir: false, size: Int64(data.count), hash: Blake3.hex(of: data), contentVersion: "1")
        items[it.id] = it; content[it.id] = data; anchor += 1; log.append((anchor, it.id, .upsert))
        return it
    }
    public func replaceContent(_ id: String, from file: URL, baseEtag: String) throws -> Item {
        lock.lock(); defer { lock.unlock() }
        try check()
        guard let old = items[id] else { throw BackendErrorCode.notFound }
        if old.contentVersion != baseEtag { throw BackendErrorCode.stale }
        let data = try Data(contentsOf: file)
        let n = bump(old, size: Int64(data.count), hash: Blake3.hex(of: data), content: true)
        items[id] = n; content[id] = data; anchor += 1; log.append((anchor, id, .upsert))
        return n
    }
    public func move(_ id: String, toParent: String, name: String) throws -> Item {
        lock.lock(); defer { lock.unlock() }
        try check()
        guard let old = items[id] else { throw BackendErrorCode.notFound }
        if exists(toParent, name, except: id) { throw BackendErrorCode.nameExists }
        let n = bump(old, name: name, parent: toParent, content: false)
        items[id] = n; anchor += 1; log.append((anchor, id, .upsert))
        return n
    }
    public func delete(_ id: String, baseEtag: String?) throws {
        lock.lock(); defer { lock.unlock() }
        try check()
        guard let old = items[id] else { throw BackendErrorCode.notFound }
        if !old.isDir, let e = baseEtag, e != old.contentVersion { throw BackendErrorCode.stale }
        items[id] = nil; content[id] = nil; anchor += 1; log.append((anchor, id, .delete))
    }
    /// A change made "on the server" by someone else, for tests: new content, new version, journalled.
    public func serverEdit(_ id: String, content data: Data) {
        lock.lock(); defer { lock.unlock() }
        guard let old = items[id] else { return }
        items[id] = bump(old, size: Int64(data.count), content: true); content[id] = data
        anchor += 1; log.append((anchor, id, .upsert))
    }
    public func contentOf(_ id: String) -> Data? { lock.lock(); defer { lock.unlock() }; return content[id] }
}
