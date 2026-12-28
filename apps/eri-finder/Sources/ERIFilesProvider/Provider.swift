// SPDX-License-Identifier: MPL-2.0
// The Apple side. Compiles with the Xcode 26.6 SDK for macOS and iOS (docs/dev/eri-files-finder.md section 7); no domain has served it from a real
// backend yet. On Linux the whole file is empty.
#if canImport(FileProvider)
import FileProvider
import UniformTypeIdentifiers
import ERIFilesCore

/// An item as the system sees it. Identifiers are the server's item ids; the root is `.rootContainer`.
public final class ERIFileProviderItem: NSObject, NSFileProviderItem {
    private let item: Item
    private let caps: Capabilities
    public init(_ item: Item, capabilities: Capabilities) { self.item = item; self.caps = capabilities }

    public var itemIdentifier: NSFileProviderItemIdentifier { item.id == Item.rootId ? .rootContainer : NSFileProviderItemIdentifier(item.id) }
    public var parentItemIdentifier: NSFileProviderItemIdentifier {
        guard let p = item.parent else { return .rootContainer }
        return p == Item.rootId ? .rootContainer : NSFileProviderItemIdentifier(p)
    }
    // the root has no name in the core, but the system rejects an item without a filename (the extension is killed on the first listing)
    public var filename: String { item.name.isEmpty ? "ERI Files" : item.name }
    public var contentType: UTType { item.isDir ? .folder : (UTType(filenameExtension: (item.name as NSString).pathExtension) ?? .data) }
    public var documentSize: NSNumber? { item.isDir ? nil : NSNumber(value: item.size) }
    public var itemVersion: NSFileProviderItemVersion {
        NSFileProviderItemVersion(contentVersion: Data("\(item.contentVersion):\(item.hash ?? "")".utf8), metadataVersion: Data(item.metadataVersion.utf8))
    }
    public var capabilities: NSFileProviderItemCapabilities {
        var c: NSFileProviderItemCapabilities = []
        if caps.contains(.reading) { c.insert(.allowsReading); if item.isDir { c.insert(.allowsContentEnumerating) } }
        if caps.contains(.writing) { c.insert(.allowsWriting) }
        if caps.contains(.deleting) { c.insert(.allowsDeleting) }
        if caps.contains(.renaming) { c.insert([.allowsRenaming, .allowsReparenting]) }
        if caps.contains(.addingChildren) && item.isDir { c.insert(.allowsAddingSubItems) }
        return c
    }
}

/// Folder enumerator over the portable core.
public final class ERIEnumerator: NSObject, NSFileProviderEnumerator {
    private let backend: Backend, folder: String, caps: Capabilities
    public init(backend: Backend, folder: String, capabilities: Capabilities) { self.backend = backend; self.folder = folder; self.caps = capabilities }
    public func invalidate() {}

    public func enumerateItems(for observer: NSFileProviderEnumerationObserver, startingAt page: NSFileProviderPage) {
        do {
            // the system's two initial pages are short markers; ours are 8 bytes
            let token: Data? = page.rawValue.count == 8 ? page.rawValue : nil
            let step = try listingStep(backend, folder: folder, page: token)
            observer.didEnumerate(step.items.map { ERIFileProviderItem($0, capabilities: caps) })
            observer.finishEnumerating(upTo: step.next.map { NSFileProviderPage($0) })
        } catch let e as BackendErrorCode { observer.finishEnumeratingWithError(map(e)) }
        catch { observer.finishEnumeratingWithError(error) }
    }

    public func currentSyncAnchor(completionHandler: @escaping (NSFileProviderSyncAnchor?) -> Void) {
        completionHandler((try? backend.currentAnchor()).map { NSFileProviderSyncAnchor(AnchorCodec.encode($0)) })
    }

    public func enumerateChanges(for observer: NSFileProviderChangeObserver, from anchor: NSFileProviderSyncAnchor) {
        do {
            switch try changeReport(backend, from: anchor.rawValue) {
            case .expired: observer.finishEnumeratingWithError(NSFileProviderError(.syncAnchorExpired))
            case let .changes(updated, deleted, newAnchor, more):
                observer.didUpdate(updated.map { ERIFileProviderItem($0, capabilities: caps) })
                observer.didDeleteItems(withIdentifiers: deleted.map { NSFileProviderItemIdentifier($0) })
                observer.finishEnumeratingChanges(upTo: NSFileProviderSyncAnchor(newAnchor), moreComing: more)
            }
        } catch let e as BackendErrorCode { observer.finishEnumeratingWithError(map(e)) }
        catch { observer.finishEnumeratingWithError(error) }
    }
}

func map(_ code: BackendErrorCode) -> NSError {
    switch failure(for: code) {
    case .serverUnreachable: return NSFileProviderError(.serverUnreachable) as NSError
    case .noSuchItem: return NSFileProviderError(.noSuchItem) as NSError
    case .insufficientSpace: return NSFileProviderError(.insufficientQuota) as NSError
    case .disconnectDomain, .refreshThenRetry, .cannotSynchronize: return NSFileProviderError(.cannotSynchronize) as NSError
    }
}
#endif
