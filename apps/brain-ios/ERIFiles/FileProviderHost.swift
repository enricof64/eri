// SPDX-License-Identifier: MPL-2.0
// The host side of the "ERI Files" locations in the iOS Files app (docs/dev/eri-files-ios-provider.md section 4). The extension itself is
// the Mac one (apps/eri-finder/Sources/ERIFilesProvider), built for iOS by generate-xcodeproj.rb.
//
// iOS runs no app in the background for us, so there is NO poller here (the Mac host polls every 5 s). Instead, one round each time the
// app starts or comes back to the front:
//   1. ask Kotlin for the active profile's login (`FileProviderHooksKt.fileProviderLogin`);
//   2. store what the extension needs: the settings in the App Group, the token in the shared Keychain group (`Connection.save`);
//   3. one request (`GET /v1/files/spaces`), then register the missing domains (one per space) and signal the spaces whose head moved;
//   4. tell the system that errors it is holding (offline, signed out) are resolved, so it retries now.
// A sign-out removes the domains (on iOS that deletes their local copies, which is what signing out promises). Nothing else removes one.
import FileProvider
import Foundation
import UIKit
import ERIFilesCore   // not ERIFilesShared: the Kotlin framework exports types of the same names (ERIFilesApp.swift hands the login over)

enum FileProviderHost {
    private static let queue = DispatchQueue(label: "eri.files.provider-host")
    private static let lock = NSLock()
    private static var locationsKnown = false   // guarded by `lock`: the last round left at least one location registered

    /// `true` after a signed-in round that found the locations registered (the app then tells the person where to switch them on).
    static var hasLocations: Bool { lock.lock(); defer { lock.unlock() }; return locationsKnown }
    private static func setLocations(_ v: Bool) { lock.lock(); locationsKnown = v; lock.unlock() }
    private static var latest: (json: String, model: String)?   // guarded by `lock`: the newest login not yet looked at

    /// One round with the login the app handed over (`FileProviderHooksKt.fileProviderLogin`). Safe to call often: rounds run one after
    /// the other on a serial queue, and only the NEWEST login waiting is looked at (an older one that nobody ran is replaced, never the
    /// other way round: a sign-out must not be lost behind a round that started earlier). A round that finds nothing new does one request.
    @MainActor static func refresh(loginJSON json: String, then done: (() -> Void)? = nil) {
        let model = UIDevice.current.model   // main thread only
        lock.lock(); latest = (json, model); lock.unlock()
        queue.async {
            lock.lock(); let job = latest; latest = nil; lock.unlock()
            if let job { round(ProviderLogin.parse(job.json), model: job.model) }
            done?()
        }
    }

    private static func round(_ login: ProviderLogin, model: String) {
        guard let dir = Connection.stateDir() else { return }   // unsigned build: no App Group, the extension cannot work, nothing to do
        switch login {
        case .unknown: return
        case .signedOut:
            // at once, from the app's own sign-out (not at the next return to the front): no location of someone who left, no token, no settings
            Connection.forget()   // the token in the shared keychain and settings.json
            let plan = planSignOut(registered: Set(domains().map { $0.identifier.rawValue }), stateFiles: dir.names())
            for n in plan.removeFiles { dir.remove(n) }   // remembered heads, guard files, roles
            removeAllDomains()
            setLocations(false)
            return
        case .signedIn:
            let old = dir.read("settings.json", as: SharedSettings.self)
            guard let stored = login.settings(deviceName: conflictDeviceLabel(model: model), keeping: old) else { return }
            // another server or another way in: every space is looked at once (the remembered heads belong to the old one)
            let changed = old?.server != stored.settings.server || old?.sessionURL != stored.settings.sessionURL
            do { try Connection.save(settings: stored.settings, token: stored.token) } catch { return }
            guard let loaded = Connection.load(domain: ""), let backend = try? HTTPBackend(loaded.config),
                  let heads = try? backend.heads() else { return }   // offline or refused: the domains stay as they are
            let registered = Set(domains().map { $0.identifier.rawValue })
            let last = dir.read("ios-heads.json", as: RememberedHeads.self)?.heads
            let plan = planHostRound(registered: registered, heads: heads, last: changed ? nil : last)
            for name in plan.add { add(name) }
            for name in plan.signal { NSFileProviderManager(for: domain(name))?.signalEnumerator(for: .workingSet) { _ in } }
            setLocations(!registered.isEmpty || !plan.add.isEmpty)
            dir.write("ios-heads.json", RememberedHeads(heads: plan.heads))
            // the server answered with this login: whatever the system is holding as offline or signed out can go again
            resolveAll(.serverUnreachable)
            resolveAll(.notAuthenticated)
        }
    }

