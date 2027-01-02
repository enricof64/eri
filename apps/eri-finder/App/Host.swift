// SPDX-License-Identifier: MPL-2.0
// "ERI Files Finder": the host app (docs/dev/eri-files-finder.md section 12). A menu-bar agent (no Dock icon) that
//   * polls the server for as long as it runs (the File Provider extension is stopped when idle, so it cannot) and signals the domains,
//   * shows the state: connected / offline (with the next retry) / sign in again / waiting for the network,
//   * registers one domain per space, keeps the connection (server address in the App Group, token in the shared keychain),
//   * starts at login (`SMAppService`), and
//   * says when the extension stopped a mass deletion and lets the person restore the files (recommended) or allow the deletion.
// With arguments it is a command line instead (one command, then exit): `status`, `add`, `list`, `remove`, `signal`, `allow-deletions`, `restore-deletions`,
// `login-item on|off|status`, `connect <server>` (token on standard input), `keychain-selftest <dir>`. Apple only.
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
func domainFor(_ name: String, displayName: String? = nil) -> NSFileProviderDomain { NSFileProviderDomain(identifier: NSFileProviderDomainIdentifier(rawValue: name), displayName: displayName ?? name) }

/// One recorder for the host: the guard's notice files are cleared under its lock (`GuardRecorder.reset`).
let guardRecorder = GuardRecorder()

/// Run an async body from a plain thread and wait for it (the CLI commands and the menu actions run on plain threads). Never call it on the main thread.
final class Box<T>: @unchecked Sendable { var value: T?; init() {} }
func blocking<T: Sendable>(timeout: Double = 240, _ body: @escaping @Sendable () async -> T) -> T? {
    let s = DispatchSemaphore(value: 0), b = Box<T>()
    Task.detached { b.value = await body(); s.signal() }
    _ = s.wait(timeout: .now() + timeout)
    return b.value
}

/// The real system behind `DomainSequence`: every call is awaited through its completion handler.
struct AppleDomains: DomainSystem {
    func listed() async -> [String] {
        await withCheckedContinuation { c in NSFileProviderManager.getDomainsWithCompletionHandler { ds, _ in c.resume(returning: ds.map { $0.identifier.rawValue }) } }
    }
    func remove(_ id: String) async throws {
        let d: NSFileProviderDomain? = await withCheckedContinuation { c in
            NSFileProviderManager.getDomainsWithCompletionHandler { ds, _ in c.resume(returning: ds.first { $0.identifier.rawValue == id }) }
        }
        guard let d else { return }   // already gone
        try await withCheckedThrowingContinuation { (c: CheckedContinuation<Void, Error>) in
            NSFileProviderManager.remove(d, mode: .removeAll) { _, e in
                print("remove \(id) -> \(e.map { "ERROR \(($0 as NSError).code)" } ?? "ok")")
                if let e { c.resume(throwing: e) } else { c.resume() }
            }
        }
    }
    func add(_ id: String, displayName: String) async throws {
        try await withCheckedThrowingContinuation { (c: CheckedContinuation<Void, Error>) in
            NSFileProviderManager.add(domainFor(id, displayName: displayName)) { e in
                print("add \(id) -> \(e.map { "ERROR \(($0 as NSError).code)" } ?? "ok")")
                if let e { c.resume(throwing: e) } else { c.resume() }
            }
        }
    }
    func signalWorkingSet(_ id: String) async throws {
        guard let m = NSFileProviderManager(for: domainFor(id)) else { throw NSError(domain: "eri.files", code: 1) }
        try await withCheckedThrowingContinuation { (c: CheckedContinuation<Void, Error>) in
            m.signalEnumerator(for: .workingSet) { e in if let e { c.resume(throwing: e) } else { c.resume() } }
        }
    }
    func sleep(_ seconds: Double) async { try? await Task.sleep(nanoseconds: UInt64(seconds * 1_000_000_000)) }
}

func loginItemLabel() -> String {
    switch SMAppService.mainApp.status {
    case .enabled: return "enabled"
    case .requiresApproval: return "needs approval in System Settings"
    case .notRegistered: return "off"
    case .notFound: return "not found"
    @unknown default: return "unknown"
    }
}

final class Agent: NSObject, NSApplicationDelegate, NSMenuDelegate {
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
    private let menu = NSMenu()

