// SPDX-License-Identifier: MPL-2.0
// The Apple side. Compiles with the Xcode 26.6 SDK for macOS and iOS (docs/dev/eri-files-finder.md sections 7 and 11). On Linux the whole file is empty.
#if canImport(FileProvider)
import FileProvider
import UniformTypeIdentifiers
import ERIFilesCore

/// An item as the system sees it. Identifiers are the server's item ids; the root is `.rootContainer`.
public final class ERIFileProviderItem: NSObject, NSFileProviderItem {
    private let item: Item
    private let caps: Capabilities
    private let keep: Bool
    private let parentOverride: NSFileProviderItemIdentifier?
    /// `parent`: set only for an item handed back as moved to the system's trash (`.trashContainer`).
    public init(_ item: Item, capabilities: Capabilities, keepDownloaded: Bool = false, parent: NSFileProviderItemIdentifier? = nil) {
        self.item = item; self.caps = capabilities; self.keep = keepDownloaded; self.parentOverride = parent
    }

    public var itemIdentifier: NSFileProviderItemIdentifier { item.id == Item.rootId ? .rootContainer : NSFileProviderItemIdentifier(item.id) }
    public var parentItemIdentifier: NSFileProviderItemIdentifier {
        if let o = parentOverride { return o }
        guard let p = item.parent else { return .rootContainer }
        return p == Item.rootId ? .rootContainer : NSFileProviderItemIdentifier(p)
    }
    // the root has no name in the core, but the system rejects an item without a filename (the extension is killed on the first listing)
    public var filename: String { item.name.isEmpty ? "ERI Files" : item.name }
    public var contentType: UTType { item.isDir ? .folder : (UTType(filenameExtension: (item.name as NSString).pathExtension) ?? .data) }
    public var documentSize: NSNumber? { item.isDir ? nil : NSNumber(value: item.size) }
    public var contentModificationDate: Date? { item.modified }
    /// The content version is the server's etag, the metadata version its place revision: `modifyItem` can send a conditional write from
    /// `baseVersion` alone, with no state kept here.
    public var itemVersion: NSFileProviderItemVersion {
        NSFileProviderItemVersion(contentVersion: Data(item.contentVersion.utf8), metadataVersion: Data(item.metadataVersion.utf8))
    }
    public var capabilities: NSFileProviderItemCapabilities {
        var c: NSFileProviderItemCapabilities = []
        if caps.contains(.reading) { c.insert(.allowsReading); if item.isDir { c.insert(.allowsContentEnumerating) } }
        if caps.contains(.writing) { c.insert(.allowsWriting) }
        if caps.contains(.deleting) { c.insert(.allowsDeleting) }
        #if os(iOS)
        // iOS says "deleted immediately, you can't undo" unless the item can be trashed; the server keeps what is deleted in its trash
        if caps.contains(.deleting) { c.insert(.allowsTrashing) }
        #endif
        if caps.contains(.renaming) { c.insert([.allowsRenaming, .allowsReparenting]) }
        if caps.contains(.addingChildren) && item.isDir { c.insert(.allowsAddingSubItems) }
        return c
    }
    /// "Keep downloaded": the system downloads the item (and what is inside a folder) ahead of any read and does not evict it under disk pressure.
    /// `contentPolicy` exists from iOS 16. `.downloadEagerlyAndKeepDownloaded` exists on macOS only: on iOS the policy stays `.inherited` (the
    /// person keeps an item with "Keep Downloaded" in the Files app; the system then reads it through the provider as any other item).
    @available(macOS 13.0, iOS 16.0, *)
    public var contentPolicy: NSFileProviderContentPolicy {
        #if os(macOS)
        return keep ? .downloadEagerlyAndKeepDownloaded : .inherited
        #else
        return .inherited
        #endif
    }
}

/// Folder enumerator over the portable core. The backend blocks (it is the network), so every call leaves the system's queue at once.
public final class ERIEnumerator: NSObject, NSFileProviderEnumerator {
    private let backend: Backend, folder: String, caps: Capabilities, keep: @Sendable (Item) -> Bool
    private let onError: @Sendable (Error) -> Void
    private static let queue = DispatchQueue(label: "eri.files.enumerator", attributes: .concurrent)
    /// `onError`: told of every failure before the system is (the extension uses it to notice an outage).
    public init(backend: Backend, folder: String, capabilities: Capabilities, keep: @escaping @Sendable (Item) -> Bool = { _ in false },
                onError: @escaping @Sendable (Error) -> Void = { _ in }) {
        self.backend = backend; self.folder = folder; self.caps = capabilities; self.keep = keep; self.onError = onError
    }
    public func invalidate() {}

