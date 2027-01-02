// SPDX-License-Identifier: MPL-2.0
import Foundation

// What the person answers when the delete guard stopped a run of deletions (docs/dev/eri-files-finder.md section 12.3).
// Two answers, and they are different things:
//   * "Restore the files": the deletions were a mistake. The server still has every item (nothing was sent): the host tells the system to retry
//     the stopped deletes and the extension rejects each one explicitly (`deletionRejected`), so the system puts the item back on the Mac. The answer is `guard-restore.json`.
//   * "Allow the deletion": the deletions were meant. The answer is `guard-allow.json` (an end time), unchanged since slice 2.
// `guard-trip.json` (GuardTrip) keeps its format. Everything here is Foundation only: the Apple calls live in the host and the extension.

/// The answer "restore". `at` is when the person asked; a trip older than this is answered.
public struct GuardRestore: Codable, Equatable, Sendable {
    public var at: Double, space: String
    public init(at: Double, space: String) { self.at = at; self.space = space }
}

/// The items the guard refused, by id, so that the system's own retries of those deletes are still refused after a restore (the guard's latch
/// is cleared then: a later, deliberate delete must work). Bounded: the person is shown a number, the ids are only a safety net.
public struct GuardRefused: Codable, Equatable, Sendable {
    public static let cap = 2000
    public var space: String, ids: [String]
    public init(space: String, ids: [String] = []) { self.space = space; self.ids = ids }
    public mutating func add(_ id: String) {
        guard !ids.contains(id) else { return }
        ids.append(id)
        if ids.count > Self.cap { ids.removeFirst(ids.count - Self.cap) }
    }
    public func contains(_ id: String) -> Bool { ids.contains(id) }
}

/// What the extension does with one delete call, given the files the host and the guard left in the state folder.
public enum GuardStep: Equatable, Sendable {
    /// Nothing special: ask the guard (and the allowance) as before.
    case evaluate
    /// The person restored after the trip: clear the latch (once), then evaluate normally.
    case clearLatchThenEvaluate
    /// A delete the guard had refused and the person then restored: reject it (`deletionRejected`), send nothing: the system puts the item back.
    /// This is the answer to the retry the host provokes, and to any later retry. Expires (`restoreGrace`) so that a deliberate delete of that item later is not blocked for ever.
    case refuseRestored
}

public enum GuardResponse {
    /// How long a refused id stays refused after a restore (seconds): enough for the system to drop its retries, short enough to get out of the way.
    public static let restoreGrace: TimeInterval = 30 * 60

    /// `tripSince`: when the guard tripped (the extension's own latch); nil when it is not tripped.
    public static func decide(id: String, tripSince: Date?, restore: GuardRestore?, refused: GuardRefused?, space: String, now: Date) -> GuardStep {
        guard let r = restore, r.space == space else { return .evaluate }
        let at = Date(timeIntervalSince1970: r.at)
        if now.timeIntervalSince(at) <= restoreGrace, let f = refused, f.space == space, f.contains(id) { return .refuseRestored }
        if let t = tripSince, t <= at { return .clearLatchThenEvaluate }
        return .evaluate
    }
}

/// Which way a choice in the menu goes. `restore` is the recommended one and the first in the menu; `allow` needs a confirmation that repeats the number.
public enum GuardChoice: Equatable, Sendable { case restore, allow }

/// The words of the guard's notice, in English and Italian (short, plain sentences). `language` is a BCP 47 code such as `it` or `it-IT`;
/// anything that is not Italian reads in English.
public struct GuardTexts: Equatable, Sendable {
    public var notice: String, restore: String, allow: String
    public var confirmTitle: String, confirmBody: String, confirmAllow: String, confirmCancel: String
    public var restoredTitle: String, restoredBody: String, restoreFailedTitle: String, restoreFailedBody: String

    public static func forLanguage(_ language: String, count n: Int) -> GuardTexts {
        language.lowercased().hasPrefix("it") ? italian(n) : english(n)
    }
    /// The first preferred language of the system decides.
    public static func current(count n: Int, preferred: [String] = Locale.preferredLanguages) -> GuardTexts { forLanguage(preferred.first ?? "en", count: n) }

