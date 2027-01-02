// SPDX-License-Identifier: MPL-2.0
// "ERI Files Finder": the host app (docs/dev/eri-files-finder.md section 12). A menu-bar agent (no Dock icon) that
//   * polls the server for as long as it runs (the File Provider extension is stopped when idle, so it cannot) and signals the domains,
//   * shows the state: connected / offline (with the next retry) / sign in again / waiting for the network,
//   * registers one domain per space, keeps the connection (server address in the App Group, token in the shared keychain),
//   * starts at login (`SMAppService`), and
//   * says when the extension stopped a mass deletion and lets the person restore the files (recommended) or allow the deletion.
// With arguments it is a command line instead (one command, then exit): `status`, `add`, `list`, `remove`, `signal`, `allow-deletions`, `restore-deletions`,
// `login-item on|off|status`, `connect <server>` (token on standard input), `keychain-selftest <dir>`, `known-folders` (read-only checks). Apple only.
import AppKit
import FileProvider
import Network
import ServiceManagement
import ERIFilesCore

struct HostStatus: Codable {
    var state: String, since: Double, rounds: Int, avgIntervalSeconds: Double?, spaces: [String], pid: Int32
    var deletionsStopped: Int?, loginItem: String
    enum CodingKeys: String, CodingKey { case state, since, rounds, avgIntervalSeconds = "avg_interval_seconds", spaces, pid, deletionsStopped = "deletions_stopped", loginItem = "login_item" }
}

func wait(_ body: (@escaping () -> Void) -> Void) { let s = DispatchSemaphore(value: 0); body { s.signal() }; _ = s.wait(timeout: .now() + 30) }
func domainFor(_ name: String) -> NSFileProviderDomain { NSFileProviderDomain(identifier: NSFileProviderDomainIdentifier(rawValue: name), displayName: name) }

func loginItemLabel() -> String {
    switch SMAppService.mainApp.status {
    case .enabled: return "enabled"
    case .requiresApproval: return "needs approval in System Settings"
    case .notRegistered: return "off"
    case .notFound: return "not found"
    @unknown default: return "unknown"
    }
}

final class Agent: NSObject, NSApplicationDelegate {
    private var item: NSStatusItem!
    private var poller: Poller?
    private var backend: HTTPBackend?
    private var state: LinkState = .starting
    private var stateSince = Date()
    private var names: [String] = []
    private let monitor = NWPathMonitor()
    private var activity: NSObjectProtocol?
    private let dir = Connection.stateDir()
    private var heartbeat: Timer?
    private var lastConfig: ServerConfig?

    func applicationDidFinishLaunching(_ n: Notification) {
        // a background agent's timers are stretched by App Nap: ask not to be napped (the network stays the only cost)
        activity = ProcessInfo.processInfo.beginActivity(options: [.userInitiatedAllowingIdleSystemSleep], reason: "ERI Files poller")
        item = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        item.button?.image = NSImage(systemSymbolName: "externaldrive.badge.icloud", accessibilityDescription: "ERI Files")
        monitor.pathUpdateHandler = { [weak self] p in self?.poller?.setNetwork(up: p.status == .satisfied) }
        monitor.start(queue: DispatchQueue(label: "eri.files.path"))
        startPolling()
        heartbeat = Timer.scheduledTimer(withTimeInterval: 30, repeats: true) { [weak self] _ in self?.beat() }
        rebuildMenu()
    }

    /// Every 30 s: the status file and the menu, and a look at the connection: a token rotated by another app, or the person signing in again
    /// after "sign in again", is picked up here without a restart.
    func beat() {
        let now = Connection.load(domain: "")?.config
        if now != lastConfig {
            startPolling()
            // a new token or server: the extension takes it at its next 401; the items the system holds as "not authenticated" go now
            if now != nil { resolveAll(NSFileProviderError(.notAuthenticated)) }
        }
        NSFileProviderManager.getDomainsWithCompletionHandler { [weak self] ds, _ in let n = ds.map { $0.identifier.rawValue }.sorted(); DispatchQueue.main.async { self?.names = n } }
        writeStatus(); rebuildMenu()
    }

    func startPolling() {
        poller?.stop(); poller = nil
        guard let loaded = Connection.load(domain: "") else { lastConfig = nil; set(.authFailed); return }
        lastConfig = loaded.config
        guard let b = try? HTTPBackend(loaded.config) else { set(.error("bad settings")); return }
        backend = b
        let p = Poller(fetch: { try b.heads() },
                       onMoved: { names in
                           for n in names { NSFileProviderManager(for: domainFor(n))?.signalEnumerator(for: .workingSet) { _ in } }
                       },
                       onRecovered: { [weak self] in
                           NSFileProviderManager.getDomainsWithCompletionHandler { ds, _ in
                               for d in ds { NSFileProviderManager(for: d)?.signalErrorResolved(NSFileProviderError(.serverUnreachable)) { _ in } }
                           }
                           _ = self
                       },
                       onState: { [weak self] s in DispatchQueue.main.async { self?.set(s) } })
        poller = p
        p.start()
    }

