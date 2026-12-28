// SPDX-License-Identifier: MPL-2.0
// SPIKE (docs/dev/eri-files-finder.md section 7): a minimal NSFileProviderReplicatedExtension over the in-memory FakeBackend, to find out
// what the system really does on a Mac. Not the product extension: no network, no Rust core, state is lost when the process ends.
import FileProvider
import UniformTypeIdentifiers
import ERIFilesCore

private func log(_ s: String) {
    NSLog("eri-finder-spike: %@", s)
}

/// The working set only reports changes; it lists nothing itself.
final class WorkingSetEnumerator: NSObject, NSFileProviderEnumerator {
    private let inner: ERIEnumerator
    init(_ inner: ERIEnumerator) { self.inner = inner }
    func invalidate() {}
    func enumerateItems(for observer: NSFileProviderEnumerationObserver, startingAt page: NSFileProviderPage) {
        observer.finishEnumerating(upTo: nil)
    }
    func currentSyncAnchor(completionHandler: @escaping (NSFileProviderSyncAnchor?) -> Void) { inner.currentSyncAnchor(completionHandler: completionHandler) }
    func enumerateChanges(for observer: NSFileProviderChangeObserver, from anchor: NSFileProviderSyncAnchor) { inner.enumerateChanges(for: observer, from: anchor) }
}

@objc(ERIFilesExtension)
public final class ERIFilesExtension: NSObject, NSFileProviderReplicatedExtension {
    private let domain: NSFileProviderDomain
    private let backend = FakeBackend()
    private var counter = 0

    public required init(domain: NSFileProviderDomain) {
        self.domain = domain
        super.init()
        // invented content, the same for every start
        backend.put(Item(id: "d1", parent: "root", name: "Recipes", isDir: true))
        backend.put(Item(id: "f1", parent: "d1", name: "soup.txt", isDir: false, size: 11, hash: "h1"), content: Data("hello soup\n".utf8))
        backend.put(Item(id: "f2", parent: "root", name: "Notes.txt", isDir: false, size: 12, hash: "h2"), content: Data("hello notes\n".utf8))
        // a 40 MB file made of a repeating pattern, for the large-file test
        var big = Data(capacity: 40 << 20)
        let chunk = Data((0..<1024).map { UInt8($0 % 251) })
        for _ in 0..<(40 << 10) { big.append(chunk) }
        backend.put(Item(id: "f3", parent: "root", name: "large.bin", isDir: false, size: Int64(big.count), hash: "h3"), content: big)
        log("init domain=\(domain.identifier.rawValue)")
    }

    public func invalidate() { log("invalidate") }

    private func fpItem(_ i: Item) -> ERIFileProviderItem { ERIFileProviderItem(i, capabilities: .editor) }
    private func id(_ i: NSFileProviderItemIdentifier) -> String { i == .rootContainer ? Item.rootId : i.rawValue }

    public func item(for identifier: NSFileProviderItemIdentifier, request: NSFileProviderRequest, completionHandler: @escaping (NSFileProviderItem?, Error?) -> Void) -> Progress {
        do { completionHandler(fpItem(try backend.item(id(identifier))), nil) }
        catch { completionHandler(nil, NSFileProviderError(.noSuchItem)) }
        return Progress()
    }

    public func fetchContents(for itemIdentifier: NSFileProviderItemIdentifier, version requestedVersion: NSFileProviderItemVersion?, request: NSFileProviderRequest, completionHandler: @escaping (URL?, NSFileProviderItem?, Error?) -> Void) -> Progress {
        log("fetchContents \(itemIdentifier.rawValue)")
        do {
            let dir = (try? NSFileProviderManager(for: domain)?.temporaryDirectoryURL()) ?? FileManager.default.temporaryDirectory
            let tmp = dir.appendingPathComponent(UUID().uuidString)
            _ = try backend.fetch(id(itemIdentifier), to: tmp)
            completionHandler(tmp, fpItem(try backend.item(id(itemIdentifier))), nil)
        } catch { completionHandler(nil, nil, NSFileProviderError(.noSuchItem)) }
        return Progress()
    }