    func applicationDidFinishLaunching(_ n: Notification) {
        // a background agent's timers are stretched by App Nap: ask not to be napped (the network stays the only cost)
        activity = ProcessInfo.processInfo.beginActivity(options: [.userInitiatedAllowingIdleSystemSleep], reason: "ERI Files poller")
        item = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        item.button?.image = NSImage(systemSymbolName: "externaldrive.badge.icloud", accessibilityDescription: "ERI Files")
        monitor.pathUpdateHandler = { [weak self] p in self?.poller?.setNetwork(up: p.status == .satisfied) }
        monitor.start(queue: DispatchQueue(label: "eri.files.path"))
        menu.delegate = self
        item.menu = menu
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

    /// The menu is filled from `MenuPlan` (its order is tested on Linux) and refreshed when it OPENS: the timer only runs every 30 s, so a guard trip
    /// a few seconds old was not there yet and the entries sat in other places. The notice block is always on top; the actions never move.
    func rebuildMenu() {
        let trip = dir?.read("guard-trip.json", as: GuardTrip.self)
        let plan = MenuPlan.build(state: state, refused: trip?.refused, loginOn: SMAppService.mainApp.status == .enabled,
                                  language: Locale.preferredLanguages.first ?? "en")
        menu.removeAllItems()
        for e in plan {
            switch e {
            case .separator: menu.addItem(.separator())
            case let .notice(t), let .state(t):
                let i = NSMenuItem(title: t, action: nil, keyEquivalent: ""); i.isEnabled = false; menu.addItem(i)
            case let .action(a, title, on):
                let sel: Selector
                switch a {
                case .restore: sel = #selector(restoreFiles)
                case .allow: sel = #selector(allowDeletions)
                case .connect: sel = #selector(connect)
                case .showSpaces: sel = #selector(addDomains)
                case .removeSpaces: sel = #selector(removeDomains)
                case .openAtLogin: sel = #selector(toggleLogin)
                case .quit: sel = #selector(quit)
                }
                let i = NSMenuItem(title: title, action: sel, keyEquivalent: a == .quit ? "q" : ""); i.target = self
                if a == .restore { i.image = NSImage(systemSymbolName: "arrow.uturn.backward.circle.fill", accessibilityDescription: title) }
                if a == .openAtLogin { i.state = on ? .on : .off }
                menu.addItem(i)
            }
        }
    }

    /// Opening the menu: read the newest state first (the trip file, the login item), write the status file, then show.
    func menuWillOpen(_ menu: NSMenu) { writeStatus(); rebuildMenu() }

    @objc func quit() { NSApp.terminate(nil) }
    @objc func toggleLogin() { toggleLoginItem(); rebuildMenu() }
    /// "Allow the deletion": asks once more, with the number, because it cannot be taken back from the Finder. "Do not allow" is the default button.
    @objc func allowDeletions() {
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
    @objc func addDomains() { let b = backend; DispatchQueue.global().async { registerDomains(b) { n in DispatchQueue.main.async { self.names = n; self.writeStatus(); self.rebuildMenu() } } } }
    @objc func removeDomains() { DispatchQueue.global().async { removeAllDomains(); DispatchQueue.main.async { self.names = []; self.writeStatus(); self.rebuildMenu() } } }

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
    let s = SharedSettings(server: server)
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

/// Put the spaces in, in the order of `DomainSequence.add`: a domain still being removed is awaited first, each add is awaited, then the working set is signalled.
/// What the guard had recorded is cleared (those files are about an earlier set of domains).
func registerDomains(_ backend: HTTPBackend?, then: @escaping ([String]) -> Void) {
    guard let b = backend ?? (Connection.load(domain: "").flatMap { try? HTTPBackend($0.config) }), let heads = try? b.heads() else { then([]); return }
    let plans = heads.map { (id: $0.name, name: $0.name) }
    let r = blocking { await DomainSequence(system: AppleDomains()).add(plans) }
    if let r, !r.ok { print("domains: problems \(r.problems.map { "\($0.step) \($0.id)" }.joined(separator: ", "))") }
    guardRecorder.reset(dir: Connection.stateDir())
    then(r?.added ?? [])
}

/// Take every domain out and return when the system no longer lists them (or after the wait, with the problem printed): a quick "Show spaces"
/// after this must not land on a domain that is still being torn down.
func removeAllDomains() {
    guardRecorder.reset(dir: Connection.stateDir())
    let r = blocking { await DomainSequence(system: AppleDomains()).remove() }
    if let r, !r.ok { print("domains: problems \(r.problems.map { "\($0.step) \($0.id)" }.joined(separator: ", "))") }
    guardRecorder.reset(dir: Connection.stateDir())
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
case "allow-deletions": allowPending(); print("deletions allowed for 10 minutes")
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
