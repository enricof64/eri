// SPDX-License-Identifier: MPL-2.0
// Desktop and Documents in ERI Files (docs/dev/eri-files-finder.md section 14). The portable half: the off switch, which space holds the two
// folders, the checks that must pass before the person is even asked, the words of the dialogs (EN and IT), what is synced and what stays on
// this Mac only, and the small status file the host and the extension share. No Apple import: all of it is tested on Linux. The Apple calls
// (`claimKnownFolders`, `releaseKnownFolders`, `NSFileProviderKnownFolderSupporting`) live in `ERIFilesProvider/KnownFoldersApple.swift` and in
// the host app, behind `#if os(macOS)` and `#available(macOS 15.0, *)`.
import Foundation

/// The two folders macOS lets a File Provider take over. Only together: the system refuses a claim of one of them alone.
public enum KnownFolder: String, CaseIterable, Codable, Sendable {
    case desktop = "Desktop", documents = "Documents"
    /// The folder's name at the root of the space: the same on every Mac (never per device), so every Mac shows the same Desktop.
    public var serverName: String { rawValue }
}

// MARK: the switch

/// `known_folders` in `settings.json`. OFF by default, and an older file without the key is off too. The switch only decides whether the
/// host OFFERS "Use Desktop and Documents in ERI Files"; once the folders are claimed, "Stop using" is always offered, switch or not.
public struct KnownFoldersOptions: Codable, Equatable, Sendable {
    public var enabled: Bool
    /// true (default): Desktop and Documents are kept downloaded (no eviction under disk pressure), like local folders.
    public var keepDownloaded: Bool
    /// Labels of LaunchAgents that also keep Desktop or Documents in step (an older tool of this deployment). Local config only.
    public var conflictingAgentLabels: [String]
    public init(enabled: Bool = false, keepDownloaded: Bool = true, conflictingAgentLabels: [String] = []) {
        self.enabled = enabled; self.keepDownloaded = keepDownloaded; self.conflictingAgentLabels = conflictingAgentLabels
    }
    enum CodingKeys: String, CodingKey { case enabled, keepDownloaded = "keep_downloaded", conflictingAgentLabels = "conflicting_agent_labels" }
    public init(from d: Decoder) throws {
        let c = try d.container(keyedBy: CodingKeys.self)
        enabled = try c.decodeIfPresent(Bool.self, forKey: .enabled) ?? false
        keepDownloaded = try c.decodeIfPresent(Bool.self, forKey: .keepDownloaded) ?? true
        conflictingAgentLabels = try c.decodeIfPresent([String].self, forKey: .conflictingAgentLabels) ?? []
    }
    public static let off = KnownFoldersOptions()

    /// Read from a `settings.json` (the signed build's shared settings or a test build's settings file). Anything unreadable is OFF.
    public static func from(settingsJSON data: Data?) -> KnownFoldersOptions {
        struct Wrap: Decodable { let known_folders: KnownFoldersOptions? }
        guard let data, let w = try? JSONDecoder().decode(Wrap.self, from: data) else { return .off }
        return w.known_folders ?? .off
    }
}

// MARK: the shared status

/// `known-folders.json` in the state folder, written by the host, read by the extension and the menu. It is the record of a claim: the extension
/// applies the Desktop/Documents rules (keep downloaded, exclusions, the delete hold) in the claimed domain only, from this file, not from the switch.
public struct KnownFoldersStatus: Codable, Equatable, Sendable {
    public enum State: String, Codable, Sendable {
        case off          // nothing claimed (or the file is missing)
        case claiming     // the person said yes; the system is moving the folders into the domain
        case on           // the system confirmed the claim
        case releasing    // the person asked to stop; deletions in the domain are HELD until the person answers (section 14.7)
        case failed       // the last claim or release failed; `error` says which code
    }
    public var state: State
    public var domain: String        // the domain identifier (the space name, as the host registers it)
    public var since: Double
    public var keepDownloaded: Bool
    public var error: String?        // a code, never a path or a name
    /// Set when the system confirmed the release. The state STAYS `releasing` (deletes held) until the person picks "Finish" in the menu:
    /// a delete that arrives after the release (the system moving files back) must not empty every Mac's Desktop.
    public var releasedAt: Double?
    public init(state: State, domain: String, since: Double = Date().timeIntervalSince1970, keepDownloaded: Bool = true, error: String? = nil,
                releasedAt: Double? = nil) {
        self.state = state; self.domain = domain; self.since = since; self.keepDownloaded = keepDownloaded; self.error = error; self.releasedAt = releasedAt
    }
    enum CodingKeys: String, CodingKey { case state, domain, since, keepDownloaded = "keep_downloaded", error, releasedAt = "released_at" }
    public static let fileName = "known-folders.json"