    func set(_ s: LinkState) {
        if s != state { stateSince = Date() }
        // signed in again: the system holds the extension's `notAuthenticated` failures until told they are resolved
        if case .authFailed = state, s == .connected { resolveAll(NSFileProviderError(.notAuthenticated)) }
        state = s
        writeStatus(); rebuildMenu()
    }

    func writeStatus() {
        var avg: Double?
        if let t = poller?.roundTimes, t.count > 2 { avg = (t.last!.timeIntervalSince(t.first!)) / Double(t.count - 1) }
        let trip = dir?.read("guard-trip.json", as: GuardTrip.self)
        dir?.write("host-status.json", HostStatus(state: state.label, since: stateSince.timeIntervalSince1970, rounds: poller?.roundTimes.count ?? 0,
                                                    avgIntervalSeconds: avg, spaces: names, pid: getpid(), deletionsStopped: trip?.refused, loginItem: loginItemLabel()))
    }

    func rebuildMenu() {
        let m = NSMenu()
        let head = NSMenuItem(title: MenuTexts.head(state), action: nil, keyEquivalent: ""); head.isEnabled = false; m.addItem(head)
        if let t = dir?.read("guard-trip.json", as: GuardTrip.self), t.refused > 0 {
            // two different answers: bring the files back (recommended, first) or let the deletion go through (asks again, with the number)
            let x = GuardTexts.current(count: t.refused)
            let w = NSMenuItem(title: x.notice, action: nil, keyEquivalent: ""); w.isEnabled = false; m.addItem(w)
            let r = NSMenuItem(title: x.restore, action: #selector(restoreFiles), keyEquivalent: ""); r.target = self
            r.image = NSImage(systemSymbolName: "arrow.uturn.backward.circle.fill", accessibilityDescription: x.restore); m.addItem(r)
            let a = NSMenuItem(title: x.allow, action: #selector(allowDeletions), keyEquivalent: ""); a.target = self; m.addItem(a)
        }
        m.addItem(.separator())
        let mt = MenuTexts.current()
        for (title, sel) in [(mt.connect, #selector(connect)), (mt.showSpaces, #selector(addDomains)), (mt.removeSpaces, #selector(removeDomains))] {
            let i = NSMenuItem(title: title, action: sel, keyEquivalent: ""); i.target = self; m.addItem(i)
        }
        addKnownFoldersMenu(m)
        let login = NSMenuItem(title: mt.openAtLogin, action: #selector(toggleLogin), keyEquivalent: ""); login.target = self
        login.state = SMAppService.mainApp.status == .enabled ? .on : .off; m.addItem(login)
        m.addItem(.separator())
        let q = NSMenuItem(title: mt.quit, action: #selector(quit), keyEquivalent: "q"); q.target = self; m.addItem(q)
        item.menu = m
    }

    var isConnected: Bool { state == .connected }
    @objc func quit() { NSApp.terminate(nil) }
    @objc func toggleLogin() { toggleLoginItem(); rebuildMenu() }
    /// "Allow the deletion": asks once more, with the number, because it cannot be taken back from the Finder. "Do not allow" is the default button.
    @objc func allowDeletions() {
        if knownFoldersStatus()?.state == .releasing { return }   // held deletes must not go through while leaving (use "Restore")
        guard let t = dir?.read("guard-trip.json", as: GuardTrip.self) else { return }
        let x = GuardTexts.current(count: t.refused)
        NSApp.activate(ignoringOtherApps: true)
        let a = NSAlert()
        a.alertStyle = .warning
        a.messageText = x.confirmTitle; a.informativeText = x.confirmBody
        a.addButton(withTitle: x.confirmCancel); a.addButton(withTitle: x.confirmAllow)   // the first button is the default
        guard a.runModal() == .alertSecondButtonReturn else { return }
        allowPending(); rebuildMenu()
    }
    /// "Restore the files": the server still has everything (nothing was sent), the Mac lost the items. See `restoreStopped`.
    @objc func restoreFiles() {
        let x = GuardTexts.current(count: dir?.read("guard-trip.json", as: GuardTrip.self)?.refused ?? 0)
        restoreStopped { ok in
            DispatchQueue.main.async {
                NSApp.activate(ignoringOtherApps: true)
                let a = NSAlert()
                a.messageText = ok ? x.restoredTitle : x.restoreFailedTitle
                a.informativeText = ok ? x.restoredBody : x.restoreFailedBody
                a.runModal(); self.rebuildMenu()
            }
        }
    }
    @objc func addDomains() { let b = backend; DispatchQueue.global().async { registerDomains(b) { n in DispatchQueue.main.async { self.names = n; self.writeStatus() } } } }
    @objc func removeDomains() { DispatchQueue.global().async { removeAllDomains(); DispatchQueue.main.async { self.names = []; self.writeStatus() } } }

    /// Onboarding: the server address and a device token (made in the ERI Files web app, "Devices"). The token field hides what is typed.
    @objc func connect() {
        NSApp.activate(ignoringOtherApps: true)
        let a = NSAlert()
        a.messageText = "Connect to ERI Files"
        a.informativeText = "Server address and a device token from the web app (Devices)."
        let server = NSTextField(frame: NSRect(x: 0, y: 30, width: 320, height: 24)); server.placeholderString = "https://files.example.org"
        let token = NSSecureTextField(frame: NSRect(x: 0, y: 0, width: 320, height: 24)); token.placeholderString = "device token"
        let box = NSView(frame: NSRect(x: 0, y: 0, width: 320, height: 56)); box.addSubview(server); box.addSubview(token)
        a.accessoryView = box
        a.addButton(withTitle: "Connect"); a.addButton(withTitle: "Cancel")
        guard a.runModal() == .alertFirstButtonReturn else { return }
        let r = connectTo(server: server.stringValue.trimmingCharacters(in: .whitespaces), token: token.stringValue.trimmingCharacters(in: .whitespacesAndNewlines))
        if let err = r {
            let e = NSAlert(); e.messageText = "Could not connect"; e.informativeText = err; e.runModal()
        } else { startPolling(); addDomains() }
    }
}

/// Check the address and the token with one request, then keep them. The message never contains the token.
func connectTo(server: String, token: String) -> String? {
    var s = SharedSettings(server: server)
    s.knownFolders = Connection.stateDir()?.read("settings.json", as: SharedSettings.self)?.knownFolders   // a new sign-in keeps the switch as it was
    let cfg = s.config(token: token, space: "")
    if let why = cfg.refusal() { return why }
    guard let b = try? HTTPBackend(cfg) else { return "the address is not usable" }
    do {
        let heads = try b.heads()
        if heads.isEmpty { return "this device has no space" }
    } catch let e as BackendErrorCode {
        return e == .unauthorized ? "the server did not accept this token" : "the server did not answer (\(e.rawValue))"
    } catch { return "the server did not answer" }
    do { try Connection.save(settings: s, token: token) } catch { return "could not store the token in the keychain" }
    return nil
}

func registerDomains(_ backend: HTTPBackend?, then: @escaping ([String]) -> Void) {
    guard let b = backend ?? (Connection.load(domain: "").flatMap { try? HTTPBackend($0.config) }), let heads = try? b.heads() else { then([]); return }
    // Desktop and Documents (section 14): only the chosen personal space advertises them, and only with the switch on or a claim recorded
    let kf = knownFoldersDomain(options: knownFoldersOptions(), status: knownFoldersStatus(), spaces: heads.map { SpaceCandidate(name: $0.name, kind: $0.kind, role: $0.role) })
    for h in heads {
        let d = domainFor(h.name)
        if #available(macOS 15.0, *), h.name == kf { d.supportedKnownFolders = [.desktop, .documents] }
        wait { done in NSFileProviderManager.add(d) { e in print("add \(h.name) -> \(e.map { "ERROR \(($0 as NSError).code)" } ?? "ok")"); done() } }
    }
    then(heads.map(\.name))
}

func removeAllDomains() {
    wait { done in
        NSFileProviderManager.getDomainsWithCompletionHandler { ds, _ in
            let g = DispatchGroup()
            for d in ds { g.enter(); NSFileProviderManager.remove(d, mode: .removeAll) { _, e in print("remove \(d.identifier.rawValue) -> \(e.map { "ERROR \(($0 as NSError).code)" } ?? "ok")"); g.leave() } }
            g.notify(queue: .global()) { done() }
        }
    }
}

/// Tell every domain that an error it is holding items for is resolved: the system retries them now instead of on its own schedule.
func resolveAll(_ error: NSFileProviderError) {
    NSFileProviderManager.getDomainsWithCompletionHandler { ds, _ in
        for d in ds { NSFileProviderManager(for: d)?.signalErrorResolved(error) { _ in } }
    }
}

func allowPending() {
    guard let dir = Connection.stateDir() else { return }
    GuardAnswers.allow(dir)
    // the stopped deletions are retried by the system on its own schedule (minutes); say the error is resolved so that it retries now
    wait { done in
        NSFileProviderManager.getDomainsWithCompletionHandler { ds, _ in
            for d in ds { NSFileProviderManager(for: d)?.signalErrorResolved(NSFileProviderError(.cannotSynchronize)) { _ in } }
            done()
        }
    }
}

/// "Restore the files" after the guard stopped deletions (docs/dev/eri-files-finder.md section 12.3). The server never received the deletes, so
/// it still holds every item; the Mac lost them and the system keeps a pending delete for each.
///   1. the answer goes to the state folder FIRST (`guard-restore.json`, the trip file removed): from then on the extension answers the system's
///      retry of each stopped delete with `deletionRejected`, and lifts the guard's latch for later, deliberate deletes;
///   2. `signalErrorResolved(.cannotSynchronize)`: the system retries the pending deletes NOW, gets the explicit rejection for each, and puts the
///      item back on the disk (verified on a Mac: 15 of 15 back in about a second, with their content).
/// NEVER `reimportItems` (root or folder): the system drops its database and the files never downloaded come back as 0-byte conflict copies on the
/// server (seen on a Mac), and a folder that went through it stays empty.
/// `done(true)` once the signal went to the space's domain (every domain when the trip did not say which).
func restoreStopped(done finish: @escaping (Bool) -> Void) {
    guard let dir = Connection.stateDir() else { finish(false); return }
    let trip = dir.read("guard-trip.json", as: GuardTrip.self)
    GuardAnswers.restore(dir, space: trip?.space ?? "")
    NSFileProviderManager.getDomainsWithCompletionHandler { ds, _ in
        let targets = ds.filter { trip == nil || $0.identifier.rawValue == trip!.space }
        guard !targets.isEmpty else { finish(false); return }
        let g = DispatchGroup()
        let lock = NSLock(); var ok = true
        for d in targets {
            guard let m = NSFileProviderManager(for: d) else { lock.lock(); ok = false; lock.unlock(); continue }
            g.enter()
            m.signalErrorResolved(NSFileProviderError(.cannotSynchronize)) { e in
                if let e { print("resolve \(d.identifier.rawValue) -> ERROR \((e as NSError).code)"); lock.lock(); ok = false; lock.unlock() }
                g.leave()
            }
        }
        g.notify(queue: .global()) { finish(ok) }
    }
}

func toggleLoginItem() {
    do { if SMAppService.mainApp.status == .enabled { try SMAppService.mainApp.unregister() } else { try SMAppService.mainApp.register() } }
    catch { print("login item: \((error as NSError).code)") }
}

// MARK: Desktop and Documents (docs/dev/eri-files-finder.md section 14)
//
// Offered only when `known_folders.enabled` is true in settings.json (OFF by default). `claimKnownFolders` is called ONLY from the person's click
// on the confirm button of the dialog below, never from the command line or a timer. UNVERIFIED Swift spellings of the macOS 15 API: compile on the
// Mac first (section 14.10, step 1).

/// The real home folder (the sandbox's `NSHomeDirectory()` is the container).
func realHome() -> String {
    guard let pw = getpwuid(getuid()), let h = pw.pointee.pw_dir else { return NSHomeDirectory() }
    return String(cString: h)
}

func knownFoldersOptions() -> KnownFoldersOptions {
    KnownFoldersOptions.from(settingsJSON: Connection.settingsFileURL().flatMap { try? Data(contentsOf: $0) })
}
func knownFoldersStatus() -> KnownFoldersStatus? { Connection.stateDir()?.read(KnownFoldersStatus.fileName, as: KnownFoldersStatus.self) }
func writeKnownFoldersStatus(_ s: KnownFoldersStatus) { Connection.stateDir()?.write(KnownFoldersStatus.fileName, s) }
func uiLang() -> UILang { UILang.from(Locale.preferredLanguages) }

/// A file that is there, missing, or that the sandbox does not let us see (the last one makes a check `unknown`, never `pass`).
enum Peek { case data(Data), missing, denied }
func peek(_ path: String) -> Peek {
    var st = stat()
    if lstat(path, &st) != 0 { return errno == ENOENT ? .missing : .denied }
    guard let d = FileManager.default.contents(atPath: path) else { return .denied }
    return .data(d)
}

/// SF_DATALESS: a placeholder whose bytes are not on this Mac (any provider).
let sfDataless: UInt32 = 0x40000000
func isDataless(_ path: String) -> Bool? { var st = stat(); return lstat(path, &st) == 0 ? (st.st_flags & sfDataless) != 0 : nil }

/// Count what Desktop and Documents hold, with the section 14.6 policy for each entry. nil: a folder could not be read.
func knownFoldersInventory(home: String) -> KnownFoldersInventory? {
    var inv = KnownFoldersInventory()
    let keys: [URLResourceKey] = [.isPackageKey, .isSymbolicLinkKey, .isAliasFileKey, .isDirectoryKey, .fileSizeKey]
    for f in KnownFolder.allCases {
        let root = URL(fileURLWithPath: home).appendingPathComponent(f.rawValue, isDirectory: true)
        var failed = false
        guard let e = FileManager.default.enumerator(at: root, includingPropertiesForKeys: keys, options: [.skipsPackageDescendants],
                                                     errorHandler: { _, _ in failed = true; return false }) else { return nil }
        for case let u as URL in e {
            let v = try? u.resourceValues(forKeys: Set(keys))
            let isDir = v?.isDirectory ?? false, isPkg = v?.isPackage ?? false
            if isDir && !isPkg { continue }   // plain folders: their content is counted
            inv.add(entryPolicy(name: u.lastPathComponent, isPackage: isPkg, isSymlink: v?.isSymbolicLink ?? false, isAlias: v?.isAliasFile ?? false,
                                isDataless: isDataless(u.path) ?? false), size: Int64(v?.fileSize ?? 0))
        }
        if failed { return nil }
    }
    return inv
}

func combine(_ cs: [Check]) -> Check { cs.contains(.fail) ? .fail : (cs.contains(.unknown) ? .unknown : .pass) }

/// Everything the checks need, gathered off the main thread. `state`: the poller's link state.
func gatherKnownFoldersFacts(connected: Bool) -> (facts: KnownFoldersFacts, places: [KnownFolder: KnownFolderPlace], inventory: KnownFoldersInventory?, space: String?) {
    let opts = knownFoldersOptions(), status = knownFoldersStatus(), home = realHome()
    let desktop = home + "/Desktop", documents = home + "/Documents"
    var heads: [SpaceHead] = []
    if let b = Connection.load(domain: "").flatMap({ try? HTTPBackend($0.config) }) { heads = (try? b.heads()) ?? [] }
    let choice = choosePersonalSpace(heads.map { SpaceCandidate(name: $0.name, kind: $0.kind, role: $0.role) })
    var places: [KnownFolder: KnownFolderPlace] = [:], space: String?
    if case let .chosen(name) = choice, let b = Connection.load(domain: name).flatMap({ try? HTTPBackend($0.config) }) {
        space = name; places = (try? knownFolderPlaces(b)) ?? [:]
    }
    let fm = FileManager.default
    func resolved(_ p: String) -> String? { fm.fileExists(atPath: p) ? URL(fileURLWithPath: p).resolvingSymlinksInPath().path : nil }
    func isLink(_ p: String) -> Bool? { (try? fm.attributesOfItem(atPath: p)[.type] as? FileAttributeType).map { $0 == .typeSymbolicLink } }
    let rd = resolved(desktop), rdoc = resolved(documents)
    let sameParent: Check = (rd == nil || rdoc == nil) ? .unknown
        : ((rd! as NSString).deletingLastPathComponent == (rdoc! as NSString).deletingLastPathComponent ? .pass : .fail)
    // the volume of the domain: its user-visible folder
    var domainURL: URL?
    if let name = space {
        wait { done in NSFileProviderManager(for: domainFor(name))?.getUserVisibleURL(for: .rootContainer) { u, _ in domainURL = u; done() } ?? done() }
    }
    func vol(_ u: URL?) -> NSObject? { (try? u?.resourceValues(forKeys: [.volumeIdentifierKey]))?.volumeIdentifier as? NSObject }
    let vd = vol(URL(fileURLWithPath: desktop)), vdoc = vol(URL(fileURLWithPath: documents)), vdom = vol(domainURL)
    let sameVolume: Check = (vd == nil || vdoc == nil || vdom == nil) ? .unknown : ((vd!.isEqual(vdoc) && vd!.isEqual(vdom)) ? .pass : .fail)
    let other = combine([ordinaryFolderCheck(resolved: rd, isSymlink: isLink(desktop), home: home),
                         ordinaryFolderCheck(resolved: rdoc, isSymlink: isLink(documents), home: home)])
    // the system's own cloud option for Desktop and Documents: a heuristic (section 14.4), to be confirmed on the Mac
    let cloudRoot = home + "/Library/Mobile Documents/com~apple~CloudDocs"
    func there(_ p: String) -> Check { var st = stat(); return lstat(p, &st) == 0 ? .fail : (errno == ENOENT ? .pass : .unknown) }
    let cloud = combine([there(cloudRoot + "/Desktop"), there(cloudRoot + "/Documents")])   // a folder there: fail; not allowed to look: unknown
    let agentsDir = home + "/Library/LaunchAgents"
    var plists: [Data]? = []
    if let names = try? fm.contentsOfDirectory(atPath: agentsDir) {
        for n in names where n.hasSuffix(".plist") {
            if case let .data(d) = peek(agentsDir + "/" + n) { plists?.append(d) } else { plists = nil; break }
        }
    } else if case .missing = peek(agentsDir) { plists = [] } else { plists = nil }
    let foldersJSON = home + "/Library/Application Support/ERI Files/folders.json"
    let synced: Check
    switch peek(foldersJSON) {
    case .missing: synced = .pass
    case .denied: synced = .unknown
    case let .data(d): synced = syncedFolderCheck(synced: syncedFolders(fromFoldersJSON: d), desktop: desktop, documents: documents)
    }
    let inv = knownFoldersInventory(home: home)
    let trip = Connection.stateDir()?.read("guard-trip.json", as: GuardTrip.self)
    let facts = KnownFoldersFacts(featureEnabled: opts.enabled, macOSMajor: ProcessInfo.processInfo.operatingSystemVersion.majorVersion,
                                  connected: connected, space: choice, place: places, sameParent: sameParent, sameVolume: sameVolume,
                                  noOtherProvider: other, systemCloudOff: cloud,
                                  noOtherAgent: agentCheck(plists: plists, home: home, extraLabels: opts.conflictingAgentLabels),
                                  noSyncedFolder: synced, datalessFiles: inv?.datalessCount, deletionsStopped: (trip?.refused ?? 0) > 0, status: status)
    return (facts, places, inv, space)
}

/// A dialog from the portable model: CANCEL is added first, so it is the default (Return) button; the confirm button is never the default.
func runChoice(_ d: ChoiceDialog) -> Bool {
    NSApp.activate(ignoringOtherApps: true)
    let a = NSAlert()
    a.messageText = d.title; a.informativeText = d.body; a.alertStyle = .warning
    let cancel = a.addButton(withTitle: d.cancel); cancel.keyEquivalent = "\r"
    let ok = a.addButton(withTitle: d.confirm); ok.keyEquivalent = ""
    return a.runModal() == .alertSecondButtonReturn
}

func tell(_ title: String, _ lines: [String]) {
    NSApp.activate(ignoringOtherApps: true)
    let a = NSAlert(); a.messageText = title; a.informativeText = lines.joined(separator: "\n"); a.runModal()
}

extension Agent {
    func addKnownFoldersMenu(_ m: NSMenu) {
        let l = uiLang(), st = knownFoldersStatus()
        if let line = KnownFoldersText.status(st, l) { let i = NSMenuItem(title: line, action: nil, keyEquivalent: ""); i.isEnabled = false; m.addItem(i) }
        if let s = st, s.state == .releasing {
            // while leaving, "allow" would send the held deletes and empty the Desktop of every Mac: not offered (the guard's restore is)
            for i in m.items where i.action == #selector(allowDeletions) { m.removeItem(i) }
            let w = NSMenuItem(title: KnownFoldersText.heldWhileLeaving(l), action: nil, keyEquivalent: ""); w.isEnabled = false; m.addItem(w)
            if s.releasedAt != nil {
                let f = NSMenuItem(title: KnownFoldersText.menuFinish(l), action: #selector(finishKnownFolders), keyEquivalent: ""); f.target = self; m.addItem(f)
            } else if s.error != nil {   // the release failed: try again (the deletes stay held meanwhile)
                let i = NSMenuItem(title: KnownFoldersText.menuStop(l), action: #selector(stopKnownFolders), keyEquivalent: ""); i.target = self; m.addItem(i)
            }
        } else if let s = st, s.state == .on || s.state == .claiming {
            let i = NSMenuItem(title: KnownFoldersText.menuStop(l), action: #selector(stopKnownFolders), keyEquivalent: ""); i.target = self; m.addItem(i)
        } else if knownFoldersOptions().enabled {
            let i = NSMenuItem(title: KnownFoldersText.menuUse(l), action: #selector(useKnownFolders), keyEquivalent: ""); i.target = self; m.addItem(i)
        }
    }

    /// "Use Desktop and Documents in ERI Files...": checks, then the dialog (Cancel is the default), then the claim from the person's click.
    @objc func useKnownFolders() {
        let connected = isConnected
        DispatchQueue.global().async {
            let g = gatherKnownFoldersFacts(connected: connected)
            DispatchQueue.main.async { self.askAndClaim(g.facts, g.places, g.inventory, g.space) }
        }
    }

    func askAndClaim(_ facts: KnownFoldersFacts, _ places: [KnownFolder: KnownFolderPlace], _ inv: KnownFoldersInventory?, _ space: String?) {
        let l = uiLang()
        let blockers = knownFoldersBlockers(facts)
        guard blockers.isEmpty, let space, let inv else { tell(KnownFoldersText.blockedTitle(l), blockers.map { KnownFoldersText.blocker($0, l) }); return }
        let keep = knownFoldersOptions().keepDownloaded
        guard runChoice(KnownFoldersText.claimDialog(space: space, inventory: inv, isFirstMac: isFirstMac(places), keepDownloaded: keep, l)) else { return }
        guard #available(macOS 15.0, *) else { return }
        // the record FIRST: the extension answers the system's location request only for a domain that is claiming
        writeKnownFoldersStatus(KnownFoldersStatus(state: .claiming, domain: space, keepDownloaded: keep))
        let d = domainFor(space); d.supportedKnownFolders = [.desktop, .documents]
        NSFileProviderManager.add(d) { _ in   // the same identifier again: updates the domain (UNVERIFIED that the new property is taken, section 14.10)
            guard let m = NSFileProviderManager(for: d), let locs = try? knownFolderLocations(places) else {
                writeKnownFoldersStatus(KnownFoldersStatus(state: .failed, domain: space, keepDownloaded: keep, error: "no_locations")); return
            }
            m.claimKnownFolders(locs, localizedReason: KnownFoldersText.reason(l)) { e in
                // the system asks the person for consent: a refusal is "cancelled by the person", not a failure
                let cancelled = (e as NSError?).map { $0.domain == NSCocoaErrorDomain && $0.code == NSUserCancelledError } ?? false
                writeKnownFoldersStatus(KnownFoldersStatus(state: e == nil ? .on : (cancelled ? .off : .failed), domain: space, keepDownloaded: keep,
                                                           error: (e == nil || cancelled) ? nil : e.map { "\(($0 as NSError).domain):\(($0 as NSError).code)" }))
                DispatchQueue.main.async { self.rebuildMenu() }
            }
        }
    }

    /// "Stop using...": files not on this Mac are downloaded first; then `releaseKnownFolders`. Deletes stay HELD afterwards until "Finish".
    @objc func stopKnownFolders() {
        guard let s = knownFoldersStatus() else { return }
        DispatchQueue.global().async {   // the scan walks all of Documents: never on the main thread
            let home = realHome()
            var placeholders: [URL] = []
            for f in KnownFolder.allCases {
                let e = FileManager.default.enumerator(at: URL(fileURLWithPath: home).appendingPathComponent(f.rawValue), includingPropertiesForKeys: nil, options: [.skipsPackageDescendants])
                while let u = e?.nextObject() as? URL { if isDataless(u.path) == true { placeholders.append(u) } }
            }
            DispatchQueue.main.async { self.askAndRelease(s, placeholders) }
        }
    }

    func askAndRelease(_ s: KnownFoldersStatus, _ placeholders: [URL]) {
        let l = uiLang()
        guard runChoice(KnownFoldersText.releaseDialog(placeholders: placeholders.count, l)) else { return }
        if !placeholders.isEmpty {
            guard let m = NSFileProviderManager(for: domainFor(s.domain)) else { return }
            for u in placeholders {
                NSFileProviderManager.getIdentifierForUserVisibleFile(at: u) { id, _, _ in if let id { m.requestDownloadForItem(withIdentifier: id, requestedRange: NSRange(location: NSNotFound, length: 0)) { _ in } } }
            }
            tell(KnownFoldersText.menuStop(l), [KnownFoldersText.downloadFirst(l, count: placeholders.count)])
            return
        }
        guard #available(macOS 15.0, *), let m = NSFileProviderManager(for: domainFor(s.domain)) else { return }
        var r = s; r.state = .releasing; r.since = Date().timeIntervalSince1970; r.error = nil
        writeKnownFoldersStatus(r)
        m.releaseKnownFolders([.desktop, .documents], localizedReason: KnownFoldersText.reason(l)) { e in
            var done = r
            if let e { done.error = "\((e as NSError).domain):\((e as NSError).code)" } else { done.releasedAt = Date().timeIntervalSince1970 }
            writeKnownFoldersStatus(done)
            DispatchQueue.main.async { self.rebuildMenu() }
        }
    }

    /// "Finish": the folders are back on the Mac; deletes in the domain go the usual way again (the mass-delete guard still counts them).
    @objc func finishKnownFolders() {
        guard var s = knownFoldersStatus(), s.releasedAt != nil else { return }
        s.state = .off; writeKnownFoldersStatus(s); rebuildMenu()
    }
}

@available(macOS 15.0, *)
func knownFolderLocations(_ places: [KnownFolder: KnownFolderPlace]) throws -> NSFileProviderKnownFolderLocations {
    func loc(_ p: KnownFolderPlace?) throws -> NSFileProviderKnownFolderLocations.Location {
        switch p {
        case let .existing(id)?: return NSFileProviderKnownFolderLocations.Location(existingItemIdentifier: NSFileProviderItemIdentifier(id))
        case let .create(name)?: return NSFileProviderKnownFolderLocations.Location(parentItemIdentifier: .rootContainer, filename: name)
        default: throw BackendErrorCode.nameExists
        }
    }
    let l = NSFileProviderKnownFolderLocations()
    l.desktopLocation = try loc(places[.desktop]); l.documentsLocation = try loc(places[.documents])
    return l
}

// MARK: entry point

setlinebuf(stdout)
let args = Array(CommandLine.arguments.dropFirst())
switch args.first ?? "agent" {
case "agent":
    let app = NSApplication.shared
    app.setActivationPolicy(.accessory)
    let agent = Agent()
    app.delegate = agent
    app.run()
case "status":
    if let d = Connection.stateDir(), let data = try? Data(contentsOf: d.url.appendingPathComponent("host-status.json")) { print(String(decoding: data, as: UTF8.self)) } else { print("{\"state\":\"agent not running\"}") }
case "add": registerDomains(nil) { print("domains: \($0.joined(separator: ", "))") }
case "list":
    wait { done in NSFileProviderManager.getDomainsWithCompletionHandler { ds, _ in for d in ds { print("domain id=\(d.identifier.rawValue) userEnabled=\(d.userEnabled) disconnected=\(d.isDisconnected)") }; done() } }
case "remove": removeAllDomains()
case "id":      // the item id behind a path in a domain
    wait { done in NSFileProviderManager.getIdentifierForUserVisibleFile(at: URL(fileURLWithPath: args[1])) { id, d, _ in print("id=\(id?.rawValue ?? "nil") domain=\(d?.rawValue ?? "nil")"); done() } }
case "evict":
    wait { done in NSFileProviderManager.getDomainsWithCompletionHandler { ds, _ in
        if let d = ds.first, let m = NSFileProviderManager(for: d) { m.evictItem(identifier: NSFileProviderItemIdentifier(rawValue: args[1])) { e in print("evict \(e == nil ? "ok" : "error \((e! as NSError).code)")"); done() } } else { done() } } }
case "signal":
    wait { done in NSFileProviderManager.getDomainsWithCompletionHandler { ds, _ in for d in ds { NSFileProviderManager(for: d)?.signalEnumerator(for: .workingSet) { e in print("signal \(d.identifier.rawValue) \(e == nil ? "ok" : "error")") } }; done() } }
case "known-folders":   // READ-ONLY: what the checks of section 14.4 say. There is no command that claims: only the menu's dialog does.
    let g = gatherKnownFoldersFacts(connected: (Connection.stateDir()?.read("host-status.json", as: HostStatus.self)?.state ?? "") == LinkState.connected.label)
    let codes = knownFoldersBlockers(g.facts).map { "\($0.code.rawValue)\($0.unknown ? "?" : "")" }
    print("{\"blockers\":[\(codes.map { "\"\($0)\"" }.joined(separator: ","))],\"space\":\"\(g.space ?? "")\",\"files\":\(g.inventory?.files ?? -1),\"status\":\"\(knownFoldersStatus()?.state.rawValue ?? "off")\"}")
case "allow-deletions":
    if knownFoldersStatus()?.state == .releasing { print("not offered while Desktop and Documents are being released: use restore-deletions") }
    else { allowPending(); print("deletions allowed for 10 minutes") }
case "restore-deletions": wait { done in restoreStopped { print($0 ? "restore asked for every stopped item" : "restore failed"); done() } }
case "login-item":
    switch args.dropFirst().first ?? "status" {
    case "on": try? SMAppService.mainApp.register()
    case "off": try? SMAppService.mainApp.unregister()
    default: break
    }
    print("login item: \(loginItemLabel())")
case "connect":
    let token = (readLine(strippingNewline: true) ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
    print(connectTo(server: args.count > 1 ? args[1] : "", token: token) ?? "connected")
case "keychain-selftest":
    // the keychain logic (add, read, replace, delete) on a keychain file of its own: a random password that stays in the given folder
    let folder = URL(fileURLWithPath: args.count > 1 ? args[1] : ".")
    try? FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
    let pwFile = folder.appendingPathComponent("kc.pw")
    var pw = (try? String(contentsOf: pwFile, encoding: .utf8)) ?? ""
    if pw.isEmpty { pw = (0..<4).map { _ in UUID().uuidString }.joined(); try? pw.write(to: pwFile, atomically: true, encoding: .utf8); try? FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: pwFile.path) }
    let store = KeychainTokenStore(.file(path: folder.appendingPathComponent("test.keychain").path, password: pw))
    func step(_ n: String, _ ok: Bool) { print("\(ok ? "PASS" : "FAIL") \(n)") }
    do {
        try? store.delete()
        step("empty keychain reads nothing", (try store.read()) == nil)
        try store.write("test-token-one"); step("write then read", (try store.read()) == "test-token-one")
        try store.write("test-token-two"); step("rotate replaces", (try store.read()) == "test-token-two")
        try store.delete(); step("delete", (try store.read()) == nil)
        try store.write("test-token-three"); step("write after delete", (try store.read()) == "test-token-three")
        try store.delete()
    } catch { print("FAIL keychain error \(error)") }
default: print("unknown command")
}
