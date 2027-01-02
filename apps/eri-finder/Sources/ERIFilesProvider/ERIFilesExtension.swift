// SPDX-License-Identifier: MPL-2.0
// The File Provider extension over the real server (docs/dev/eri-files-finder.md section 11). Principal class `ERIFilesExtension`.
#if canImport(FileProvider)
import FileProvider
import UniformTypeIdentifiers
import ERIFilesCore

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
    private let state: StateDir?
    private let queue = DispatchQueue(label: "eri.files.extension", attributes: .concurrent)
    private let stateLock = NSLock()
    private var role: Role = .editor            // until the server says otherwise; the server enforces anyway
    private var roleAt = Date.distantPast, roleKnown = false
    private let deleteGuard: DeleteGuard
    private let recorder = GuardRecorder()
    private let openRefresh = RefreshThrottle(interval: 20)   // at most one change round per 20 s when folders are opened
    private let offline = OfflineLatch()
    private let trashView = TrashView()           // what "Recently Deleted" was last told (iOS)
    private var openFolders: [NSFileProviderItemIdentifier] = []   // the last folders a person opened: told to reload when the server is back
    private var roleFile: String { "role-\(domain.identifier.rawValue).json" }

    public required init(domain: NSFileProviderDomain) {
        self.domain = domain
        self.manager = NSFileProviderManager(for: domain)
        let loaded = Connection.load(domain: domain.identifier.rawValue)
        self.state = loaded?.state
        var limit = 25
        if let l = loaded, let s = l.state?.read("settings.json", as: SharedSettings.self) { limit = s.guardLimit }
        self.deleteGuard = DeleteGuard(policy: .init(window: 60, limit: limit))
        if let l = loaded {
            let support = (try? FileManager.default.url(for: .applicationSupportDirectory, in: .userDomainMask, appropriateFor: nil, create: true))?
                .appendingPathComponent("eri-files-" + domain.identifier.rawValue, isDirectory: true)
            self.backend = try? HTTPBackend(l.config, stateDir: support)
            // a token replaced in the keychain (sign in again, rotation) is read on the next 401: no extension restart needed
            let name = domain.identifier.rawValue
            self.backend?.tokenSource = { Connection.load(domain: name)?.config.token }
            self.backend?.pruneUploadSessions()
        } else { self.backend = nil }
        super.init()
        if let r = state?.read(roleFile, as: RoleNote.self), let known = Role(rawValue: r.role) { role = known; roleKnown = true }   // no network needed for the first answer
        if let t = state?.read("guard-trip.json", as: GuardTrip.self), t.space == domain.identifier.rawValue {
            deleteGuard.restoreTrip(since: Date(timeIntervalSince1970: t.since), refused: t.refused)   // a stopped and restarted extension stays stopped
        }
    }

    public func invalidate() {}

    // MARK: helpers

    /// What Finder may do with an item. The role is known before the first item is described (the root is asked for before any listing), and
    /// kept fresh without ever blocking a described item once it is known.
    private var caps: Capabilities {
        stateLock.lock(); let known = roleKnown; stateLock.unlock()
        if !known { refreshRole() } else { queue.async { [self] in refreshRole() } }
        stateLock.lock(); defer { stateLock.unlock() }
        return capabilities(role: role, slice: .two)
    }
    private func wrap(_ i: Item) -> ERIFileProviderItem { ERIFileProviderItem(i, capabilities: caps, keepDownloaded: keeps(i)) }
    private func keeps(_ i: Item) -> Bool { i.id != Item.rootId && (backend?.config.keepDownloaded.contains(i.name) ?? false) }
    private func id(_ i: NSFileProviderItemIdentifier) -> String { i == .rootContainer ? Item.rootId : i.rawValue }
    private func need() throws -> HTTPBackend {
        guard let backend else { throw BackendErrorCode.unauthorized }   // no settings: the person signs in (notAuthenticated), nothing is touched
        return backend
    }
    private func device() -> String { backend?.config.deviceName ?? "Mac" }

    private func run(_ work: @escaping () -> Void) { queue.async(execute: work) }

    // MARK: offline

    /// Every error the system is handed goes through here: it is mapped, and the first offline one starts a few probes, so that when the
    /// server answers again the system is told at once (`signalErrorResolved`) instead of after its own, slower, retry.
    private func fail(_ error: Error) -> NSError {
        #if os(iOS)
        if offline.noteFailure(error) { probe(attempt: 0) }   // iOS only: the Mac host has its own poller and resolves the errors itself
        #endif
        return mapError(error)
    }

    private func probe(attempt: Int) {
        guard attempt < OfflineLatch.maxAttempts else { _ = offline.clear(); return }   // give up: the host's next round and the system's retries remain
        queue.asyncAfter(deadline: .now() + OfflineLatch.delay(attempt: attempt)) { [self] in
            guard backend != nil else { _ = offline.clear(); return }
            if !resolveIfReachable() { probe(attempt: attempt + 1) }
        }
    }

    /// One look at the server. When it answers (a refusal is an answer too), the system is told that what it holds as an error is resolved and every
    /// screen that may show it is asked to load again. "Syncing Paused" in the Files app is the system's back-off after `serverUnreachable`: it
    /// lasts until the provider calls `signalErrorResolved` (or the person taps Try Again), so this is what lifts it.
    @discardableResult
    private func resolveIfReachable() -> Bool {
        guard let backend else { return true }
        var reachable = true
        do { _ = try backend.spaceState() } catch { reachable = !OfflineLatch.isUnreachable(error) }
        guard reachable else { return false }
        if offline.clear() {
            manager?.signalErrorResolved(NSFileProviderError(.serverUnreachable)) { _ in }
            manager?.signalErrorResolved(NSFileProviderError(.cannotSynchronize)) { _ in }
            manager?.signalEnumerator(for: .workingSet) { _ in }
            manager?.signalEnumerator(for: .rootContainer) { _ in }
            #if os(iOS)
            manager?.signalEnumerator(for: .trashContainer) { _ in }
            #endif
            stateLock.lock(); let open = openFolders; stateLock.unlock()
            for f in open { manager?.signalEnumerator(for: f) { _ in } }   // the screen showing the error reloads now
        }
        return true
    }

    /// The system is asking for an enumerator while an outage is recorded: the person is looking, so look now instead of waiting for the next probe.
    private func probeNowIfFailing() {
        #if os(iOS)
        guard offline.isFailing else { return }
        queue.async { [self] in resolveIfReachable() }
        #endif
    }

    /// A folder was opened in the Files app: the one moment the extension knows the person is looking. Ask the system to look for changes
    /// (the working set asks the server what moved since its anchor). Throttled; nothing runs while no folder is opened.
    private func refreshOnOpen() {
        #if os(iOS)   // the Mac host's long-lived poller already signals this domain when the server moves
        guard openRefresh.admit() else { return }
        run { [self] in manager?.signalEnumerator(for: .workingSet) { _ in } }
        #endif
    }
    private func note(_ op: String, _ error: Error) {
        let code = (error as? BackendErrorCode)?.rawValue ?? "system"
        state?.write("ext-last-error.json", ExtensionNote(op: op, code: code))
    }

    /// The role of the person in this space decides what Finder offers (a viewer gets read-only items). It is asked of the server before the
    /// first listing and again when older than 30 s; offline it stays what it was (the server enforces the real answer on every write).
    /// Nothing polls here any more: the host app's long-lived poller signals this domain when the server moved (`Poller`).
    private func refreshRole(force: Bool = false) {
        stateLock.lock(); let fresh = Date().timeIntervalSince(roleAt) < 30 && !force; stateLock.unlock()
        guard !fresh, let backend else { return }
        let s = try? backend.spaceState()
        stateLock.lock()
        roleAt = Date()      // also after a failure: offline, the next try is in 30 s, not at every item
        if let s { role = s.role; roleKnown = true }
        stateLock.unlock()
        if let s { state?.write(roleFile, RoleNote(role: s.role.rawValue)) }
    }

    // MARK: reading

    public func item(for identifier: NSFileProviderItemIdentifier, request: NSFileProviderRequest, completionHandler: @escaping (NSFileProviderItem?, Error?) -> Void) -> Progress {
        let p = Progress(totalUnitCount: 1)
        run { [self] in
            #if os(iOS)
            if let n = TrashIdMap.resolve(identifier.rawValue, in: state) {
                if let t = trashItem(n) { completionHandler(shownTrashItem(t), nil) } else { completionHandler(nil, NSFileProviderError(.noSuchItem)) }
                p.completedUnitCount = 1; return
            }
            #endif
            do { completionHandler(wrap(try need().item(id(identifier))), nil) } catch { completionHandler(nil, fail(error)) }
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
                var it = try r.item ?? be.item(id(itemIdentifier))   // the download already described it: no second request
                if !r.etag.isEmpty { it = it.atContentVersion(r.etag) }   // the bytes we hand over are THIS version, whatever the server holds now
                p.completedUnitCount = 100
                completionHandler(dest, wrap(it), nil)
            } catch { note("fetch", error); completionHandler(nil, nil, fail(error)) }
        }
        return p
    }

    public func enumerator(for c: NSFileProviderItemIdentifier, request: NSFileProviderRequest) throws -> NSFileProviderEnumerator {
        let be: HTTPBackend
        do { be = try need() } catch { throw fail(error) }   // an NSFileProviderError, never a bare code: the system shows the reason instead of an empty folder
        probeNowIfFailing()
        _ = caps          // the role: from the last answer on disk, asked again in the background; the first ever answer is waited for
        let names = Set(be.config.keepDownloaded)
        let keep: @Sendable (Item) -> Bool = { $0.id != Item.rootId && names.contains($0.name) }
        // a listing that fails is recorded (`ext-last-error.json`: what the listing saw, for support) and counts as an outage too
        let onError: @Sendable (Error) -> Void = { [weak self] e in self?.note("list", e); _ = self?.fail(e) }
        switch c {
        case .workingSet: return WorkingSetEnumerator(ERIEnumerator(backend: be, folder: Item.rootId, capabilities: caps, keep: keep, onError: onError))
        case .trashContainer:
            #if os(iOS)
            return TrashEnumerator(backend: be, view: trashView, writable: caps.contains(.deleting), state: state, onError: onError)   // the server's trash
            #else
            throw NSFileProviderError(.noSuchItem)
            #endif
        default:
            stateLock.lock(); openFolders.removeAll { $0 == c }; openFolders.append(c); if openFolders.count > 5 { openFolders.removeFirst() }; stateLock.unlock()
            refreshOnOpen()
            return ERIEnumerator(backend: be, folder: id(c), capabilities: caps, keep: keep, onError: onError)
        }
    }

    // MARK: writing

    public func createItem(basedOn t: NSFileProviderItem, fields: NSFileProviderItemFields, contents url: URL?, options: NSFileProviderCreateItemOptions = [], request: NSFileProviderRequest, completionHandler: @escaping (NSFileProviderItem?, NSFileProviderItemFields, Bool, Error?) -> Void) -> Progress {
        let p = Progress(totalUnitCount: 1)
        run { [self] in
            do {
                let be = try need()
                _ = caps
                let parent = id(t.parentItemIdentifier)
                let created: Item
                if t.contentType == .folder {
                    // a folder that already has the name is adopted; a FILE holding it keeps it and ours becomes a conflict-named folder. Never the
                    // system's collision error: the system would then rename the item that is on the server (section 12.4).
                    created = try createFolderTolerant(be, parent: parent, name: t.filename, device: device())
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
            } catch { note("create", error); completionHandler(nil, [], false, fail(error)) }
            p.completedUnitCount = 1
        }
        return p
    }

    public func modifyItem(_ item: NSFileProviderItem, baseVersion version: NSFileProviderItemVersion, changedFields: NSFileProviderItemFields, contents newContents: URL?, options: NSFileProviderModifyItemOptions = [], request: NSFileProviderRequest, completionHandler: @escaping (NSFileProviderItem?, NSFileProviderItemFields, Bool, Error?) -> Void) -> Progress {
        let p = Progress(totalUnitCount: 1)
        run { [self] in
            #if os(iOS)
            // the entry's own id, or the id the item had before it was deleted (the system may come back with either): BEFORE any server lookup
            if let trashId = TrashIdMap.resolve(item.itemIdentifier.rawValue, in: state) {
                recoverFromTrash(trashId, changedFields: changedFields, newParent: item.parentItemIdentifier) { item, error in
                    completionHandler(item, [], false, error); p.completedUnitCount = 1
                }
                return
            }
            #endif
            do {
                let be = try need()
                _ = caps
                let itemId = id(item.itemIdentifier)
                var current = try be.item(itemId)
                #if os(iOS)
                // "Delete" in the Files app on iOS is a move to the system's trash (`allowsTrashing`). The server has a trash of its own, and a
                // delete lands there: the same guarded delete as `deleteItem`, and the item is handed back as trashed so the system lets it go.
                if changedFields.contains(.parentItemIdentifier), item.parentItemIdentifier == .trashContainer {
                    let trashed = current
                    let path = (try? be.pathOf(itemId))?.joined(separator: "/")
                    removeOnServer(item.itemIdentifier, version: version) { [self] outcome in
                        switch outcome {
                        case .done:
                            // hand back the TRASH entry (its own id, parent the trash), and remember original id -> trash id: Recover and Delete
                            // arrive with whichever of the two the system holds
                            if let path, let all = try? loadTrash(be), let mine = TrashIdMap.entry(forPath: path, in: all), let n = TrashIdentifier.entry(mine.identifier) {
                                TrashIdMap.record(itemId, trashId: n, content: trashed.contentVersion, metadata: trashed.metadataVersion, in: state)
                                trashView.replace(with: all)
                                // the SAME item the listing will show: original id, the versions it had, the trash as parent
                                completionHandler(shownTrashItem(mine), [], false, nil)
                            } else {
                                completionHandler(ERIFileProviderItem(trashed, capabilities: caps, keepDownloaded: false, parent: .trashContainer), [], false, nil)
                            }
                            manager?.signalEnumerator(for: .trashContainer) { _ in }   // "Recently Deleted" lists it now
                        // "Restore the files": `deletionRejected` is documented for `deleteItem` only, so a refused move to the trash hands the live
                        // server item back, in its real place: the system sees the move undone and shows the item again
                        case let .putBack(it): completionHandler(wrap(it), [], false, nil)
                        case let .failed(e): completionHandler(nil, [], false, e)
                        }
                        p.completedUnitCount = 1
                    }
                    return
                }
                #endif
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
                    // a name taken on the server stays the server's; ours lands next to it under a conflict name (moveTolerant)
                    current = try moveTolerant(be, id: itemId, toParent: parent, name: name, isDir: current.isDir, device: device())
                }
                completionHandler(wrap(current), [], false, nil)
            } catch { note("modify", error); completionHandler(nil, [], false, fail(error)) }
            p.completedUnitCount = 1
        }
        return p
    }

    public func deleteItem(identifier: NSFileProviderItemIdentifier, baseVersion version: NSFileProviderItemVersion, options: NSFileProviderDeleteItemOptions = [], request: NSFileProviderRequest, completionHandler: @escaping (Error?) -> Void) -> Progress {
        let p = Progress(totalUnitCount: 1)
        run { [self] in
            #if os(iOS)
            if let trashId = TrashIdMap.resolve(identifier.rawValue, in: state) {
                purgeFromTrash(trashId, identifier: identifier) { e in completionHandler(e); p.completedUnitCount = 1 }
                return
            }
            #endif
            removeOnServer(identifier, version: version) { [self] outcome in
                switch outcome {
                case .done: completionHandler(nil)
                // an explicit "this deletion is rejected": the system puts the item back on the disk (NSFileProviderError.h, deletionRejected)
                case let .putBack(it): completionHandler(NSError.fileProviderErrorForRejectedDeletion(of: wrap(it)))
                case let .failed(e): completionHandler(e)
                }
                p.completedUnitCount = 1
            }
        }
        return p
    }

    /// What one guarded delete came to. `putBack`: the person restored after a stopped run, so the delete is refused and the system must bring the
    /// item back; it carries the live server item. How that is told to the system depends on the call (a delete or a move to the trash).
    private enum RemoveOutcome { case done, putBack(Item), failed(Error) }

    #if os(iOS)
    /// The entry with this trash id, from what the system was last told or from the server.
    private func trashItem(_ n: Int64) -> TrashItem? {
        trashView.item(TrashIdentifier.of(n)) ?? (try? loadTrash(need()))?.first(where: { TrashIdentifier.entry($0.identifier) == n })
    }

    /// An entry as the listing shows it (original id and versions when the map knows them); remembers how it was shown.
    private func shownTrashItem(_ t: TrashItem) -> ERITrashItem {
        let i = ERITrashItem(t, writable: caps.contains(.deleting), map: TrashIdMap.load(state))
        trashView.noteDisplay(t.identifier, as: i.itemIdentifier.rawValue)
        return i
    }

    /// "Recover" in "Recently Deleted": the server puts the entry back (its restore), and the restored item is handed to the system. A move
    /// anywhere else, or a rename, is refused: the trash is not a place to edit in.
    private func recoverFromTrash(_ trashId: Int64, changedFields: NSFileProviderItemFields, newParent: NSFileProviderItemIdentifier,
                                  done: @escaping (NSFileProviderItem?, Error?) -> Void) {
        do {
            let be = try need()
            // the move to the trash arriving again for an item that is already there: the answer is the entry
            if newParent == .trashContainer, let t = trashItem(trashId) { done(shownTrashItem(t), nil); return }
            guard changedFields.contains(.parentItemIdentifier), !changedFields.contains(.filename) else { done(nil, NSFileProviderError(.cannotSynchronize)); return }
            let target = newParent == .trashContainer ? TrashIdentifier.container : id(newParent)
            guard case .restore = TrashContainer(be).interpretMove(identifier: TrashIdentifier.of(trashId), toParent: target) else {
                done(nil, NSFileProviderError(.cannotSynchronize)); return
            }
            guard let restored = try be.restoreTrashItem(trashId) else {
                // restored, but the server did not describe the item: the next change round brings it; the entry is gone from the trash
                TrashIdMap.forget(trashId: trashId, in: state)
                manager?.signalEnumerator(for: .trashContainer) { _ in }; manager?.signalEnumerator(for: .workingSet) { _ in }
                done(nil, NSFileProviderError(.cannotSynchronize)); return
            }
            TrashIdMap.forget(trashId: trashId, in: state)
            manager?.signalEnumerator(for: .trashContainer) { _ in }
            manager?.signalEnumerator(for: .workingSet) { _ in }
            done(wrap(restored), nil)
        } catch { note("recover", error); done(nil, fail(error)) }
    }

    /// "Delete" in "Recently Deleted": the entry goes for good. It is a deletion like any other for the mass-delete guard.
    private func purgeFromTrash(_ trashId: Int64, identifier: NSFileProviderItemIdentifier, done: @escaping (Error?) -> Void) {
        do {
            let be = try need()
            let allowed = state?.read("guard-allow.json", as: GuardAllow.self).map { Date(timeIntervalSince1970: $0.until) }
            if case .block = deleteGuard.admit(weight: 1, allowedUntil: allowed) {
                recorder.record(dir: state, guard: deleteGuard, space: domain.identifier.rawValue, id: identifier.rawValue)
                done(NSFileProviderError(.cannotSynchronize)); return   // stays in the trash; nothing is sent
            }
            do { try be.purgeTrash(trashId) } catch BackendErrorCode.notFound {}   // already gone: that is what was asked
            // the answer is checked, not assumed: an entry still in the trash is an error the system retries, never a silent "done"
            if let left = try? loadTrash(be), left.contains(where: { TrashIdentifier.entry($0.identifier) == trashId }) {
                note("purge", BackendErrorCode.internal); done(NSFileProviderError(.cannotSynchronize)); return
            }
            TrashIdMap.forget(trashId: trashId, in: state)
            manager?.signalEnumerator(for: .trashContainer) { _ in }
            done(nil)
        } catch { note("purge", error); done(fail(error)) }
    }
    #endif

    /// One delete, guard included. The server puts what it deletes in the trash of the space. Used by `deleteItem` and, on iOS, by a move to
    /// the system's trash (`modifyItem` with the new parent `.trashContainer`), so both go through the same mass-delete guard.
    /// Call it from the extension's queue: it blocks on the network.
    private func removeOnServer(_ identifier: NSFileProviderItemIdentifier, version: NSFileProviderItemVersion, done finish: @escaping (RemoveOutcome) -> Void) {
        let completionHandler: (Error?) -> Void = { finish($0.map { .failed($0) } ?? .done) }
        do {
            let be = try need()
            let target = id(identifier)
            // the mass-delete guard: what this call removes (a folder takes everything below it) against the recent deletions
            // FAIL CLOSED: a lookup or a listing that does not answer is an error the system retries, never "weight 1"
            let weight: Int
            do {
                let it = try be.item(target)
                weight = it.isDir ? max(1, try countBelow(be, folder: target, cap: deleteGuard.policy.limit)) : 1
            } catch BackendErrorCode.notFound {
                completionHandler(nil); return   // already gone: that is what was asked
            }
            let allowed = state?.read("guard-allow.json", as: GuardAllow.self).map { Date(timeIntervalSince1970: $0.until) }
            let space = domain.identifier.rawValue
            // the person chose "Restore the files" after a trip: the system's retries of the refused deletes stay refused (they must not
            // take away what was just brought back), and the latch is cleared so that a later, deliberate delete works
            switch GuardResponse.decide(id: target, tripSince: deleteGuard.trippedSince, restore: state?.read("guard-restore.json", as: GuardRestore.self),
                                        space: space, now: Date()) {
            case .refuseRestored:
                // an explicit "this deletion is rejected": the system puts the item back on the disk (NSFileProviderError.h, deletionRejected)
                // ONE rejection per id is enough, and it is then out of the snapshot: a later delete of that item is a normal delete
                do { let it = try be.item(target); recorder.delivered(dir: state, id: target); finish(.putBack(it)) }
                catch BackendErrorCode.notFound { completionHandler(nil) }   // gone on the server meanwhile: nothing to bring back
                catch { completionHandler(fail(error)) }
                return
            case .clearLatchThenEvaluate: deleteGuard.reset()
            case .evaluate: break
            }
            if case .block = deleteGuard.admit(weight: weight, allowedUntil: allowed) {
                recorder.record(dir: state, guard: deleteGuard, space: space, id: target)   // count and ids together, under one lock
                manager?.signalEnumerator(for: .workingSet) { _ in }
                completionHandler(NSFileProviderError(.cannotSynchronize))   // the item stays on the server; nothing is sent
                return
            }
            if allowed != nil { state?.remove("guard-trip.json"); state?.remove("guard-refused.json") }
            do { try be.delete(target, baseEtag: String(data: version.contentVersion, encoding: .utf8)) }
            catch BackendErrorCode.notFound {}   // already gone: that is what was asked
            completionHandler(nil)
        } catch {
            // a file that changed on the server since is NOT deleted (edit beats delete): the item comes back with the next change round
            if (error as? BackendErrorCode) == .stale { manager?.signalEnumerator(for: .workingSet) { _ in } }
            note("delete", error)
            completionHandler(fail(error))
        }
    }
}
#endif