    /// Is this domain the one holding Desktop and Documents (or on its way in or out)?
    public func holds(domain d: String) -> Bool { state != .off && state != .failed && domain == d }
}

// MARK: which space

/// One space as the host sees it in `/v1/files/spaces`.
public struct SpaceCandidate: Equatable, Sendable {
    public let name: String, kind: String?, role: Role
    public init(name: String, kind: String?, role: Role) { self.name = name; self.kind = kind; self.role = role }
}

public enum SpaceChoice: Equatable, Sendable {
    case chosen(String)
    case none            // no personal space this device may write to
    case several([String])   // the person must say which one; we never guess
    case readOnly(String)    // the personal space is there, but this device may not write
}

/// Desktop and Documents go to the person's OWN personal space: `kind == "personal"` and the person manages it. Never a team or shared space
/// (someone else could empty it), never a guess between two.
public func choosePersonalSpace(_ spaces: [SpaceCandidate]) -> SpaceChoice {
    let personal = spaces.filter { $0.kind == "personal" }
    let owned = personal.filter { $0.role == .owner }
    if owned.count == 1 { return .chosen(owned[0].name) }
    if owned.count > 1 { return .several(owned.map(\.name).sorted()) }
    if let p = personal.first { return .readOnly(p.name) }
    return .none
}

/// Where the folder goes inside the domain: the root-level folder of that name if the server has one (every Mac after the first), else a new
/// folder under the root. A FILE with the name at the root blocks: it is not ours to move.
public enum KnownFolderPlace: Equatable, Sendable {
    case existing(id: String)
    case create(name: String)
    case blockedByFile(name: String)
}

public func placeKnownFolder(_ f: KnownFolder, rootChildren: [Item]) -> KnownFolderPlace {
    let key = nameKey(f.serverName)
    let same = rootChildren.filter { nameKey($0.name) == key }
    if let dir = same.first(where: { $0.isDir }) { return .existing(id: dir.id) }
    if !same.isEmpty { return .blockedByFile(name: f.serverName) }
    return .create(name: f.serverName)
}

/// True for the root-level `Desktop` or `Documents` folder of a space (by identity of place: parent is the root, name compared as the server
/// compares names). A folder called "Desktop" deeper in the space is NOT one of them.
public func isKnownFolderItem(_ i: Item) -> Bool {
    i.isDir && i.parent == Item.rootId && KnownFolder.allCases.contains { nameKey($0.serverName) == nameKey(i.name) }
}

// MARK: the checks

/// The result of one check. `unknown` (the host could not look, for example the sandbox refused) BLOCKS like a failure: the person is told what
/// could not be checked, never asked to go ahead on a guess.
public enum Check: String, Codable, Equatable, Sendable { case pass, fail, unknown }

/// What the host found on this Mac before asking anything.
public struct KnownFoldersFacts: Equatable, Sendable {
    public var featureEnabled: Bool
    public var macOSMajor: Int
    public var connected: Bool
    public var space: SpaceChoice
    public var place: [KnownFolder: KnownFolderPlace]
    public var sameParent: Check          // ~/Desktop and ~/Documents have one parent folder
    public var sameVolume: Check          // ... on the volume of the domain
    public var noOtherProvider: Check     // no other provider has claimed them (they are ordinary folders, not links elsewhere)
    public var systemCloudOff: Check      // the system's own cloud option for Desktop and Documents is off
    public var noOtherAgent: Check        // no LaunchAgent keeps them in step (an older tool)
    public var noSyncedFolder: Check      // no folder of the ERI folder engine (`eri-sync`) on, inside or above them
    public var datalessFiles: Int?        // files that are placeholders of some other provider; nil = could not count
    public var deletionsStopped: Bool     // the mass-delete guard is holding deletions: answer that first
    public var status: KnownFoldersStatus?

