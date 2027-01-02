// SPDX-License-Identifier: MPL-2.0
// The iOS host's decisions, without Apple types (docs/dev/eri-files-ios-provider.md section 4). iOS keeps no app running in the background, so
// the host does not poll: when the app opens or comes back to the front it asks the server ONCE (`GET /v1/files/spaces`) and from that
// answer registers the missing domains (one per space) and signals the spaces whose head moved. Everything here is pure and tested on Linux.
import Foundation

/// What the app (Kotlin, the active profile) hands the host: the person's login, or that there is none.
public enum ProviderLogin: Equatable, Sendable {
    /// `brainURL`: the ERI server (exchanges the token for sessions); `filesURL`: the Files host; `token`: the profile's stored token
    /// (an ERI token, or an `erif_` device token for a Files-only profile).
    case signedIn(brainURL: String, filesURL: String, token: String)
    /// No profile at all: the person signed out (or never signed in). The host removes the domains.
    case signedOut
    /// Anything else (the profiles are still loading, a profile without a files address): the host changes NOTHING.
    case unknown

    /// `{"state":"signed_in","brain_url":"…","files_url":"…","token":"…"}` or `{"state":"signed_out"}`.
    public static func parse(_ json: String?) -> ProviderLogin {
        guard let d = json?.data(using: .utf8), let o = (try? JSONSerialization.jsonObject(with: d)) as? [String: Any], let st = o["state"] as? String else { return .unknown }
        switch st {
        case "signed_out": return .signedOut
        case "signed_in":
            guard let b = o["brain_url"] as? String, let f = o["files_url"] as? String, let t = o["token"] as? String,
                  !f.isEmpty, !t.isEmpty, !b.isEmpty || isDeviceToken(t) else { return .unknown }
            return .signedIn(brainURL: b, filesURL: f, token: t)
        default: return .unknown
        }
    }

    /// What the host stores for the extension: the settings beside the token (App Group) and the token (shared keychain). A device token
    /// goes to the Files host as it is; an ERI token only to brain-assist, which mints the sessions (`SharedSettings.sessionURL`).
    public func settings(deviceName: String, keeping old: SharedSettings? = nil) -> (settings: SharedSettings, token: String)? {
        guard case let .signedIn(brain, files, token) = self else { return nil }
        var s = SharedSettings(server: files, deviceName: deviceName, keepDownloaded: old?.keepDownloaded ?? [],
                               allowPlainHTTP: cleartextAllowed(files), guardLimit: old?.guardLimit ?? 25,
                               sessionURL: isDeviceToken(token) ? nil : brain)
        if let o = old { s.space = o.space }
        return (s, token)
    }
}

/// One foreground round: which domains to add, which spaces to signal, and the heads to remember for the next round.
public struct HostPlan: Equatable, Sendable {
    public var add: [String] = []
    public var signal: [String] = []
    public var heads: [String: Int64] = [:]
}

/// `registered`: the domain identifiers the system holds now. `last`: the heads remembered from the previous round (nil: none yet).
/// A space whose head moved, a space seen for the first time, and every space on the first round are signalled. A domain whose space is
/// no longer listed is NOT removed here: on iOS removing a domain deletes its local files, unsynced edits included; only a sign-out does.
public func planHostRound(registered: Set<String>, heads: [SpaceHead], last: [String: Int64]?) -> HostPlan {
    var p = HostPlan()
    for h in heads {
        p.heads[h.name] = h.anchor
        if !registered.contains(h.name) { p.add.append(h.name) }
        if last?[h.name] != h.anchor { p.signal.append(h.name) }
    }
    p.add.sort(); p.signal.sort()
    return p
}

/// The heads the host remembered, in the App Group (`ios-heads.json`).
public struct RememberedHeads: Codable, Equatable, Sendable {
    public var heads: [String: Int64]
    public init(heads: [String: Int64]) { self.heads = heads }
}

/// The label of this device in conflict copies (`name (conflict iPhone 2027-01-02 101500).ext`): the model name the system gives
/// (`iPhone`, `iPad`), never the person's own device name.
public func conflictDeviceLabel(model: String) -> String {
    let m = model.trimmingCharacters(in: .whitespaces)
    if m.lowercased().hasPrefix("ipad") { return "iPad" }
    if m.lowercased().hasPrefix("iphone") { return "iPhone" }
    return m.isEmpty ? "iPhone" : String(m.prefix(20))
}

/// What a sign-out removes (docs/dev/eri-files-ios-provider.md section 4): every domain the system holds, and every file in the App Group
/// folder that belongs to the account (settings, remembered heads, the delete guard's files, the roles). The token is removed from the
/// shared keychain by `Connection.forget`. The host runs this at once when the app reports that no profile is left, not at the next return to
/// the front, so the Files app does not go on showing a list of someone who signed out.
public struct SignOutPlan: Equatable, Sendable {
    public var removeDomains: [String]
    public var removeFiles: [String]
}

/// Names of the App Group files that belong to the signed-in account.
public func isAccountStateFile(_ name: String) -> Bool {
    ["settings.json", "ios-heads.json", "ext-last-error.json", TrashIdMap.file].contains(name) || name.hasPrefix("guard-") || name.hasPrefix("role-")
}

/// `registered`: the domain identifiers the system holds. `stateFiles`: the file names in the App Group folder.
public func planSignOut(registered: Set<String>, stateFiles: [String]) -> SignOutPlan {
    SignOutPlan(removeDomains: registered.sorted(), removeFiles: stateFiles.filter(isAccountStateFile).sorted())
}

extension StateDir {
    /// The file names in this folder (none when it does not exist).
    public func names() -> [String] { (try? FileManager.default.contentsOfDirectory(atPath: url.path)) ?? [] }
}