    public func createItem(basedOn t: NSFileProviderItem, fields: NSFileProviderItemFields, contents url: URL?, options: NSFileProviderCreateItemOptions = [], request: NSFileProviderRequest, completionHandler: @escaping (NSFileProviderItem?, NSFileProviderItemFields, Bool, Error?) -> Void) -> Progress {
        counter += 1
        let isDir = t.contentType == .folder
        let data = url.flatMap { try? Data(contentsOf: $0) }
        let parent = id(t.parentItemIdentifier)
        let it = Item(id: "n\(counter)-\(UUID().uuidString.prefix(6))", parent: parent, name: t.filename, isDir: isDir, size: Int64(data?.count ?? 0), hash: isDir ? nil : "c\(counter)")
        log("createItem \(t.filename) dir=\(isDir) bytes=\(data?.count ?? 0)")
        backend.put(it, content: data)
        completionHandler(fpItem(it), [], false, nil)
        return Progress()
    }

    public func modifyItem(_ item: NSFileProviderItem, baseVersion version: NSFileProviderItemVersion, changedFields: NSFileProviderItemFields, contents newContents: URL?, options: NSFileProviderModifyItemOptions = [], request: NSFileProviderRequest, completionHandler: @escaping (NSFileProviderItem?, NSFileProviderItemFields, Bool, Error?) -> Void) -> Progress {
        log("modifyItem \(item.itemIdentifier.rawValue) fields=\(changedFields.rawValue) options=\(options.rawValue)")
        do {
            let old = try backend.item(id(item.itemIdentifier))
            // a stale base version is a conflict: the system keeps the local copy aside when we answer .modifiedItemsConflict
            let baseOk = version == fpItem(old).itemVersion || version.contentVersion.isEmpty
            if !baseOk && changedFields.contains(.contents) { completionHandler(nil, [], false, NSFileProviderError(.syncAnchorExpired)); return Progress() }
            let data = newContents.flatMap { try? Data(contentsOf: $0) }
            let n = Item(id: old.id, parent: changedFields.contains(.parentItemIdentifier) ? id(item.parentItemIdentifier) : old.parent,
                         name: changedFields.contains(.filename) ? item.filename : old.name, isDir: old.isDir,
                         size: data.map { Int64($0.count) } ?? old.size, hash: data != nil ? "m\(Date().timeIntervalSince1970)" : old.hash,
                         contentVersion: data != nil ? "\((Int(old.contentVersion) ?? 1) + 1)" : old.contentVersion,
                         metadataVersion: "\((Int(old.metadataVersion) ?? 1) + 1)")
            backend.put(n, content: data)
            completionHandler(fpItem(n), [], false, nil)
        } catch { completionHandler(nil, [], false, NSFileProviderError(.noSuchItem)) }
        return Progress()
    }

    public func deleteItem(identifier: NSFileProviderItemIdentifier, baseVersion version: NSFileProviderItemVersion, options: NSFileProviderDeleteItemOptions = [], request: NSFileProviderRequest, completionHandler: @escaping (Error?) -> Void) -> Progress {
        log("deleteItem \(identifier.rawValue)")
        backend.remove(id(identifier))
        completionHandler(nil)
        return Progress()
    }

    public func enumerator(for c: NSFileProviderItemIdentifier, request: NSFileProviderRequest) throws -> NSFileProviderEnumerator {
        log("enumerator \(c.rawValue)")
        switch c {
        case .workingSet: return WorkingSetEnumerator(ERIEnumerator(backend: backend, folder: Item.rootId, capabilities: .editor))
        case .trashContainer: throw NSFileProviderError(.noSuchItem)
        default: return ERIEnumerator(backend: backend, folder: id(c), capabilities: .editor)
        }
    }
}
