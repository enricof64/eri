// SPDX-License-Identifier: MPL-2.0
// The badge an item wears in Finder (and in Files): synced, in progress, error. A pure function of what the extension knows about the item,
// plus the words for an error that a person can read. The Apple layer maps `Decoration.identifier` to a declared decoration.
import Foundation

public enum SyncBadge: String, Equatable, Sendable { case synced, inProgress, error }

/// What the extension knows about one item right now.
public struct ItemSyncInfo: Equatable, Sendable {
    public var isFolder = false
    public var uploading = false          // bytes are going up (or a write is queued)
    public var downloading = false        // bytes are coming down
    public var bytesDone: Int64 = 0
    public var bytesTotal: Int64 = 0
    public var pendingOperations = 0      // writes waiting for the network
    public var failure: ProviderFailure?  // the last refusal, cleared when the item works again
    public init(isFolder: Bool = false, uploading: Bool = false, downloading: Bool = false, bytesDone: Int64 = 0, bytesTotal: Int64 = 0,
                pendingOperations: Int = 0, failure: ProviderFailure? = nil) {
        self.isFolder = isFolder; self.uploading = uploading; self.downloading = downloading; self.bytesDone = bytesDone
        self.bytesTotal = bytesTotal; self.pendingOperations = pendingOperations; self.failure = failure
    }
}

public struct Decoration: Equatable, Sendable {
    public let badge: SyncBadge
    public let fraction: Double?     // 0...1 while a byte count is known, else nil
    public let message: String?      // only for an error
    /// The declared decoration the system shows (the Apple layer lists these in the extension's Info.plist).
    public var identifier: String { "eri.sync." + badge.rawValue }
    /// For VoiceOver and the tooltip.
    public var label: String {
        switch badge {
        case .synced: return "Up to date"
        case .inProgress: return fraction.map { "Syncing, \(Int(($0 * 100).rounded())) percent" } ?? "Syncing"
        case .error: return message ?? "Could not sync"
        }
    }
}

public func decoration(for i: ItemSyncInfo) -> Decoration {
    if let f = i.failure { return Decoration(badge: .error, fraction: nil, message: readableMessage(for: f)) }
    if i.uploading || i.downloading || i.pendingOperations > 0 {
        let frac: Double? = i.bytesTotal > 0 ? min(1, max(0, Double(i.bytesDone) / Double(i.bytesTotal))) : nil
        return Decoration(badge: .inProgress, fraction: frac, message: nil)
    }
    return Decoration(badge: .synced, fraction: nil, message: nil)
}

/// A folder wears the worst badge of what is inside: an error first, then progress, else synced.
public func folderDecoration(children: [Decoration]) -> Decoration {
    if let e = children.first(where: { $0.badge == .error }) { return e }
    if children.contains(where: { $0.badge == .inProgress }) { return Decoration(badge: .inProgress, fraction: nil, message: nil) }
    return Decoration(badge: .synced, fraction: nil, message: nil)
}

/// One sentence per failure, in words a person understands and without any name, path or token.
public func readableMessage(for f: ProviderFailure) -> String {
    switch f {
    case .serverUnreachable: return "The server cannot be reached. It will try again when the connection is back."
    case .noSuchItem: return "This item is no longer on the server."
    case .disconnectDomain: return "This device is no longer connected to the space. Sign in again; your files are untouched."
    case .refreshThenRetry: return "This item changed on the server while it was being saved. It will be refreshed and tried again."
    case .insufficientSpace: return "There is not enough disk space."
    case .cannotSynchronize: return "This item could not be synced. It will be tried again."
    case .notPermitted: return "You can read this item but not change it."
    case .nameRefused: return "The name is taken or not allowed here. Rename the item."
    }
}

/// The whole queue in one line for the status item of the host app.
public struct QueueSummary: Equatable, Sendable {
    public let uploading: Int
    public let downloading: Int
    public let errors: Int
    public let bytesDone: Int64
    public let bytesTotal: Int64
    public var isIdle: Bool { uploading == 0 && downloading == 0 && errors == 0 }
}

public func summarize(_ infos: [ItemSyncInfo]) -> QueueSummary {
    var up = 0, down = 0, err = 0
    var done: Int64 = 0, total: Int64 = 0
    for i in infos {
        if i.failure != nil { err += 1; continue }
        if i.uploading { up += 1 }
        if i.downloading { down += 1 }
        if i.uploading || i.downloading { done += i.bytesDone; total += i.bytesTotal }
    }
    return QueueSummary(uploading: up, downloading: down, errors: err, bytesDone: done, bytesTotal: total)
}
