// SPDX-License-Identifier: MPL-2.0
// The space trash of the server, shown as the container the system calls "trash" in Finder. Pure types over a `TrashBackend`: nothing here
// touches the network or an Apple API, so it is tested on Linux. The extension wires it later (`trashContainer` now answers `noSuchItem`).
// Server routes (docs/dev/eri-files-folder-sharing.md): `GET /trash?limit=&offset=` (newest first, `next_offset` while more follows),
// `POST /trash/{id}/restore`, `DELETE /trash/{id}` (for good, needs write).
import Foundation

/// One row of `GET /trash`. The id is the server's trash id (an integer), not an item id.
public struct TrashEntry: Equatable, Sendable {
    public let id: Int64
    public let path: String        // the former place, `Recipes/soup.txt`
    public let size: Int64
    public let isDir: Bool
    public let deletedAt: Date
    public init(id: Int64, path: String, size: Int64, isDir: Bool, deletedAt: Date) {
        self.id = id; self.path = path; self.size = size; self.isDir = isDir; self.deletedAt = deletedAt
    }
    /// The last path component.
    public var name: String { path.split(separator: "/").last.map(String.init) ?? path }
    /// The folder it was in, `""` for the root of the space.
    public var formerFolder: String { path.split(separator: "/").dropLast().joined(separator: "/") }
}

public struct TrashPage: Equatable, Sendable {
    public let entries: [TrashEntry]
    public let nextOffset: Int?     // nil: that was the last page
    public init(entries: [TrashEntry], nextOffset: Int?) { self.entries = entries; self.nextOffset = nextOffset }
}

public enum TrashWire {
    /// `{"trash":[{"id":7,"path":"a/b.txt","size":3,"is_dir":false,"ts":1700000000}],"next_offset":200}`
    public static func parse(_ data: Data) throws -> TrashPage {
        guard let o = try? JSONSerialization.jsonObject(with: data) as? [String: Any], let rows = o["trash"] as? [[String: Any]]
        else { throw BackendErrorCode.internal }
        var out: [TrashEntry] = []
        for r in rows {
            guard let id = (r["id"] as? NSNumber)?.int64Value, let path = r["path"] as? String else { throw BackendErrorCode.internal }
            var ts = (r["ts"] as? NSNumber)?.doubleValue ?? 0
            if ts > 100_000_000_000 { ts /= 1000 }      // milliseconds
            out.append(TrashEntry(id: id, path: path, size: (r["size"] as? NSNumber)?.int64Value ?? 0, isDir: r["is_dir"] as? Bool ?? false,
                                  deletedAt: Date(timeIntervalSince1970: ts)))
        }
        return TrashPage(entries: out, nextOffset: (o["next_offset"] as? NSNumber)?.intValue)
    }
}

/// The three routes, as data, so the wiring and the tests agree on them.
public struct TrashRoute: Equatable, Sendable {
    public let method: String
    public let path: String
    public let query: [String]      // `name=value`
    public static func list(offset: Int, limit: Int) -> TrashRoute { TrashRoute(method: "GET", path: "/trash", query: ["limit=\(limit)", "offset=\(offset)"]) }
    public static func restore(_ id: Int64) -> TrashRoute { TrashRoute(method: "POST", path: "/trash/\(id)/restore", query: []) }
    public static func purge(_ id: Int64) -> TrashRoute { TrashRoute(method: "DELETE", path: "/trash/\(id)", query: []) }
}

public protocol TrashBackend: AnyObject, Sendable {
    func trashPage(offset: Int, limit: Int) throws -> TrashPage
    /// Put the entry back where it was (the server restores it to its former place). `notFound` when it is gone.
    func restoreTrash(_ id: Int64) throws
    /// Delete the entry for good. `forbidden` for a viewer.
    func purgeTrash(_ id: Int64) throws
}

/// The identifiers the system sees: the container itself and one per entry.
public enum TrashIdentifier {
    public static let container = "eri.trash"
    static let prefix = "eri.trash."
    public static func of(_ id: Int64) -> String { prefix + String(id) }
    /// The trash id, or nil when the identifier is not a trash entry (the container itself included).
    public static func entry(_ identifier: String) -> Int64? {
        guard identifier.hasPrefix(prefix), let n = Int64(identifier.dropFirst(prefix.count)), n >= 0 else { return nil }
        return n
    }
    public static func isTrash(_ identifier: String) -> Bool { identifier == container || entry(identifier) != nil }
}

/// What the container shows for one entry.
public struct TrashItem: Equatable, Sendable {
    public let identifier: String
    public let displayName: String      // unique inside the page it came with
    public let entry: TrashEntry
    public var isDir: Bool { entry.isDir }
    public var size: Int64 { entry.size }
    public var deletedAt: Date { entry.deletedAt }
    /// Shown as the description: where it used to be.
    public var formerPlace: String { entry.formerFolder.isEmpty ? "/" : entry.formerFolder }
}

