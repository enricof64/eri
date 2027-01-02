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