    public init(featureEnabled: Bool, macOSMajor: Int, connected: Bool, space: SpaceChoice, place: [KnownFolder: KnownFolderPlace] = [:],
                sameParent: Check = .unknown, sameVolume: Check = .unknown, noOtherProvider: Check = .unknown, systemCloudOff: Check = .unknown,
                noOtherAgent: Check = .unknown, noSyncedFolder: Check = .unknown, datalessFiles: Int? = nil, deletionsStopped: Bool = false,
                status: KnownFoldersStatus? = nil) {
        self.featureEnabled = featureEnabled; self.macOSMajor = macOSMajor; self.connected = connected; self.space = space; self.place = place
        self.sameParent = sameParent; self.sameVolume = sameVolume; self.noOtherProvider = noOtherProvider; self.systemCloudOff = systemCloudOff
        self.noOtherAgent = noOtherAgent; self.noSyncedFolder = noSyncedFolder; self.datalessFiles = datalessFiles
        self.deletionsStopped = deletionsStopped; self.status = status
    }
}

public enum BlockerCode: String, Codable, CaseIterable, Sendable {
    case featureOff = "feature_off"
    case macOSTooOld = "macos_too_old"
    case alreadyClaimed = "already_claimed"
    case notConnected = "not_connected"
    case noPersonalSpace = "no_personal_space"
    case severalPersonalSpaces = "several_personal_spaces"
    case personalSpaceReadOnly = "personal_space_read_only"
    case nameTakenByFile = "name_taken_by_file"
    case notSameParent = "not_same_parent"
    case notSameVolume = "not_same_volume"
    case otherProvider = "other_provider"
    case systemCloud = "system_cloud"
    case otherAgent = "other_agent"
    case syncedFolder = "synced_folder"
    case datalessFiles = "dataless_files"
    case deletionsStopped = "deletions_stopped"
}

public struct Blocker: Equatable, Sendable {
    public let code: BlockerCode
    public let unknown: Bool      // the host could not check (as opposed to: it checked and the answer is no)
    public init(_ code: BlockerCode, unknown: Bool = false) { self.code = code; self.unknown = unknown }
}

/// Every reason not to offer the claim, in the order the person should fix them. Empty: the dialog may be shown (and Cancel is still the default).
public func knownFoldersBlockers(_ f: KnownFoldersFacts) -> [Blocker] {
    var out: [Blocker] = []
    if let s = f.status, s.state == .on || s.state == .claiming || s.state == .releasing { return [Blocker(.alreadyClaimed)] }
    if !f.featureEnabled { return [Blocker(.featureOff)] }
    if f.macOSMajor < 15 { return [Blocker(.macOSTooOld)] }
    if !f.connected { out.append(Blocker(.notConnected)) }
    switch f.space {
    case .chosen: break
    case .none: out.append(Blocker(.noPersonalSpace))
    case .several: out.append(Blocker(.severalPersonalSpaces))
    case .readOnly: out.append(Blocker(.personalSpaceReadOnly))
    }
    if f.place.values.contains(where: { if case .blockedByFile = $0 { return true }; return false }) { out.append(Blocker(.nameTakenByFile)) }
    func add(_ c: Check, _ code: BlockerCode) { if c != .pass { out.append(Blocker(code, unknown: c == .unknown)) } }
    add(f.sameParent, .notSameParent)
    add(f.sameVolume, .notSameVolume)
    add(f.noOtherProvider, .otherProvider)
    add(f.systemCloudOff, .systemCloud)
    add(f.noOtherAgent, .otherAgent)
    add(f.noSyncedFolder, .syncedFolder)
    switch f.datalessFiles { case nil: out.append(Blocker(.datalessFiles, unknown: true)); case let n? where n > 0: out.append(Blocker(.datalessFiles)); default: break }
    if f.deletionsStopped { out.append(Blocker(.deletionsStopped)) }
    return out
}

// MARK: pieces of the checks that are pure

/// Does the folder of the folder engine `synced` overlap `folder` (the same folder, inside it, or above it, such as the home folder)? Paths are
/// compared as APFS compares names by default (case-insensitive, NFC), with a trailing slash ignored.
public func pathsOverlap(_ a: String, _ b: String) -> Bool {
    func norm(_ p: String) -> [String] { p.split(separator: "/").map { nameKey(String($0)) }.filter { !$0.isEmpty && $0 != "." } }
    let x = norm(a), y = norm(b)
    let n = min(x.count, y.count)
    return Array(x.prefix(n)) == Array(y.prefix(n))
}

