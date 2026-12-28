// SPDX-License-Identifier: MPL-2.0
import Foundation

/// The sync anchor the system keeps is OUR local change counter (`change.anchor` of the Rust index), not the server cursor
/// (docs/dev/eri-files-mac.md rule 2). Eight bytes, big endian, so it compares as bytes too.
public enum AnchorCodec {
    public static func encode(_ a: Int64) -> Data {
        var v = UInt64(bitPattern: a).bigEndian
        return Data(bytes: &v, count: 8)
    }
    public static func decode(_ d: Data) -> Int64? {
        guard d.count == 8 else { return nil }
        return Int64(bitPattern: d.reduce(UInt64(0)) { ($0 << 8) | UInt64($1) })
    }
}

/// What `enumerateChanges(for:from:)` reports.
public enum ChangeReport: Equatable, Sendable {
    /// Answer `NSFileProviderError.syncAnchorExpired`: the anchor is unknown or too old.
    case expired
    case changes(updated: [Item], deleted: [String], anchor: Data, moreComing: Bool)
}

/// Change enumeration over the backend: an unreadable anchor, or one the engine cannot answer, expires; an upsert whose item has
/// since vanished is reported as a deletion (the next round would say so anyway); nothing is ever invented.
public func changeReport(_ backend: Backend, from anchorData: Data) throws -> ChangeReport {
    guard let anchor = AnchorCodec.decode(anchorData) else { return .expired }
    switch try backend.changesSince(anchor) {
    case .expired:
        return .expired
    case let .changes(list, newAnchor, more):
        var updated: [Item] = [], deleted: [String] = []
        // the changed items as they are NOW, in one request per 500 (not one per change)
        let now = try backend.items(list.filter { $0.kind == .upsert }.map(\.id))
        for c in list {
            switch c.kind {
            case .delete: deleted.append(c.id)
            case .upsert:
                if let i = now[c.id] { updated.append(i) } else { deleted.append(c.id) }
            }
        }
        return .changes(updated: updated, deleted: deleted, anchor: AnchorCodec.encode(newAnchor), moreComing: more)
    }
}
