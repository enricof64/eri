// SPDX-License-Identifier: MPL-2.0
// The File Provider extension over the real server (docs/dev/eri-files-finder.md section 11). Principal class `ERIFilesExtension`.
#if canImport(FileProvider)
import FileProvider
import UniformTypeIdentifiers
import ERIFilesCore

/// Where the extension finds its server settings. A signed build reads them from the shared keychain (not built yet); a TEST build reads a
/// JSON file whose path (relative to the real home folder) its Info.plist names under `ERIFinderTestConfigPath`. The token never leaves the
/// object that sends requests: it is not logged and not part of any error.
enum ConfigLoader {
    static func load() -> ServerConfig? {
        guard let rel = Bundle.main.object(forInfoDictionaryKey: "ERIFinderTestConfigPath") as? String, !rel.isEmpty,
              let pw = getpwuid(getuid()), let home = pw.pointee.pw_dir else { return nil }
        let url = URL(fileURLWithPath: String(cString: home)).appendingPathComponent(rel)
        guard let data = try? Data(contentsOf: url) else { return nil }
        return try? ServerConfig.parse(data)
    }
}

/// The working set only reports changes; it lists nothing itself.
final class WorkingSetEnumerator: NSObject, NSFileProviderEnumerator {
    private let inner: ERIEnumerator
    init(_ inner: ERIEnumerator) { self.inner = inner }
    func invalidate() {}
    func enumerateItems(for observer: NSFileProviderEnumerationObserver, startingAt page: NSFileProviderPage) { observer.finishEnumerating(upTo: nil) }
    func currentSyncAnchor(completionHandler: @escaping (NSFileProviderSyncAnchor?) -> Void) { inner.currentSyncAnchor(completionHandler: completionHandler) }
    func enumerateChanges(for observer: NSFileProviderChangeObserver, from anchor: NSFileProviderSyncAnchor) { inner.enumerateChanges(for: observer, from: anchor) }
}

@objc(ERIFilesExtension)
public final class ERIFilesExtension: NSObject, NSFileProviderReplicatedExtension {
    private let domain: NSFileProviderDomain
    private let manager: NSFileProviderManager?
    private let backend: HTTPBackend?
    private let queue = DispatchQueue(label: "eri.files.extension", attributes: .concurrent)
    private let stateLock = NSLock()
    private var role: Role = .editor            // until the server says otherwise; the server enforces anyway
    private var lastHead: Int64 = -1
    private var unreachable = false
    private var poller: DispatchSourceTimer?
    private static let pollSeconds = 5

    public required init(domain: NSFileProviderDomain) {
        self.domain = domain
        self.manager = NSFileProviderManager(for: domain)
        if let cfg = ConfigLoader.load() { self.backend = try? HTTPBackend(cfg) } else { self.backend = nil }
        super.init()
        startPolling()
    }

    public func invalidate() { poller?.cancel(); poller = nil }

    // MARK: helpers

    private var caps: Capabilities { stateLock.lock(); defer { stateLock.unlock() }; return capabilities(role: role, slice: .two) }
    private func wrap(_ i: Item) -> ERIFileProviderItem { ERIFileProviderItem(i, capabilities: caps, keepDownloaded: keeps(i)) }
    private func keeps(_ i: Item) -> Bool { i.id != Item.rootId && (backend?.config.keepDownloaded.contains(i.name) ?? false) }
    private func id(_ i: NSFileProviderItemIdentifier) -> String { i == .rootContainer ? Item.rootId : i.rawValue }
    private func need() throws -> HTTPBackend {
        guard let backend else { throw BackendErrorCode.forbidden }   // no settings: the person signs in (notAuthenticated), nothing is touched
        return backend
    }
    private func device() -> String { backend?.config.deviceName ?? "Mac" }

    /// A name taken on the server is answered with the system's own collision error carrying the item that is there: the system then renames
    /// the local one ("Notes 2.txt") and tries again, instead of the person seeing a stuck sync.
    private func refusal(_ error: Error, parent: String, name: String) -> Error {
        guard (error as? BackendErrorCode) == .nameExists, let be = backend,
              let same = try? be.children(parent, offset: 0, limit: Int.max).items.first(where: { $0.name == name }) else { return mapError(error) }
        return NSError.fileProviderErrorForCollision(with: wrap(same))
    }