/// The folders the desktop app's folder engine keeps in step, from its `folders.json` (`[{"dir": ..., "space": ..., "url": ...}]`).
/// nil when the file cannot be read as that list (the check is then `unknown`, not `pass`). No file at all is the caller's `pass`.
public func syncedFolders(fromFoldersJSON data: Data) -> [String]? {
    guard let list = try? JSONSerialization.jsonObject(with: data) as? [[String: Any]] else { return nil }
    return list.compactMap { $0["dir"] as? String }
}

public func syncedFolderCheck(synced: [String]?, desktop: String, documents: String) -> Check {
    guard let synced else { return .unknown }
    return synced.contains { pathsOverlap($0, desktop) || pathsOverlap($0, documents) } ? .fail : .pass
}

/// Does this LaunchAgent plist keep Desktop or Documents in step? Its label is one of the configured ones, or one of its program arguments,
/// watch paths or queue folders names either folder (as an absolute path, `~/Desktop`, or `$HOME/Desktop`). nil: not a readable plist.
public func launchAgentTouchesKnownFolders(plist data: Data, home: String, extraLabels: [String]) -> Bool? {
    guard let obj = try? PropertyListSerialization.propertyList(from: data, options: [], format: nil), let d = obj as? [String: Any] else { return nil }
    if let label = d["Label"] as? String, extraLabels.contains(label) { return true }
    var strings: [String] = []
    if let p = d["Program"] as? String { strings.append(p) }
    for k in ["ProgramArguments", "WatchPaths", "QueueDirectories"] { strings += (d[k] as? [String]) ?? [] }
    let h = home.hasSuffix("/") ? String(home.dropLast()) : home
    let needles = KnownFolder.allCases.flatMap { f in ["\(h)/\(f.rawValue)", "~/\(f.rawValue)", "$HOME/\(f.rawValue)", "${HOME}/\(f.rawValue)"] }
    return strings.contains { s in needles.contains { n in s.range(of: n, options: [.caseInsensitive]) != nil } }
}

/// The whole LaunchAgent check over the plists of `~/Library/LaunchAgents`. A plist that cannot be read makes the answer `unknown`
/// (it could be the one), unless another plist already says `fail`.
public func agentCheck(plists: [Data]?, home: String, extraLabels: [String]) -> Check {
    guard let plists else { return .unknown }
    var unreadable = false
    for p in plists {
        switch launchAgentTouchesKnownFolders(plist: p, home: home, extraLabels: extraLabels) {
        case true?: return .fail
        case nil: unreadable = true
        default: break
        }
    }
    return unreadable ? .unknown : .pass
}

/// Is a folder that should be `~/Desktop` an ordinary folder of this Mac? A symbolic link, or a real path under a provider's storage
/// (`~/Library/CloudStorage`, `~/Library/Mobile Documents`) means someone else already holds it.
public func ordinaryFolderCheck(resolved: String?, isSymlink: Bool?, home: String) -> Check {
    guard let resolved, let isSymlink else { return .unknown }
    if isSymlink { return .fail }
    let lib = (home.hasSuffix("/") ? home : home + "/") + "Library/"
    for p in ["CloudStorage/", "Mobile Documents/"] where resolved.hasPrefix(lib + p) { return .fail }
    return .pass
}

// MARK: what is synced

/// What happens to one entry of Desktop or Documents once the folders are in the domain.
public enum EntryPolicy: Equatable, Sendable {
    case sync
    case syncWithNote(EntryNote)   // synced, but the person should know (an alias may not open on another Mac)
    case keepLocal(EntryNote)      // stays on THIS Mac (inside the domain folder), never uploaded: the extension answers "excluded from sync"
    case blocks(EntryNote)         // the claim is not offered while it is there
}

public enum EntryNote: String, Codable, Sendable {
    case application = "application"      // .app: code signatures break when parts are placeholders; apps belong in Applications
    case photoLibrary = "photo_library"   // a photo library is a database that must not be synced as files
    case symbolicLink = "symbolic_link"   // the server has no links; the link would point elsewhere on another Mac
    case alias = "alias"                  // a Finder alias is a small file: synced, but it may not resolve on another Mac
    case dataless = "dataless"            // a placeholder of ANOTHER provider: reading it would download it from there
}

