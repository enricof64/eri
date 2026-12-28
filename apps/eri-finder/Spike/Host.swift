// SPDX-License-Identifier: MPL-2.0
// SPIKE: the process that registers and removes the TEST domain. One source, two places: the main executable of the host app (started with
// `open`, which gives it a login session) and a helper executable nested in the app bundle (started from a shell). Output goes to stdout.
import Foundation
import FileProvider

let domainId = "eri-files-test"
let domainName = "ERI Files TEST"

func wait(_ body: (@escaping () -> Void) -> Void) {
    let s = DispatchSemaphore(value: 0)
    body { s.signal() }
    _ = s.wait(timeout: .now() + 30)
}

let args = Array(CommandLine.arguments.dropFirst())
let cmd = args.first ?? "list"
let domain = NSFileProviderDomain(identifier: NSFileProviderDomainIdentifier(rawValue: domainId), displayName: domainName)
let who = Bundle.main.bundleIdentifier ?? "(no bundle id)"
print("process=\(who) cmd=\(cmd)")

func show(_ d: NSFileProviderDomain) {
    print("domain id=\(d.identifier.rawValue) name=\(d.displayName) userEnabled=\(d.userEnabled) disconnected=\(d.isDisconnected) hidden=\(d.isHidden)")
}

switch cmd {
case "add", "add-always":
    if cmd == "add-always" { domain.testingModes = .alwaysEnabled }
    wait { done in
        NSFileProviderManager.add(domain) { e in
            print("add -> \(e.map { "ERROR \(($0 as NSError).domain) \(($0 as NSError).code) \($0.localizedDescription)" } ?? "ok")"); done()
        }
    }
    wait { done in NSFileProviderManager.getDomainsWithCompletionHandler { ds, e in ds.filter { $0.identifier == domain.identifier }.forEach(show); print("getDomains err=\(e.map { "\($0)" } ?? "none")"); done() } }
    if let m = NSFileProviderManager(for: domain) {
        wait { done in m.getUserVisibleURL(for: .rootContainer) { u, e in print("rootURL=\(u?.path ?? "nil") err=\(e.map { "\($0)" } ?? "none")"); done() } }
    }
case "list":
    wait { done in NSFileProviderManager.getDomainsWithCompletionHandler { ds, e in print("domains=\(ds.count)"); ds.forEach(show); done() } }
case "url":
    if let m = NSFileProviderManager(for: domain) {
        let id = NSFileProviderItemIdentifier(rawValue: args.count > 1 ? args[1] : NSFileProviderItemIdentifier.rootContainer.rawValue)
        wait { done in m.getUserVisibleURL(for: id) { u, e in print("url=\(u?.path ?? "nil") err=\(e.map { "\($0)" } ?? "none")"); done() } }
    }
case "signal":
    if let m = NSFileProviderManager(for: domain) {
        wait { done in m.signalEnumerator(for: .workingSet) { e in print("signal err=\(e.map { "\($0)" } ?? "none")"); done() } }
    }
case "id":      // the item id behind a path in the domain
    let u = URL(fileURLWithPath: args[1])
    wait { done in NSFileProviderManager.getIdentifierForUserVisibleFile(at: u) { id, d, e in print("id=\(id?.rawValue ?? "nil") domain=\(d?.rawValue ?? "nil") err=\(e.map { "\($0)" } ?? "none")"); done() } }
case "evict":   // drop the local bytes of a file, keep its placeholder
    if let m = NSFileProviderManager(for: domain) {
        wait { done in m.evictItem(identifier: NSFileProviderItemIdentifier(rawValue: args[1])) { e in print("evict err=\(e.map { "\($0)" } ?? "none")"); done() } }
    }
case "download": // ask the system to bring a file down now
    if let m = NSFileProviderManager(for: domain) {
        wait { done in m.requestDownloadForItem(withIdentifier: NSFileProviderItemIdentifier(rawValue: args[1]), requestedRange: NSRange(location: 0, length: 0)) { e in print("download err=\(e.map { "\($0)" } ?? "none")"); done() } }
    }
case "remove":
    wait { done in
        NSFileProviderManager.remove(domain, mode: .removeAll) { u, e in print("remove preserved=\(u?.path ?? "nil") err=\(e.map { "\($0)" } ?? "none")"); done() }
    }
default:
    print("unknown command")
}
