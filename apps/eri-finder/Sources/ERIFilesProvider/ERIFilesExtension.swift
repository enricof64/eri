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
    let domain: NSFileProviderDomain            // internal: KnownFoldersApple.swift reads it
    private let manager: NSFileProviderManager?
    private let backend: HTTPBackend?
    let state: StateDir?
    let queue = DispatchQueue(label: "eri.files.extension", attributes: .concurrent)
    private let stateLock = NSLock()
    private var role: Role = .editor            // until the server says otherwise; the server enforces anyway
    private var roleAt = Date.distantPast, roleKnown = false
    private let deleteGuard: DeleteGuard
    private let recorder = GuardRecorder()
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
    private func keeps(_ i: Item) -> Bool {
        i.id != Item.rootId && ((backend?.config.keepDownloaded.contains(i.name) ?? false) || keepsKnown(i))
    }
    /// Desktop and Documents of the claimed domain (section 14.5): the two root-level folders, by place, never a name at any depth.
    private func keepsKnown(_ i: Item) -> Bool {
        #if os(macOS)
        return keepsKnownFolder(i, domain: domain.identifier.rawValue, status: knownFoldersStatus)
        #else
        return false
        #endif
    }
    private func id(_ i: NSFileProviderItemIdentifier) -> String { i == .rootContainer ? Item.rootId : i.rawValue }
    func need() throws -> HTTPBackend {
        guard let backend else { throw BackendErrorCode.unauthorized }   // no settings: the person signs in (notAuthenticated), nothing is touched
        return backend
    }
    private func device() -> String { backend?.config.deviceName ?? "Mac" }

    private func run(_ work: @escaping () -> Void) { queue.async(execute: work) }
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
                var it = try r.item ?? be.item(id(itemIdentifier))   // the download already described it: no second request
                if !r.etag.isEmpty { it = it.atContentVersion(r.etag) }   // the bytes we hand over are THIS version, whatever the server holds now
                p.completedUnitCount = 100
                completionHandler(dest, wrap(it), nil)
            } catch { note("fetch", error); completionHandler(nil, nil, mapError(error)) }
        }
        return p
    }

    public func enumerator(for c: NSFileProviderItemIdentifier, request: NSFileProviderRequest) throws -> NSFileProviderEnumerator {
        let be = try need()
        _ = caps          // the role: from the last answer on disk, asked again in the background; the first ever answer is waited for
        let names = Set(be.config.keepDownloaded)
        let known: KnownFoldersStatus?
        #if os(macOS)
        known = knownFoldersStatus
        #else
        known = nil
        #endif
        let dom = domain.identifier.rawValue
        let keep: @Sendable (Item) -> Bool = { $0.id != Item.rootId && (names.contains($0.name) || keepsKnownFolder($0, domain: dom, status: known)) }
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
                _ = caps
                #if os(macOS)
                // in the domain holding Desktop and Documents: apps, photo libraries and links stay on this Mac only (section 14.6)
                if excludedFromSync(t) { throw NSFileProviderError(.excludedFromSync) }
                #endif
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
            } catch { note("create", error); completionHandler(nil, [], false, mapError(error)) }
            p.completedUnitCount = 1
        }
        return p
    }

    public func modifyItem(_ item: NSFileProviderItem, baseVersion version: NSFileProviderItemVersion, changedFields: NSFileProviderItemFields, contents newContents: URL?, options: NSFileProviderModifyItemOptions = [], request: NSFileProviderRequest, completionHandler: @escaping (NSFileProviderItem?, NSFileProviderItemFields, Bool, Error?) -> Void) -> Progress {
        let p = Progress(totalUnitCount: 1)
        run { [self] in
            do {
                let be = try need()
                _ = caps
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
                    // a name taken on the server stays the server's; ours lands next to it under a conflict name (moveTolerant)
                    current = try moveTolerant(be, id: itemId, toParent: parent, name: name, isDir: current.isDir, device: device())
                }
                completionHandler(wrap(current), [], false, nil)
            } catch { note("modify", error); completionHandler(nil, [], false, mapError(error)) }
            p.completedUnitCount = 1
        }
        return p
    }

    public func deleteItem(identifier: NSFileProviderItemIdentifier, baseVersion version: NSFileProviderItemVersion, options: NSFileProviderDeleteItemOptions = [], request: NSFileProviderRequest, completionHandler: @escaping (Error?) -> Void) -> Progress {
        let p = Progress(totalUnitCount: 1)
        run { [self] in
            do {
                let be = try need()
                let target = id(identifier)
                // the mass-delete guard: what this call removes (a folder takes everything below it) against the recent deletions
                // FAIL CLOSED: a lookup or a listing that does not answer is an error the system retries, never "weight 1"
                let weight: Int
                do {
                    let it = try be.item(target)
                    #if os(macOS)
                    // Desktop and Documents (section 14.7): the root-level folder itself is every Mac's Desktop and is never deleted from a Mac;
                    // while the person is leaving, every delete is HELD (the system may be moving the files back to the Mac's own folders).
                    switch knownFolderDeleteRule(item: it, domain: domain.identifier.rawValue, status: knownFoldersStatus) {
                    case .normal: break
                    case .refuseFolder:
                        completionHandler(NSFileProviderError(.cannotSynchronize)); p.completedUnitCount = 1; return
                    case .hold:
                        // an "allow" given BEFORE the person started leaving does not cover these deletes: only an answer to them does
                        if let a = state?.read("guard-allow.json", as: GuardAllow.self), let s = knownFoldersStatus, a.until - 600 < s.since { state?.remove("guard-allow.json") }
                        deleteGuard.restoreTrip(since: deleteGuard.trippedSince ?? Date(), refused: deleteGuard.refusedCount)   // the latch the guard UI answers
                    }
                    #endif
                    weight = it.isDir ? max(1, try countBelow(be, folder: target, cap: deleteGuard.policy.limit)) : 1
                } catch BackendErrorCode.notFound {
                    completionHandler(nil); p.completedUnitCount = 1; return   // already gone: that is what was asked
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
                    do { let it = try be.item(target); recorder.delivered(dir: state, id: target); completionHandler(NSError.fileProviderErrorForRejectedDeletion(of: wrap(it))) }
                    catch BackendErrorCode.notFound { completionHandler(nil) }   // gone on the server meanwhile: nothing to bring back
                    catch { completionHandler(mapError(error)) }
                    p.completedUnitCount = 1; return
                case .clearLatchThenEvaluate: deleteGuard.reset()
                case .evaluate: break
                }
                if case .block = deleteGuard.admit(weight: weight, allowedUntil: allowed) {
                    recorder.record(dir: state, guard: deleteGuard, space: space, id: target)   // count and ids together, under one lock
                    manager?.signalEnumerator(for: .workingSet) { _ in }
                    completionHandler(NSFileProviderError(.cannotSynchronize))   // the item stays on the server; nothing is sent
                    p.completedUnitCount = 1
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
                completionHandler(mapError(error))
            }
            p.completedUnitCount = 1
        }
        return p
    }
}
#endif