    private func wrap(_ i: Item) -> ERIFileProviderItem { ERIFileProviderItem(i, capabilities: caps, keepDownloaded: keep(i)) }

    public func enumerateItems(for observer: NSFileProviderEnumerationObserver, startingAt page: NSFileProviderPage) {
        Self.queue.async { [self] in
            do {
                // the system's two initial pages are short markers; ours are 8 bytes
                let token: Data? = page.rawValue.count == 8 ? page.rawValue : nil
                let step = try listingStep(backend, folder: folder, page: token)
                observer.didEnumerate(step.items.map(wrap))
                observer.finishEnumerating(upTo: step.next.map { NSFileProviderPage($0) })
            } catch { onError(error); observer.finishEnumeratingWithError(mapError(error)) }
        }
    }

    public func currentSyncAnchor(completionHandler: @escaping (NSFileProviderSyncAnchor?) -> Void) {
        Self.queue.async { [self] in completionHandler((try? backend.currentAnchor()).map { NSFileProviderSyncAnchor(AnchorCodec.encode($0)) }) }
    }

    public func enumerateChanges(for observer: NSFileProviderChangeObserver, from anchor: NSFileProviderSyncAnchor) {
        Self.queue.async { [self] in
            do {
                switch try changeReport(backend, from: anchor.rawValue) {
                case .expired: observer.finishEnumeratingWithError(NSFileProviderError(.syncAnchorExpired))
                case let .changes(updated, deleted, newAnchor, more):
                    observer.didUpdate(updated.map(wrap))
                    observer.didDeleteItems(withIdentifiers: deleted.map { NSFileProviderItemIdentifier($0) })
                    observer.finishEnumeratingChanges(upTo: NSFileProviderSyncAnchor(newAnchor), moreComing: more)
                }
            } catch { onError(error); observer.finishEnumeratingWithError(mapError(error)) }
        }
    }
}

#if os(iOS)
/// The system's trash, as far as this extension goes: empty. What the person deletes goes to the server's trash (it can be taken back in
/// the ERI Files app); listing and restoring it from the Files app needs the trash types of the Finder work and is not wired.
final class EmptyTrashEnumerator: NSObject, NSFileProviderEnumerator {
    func invalidate() {}
    func enumerateItems(for observer: NSFileProviderEnumerationObserver, startingAt page: NSFileProviderPage) { observer.finishEnumerating(upTo: nil) }
    func currentSyncAnchor(completionHandler: @escaping (NSFileProviderSyncAnchor?) -> Void) { completionHandler(nil) }
    func enumerateChanges(for observer: NSFileProviderChangeObserver, from anchor: NSFileProviderSyncAnchor) { observer.finishEnumeratingChanges(upTo: anchor, moreComing: false) }
}
#endif

/// What the system is told. Offline is `serverUnreachable`: Finder says so in words and the system retries by itself, and nothing local is
/// dropped. A revoked token or space is `notAuthenticated`: the person signs in again; nothing is deleted.
public func mapError(_ error: Error) -> NSError {
    guard let code = error as? BackendErrorCode else { return error as NSError }
    return map(code)
}

func map(_ code: BackendErrorCode) -> NSError {
    switch failure(for: code) {
    case .serverUnreachable: return NSFileProviderError(.serverUnreachable) as NSError
    case .noSuchItem: return NSFileProviderError(.noSuchItem) as NSError
    case .insufficientSpace: return NSFileProviderError(.insufficientQuota) as NSError
    case .disconnectDomain: return NSFileProviderError(.notAuthenticated) as NSError
    case .notPermitted: return NSFileProviderError(.cannotSynchronize) as NSError
    case .refreshThenRetry, .cannotSynchronize, .nameRefused: return NSFileProviderError(.cannotSynchronize) as NSError
    }
}
#endif
