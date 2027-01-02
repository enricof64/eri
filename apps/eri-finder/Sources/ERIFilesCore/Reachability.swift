// SPDX-License-Identifier: MPL-2.0
// Two small gates the extension uses (docs/dev/eri-files-ios-provider.md sections 4 and 5). No Apple types: tested on Linux.
import Foundation

/// Opening a folder in the Files app is the only moment the extension learns that the person is looking: it then asks the system to look
/// for changes (`signalEnumerator(for: .workingSet)`). This lets one request through every `interval` seconds, so that opening ten folders in
/// a row asks the server once, and a signal that provokes another enumeration cannot loop.
public final class RefreshThrottle: @unchecked Sendable {
    public let interval: TimeInterval
    private let now: @Sendable () -> Date
    private let lock = NSLock()
    private var last: Date?
    public init(interval: TimeInterval = 20, now: @escaping @Sendable () -> Date = { Date() }) { self.interval = interval; self.now = now }
    /// `true` at most once per `interval`.
    public func admit() -> Bool {
        lock.lock(); defer { lock.unlock() }
        let t = now()
        if let l = last, t.timeIntervalSince(l) < interval { return false }
        last = t
        return true
    }
}

/// "The server does not answer" as a state, so that the system is told when it answers again. An error the system holds as
/// `serverUnreachable` is retried by the system on its own schedule, which can be minutes; `signalErrorResolved` makes it retry now. The extension
/// cannot know the server is back unless it looks, so after the first failure it probes a few times with growing pauses, then stops
/// (the host app's next round and the system's own retries take over; nothing polls for ever).
public final class OfflineLatch: @unchecked Sendable {
    public static let maxAttempts = 14
    /// The pause before probe number `attempt` (0-based): 3 s, 5 s, 10 s, 15 s, 20 s, then 30 s (about 7 minutes in all). Short at first: a person is
    /// watching the failed screen.
    public static func delay(attempt: Int) -> TimeInterval { let d: [TimeInterval] = [3, 5, 10, 15, 20]; return attempt >= 0 && attempt < d.count ? d[attempt] : 30 }

    private let lock = NSLock()
    private var failing = false
    public init() {}

    /// A request failed. `true` means the caller should start the probe chain (it is the first failure since the last resolution).
    @discardableResult
    public func noteFailure(_ error: Error) -> Bool {
        guard Self.isUnreachable(error) else { return false }
        lock.lock(); defer { lock.unlock() }
        if failing { return false }
        failing = true
        return true
    }

    /// The server answered (or the probes ran out). `true` when it had been failing: the caller tells the system the error is resolved.
    @discardableResult
    public func clear() -> Bool {
        lock.lock(); defer { lock.unlock() }
        let was = failing
        failing = false
        return was
    }

    public var isFailing: Bool { lock.lock(); defer { lock.unlock() }; return failing }

    /// Offline and transport errors are the ones the system reports as `serverUnreachable`; a refusal (401, 403) means the server is there.
    public static func isUnreachable(_ error: Error) -> Bool {
        guard let c = error as? BackendErrorCode else { return false }
        return failure(for: c) == .serverUnreachable
    }
}