/// Package extensions that stay on this Mac only. Other packages (documents saved as bundles) are synced as one folder each.
public let localOnlyPackageExtensions: Set<String> = ["app", "photoslibrary", "photolibrary", "aplibrary", "migratedphotolibrary"]

public func entryPolicy(name: String, isPackage: Bool, isSymlink: Bool, isAlias: Bool, isDataless: Bool) -> EntryPolicy {
    if isDataless { return .blocks(.dataless) }
    if isSymlink { return .keepLocal(.symbolicLink) }
    let ext = (name as NSString).pathExtension.lowercased()
    if ext == "app" { return .keepLocal(.application) }
    if isPackage || localOnlyPackageExtensions.contains(ext) {
        if localOnlyPackageExtensions.contains(ext) { return .keepLocal(.photoLibrary) }
        return .sync
    }
    if isAlias { return .syncWithNote(.alias) }
    return .sync
}

/// What the host counted in Desktop and Documents (top level and below, packages counted as one entry): shown in the dialog.
public struct KnownFoldersInventory: Equatable, Sendable {
    public var files = 0, bytes: Int64 = 0
    public var localOnly: [EntryNote: Int] = [:]
    public var notes: [EntryNote: Int] = [:]
    public var blocking: [EntryNote: Int] = [:]
    public init() {}
    public mutating func add(_ p: EntryPolicy, size: Int64 = 0) {
        switch p {
        case .sync: files += 1; bytes += size
        case let .syncWithNote(n): files += 1; bytes += size; notes[n, default: 0] += 1
        case let .keepLocal(n): localOnly[n, default: 0] += 1
        case let .blocks(n): blocking[n, default: 0] += 1
        }
    }
    public var datalessCount: Int { blocking[.dataless] ?? 0 }
}

// MARK: the words

public enum UILang: String, Sendable {
    case en, it
    /// The first preferred language decides (Italian for `it`, `it-IT`, `it-CH`; English for everything else).
    public static func from(_ preferred: [String]) -> UILang { (preferred.first?.lowercased().hasPrefix("it") ?? false) ? .it : .en }
}

/// A dialog as data: the host builds an `NSAlert` from it; the test checks the words and that CANCEL is the default answer.
public struct ChoiceDialog: Equatable, Sendable {
    public enum Button: Equatable, Sendable { case cancel, confirm }
    public let title: String
    public let intro: String
    public let bullets: [String]
    public let confirm: String
    public let cancel: String
    public let defaultButton: Button
    /// `informativeText` of the alert: the intro and one line per bullet.
    public var body: String { ([intro] + bullets.map { "• " + $0 }).joined(separator: "\n") }
}

public enum KnownFoldersText {
    public static func menuUse(_ l: UILang) -> String { l == .it ? "Usa Scrivania e Documenti in ERI Files..." : "Use Desktop and Documents in ERI Files..." }
    public static func menuStop(_ l: UILang) -> String { l == .it ? "Smetti di usare Scrivania e Documenti in ERI Files..." : "Stop using Desktop and Documents in ERI Files..." }
    public static func menuFinish(_ l: UILang) -> String { l == .it ? "Fine: Scrivania e Documenti sono tornati sul Mac" : "Finish: Desktop and Documents are back on the Mac" }
    /// Shown under the guard's "deletions were stopped" while leaving: the right answer is to restore; allowing would delete on EVERY Mac.
    public static func heldWhileLeaving(_ l: UILang) -> String {
        l == .it ? "Uscendo, le cancellazioni sono ferme: scegli «Ripristina». «Consenti» cancellerebbe i file su tutti i Mac."
                 : "While leaving, deletions are held: choose Restore. Allow would delete the files on every Mac."
    }
    public static func downloadFirst(_ l: UILang, count: Int) -> String {
        l == .it ? "\(count) file vengono scaricati. Quando hanno finito, scegli di nuovo «Smetti»."
                 : "\(count) files are being downloaded. When they are done, choose Stop again."
    }
    public static func blockedTitle(_ l: UILang) -> String { l == .it ? "Non ancora possibile" : "Not possible yet" }
    public static func reason(_ l: UILang) -> String {
        l == .it ? "ERI Files tiene Scrivania e Documenti uguali su tutti i tuoi Mac." : "ERI Files keeps your Desktop and Documents the same on all your Macs."
    }

