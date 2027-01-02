// SPDX-License-Identifier: MPL-2.0
// The long-lived poller of the host app (docs/dev/eri-files-finder.md section 12). The File Provider extension is stopped by the system when
// idle, so a timer inside it dies with it: this runs in the host (a menu-bar agent that starts at login). ONE request per round
// (`GET /v1/files/spaces` reports the head of every space), a state the menu can show, and a backoff that costs nothing while offline.
import Foundation

public struct SpaceHead: Equatable, Sendable {
    public let name: String
    public let anchor: Int64     // the server journal cursor packed as `ServerCursor` does
    public let role: Role
    public let kind: String?     // `personal`, a team space, ...: what the server says (used to place Desktop and Documents, section 14)
    public init(name: String, anchor: Int64, role: Role, kind: String? = nil) { self.name = name; self.anchor = anchor; self.role = role; self.kind = kind }
}

public enum LinkState: Equatable, Sendable {
    case starting
    case connected
    case offline(retryInSeconds: Int)
    case authFailed            // the token is revoked or expired: sign in again; polling stops until then
    case paused                // the Mac's network is down: nothing is sent at all
    case error(String)

    public var label: String {
        switch self {
        case .starting: return "starting"
        case .connected: return "connected"
        case let .offline(s): return "offline, next try in \(s) s"
        case .authFailed: return "sign in again"
        case .paused: return "waiting for the network"
        case let .error(m): return "error: \(m)"
        }
    }
}

public enum PollResult: Sendable { case heads([SpaceHead]), failed(BackendErrorCode) }

public struct PollOutcome: Equatable, Sendable {
    public var moved: [String] = []        // spaces whose working set must be signalled
    public var recovered = false           // the server is back after an outage: "server unreachable" errors are resolved
    public var nextDelay: TimeInterval?    // nil: stop until reset
}

/// The pure part: what a round's answer means, and how long to wait. No clock, no network, no randomness of its own.
public struct PollMachine: Sendable {
    public static let normal: TimeInterval = 5, maxBackoff: TimeInterval = 300
    public private(set) var state: LinkState = .starting
    public private(set) var failures = 0
    private var heads: [String: Int64] = [:]
    private var wasDown = false, started = false

    public init() {}

    /// `jitter` in 0..<1 spreads the retries of many Macs coming back at once.
    public mutating func ingest(_ r: PollResult, jitter: Double = 0.5) -> PollOutcome {
        var out = PollOutcome()
        switch r {
        case let .heads(list):
            failures = 0
            out.recovered = wasDown
            for h in list {
                if let old = heads[h.name], old != h.anchor { out.moved.append(h.name) }
                else if heads[h.name] == nil && wasDown { out.moved.append(h.name) }
                heads[h.name] = h.anchor
            }
            // the first answer after the agent started, and the first one after an outage, say "look at everything once": the server may have
            // moved while nobody was polling, and the system only asks again when told
            if wasDown || !started { out.moved = Array(Set(out.moved + list.map(\.name))).sorted() }
            started = true
            wasDown = false
            state = .connected
            out.nextDelay = Self.normal
        case let .failed(code):
            if code == .unauthorized {
                state = .authFailed; out.nextDelay = nil; return out
            }
            failures += 1
            wasDown = true
            let backoff = min(Self.maxBackoff, Self.normal * pow(2, Double(min(failures, 7))))
            let delay = (backoff * (0.75 + 0.5 * min(max(jitter, 0), 0.999))).rounded()
            switch code {
            case .offline, .transport: state = .offline(retryInSeconds: Int(delay))
            default: state = .error(code.rawValue)
            }
            out.nextDelay = delay
        }
        return out
    }

    /// The person signed in again (or the network came back): start from scratch.
    public mutating func reset() { self = PollMachine() }
}

/// The runner: a serial queue, one outstanding request, one-shot timers. `fetch` blocks (it is the network).
public final class Poller: @unchecked Sendable {
    private let queue = DispatchQueue(label: "eri.files.poller")
    private let fetch: @Sendable () throws -> [SpaceHead]
    private let onMoved: @Sendable ([String]) -> Void
    private let onRecovered: @Sendable () -> Void
    private let onState: @Sendable (LinkState) -> Void
    private var machine = PollMachine()
    private var timer: DispatchSourceTimer?
    private var running = false, networkUp = true
    private var times: [Date] = []                       // the last rounds, to measure the real interval (App Nap)
    private let timesLock = NSLock()
    /// Safe to call from any thread: the runner appends on its own queue while the host reads from the main one.
    public var roundTimes: [Date] { timesLock.lock(); defer { timesLock.unlock() }; return times }

    public init(fetch: @escaping @Sendable () throws -> [SpaceHead], onMoved: @escaping @Sendable ([String]) -> Void,
                onRecovered: @escaping @Sendable () -> Void = {}, onState: @escaping @Sendable (LinkState) -> Void) {
        self.fetch = fetch; self.onMoved = onMoved; self.onRecovered = onRecovered; self.onState = onState
    }

    public func start() { queue.async { self.running = true; self.machine.reset(); self.schedule(after: 0) } }
    public func stop() { queue.async { self.running = false; self.timer?.cancel(); self.timer = nil } }
    /// The Mac's network path changed (Network.framework in the host). Down: the timer is cancelled and nothing is sent. Up: a round now.
    public func setNetwork(up: Bool) {
        queue.async {
            self.networkUp = up
            guard self.running else { return }
            if up { self.schedule(after: 1) } else { self.timer?.cancel(); self.timer = nil; self.onState(.paused) }
        }
    }
    public func pollNow() { queue.async { if self.running && self.networkUp { self.schedule(after: 0) } } }
    public func signedInAgain() { queue.async { self.machine.reset(); if self.running { self.schedule(after: 0) } } }

    private func schedule(after: TimeInterval) {
        timer?.cancel()
        let t = DispatchSource.makeTimerSource(queue: queue)
        t.schedule(deadline: .now() + after)
        t.setEventHandler { [weak self] in self?.round() }
        t.resume()
        timer = t
    }

    private func round() {
        guard running, networkUp else { return }
        let result: PollResult
        do { result = .heads(try fetch()) }
        catch let e as BackendErrorCode { result = .failed(e) }
        catch { result = .failed(.transport) }
        timesLock.lock(); times.append(Date()); if times.count > 64 { times.removeFirst() }; timesLock.unlock()
        let before = machine.state
        let out = machine.ingest(result, jitter: Double.random(in: 0..<1))
        if out.recovered { onRecovered() }
        if !out.moved.isEmpty { onMoved(out.moved) }
        if machine.state != before || out.recovered { onState(machine.state) }
        else if case .offline = machine.state { onState(machine.state) }
        if let d = out.nextDelay { schedule(after: d) } else { timer = nil }
    }
}