    private func run(_ work: @escaping () -> Void) { queue.async(execute: work) }

    /// A poll of the server's head, because nothing pushes to this Mac yet: when it moved, the working set is signalled; when the network
    /// comes back after an outage, the "server unreachable" errors are declared resolved so the system retries now and not later.
    private func startPolling() {
        guard backend != nil else { return }
        let t = DispatchSource.makeTimerSource(queue: queue)
        t.schedule(deadline: .now() + 1, repeating: .seconds(Self.pollSeconds))
        t.setEventHandler { [weak self] in self?.pollOnce() }
        t.resume()
        poller = t
    }

    private func pollOnce() {
        guard let backend else { return }
        do {
            let s = try backend.spaceState()
            stateLock.lock()
            role = s.role
            let moved = s.anchor != lastHead && lastHead != -1
            lastHead = s.anchor
            let wasDown = unreachable; unreachable = false
            stateLock.unlock()
            if wasDown { manager?.signalErrorResolved(NSFileProviderError(.serverUnreachable)) { _ in } }
            if moved || wasDown { manager?.signalEnumerator(for: .workingSet) { _ in } }
        } catch let e as BackendErrorCode where failure(for: e) == .serverUnreachable {
            stateLock.lock(); unreachable = true; stateLock.unlock()
        } catch {}
    }

    // MARK: reading

    public func item(for identifier: NSFileProviderItemIdentifier, request: NSFileProviderRequest, completionHandler: @escaping (NSFileProviderItem?, Error?) -> Void) -> Progress {
        let p = Progress(totalUnitCount: 1)
        run { [self] in
            do { completionHandler(wrap(try need().item(id(identifier))), nil) } catch { completionHandler(nil, mapError(error)) }
            p.completedUnitCount = 1
        }
        return p
    }

    public func fetchContents(for itemIdentifier: NSFileProviderItemIdentifier, version requestedVersion: NSFileProviderItemVersion?, request: NSFileProviderRequest, completionHandler: @escaping (URL?, NSFileProviderItem?, Error?) -> Void) -> Progress {
        let p = Progress(totalUnitCount: 100)
        run { [self] in
            do {
                let be = try need()
                let dir = (try? manager?.temporaryDirectoryURL()) ?? FileManager.default.temporaryDirectory
                let dest = dir.appendingPathComponent(UUID().uuidString)
                let r = try be.fetch(id(itemIdentifier), to: dest, progress: p)
                var it = try be.item(id(itemIdentifier))
                if !r.etag.isEmpty { it = it.atContentVersion(r.etag) }   // the bytes we hand over are THIS version, whatever the server holds now
                p.completedUnitCount = 100
                completionHandler(dest, wrap(it), nil)
            } catch { completionHandler(nil, nil, mapError(error)) }
        }
        return p
    }

    public func enumerator(for c: NSFileProviderItemIdentifier, request: NSFileProviderRequest) throws -> NSFileProviderEnumerator {
        let be = try need()
        let names = Set(be.config.keepDownloaded)
        let keep: @Sendable (Item) -> Bool = { $0.id != Item.rootId && names.contains($0.name) }
        switch c {
        case .workingSet: return WorkingSetEnumerator(ERIEnumerator(backend: be, folder: Item.rootId, capabilities: caps, keep: keep))
        case .trashContainer: throw NSFileProviderError(.noSuchItem)
        default: return ERIEnumerator(backend: be, folder: id(c), capabilities: caps, keep: keep)
        }
    }

    // MARK: writing