    public static func status(_ s: KnownFoldersStatus?, _ l: UILang) -> String? {
        guard let s else { return nil }
        switch (s.state, l) {
        case (.off, _): return nil
        case (.claiming, .en): return "Desktop and Documents: moving into ERI Files..."
        case (.claiming, .it): return "Scrivania e Documenti: spostamento in ERI Files..."
        case (.on, .en): return "Desktop and Documents: in ERI Files (\(s.domain))"
        case (.on, .it): return "Scrivania e Documenti: in ERI Files (\(s.domain))"
        case (.releasing, .en): return "Desktop and Documents: leaving ERI Files..."
        case (.releasing, .it): return "Scrivania e Documenti: uscita da ERI Files..."
        case (.failed, .en): return "Desktop and Documents: the last change failed (\(s.error ?? "unknown"))"
        case (.failed, .it): return "Scrivania e Documenti: l'ultima modifica non è riuscita (\(s.error ?? "sconosciuto"))"
        }
    }

    /// The question before `claimKnownFolders`. Plain words, what will happen, and Cancel as the default answer.
    public static func claimDialog(space: String, inventory: KnownFoldersInventory, isFirstMac: Bool, keepDownloaded: Bool, _ l: UILang) -> ChoiceDialog {
        let local = inventory.localOnly.values.reduce(0, +)
        if l == .it {
            var b = [
                "Scrivania e Documenti di questo Mac diventano le cartelle «Desktop» e «Documents» dello spazio «\(space)». Sono le stesse su tutti i tuoi Mac.",
                isFirstMac ? "I tuoi \(inventory.files) file vengono caricati. Non viene cancellato niente."
                           : "I tuoi \(inventory.files) file si uniscono a quelli già sul server. Non viene cancellato né sovrascritto niente.",
                "Se un file con lo stesso nome esiste già, il tuo viene salvato accanto come «nome (conflict <Mac> <data>)».",
                keepDownloaded ? "I file restano scaricati su questo Mac, anche senza rete." : "I file poco usati possono essere tolti dal disco e riscaricati quando li apri.",
                "Se cancelli molti file in poco tempo, ERI Files si ferma e ti chiede conferma.",
                "Puoi smettere quando vuoi dal menu: i file restano sul Mac e sul server.",
            ]
            if local > 0 { b.append("\(local) elementi (app, librerie di foto, collegamenti) restano solo su questo Mac e non vengono caricati.") }
            if (inventory.notes[.alias] ?? 0) > 0 { b.append("Gli alias vengono caricati ma potrebbero non aprirsi su un altro Mac.") }
            return ChoiceDialog(title: "Usare Scrivania e Documenti in ERI Files?", intro: "Cosa succede:", bullets: b,
                                confirm: "Usa Scrivania e Documenti", cancel: "Annulla", defaultButton: .cancel)
        }
        var b = [
            "This Mac's Desktop and Documents become the folders \"Desktop\" and \"Documents\" of the space \"\(space)\". They are the same on all your Macs.",
            isFirstMac ? "Your \(inventory.files) files are uploaded. Nothing is deleted."
                       : "Your \(inventory.files) files are added to the ones already on the server. Nothing is deleted or overwritten.",
            "If a file with the same name is already there, yours is kept next to it as \"name (conflict <Mac> <date>)\".",
            keepDownloaded ? "The files stay downloaded on this Mac, also offline." : "Files you rarely use may be removed from the disk and downloaded again when opened.",
            "If many files are deleted in a short time, ERI Files stops and asks you first.",
            "You can stop at any time from the menu: the files stay on the Mac and on the server.",
        ]
        if local > 0 { b.append("\(local) items (apps, photo libraries, links) stay on this Mac only and are not uploaded.") }
        if (inventory.notes[.alias] ?? 0) > 0 { b.append("Aliases are uploaded but may not open on another Mac.") }
        return ChoiceDialog(title: "Use Desktop and Documents in ERI Files?", intro: "What happens:", bullets: b,
                            confirm: "Use Desktop and Documents", cancel: "Cancel", defaultButton: .cancel)
    }