    static func english(_ n: Int) -> GuardTexts {
        let things = n == 1 ? "1 deletion was stopped" : "\(n) deletions were stopped"
        return GuardTexts(
            notice: "\(things). The files are safe on the server.",
            restore: "Restore the files",
            allow: "Allow the deletion...",
            confirmTitle: "Delete \(n == 1 ? "1 item" : "\(n) items") for real?",
            confirmBody: "You are allowing the server to delete \(n == 1 ? "1 item" : "\(n) items"). They go to the trash of the space, and you can take them back from there.",
            confirmAllow: "Allow \(n == 1 ? "1 deletion" : "\(n) deletions")",
            confirmCancel: "Do not allow",
            restoredTitle: "Bringing the files back",
            restoredBody: "They come back in Finder in a few moments.",
            restoreFailedTitle: "Could not restore the files",
            restoreFailedBody: "Try again in a minute. The files are still safe on the server.")
    }
    static func italian(_ n: Int) -> GuardTexts {
        let things = n == 1 ? "È stata fermata 1 cancellazione" : "Sono state fermate \(n) cancellazioni"
        return GuardTexts(
            notice: "\(things). I file sono al sicuro sul server.",
            restore: "Ripristina i file",
            allow: "Consenti la cancellazione...",
            confirmTitle: n == 1 ? "Cancellare davvero 1 elemento?" : "Cancellare davvero \(n) elementi?",
            confirmBody: n == 1 ? "Stai permettendo al server di cancellare 1 elemento. Va nel cestino dello spazio e da lì puoi riprenderlo."
                                : "Stai permettendo al server di cancellare \(n) elementi. Vanno nel cestino dello spazio e da lì puoi riprenderli.",
            confirmAllow: n == 1 ? "Consenti 1 cancellazione" : "Consenti \(n) cancellazioni",
            confirmCancel: "Non consentire",
            restoredTitle: "Sto riportando i file",
            restoredBody: "Tornano nel Finder fra qualche istante.",
            restoreFailedTitle: "Non sono riuscito a ripristinare i file",
            restoreFailedBody: "Riprova fra un minuto. I file sono ancora al sicuro sul server.")
    }
}

/// The answers, as the host applies them to the state folder (no Apple calls): the files the extension then reads.
public enum GuardAnswers {
    public static let allowSeconds: TimeInterval = 600

    /// "Restore": the trip is answered (its file goes), the restore is recorded. The refused ids stay for the grace period.
    public static func restore(_ dir: StateDir, space: String, now: Date = Date()) {
        dir.write("guard-restore.json", GuardRestore(at: now.timeIntervalSince1970, space: space))
        dir.remove("guard-trip.json")
        dir.remove("guard-allow.json")
    }
    /// "Allow": ten minutes of permission; a restore that came before is void (it must not refuse what the person now allows).
    public static func allow(_ dir: StateDir, now: Date = Date()) {
        dir.write("guard-allow.json", GuardAllow(until: now.addingTimeInterval(allowSeconds).timeIntervalSince1970))
        dir.remove("guard-restore.json")
        dir.remove("guard-refused.json")
    }
}

/// Writes what the guard refused, as ONE step under one lock: the trip's count and the list of ids are written together, from the set of distinct
/// refused ids (a retry of the same delete does not count twice). Parallel deletes used to write the trip file out of order (a lower count landing last), so the menu said 12 while 15 ids
/// were recorded.
public final class GuardRecorder: @unchecked Sendable {
    private let lock = NSLock()
    public init() {}
    public func record(dir: StateDir?, guard g: DeleteGuard, space: String, id: String) {
        lock.lock(); defer { lock.unlock() }
        var f = dir?.read("guard-refused.json", as: GuardRefused.self).flatMap { $0.space == space ? $0 : nil } ?? GuardRefused(space: space)
        f.add(id)
        dir?.write("guard-refused.json", f)
        dir?.write("guard-trip.json", GuardTrip(since: (g.trippedSince ?? Date()).timeIntervalSince1970, refused: f.ids.count, space: space))   // DISTINCT items: the system's retries of the same delete do not raise it
    }
}