/// Names must be unique inside a container. Two entries that were called the same (deleted, recreated, deleted again) get the trash id
/// appended, `soup (7).txt`; a name that is alone on its page stays as it was. Decided per page, so the same entry can read differently
/// if a later page holds a namesake: the identifier, not the name, is what the system keeps.
public func trashItems(_ entries: [TrashEntry]) -> [TrashItem] {
    var count: [String: Int] = [:]
    for e in entries { count[e.name, default: 0] += 1 }
    return entries.map { e in
        var name = e.name
        if count[e.name, default: 0] > 1 {
            let ns = e.name as NSString, ext = e.isDir ? "" : ns.pathExtension
            let base = ext.isEmpty ? e.name : String(e.name.dropLast(ext.count + 1))
            name = ext.isEmpty ? "\(base) (\(e.id))" : "\(base) (\(e.id)).\(ext)"
        }
        return TrashItem(identifier: TrashIdentifier.of(e.id), displayName: name, entry: e)
    }
}

public struct TrashListing: Equatable, Sendable {
    public let items: [TrashItem]
    public let next: Data?     // the opaque page for the system, nil at the end
}

/// What a move of an item means once the trash is one of the containers.
public enum TrashAction: Equatable, Sendable {
    case restore(Int64)         // dragged out of the trash: the server puts it back where it was
    case refuse                 // dragged INTO the trash from outside, or onto another trash entry: a delete is a delete, not a move
    case notTrash               // not ours
}

public final class TrashContainer: @unchecked Sendable {
    private let backend: TrashBackend
    private let pageSize: Int
    public init(_ backend: TrashBackend, pageSize: Int = 200) { self.backend = backend; self.pageSize = max(1, pageSize) }

    /// One page, newest first, in the system's own opaque page token (`PageToken`).
    public func listing(page: Data?) throws -> TrashListing {
        let offset = PageToken.decode(page)
        let p = try backend.trashPage(offset: offset, limit: pageSize)
        let next: Data? = (p.nextOffset != nil && !p.entries.isEmpty) ? PageToken.encode(p.nextOffset!) : nil
        return TrashListing(items: trashItems(p.entries), next: next)
    }

    /// `noSuchItem` (via `notFound`) when the identifier is not a trash entry.
    public func restore(_ identifier: String) throws {
        guard let id = TrashIdentifier.entry(identifier) else { throw BackendErrorCode.notFound }
        try backend.restoreTrash(id)
    }

    public func purge(_ identifier: String) throws {
        guard let id = TrashIdentifier.entry(identifier) else { throw BackendErrorCode.notFound }
        try backend.purgeTrash(id)
    }

    /// `modifyItem` with a new parent: out of the trash is a restore, into it from outside is refused (a delete goes through `deleteItem`).
    public func interpretMove(identifier: String, toParent parent: String) -> TrashAction {
        if let id = TrashIdentifier.entry(identifier) { return parent == TrashIdentifier.container ? .refuse : .restore(id) }
        return parent == TrashIdentifier.container ? .refuse : .notTrash
    }
}

/// An in-memory trash for tests and for a first run without a server. Invented data only.
public final class FakeTrashBackend: TrashBackend, @unchecked Sendable {
    private let lock = NSLock()
    private var rows: [TrashEntry]
    public private(set) var restored: [Int64] = []
    public var failNext: BackendErrorCode?
    public init(_ entries: [TrashEntry] = []) { rows = entries }
    private func check() throws { if let f = failNext { failNext = nil; throw f } }
    public func trashPage(offset: Int, limit: Int) throws -> TrashPage {
        lock.lock(); defer { lock.unlock() }
        try check()
        let all = rows.sorted { $0.deletedAt > $1.deletedAt }
        let slice = Array(all.dropFirst(offset).prefix(limit))
        let end = offset + slice.count
        return TrashPage(entries: slice, nextOffset: end < all.count ? end : nil)
    }
    public func restoreTrash(_ id: Int64) throws {
        lock.lock(); defer { lock.unlock() }
        try check()
        guard rows.contains(where: { $0.id == id }) else { throw BackendErrorCode.notFound }
        rows.removeAll { $0.id == id }; restored.append(id)
    }
    public func purgeTrash(_ id: Int64) throws {
        lock.lock(); defer { lock.unlock() }
        try check()
        guard rows.contains(where: { $0.id == id }) else { throw BackendErrorCode.notFound }
        rows.removeAll { $0.id == id }
    }
}
