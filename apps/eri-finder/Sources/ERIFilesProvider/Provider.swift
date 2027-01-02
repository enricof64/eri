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
/// One entry of the server trash as the system's "Recently Deleted" shows it. It keeps the IDENTITY of the item that was deleted: the
/// original id and the versions the item had, with the trash as its parent (so the system sees one item that moved, which keeps Recover
/// and Delete enabled). An entry the extension never saw being deleted has no original: it shows under its own id (`eri.trash.<n>`).
/// Recover moves it out (a restore on the server), Delete removes it for good.
final class ERITrashItem: NSObject, NSFileProviderItem {
    private let t: TrashItem
    private let writable: Bool
    private let shownId: String, content: String, metadata: String
    init(_ t: TrashItem, writable: Bool, map: TrashIdMap) {
        self.t = t; self.writable = writable
        let i = TrashIdMap.identity(of: t, in: map)
        shownId = i.id; content = i.content; metadata = i.metadata
    }
    var itemIdentifier: NSFileProviderItemIdentifier { NSFileProviderItemIdentifier(shownId) }
    var parentItemIdentifier: NSFileProviderItemIdentifier { .trashContainer }
    var filename: String { t.displayName }
    var contentType: UTType { t.isDir ? .folder : (UTType(filenameExtension: (t.entry.name as NSString).pathExtension) ?? .data) }
    var documentSize: NSNumber? { t.isDir ? nil : NSNumber(value: t.size) }
    var contentModificationDate: Date? { t.deletedAt }
    var creationDate: Date? { t.deletedAt }
    var itemVersion: NSFileProviderItemVersion { NSFileProviderItemVersion(contentVersion: Data(content.utf8), metadataVersion: Data(metadata.utf8)) }
    // complete for the system: without these the row stays "Waiting..." and Recover is disabled
    var isUploaded: Bool { true }
    var isUploading: Bool { false }
    var isDownloaded: Bool { false }
    var isDownloading: Bool { false }
    var capabilities: NSFileProviderItemCapabilities {
        writable ? [.allowsReading, .allowsWriting, .allowsDeleting, .allowsRenaming, .allowsReparenting] : [.allowsReading]
    }
}

/// The system's trash container over the server's trash. Every call reads the whole trash (bounded), so names are consistent; the change
/// round compares with what `TrashView` last told the system, and without a baseline asks the system to start again. `state` holds the map
/// of original ids (`TrashIdMap`), read at each call: the extension writes it when something is deleted.
final class TrashEnumerator: NSObject, NSFileProviderEnumerator {
    private let backend: TrashBackend, view: TrashView, writable: Bool, state: StateDir?, onError: @Sendable (Error) -> Void
    private static let queue = DispatchQueue(label: "eri.files.trash-enumerator", attributes: .concurrent)
    init(backend: TrashBackend, view: TrashView, writable: Bool, state: StateDir?, onError: @escaping @Sendable (Error) -> Void) {
        self.backend = backend; self.view = view; self.writable = writable; self.state = state; self.onError = onError
    }
    func invalidate() {}

    private func anchor() -> NSFileProviderSyncAnchor { NSFileProviderSyncAnchor(Data(String(Int(Date().timeIntervalSince1970 * 1000)).utf8)) }

    private func shown(_ items: [TrashItem]) -> [ERITrashItem] {
        let map = TrashIdMap.load(state)
        return items.map { t in
            let i = ERITrashItem(t, writable: writable, map: map)
            view.noteDisplay(t.identifier, as: i.itemIdentifier.rawValue)
            return i
        }
    }

    func enumerateItems(for observer: NSFileProviderEnumerationObserver, startingAt page: NSFileProviderPage) {
        Self.queue.async { [self] in
            do {
                let all = try loadTrash(backend)
                view.replace(with: all)
                observer.didEnumerate(shown(all))
                observer.finishEnumerating(upTo: nil)
            } catch { onError(error); observer.finishEnumeratingWithError(mapError(error)) }
        }
    }

    func currentSyncAnchor(completionHandler: @escaping (NSFileProviderSyncAnchor?) -> Void) { completionHandler(anchor()) }

    func enumerateChanges(for observer: NSFileProviderChangeObserver, from syncAnchor: NSFileProviderSyncAnchor) {
        Self.queue.async { [self] in
            do {
                let all = try loadTrash(backend)
                guard let diff = view.replace(with: all) else { observer.finishEnumeratingWithError(NSFileProviderError(.syncAnchorExpired)); return }
                observer.didUpdate(shown(diff.updated))
                observer.didDeleteItems(withIdentifiers: diff.deleted.map { NSFileProviderItemIdentifier(view.shownID($0)) })
                observer.finishEnumeratingChanges(upTo: anchor(), moreComing: false)
            } catch { onError(error); observer.finishEnumeratingWithError(mapError(error)) }
        }
    }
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