    /// The question before `releaseKnownFolders`.
    public static func releaseDialog(placeholders: Int, _ l: UILang) -> ChoiceDialog {
        if l == .it {
            var b = [
                "Scrivania e Documenti tornano cartelle normali di questo Mac.",
                "Niente viene cancellato: i file restano su questo Mac e nello spazio sul server.",
                "Gli altri Mac non cambiano.",
            ]
            if placeholders > 0 { b.append("\(placeholders) file non sono scaricati su questo Mac: vengono scaricati prima di uscire.") }
            return ChoiceDialog(title: "Smettere di usare Scrivania e Documenti in ERI Files?", intro: "Cosa succede:", bullets: b,
                                confirm: "Smetti", cancel: "Annulla", defaultButton: .cancel)
        }
        var b = [
            "Desktop and Documents become ordinary folders of this Mac again.",
            "Nothing is deleted: the files stay on this Mac and in the space on the server.",
            "Your other Macs do not change.",
        ]
        if placeholders > 0 { b.append("\(placeholders) files are not downloaded on this Mac: they are downloaded before leaving.") }
        return ChoiceDialog(title: "Stop using Desktop and Documents in ERI Files?", intro: "What happens:", bullets: b,
                            confirm: "Stop", cancel: "Cancel", defaultButton: .cancel)
    }

    /// One sentence per blocker, in the person's language. `unknown` says what could not be checked.
    public static func blocker(_ b: Blocker, _ l: UILang) -> String {
        let it = l == .it
        if b.unknown {
            let what: String
            switch b.code {
            case .notSameParent: what = it ? "dove si trovano Scrivania e Documenti" : "where Desktop and Documents are"
            case .notSameVolume: what = it ? "il disco di Scrivania e Documenti" : "the disk of Desktop and Documents"
            case .otherProvider: what = it ? "se un'altra app gestisce già Scrivania e Documenti" : "whether another app already holds Desktop and Documents"
            case .systemCloud: what = it ? "se l'opzione cloud del sistema per Scrivania e Documenti è spenta" : "whether the system's own cloud option for Desktop and Documents is off"
            case .otherAgent: what = it ? "se un altro strumento tiene in sincronia queste cartelle" : "whether another tool keeps these folders in step"
            case .syncedFolder: what = it ? "le cartelle sincronizzate di ERI Files su questo Mac" : "the folders ERI Files keeps in step on this Mac"
            case .datalessFiles: what = it ? "se ci sono file non scaricati di un'altra app" : "whether some files are placeholders of another app"
            default: what = b.code.rawValue
            }
            return it ? "ERI Files non ha potuto controllare \(what). Per sicurezza non procede." : "ERI Files could not check \(what). To be safe it does not go ahead."
        }
        switch (b.code, it) {
        case (.featureOff, false): return "This option is not turned on."
        case (.featureOff, true): return "Questa opzione non è attiva."
        case (.macOSTooOld, false): return "This needs macOS 15 or later."
        case (.macOSTooOld, true): return "Serve macOS 15 o successivo."
        case (.alreadyClaimed, false): return "Desktop and Documents are already in ERI Files."
        case (.alreadyClaimed, true): return "Scrivania e Documenti sono già in ERI Files."
        case (.notConnected, false): return "Connect to the server first."
        case (.notConnected, true): return "Prima collegati al server."
        case (.noPersonalSpace, false): return "You have no personal space you can write to."
        case (.noPersonalSpace, true): return "Non hai uno spazio personale in cui puoi scrivere."
        case (.severalPersonalSpaces, false): return "You have more than one personal space: ERI Files does not guess which one."
        case (.severalPersonalSpaces, true): return "Hai più di uno spazio personale: ERI Files non sceglie a caso."
        case (.personalSpaceReadOnly, false): return "This device may only read your personal space."
        case (.personalSpaceReadOnly, true): return "Questo dispositivo può solo leggere il tuo spazio personale."
        case (.nameTakenByFile, false): return "Your space has a FILE called \"Desktop\" or \"Documents\" at the top. Rename it first."
        case (.nameTakenByFile, true): return "Il tuo spazio ha un FILE chiamato «Desktop» o «Documents» in cima. Prima rinominalo."
        case (.notSameParent, false): return "Desktop and Documents are not in the same folder. macOS needs them side by side."
        case (.notSameParent, true): return "Scrivania e Documenti non sono nella stessa cartella. macOS le vuole una accanto all'altra."
        case (.notSameVolume, false): return "Desktop and Documents are on another disk than ERI Files."
        case (.notSameVolume, true): return "Scrivania e Documenti sono su un disco diverso da ERI Files."
        case (.otherProvider, false): return "Another app already holds Desktop and Documents. Turn it off there first."
        case (.otherProvider, true): return "Un'altra app gestisce già Scrivania e Documenti. Prima spegnila lì."
        case (.systemCloud, false): return "The system's own cloud option for Desktop and Documents is on. Two sync systems on one folder is how files are lost: turn it off first."
        case (.systemCloud, true): return "L'opzione cloud del sistema per Scrivania e Documenti è attiva. Due sistemi sulla stessa cartella fanno perdere file: prima spegnila."
        case (.otherAgent, false): return "Another tool keeps these folders in step (a login agent). Turn it off first."
        case (.otherAgent, true): return "Un altro strumento tiene in sincronia queste cartelle (un agente di login). Prima spegnilo."
        case (.syncedFolder, false): return "ERI Files already keeps Desktop or Documents in step as a folder on this Mac. Stop that folder first: one engine per folder."
        case (.syncedFolder, true): return "ERI Files tiene già in sincronia Scrivania o Documenti come cartella di questo Mac. Prima ferma quella cartella: un solo motore per cartella."
        case (.datalessFiles, false): return "Some files are not downloaded (they belong to another app). Download them or move them out first."
        case (.datalessFiles, true): return "Alcuni file non sono scaricati (appartengono a un'altra app). Prima scaricali o spostali."
        case (.deletionsStopped, false): return "ERI Files is holding stopped deletions. Answer them first."
        case (.deletionsStopped, true): return "ERI Files ha delle cancellazioni ferme. Prima rispondi a quelle."
        }
    }
}