    static func domain(_ name: String) -> NSFileProviderDomain {
        NSFileProviderDomain(identifier: NSFileProviderDomainIdentifier(rawValue: name), displayName: name)
    }

    private static func wait(_ body: (@escaping () -> Void) -> Void) {
        let s = DispatchSemaphore(value: 0); body { s.signal() }; _ = s.wait(timeout: .now() + 30)
    }

    private static func domains() -> [NSFileProviderDomain] {
        var out: [NSFileProviderDomain] = []
        wait { done in NSFileProviderManager.getDomainsWithCompletionHandler { ds, _ in out = ds; done() } }
        return out
    }

    private static func add(_ name: String) {
        wait { done in NSFileProviderManager.add(domain(name)) { _ in done() } }
    }

    private static func removeAllDomains() {
        for d in domains() { wait { done in NSFileProviderManager.remove(d) { _ in done() } } }
    }

    private static func resolveAll(_ code: NSFileProviderError.Code) {
        for d in domains() {
            let m = NSFileProviderManager(for: d)
            m?.signalErrorResolved(NSFileProviderError(code)) { _ in }
            // a screen that was left showing the error reloads now, not when the system next retries
            if code == .serverUnreachable { m?.signalEnumerator(for: .workingSet) { _ in }; m?.signalEnumerator(for: .rootContainer) { _ in } }
        }
    }

    // MARK: the delete guard

    /// The stopped deletions the extension recorded (`guard-trip.json`), if any: the app asks the person what to do.
    static func stoppedDeletions() -> Int {
        Connection.stateDir()?.read("guard-trip.json", as: GuardTrip.self)?.refused ?? 0
    }

    /// "Allow the deletion" (10 minutes): the extension lets the stopped deletes through and the system retries them now.
    static func allowStoppedDeletions() {
        queue.async {
            guard let dir = Connection.stateDir() else { return }
            GuardAnswers.allow(dir)
            resolveAll(.cannotSynchronize)
        }
    }

    /// "Restore the files": the server still has every item (nothing was sent). The extension rejects each stopped delete explicitly
    /// (`deletionRejected`) when the system retries it, and the system puts the item back. A copy of `restoreStopped` in
    /// apps/eri-finder/App/Host.swift. NEVER `reimportItems`: the system drops its database and files never downloaded come back as
    /// empty conflict copies. `done(true)` once the signal went to the space's domain (every domain when the trip did not say which).
    static func restoreStoppedDeletions(done finish: @escaping (Bool) -> Void) {
        queue.async {
            guard let dir = Connection.stateDir() else { finish(false); return }
            let trip = dir.read("guard-trip.json", as: GuardTrip.self)
            GuardAnswers.restore(dir, space: trip?.space ?? "")
            let targets = domains().filter { trip == nil || $0.identifier.rawValue == trip!.space }
            guard !targets.isEmpty else { finish(false); return }
            let group = DispatchGroup()
            let resultLock = NSLock()
            var ok = true
            for d in targets {
                guard let m = NSFileProviderManager(for: d) else { resultLock.lock(); ok = false; resultLock.unlock(); continue }
                group.enter()
                m.signalErrorResolved(NSFileProviderError(.cannotSynchronize)) { e in
                    if e != nil { resultLock.lock(); ok = false; resultLock.unlock() }
                    group.leave()
                }
            }
            group.notify(queue: .global()) { finish(ok) }
        }
    }
}
