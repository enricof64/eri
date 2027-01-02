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
    private static var running = false

    /// One round with the login the app handed over (`FileProviderHooksKt.fileProviderLogin`). Safe to call often: rounds never overlap
    /// (a call while one runs is dropped), and a round that finds nothing new does one request.
    @MainActor static func refresh(loginJSON json: String, then done: (() -> Void)? = nil) {
        let model = UIDevice.current.model   // main thread only
        queue.async {
            if running { done?(); return }
            running = true
            defer { running = false; done?() }
            round(ProviderLogin.parse(json), model: model)
        }
    }

    private static func round(_ login: ProviderLogin, model: String) {
        guard let dir = Connection.stateDir() else { return }   // unsigned build: no App Group, the extension cannot work, nothing to do
        switch login {
        case .unknown: return
        case .signedOut:
            Connection.forget()
            dir.remove("ios-heads.json")
            removeAllDomains()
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
        for d in domains() { NSFileProviderManager(for: d)?.signalErrorResolved(NSFileProviderError(code)) { _ in } }
    }

    // MARK: the delete guard

    /// The stopped deletions the extension recorded (`guard-trip.json`), if any: the app asks the person what to do.
    static func stoppedDeletions() -> Int {
        Connection.stateDir()?.read("guard-trip.json", as: GuardTrip.self)?.refused ?? 0
    }

    /// "Allow the deletion" (10 minutes): the extension lets the stopped deletes through and the system retries them now.
    /// "Restore the files" needs the extension's `deletionRejected` answer of the Finder work (docs/dev/eri-files-ios-provider.md section 6).
    static func allowStoppedDeletions() {
        queue.async {
            guard let dir = Connection.stateDir() else { return }
            dir.write("guard-allow.json", GuardAllow(until: Date().addingTimeInterval(600).timeIntervalSince1970))
            resolveAll(.cannotSynchronize)
        }
    }
}
