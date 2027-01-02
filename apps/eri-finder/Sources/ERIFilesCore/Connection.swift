// SPDX-License-Identifier: MPL-2.0
// How the host app and the extension find the server and the token (docs/dev/eri-files-finder.md section 12). Apple only.
#if canImport(Security)
import Foundation

public enum Connection {
    public struct Loaded: Sendable { public let config: ServerConfig; public let state: StateDir? }

    /// The keys the signing script writes into Info.plist of BOTH bundles. None of them is in the repository.
    static func groups(_ b: Bundle = .main) -> (appGroup: String, keychainGroup: String)? {
        guard let g = b.object(forInfoDictionaryKey: "ERIFinderAppGroup") as? String, !g.isEmpty,
              let k = b.object(forInfoDictionaryKey: "ERIFinderKeychainGroup") as? String, !k.isEmpty else { return nil }
        return (g, k)
    }

    /// The folder host and extension leave small files in: the App Group container (signed) or the folder of the test settings file.
    public static func stateDir(_ b: Bundle = .main) -> StateDir? {
        if let g = groups(b) {
            return FileManager.default.containerURL(forSecurityApplicationGroupIdentifier: g.appGroup).map { StateDir($0.appendingPathComponent("eri-files", isDirectory: true)) }
        }
        return testFile(b).map { StateDir($0.deletingLastPathComponent()) }
    }

    static func testFile(_ b: Bundle = .main) -> URL? {
        guard let rel = b.object(forInfoDictionaryKey: "ERIFinderTestConfigPath") as? String, !rel.isEmpty,
              let pw = getpwuid(getuid()), let home = pw.pointee.pw_dir else { return nil }
        return URL(fileURLWithPath: String(cString: home)).appendingPathComponent(rel)
    }

    /// `domain`: the space this domain stands for (a signed build has one domain per space and the identifier is the space name).
    public static func load(domain: String, _ b: Bundle = .main) -> Loaded? {
        if let g = groups(b) {
            guard let state = stateDir(b), let s = state.read("settings.json", as: SharedSettings.self),
                  let stored = (try? KeychainTokenStore(.shared(accessGroup: g.keychainGroup)).read()) ?? nil else { return nil }
            return Loaded(config: s.config(token: filesToken(stored: stored, sessionURL: s.sessionURL), space: domain), state: state)
        }
        guard let url = testFile(b), let data = try? Data(contentsOf: url), let cfg = try? ServerConfig.parse(data) else { return nil }
        return Loaded(config: cfg, state: StateDir(url.deletingLastPathComponent()))
    }

    private static let minterLock = NSLock()
    private static var minter: SessionMinter?   // guarded by minterLock

    /// What goes to the Files host for the stored token. A device token (`erif_`), or settings without `session_url` (the Mac host): the
    /// token itself. An ERI token (the iOS host): a session minted from it, held in memory until it is about to end. A mint that fails
    /// answers an empty token: the request is then refused (401, `notAuthenticated`) or, offline, never leaves (`serverUnreachable`), and
    /// the next 401 asks again through `HTTPBackend.tokenSource`, which calls `load` (at most one mint every 10 s).
    static func filesToken(stored: String, sessionURL: String?) -> String {
        guard let brain = sessionURL, !brain.isEmpty, !isDeviceToken(stored) else { return stored }
        minterLock.lock()
        let m: SessionMinter
        if let held = minter, held.serves(brainURL: brain, eriToken: stored) { m = held } else { m = SessionMinter(brainURL: brain, eriToken: stored); minter = m }
        minterLock.unlock()
        return (try? m.token()) ?? ""
    }

    /// The onboarding's last step: remember the server address (App Group) and the token (shared keychain). Signed builds only.
    public static func save(settings: SharedSettings, token: String, _ b: Bundle = .main) throws {
        guard let g = groups(b), let state = stateDir(b) else { throw BackendErrorCode.badConfig }
        try KeychainTokenStore(.shared(accessGroup: g.keychainGroup)).write(token)
        state.write("settings.json", settings)
    }

    public static func forget(_ b: Bundle = .main) {
        guard let g = groups(b) else { return }
        try? KeychainTokenStore(.shared(accessGroup: g.keychainGroup)).delete()
        stateDir(b)?.remove("settings.json")
    }
}
#endif
