// SPDX-License-Identifier: MPL-2.0
import Foundation

// The order in which the host takes the spaces out of the Finder and puts them back (docs/dev/eri-files-finder.md section 12.3a).
// Foundation only: the Apple calls sit behind `DomainSystem`, and the host gives the real ones.
//
// Why an order at all: `NSFileProviderManager.remove` hands back its completion when the request was accepted, and the system tears the
// domain down after that (the extension is stopped, the folder is emptied). One observation on a Mac: "Remove spaces" followed at once by
// "Show spaces" left the folder unresponsive for about 1 min 30 s and it came back after about 3 min, with File Provider errors -1005
// (`noSuchItem`) in the log: the system still asked for items of the old domain that was being torn down. So:
//   remove: ask, await the completion of each, then WAIT until the domain list no longer has them (bounded);
//   add:    never add while the same identifier is still listed (remove it first, wait), await the completion of each add, check the
//           domain is listed, then signal the working set of each, so the system lists it again now and not on its own schedule.
// Whether this removes the delay is NOT known from Linux: see section 12.5.

public protocol DomainSystem: Sendable {
    /// The identifiers of the domains the system lists now.
    func listed() async -> [String]
    func remove(_ id: String) async throws
    func add(_ id: String, displayName: String) async throws
    func signalWorkingSet(_ id: String) async throws
    func sleep(_ seconds: Double) async
}

public struct DomainSequence: Sendable {
    public struct Report: Equatable, Sendable {
        public var removed: [String] = [], added: [String] = [], signalled: [String] = []
        /// Something did not go through: `(step, id)`. The steps are `remove`, `gone` (still listed after the wait), `add`, `listed` (not listed after the add), `signal`.
        public var problems: [Problem] = []
        public struct Problem: Equatable, Sendable { public let step: String, id: String; public init(_ step: String, _ id: String) { self.step = step; self.id = id } }
        public var ok: Bool { problems.isEmpty }
    }
    public let system: DomainSystem
    /// How long to wait for the list to change, and how often to look.
    public let waitSeconds: Double, pollSeconds: Double
    public init(system: DomainSystem, waitSeconds: Double = 60, pollSeconds: Double = 0.5) { self.system = system; self.waitSeconds = waitSeconds; self.pollSeconds = pollSeconds }

    /// Until `done(listed)`, or the time is up. Time is counted in the sleeps, so a fake system that sleeps for nothing still ends.
    private func wait(until done: ([String]) -> Bool) async -> Bool {
        var waited = 0.0
        while true {
            if done(await system.listed()) { return true }
            if waited >= waitSeconds { return false }
            await system.sleep(pollSeconds); waited += pollSeconds
        }
    }

    /// Take out `ids` (every listed domain when nil) and return once the system no longer lists them.
    public func remove(_ ids: [String]? = nil) async -> Report {
        var r = Report()
        var target = ids
        if target == nil { target = await system.listed() }
        for id in target ?? [] {
            do { try await system.remove(id); r.removed.append(id) } catch { r.problems.append(.init("remove", id)) }
        }
        let asked = r.removed
        let goneInTime = asked.isEmpty ? true : await wait(until: { l in asked.allSatisfy { !l.contains($0) } })
        if !goneInTime {
            let l = await system.listed()
            for id in asked where l.contains(id) { r.problems.append(.init("gone", id)) }
        }
        return r
    }

    /// Put the spaces in: `plans` are (identifier, display name).
    public func add(_ plans: [(id: String, name: String)]) async -> Report {
        var r = Report()
        // a domain with the same identifier still there (or half gone) is taken out first, and its going is awaited
        let stale = Set(await system.listed()).intersection(plans.map(\.id))
        if !stale.isEmpty {
            let rr = await remove(plans.map(\.id).filter { stale.contains($0) })
            r.problems += rr.problems
            if !rr.ok { return r }   // never add on top of a domain that is still being torn down
        }
        for p in plans {
            do { try await system.add(p.id, displayName: p.name); r.added.append(p.id) } catch { r.problems.append(.init("add", p.id)) }
        }
        let want = r.added
        let listedInTime = want.isEmpty ? true : await wait(until: { l in want.allSatisfy { l.contains($0) } })
        if !listedInTime {
            let l = await system.listed()
            for id in want where !l.contains(id) { r.problems.append(.init("listed", id)) }
        }
        for id in want {
            do { try await system.signalWorkingSet(id); r.signalled.append(id) } catch { r.problems.append(.init("signal", id)) }
        }
        return r
    }
}
