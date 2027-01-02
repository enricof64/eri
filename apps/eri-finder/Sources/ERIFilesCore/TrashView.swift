// SPDX-License-Identifier: MPL-2.0
// What the iOS Files app's "Recently Deleted" shows for the server trash (docs/dev/eri-files-ios-provider.md section 6). Pure: tested on Linux.
import Foundation

/// The whole trash as `TrashItem`s, newest first, names made unique across ALL pages (one consistent name per entry). `cap` bounds the
/// listing: the system shows a recent-deletions list, not an archive.
public func loadTrash(_ backend: TrashBackend, pageSize: Int = 200, cap: Int = 1000) throws -> [TrashItem] {
    var entries: [TrashEntry] = []
    var offset = 0
    while entries.count < cap {
        let p = try backend.trashPage(offset: offset, limit: pageSize)
        entries += p.entries
        guard let n = p.nextOffset, !p.entries.isEmpty else { break }
        offset = n
    }
    return trashItems(Array(entries.prefix(cap)))
}

/// What the extension last told the system about the trash, so that a change round can say what was added and what left. In memory only:
/// after the extension process restarts there is no baseline, and the answer is "start again" (the system lists the trash afresh).
public final class TrashView: @unchecked Sendable {
    private let lock = NSLock()
    private var known: [String: TrashItem]?
    public init() {}

    /// The current trash replaces what was known. `nil`: there was no baseline (the caller answers "anchor expired"); otherwise the entries that are
    /// new or changed, and the identifiers that are gone.
    @discardableResult
    public func replace(with items: [TrashItem]) -> (updated: [TrashItem], deleted: [String])? {
        lock.lock(); defer { lock.unlock() }
        let now = Dictionary(items.map { ($0.identifier, $0) }, uniquingKeysWith: { a, _ in a })
        defer { known = now }
        guard let old = known else { return nil }
        let updated = items.filter { old[$0.identifier] != $0 }
        let deleted = old.keys.filter { now[$0] == nil }.sorted()
        return (updated, deleted)
    }

    public func item(_ identifier: String) -> TrashItem? { lock.lock(); defer { lock.unlock() }; return known?[identifier] }
    public func forget(_ identifier: String) { lock.lock(); known?[identifier] = nil; lock.unlock() }
    public var hasBaseline: Bool { lock.lock(); defer { lock.unlock() }; return known != nil }
}

/// Which server trash entry an item became when it was deleted from the Files app: original item id to trash id. The system may come back
/// (Recover, Delete) with the id the item had before, so the extension looks here BEFORE asking the server about the item, which is gone.
/// Kept in the App Group folder (`trash-map.json`) because the extension process can be stopped at any time. Bounded: the oldest pairs go first.
public struct TrashIdMap: Codable, Equatable, Sendable {
    public static let file = "trash-map.json"
    public static let cap = 500
    public private(set) var order: [String] = []
    public private(set) var ids: [String: Int64] = [:]
    public init() {}
    public func lookup(_ original: String) -> Int64? { ids[original] }
    public mutating func set(_ original: String, trashId: Int64) {
        if ids[original] != nil { order.removeAll { $0 == original } }
        order.append(original); ids[original] = trashId
        while order.count > Self.cap { ids[order.removeFirst()] = nil }
    }
    public mutating func remove(_ original: String) { ids[original] = nil; order.removeAll { $0 == original } }
    /// Drops every pair that points at this trash entry (it was recovered or deleted for good).
    public mutating func remove(trashId: Int64) { for (k, v) in ids where v == trashId { remove(k) } }

    /// The trash id a call is about: the entry's own identifier (`eri.trash.<n>`), or the id of the item before it was deleted.
    public static func resolve(_ identifier: String, in state: StateDir?) -> Int64? {
        if let n = TrashIdentifier.entry(identifier) { return n }
        return state?.read(file, as: TrashIdMap.self)?.lookup(identifier)
    }
    public static func record(_ original: String, trashId: Int64, in state: StateDir?) {
        var m = state?.read(file, as: TrashIdMap.self) ?? TrashIdMap()
        m.set(original, trashId: trashId); state?.write(file, m)
    }
    public static func forget(trashId: Int64, in state: StateDir?) {
        guard var m = state?.read(file, as: TrashIdMap.self) else { return }
        m.remove(trashId: trashId); state?.write(file, m)
    }
    /// The newest entry whose former place is `path`: the one a delete of that item just made.
    public static func entry(forPath path: String, in items: [TrashItem]) -> TrashItem? {
        items.filter { $0.entry.path == path }.max { $0.deletedAt < $1.deletedAt }
    }
}