// MARK: rules the extension applies in the claimed domain

/// What the extension does with a delete in the domain that holds Desktop and Documents.
public enum KnownFolderDeleteRule: Equatable, Sendable {
    case normal          // the usual path (the mass-delete guard still counts it)
    case refuseFolder    // the root-level Desktop or Documents folder itself: never deleted from a Mac (it is every Mac's Desktop)
    case hold            // the person is leaving: hold every delete, the system may be moving the files back to the Mac
}

public func knownFolderDeleteRule(item: Item?, domain: String, status: KnownFoldersStatus?) -> KnownFolderDeleteRule {
    guard let s = status, s.holds(domain: domain) else { return .normal }
    if s.state == .releasing { return .hold }
    if let i = item, isKnownFolderItem(i) { return .refuseFolder }
    return .normal
}

/// Keep downloaded: the root-level Desktop and Documents folders of the claimed domain (their content inherits the policy). Never by name at any depth.
public func keepsKnownFolder(_ i: Item, domain: String, status: KnownFoldersStatus?) -> Bool {
    guard let s = status, s.holds(domain: domain), s.keepDownloaded else { return false }
    return isKnownFolderItem(i)
}

/// Where Desktop and Documents go in this space, from the root listing (paged). Used by the host before the dialog (a FILE on the name blocks)
/// and by the extension when the system asks for the locations.
public func knownFolderPlaces(_ b: Backend) throws -> [KnownFolder: KnownFolderPlace] {
    var all: [Item] = []
    var offset = 0
    while true {
        let p = try b.children(Item.rootId, offset: offset, limit: 500)
        all += p.items
        offset += p.items.count
        if p.items.isEmpty || offset >= p.total { break }
    }
    var out: [KnownFolder: KnownFolderPlace] = [:]
    for f in KnownFolder.allCases { out[f] = placeKnownFolder(f, rootChildren: all) }
    return out
}

/// The first Mac: neither folder exists on the server yet (the dialog says "uploaded" instead of "added to the ones already there").
public func isFirstMac(_ places: [KnownFolder: KnownFolderPlace]) -> Bool {
    !places.values.contains { if case .existing = $0 { return true }; return false }
}

/// The one domain that is registered with `supportedKnownFolders` (Desktop and Documents), or nil for none. With the switch off and nothing
/// claimed the answer is nil, and domains are registered exactly as before.
public func knownFoldersDomain(options: KnownFoldersOptions, status: KnownFoldersStatus?, spaces: [SpaceCandidate]) -> String? {
    if let s = status, s.state != .off, s.state != .failed { return s.domain }
    guard options.enabled, case let .chosen(name) = choosePersonalSpace(spaces) else { return nil }
    return name
}
