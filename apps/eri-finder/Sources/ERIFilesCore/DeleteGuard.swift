// SPDX-License-Identifier: MPL-2.0
import Foundation

/// The guard against a mass delete (docs/dev/eri-files-finder.md section 12). Finder sends one `deleteItem` per item (a folder is ONE call
/// that takes everything below it), so a person who empties a big folder by mistake, or a sync that went wrong, would hand the server hundreds
/// of deletions in seconds. Deleting to the server's trash is recoverable, but a quiet disaster is still a disaster: past `limit` deletions
/// inside `window` seconds the guard TRIPS and every further delete is refused (nothing is sent: the item stays on the server, while on the Mac it stays gone and the system keeps
/// retrying the delete) until the person allows it. It stays tripped (a latch): a window that decays must not let the system's retries slip through.
public final class DeleteGuard: @unchecked Sendable {
    public struct Policy: Equatable, Sendable {
        public var window: TimeInterval, limit: Int
        public init(window: TimeInterval = 60, limit: Int = 25) { self.window = window; self.limit = limit }
    }
    public enum Verdict: Equatable, Sendable { case allow, block(tripped: Int) }

    public let policy: Policy
    private let now: @Sendable () -> Date
    private let lock = NSLock()
    private var events: [(at: Date, weight: Int)] = []
    private var trippedAt: Date?
    private var refused = 0

    public init(policy: Policy = Policy(), now: @escaping @Sendable () -> Date = { Date() }) { self.policy = policy; self.now = now }

    /// `weight`: how many things this one call removes (1 for a file; the number of entries below a folder, up to `limit + 1` is enough).
    /// `allowedUntil`: the person said "go ahead" until then: the delete is allowed and the latch is cleared.
    public func admit(weight: Int, allowedUntil: Date? = nil) -> Verdict {
        lock.lock(); defer { lock.unlock() }
        let t = now()
        if let a = allowedUntil, a > t { trippedAt = nil; refused = 0; events.append((t, weight)); return .allow }
        if trippedAt != nil { refused += 1; return .block(tripped: refused) }
        events.removeAll { t.timeIntervalSince($0.at) > policy.window }
        let total = events.reduce(0) { $0 + $1.weight } + weight
        if total > policy.limit { trippedAt = t; refused = 1; return .block(tripped: 1) }
        events.append((t, weight))
        return .allow
    }

    /// The person restored the stopped items: the latch is cleared and the window starts empty (the refused deletions were never done).
    public func reset() { lock.lock(); trippedAt = nil; refused = 0; events.removeAll(); lock.unlock() }

    public var isTripped: Bool { lock.lock(); defer { lock.unlock() }; return trippedAt != nil }
    public var refusedCount: Int { lock.lock(); defer { lock.unlock() }; return refused }
    public var trippedSince: Date? { lock.lock(); defer { lock.unlock() }; return trippedAt }
    /// Restore a trip that an earlier extension process recorded (the process can be stopped and started at any time).
    public func restoreTrip(since: Date?, refused: Int) { lock.lock(); trippedAt = since; self.refused = refused; lock.unlock() }
}

/// How many entries are below a folder, counted up to `cap` (more than that is "a lot" and the exact number is not needed).
/// It THROWS when a listing fails: a guard that counted a big folder as "1" because one page did not arrive would let it through.
public func countBelow(_ b: Backend, folder: String, cap: Int) throws -> Int {
    var count = 0
    var queue = [folder]
    while let f = queue.popLast(), count <= cap {
        var offset = 0
        while count <= cap {
            let p = try b.children(f, offset: offset, limit: 200)
            if p.items.isEmpty { break }
            for i in p.items { count += 1; if i.isDir { queue.append(i.id) } }
            offset += p.items.count
            if offset >= p.total { break }
        }
    }
    return count
}