    public func createItem(basedOn t: NSFileProviderItem, fields: NSFileProviderItemFields, contents url: URL?, options: NSFileProviderCreateItemOptions = [], request: NSFileProviderRequest, completionHandler: @escaping (NSFileProviderItem?, NSFileProviderItemFields, Bool, Error?) -> Void) -> Progress {
        let p = Progress(totalUnitCount: 1)
        run { [self] in
            do {
                let be = try need()
                let parent = id(t.parentItemIdentifier)
                let created: Item
                if t.contentType == .folder {
                    do { created = try be.createFolder(parent: parent, name: t.filename) }
                    catch BackendErrorCode.nameExists where options.contains(.mayAlreadyExist) {
                        guard let same = try be.children(parent, offset: 0, limit: Int.max).items.first(where: { $0.name == t.filename && $0.isDir }) else { throw BackendErrorCode.nameExists }
                        created = same
                    }
                } else {
                    var file = url
                    if file == nil {   // an empty file arrives without a URL
                        let e = FileManager.default.temporaryDirectory.appendingPathComponent("eri-empty-\(UUID().uuidString)")
                        FileManager.default.createFile(atPath: e.path, contents: Data())
                        file = e
                    }
                    created = try createFileTolerant(be, parent: parent, name: t.filename, file: file!, mayAlreadyExist: options.contains(.mayAlreadyExist), device: device())
                }
                completionHandler(wrap(created), [], false, nil)
            } catch { completionHandler(nil, [], false, refusal(error, parent: id(t.parentItemIdentifier), name: t.filename)) }
            p.completedUnitCount = 1
        }
        return p
    }

    public func modifyItem(_ item: NSFileProviderItem, baseVersion version: NSFileProviderItemVersion, changedFields: NSFileProviderItemFields, contents newContents: URL?, options: NSFileProviderModifyItemOptions = [], request: NSFileProviderRequest, completionHandler: @escaping (NSFileProviderItem?, NSFileProviderItemFields, Bool, Error?) -> Void) -> Progress {
        let p = Progress(totalUnitCount: 1)
        run { [self] in
            do {
                let be = try need()
                let itemId = id(item.itemIdentifier)
                var current = try be.item(itemId)
                if changedFields.contains(.contents), let file = newContents, !current.isDir {
                    let base = String(data: version.contentVersion, encoding: .utf8) ?? ""
                    switch try replaceOrConflictCopy(be, id: itemId, baseEtag: base, file: file, device: device()) {
                    case let .done(i): current = i
                    case let .conflicted(server, _):
                        // The server keeps its version under the name; the local bytes now live in the conflict copy next to it. Hand the
                        // server's item back and have the system fetch its content, so the Finder copy and the server agree again. A rename
                        // asked for in the same change is applied by the next round.
                        manager?.signalEnumerator(for: .workingSet) { _ in }
                        completionHandler(wrap(server), changedFields.subtracting(.contents), true, nil)
                        p.completedUnitCount = 1
                        return
                    }
                }
                if changedFields.contains(.filename) || changedFields.contains(.parentItemIdentifier) {
                    let parent = changedFields.contains(.parentItemIdentifier) ? id(item.parentItemIdentifier) : (current.parent ?? Item.rootId)
                    let name = changedFields.contains(.filename) ? item.filename : current.name
                    do { current = try be.move(itemId, toParent: parent, name: name) }
                    catch { completionHandler(nil, [], false, refusal(error, parent: parent, name: name)); p.completedUnitCount = 1; return }
                }
                completionHandler(wrap(current), [], false, nil)
            } catch { completionHandler(nil, [], false, mapError(error)) }
            p.completedUnitCount = 1
        }
        return p
    }

    public func deleteItem(identifier: NSFileProviderItemIdentifier, baseVersion version: NSFileProviderItemVersion, options: NSFileProviderDeleteItemOptions = [], request: NSFileProviderRequest, completionHandler: @escaping (Error?) -> Void) -> Progress {
        let p = Progress(totalUnitCount: 1)
        run { [self] in
            do {
                let be = try need()
                do { try be.delete(id(identifier), baseEtag: String(data: version.contentVersion, encoding: .utf8)) }
                catch BackendErrorCode.notFound {}   // already gone: that is what was asked
                completionHandler(nil)
            } catch {
                // a file that changed on the server since is NOT deleted (edit beats delete): the item comes back with the next change round
                if (error as? BackendErrorCode) == .stale { manager?.signalEnumerator(for: .workingSet) { _ in } }
                completionHandler(mapError(error))
            }
            p.completedUnitCount = 1
        }
        return p
    }
}
#endif
