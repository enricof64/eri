// SPDX-License-Identifier: MPL-2.0
import Foundation

/// An in-memory space for tests and for the first run of the extension without a server. Invented data only.
public final class FakeBackend: Backend, @unchecked Sendable {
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
        return FetchResult(hash: i.hash ?? "", size: Int64(data.count))
    }
}
