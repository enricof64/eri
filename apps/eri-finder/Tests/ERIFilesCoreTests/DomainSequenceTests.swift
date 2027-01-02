// SPDX-License-Identifier: MPL-2.0
import XCTest
@testable import ERIFilesCore

/// A system that tears a removed domain down only after `tearDownPolls` looks at the list, and records the order of the calls.
private final class FakeSystem: DomainSystem, @unchecked Sendable {
    private let lock = NSLock()
    var domains: [String], calls: [String] = [], tearDownPolls: Int, dying: [String: Int] = [:]
    var failAdd: Set<String> = [], neverGone = false
    init(domains: [String] = [], tearDownPolls: Int = 0) { self.domains = domains; self.tearDownPolls = tearDownPolls }
    private func locked<T>(_ body: () -> T) -> T { lock.lock(); defer { lock.unlock() }; return body() }
    func listed() async -> [String] {
        locked {
            for (id, n) in dying { if n <= 0 { if !neverGone { domains.removeAll { $0 == id } }; dying[id] = nil } else { dying[id] = n - 1 } }
            return domains
        }
    }
    func remove(_ id: String) async throws { locked { calls.append("remove \(id)"); dying[id] = tearDownPolls } }
    func add(_ id: String, displayName: String) async throws {
        let fail = locked { () -> Bool in
            calls.append("add \(id)")
            if failAdd.contains(id) { return true }
            domains.append(id); return false
        }
        if fail { throw NSError(domain: "t", code: 1) }
    }
    func signalWorkingSet(_ id: String) async throws { locked { calls.append("signal \(id)") } }
    func sleep(_ seconds: Double) async {}
}

final class DomainSequenceTests: XCTestCase {
    func testRemoveReturnsOnlyWhenTheListNoLongerHasTheDomain() async {
        let s = FakeSystem(domains: ["a", "b"], tearDownPolls: 3)
        let r = await DomainSequence(system: s).remove()
        XCTAssertTrue(r.ok); XCTAssertEqual(r.removed, ["a", "b"])
        XCTAssertEqual(s.domains, [])
    }
    func testAddAfterARemoveThatIsStillDyingWaitsForTheRemovalThenAddsThenSignals() async {
        let s = FakeSystem(domains: ["a"], tearDownPolls: 4)
        let seq = DomainSequence(system: s)
        _ = await seq.remove(["a"])
        let r = await seq.add([(id: "a", name: "Nova")])
        XCTAssertTrue(r.ok)
        XCTAssertEqual(s.calls, ["remove a", "add a", "signal a"], "the add comes after the domain is gone, the signal after the add")
    }
    func testAddOnTopOfAStaleDomainRemovesItFirstAndAwaitsIt() async {
        let s = FakeSystem(domains: ["a"], tearDownPolls: 2)
        let r = await DomainSequence(system: s).add([(id: "a", name: "Nova"), (id: "b", name: "Luna")])
        XCTAssertTrue(r.ok)
        XCTAssertEqual(s.calls, ["remove a", "add a", "add b", "signal a", "signal b"])
        XCTAssertEqual(Set(s.domains), ["a", "b"])
    }
    func testAddNeverGoesOnTopOfADomainThatDoesNotGo() async {
        let s = FakeSystem(domains: ["a"], tearDownPolls: 1); s.neverGone = true
        let r = await DomainSequence(system: s, waitSeconds: 3, pollSeconds: 1).add([(id: "a", name: "Nova")])
        XCTAssertFalse(r.ok); XCTAssertTrue(r.problems.contains(.init("gone", "a")))
        XCTAssertFalse(s.calls.contains("add a"))
        XCTAssertTrue(r.added.isEmpty)
    }
    func testAFailedAddIsReportedAndTheOthersStillGo() async {
        let s = FakeSystem(); s.failAdd = ["a"]
        let r = await DomainSequence(system: s).add([(id: "a", name: "Nova"), (id: "b", name: "Luna")])
        XCTAssertEqual(r.problems, [.init("add", "a")]); XCTAssertEqual(r.added, ["b"]); XCTAssertEqual(r.signalled, ["b"])
    }
    func testAnEmptySystemRemovesNothingAndSucceeds() async {
        let r = await DomainSequence(system: FakeSystem()).remove()
        XCTAssertTrue(r.ok); XCTAssertEqual(r.removed, [])
    }
}

final class MenuPlanTests: XCTestCase {
    private func actions(_ m: [MenuEntry]) -> [MenuAction] { m.compactMap { if case let .action(a, _, _) = $0 { return a } else { return nil } } }
    func testTheNoticeIsOnTopAndTheActionsKeepTheirOrderWithOrWithoutIt() {
        let plain = MenuPlan.build(state: .connected, refused: nil, loginOn: false, language: "en")
        let tripped = MenuPlan.build(state: .connected, refused: 15, loginOn: false, language: "en")
        XCTAssertEqual(actions(plain), [.connect, .showSpaces, .removeSpaces, .openAtLogin, .quit])
        XCTAssertEqual(actions(tripped), [.restore, .allow, .connect, .showSpaces, .removeSpaces, .openAtLogin, .quit])
        XCTAssertEqual(Array(tripped.dropFirst(4)), plain, "everything after the notice block is the plain menu, unchanged")
        if case .notice = tripped[0] {} else { XCTFail("the notice is the first entry") }
    }
    func testZeroRefusedIsNoNotice() {
        XCTAssertEqual(MenuPlan.build(state: .connected, refused: 0, loginOn: false, language: "it"), MenuPlan.build(state: .connected, refused: nil, loginOn: false, language: "it"))
    }
    func testItalianAndTheLoginCheckMark() {
        let m = MenuPlan.build(state: .connected, refused: 1, loginOn: true, language: "it-IT")
        XCTAssertTrue(m.contains(.action(.restore, title: "Ripristina i file", on: false)))
        XCTAssertTrue(m.contains(.action(.openAtLogin, title: "Apri all'accesso", on: true)))
        XCTAssertTrue(m.contains(.state("ERI Files: collegato")))
    }
}

final class GuardResetTests: XCTestCase {
    private func dir() -> StateDir { StateDir(FileManager.default.temporaryDirectory.appendingPathComponent("eri-reset-\(UUID().uuidString)")) }
    func testResetRemovesTheThreeGuardFilesAndKeepsTheAllowance() {
        let d = dir(); defer { try? FileManager.default.removeItem(at: d.url) }
        let rec = GuardRecorder(), g = DeleteGuard(policy: .init(window: 60, limit: 0))
        for id in ["a", "b"] { _ = g.admit(weight: 1); rec.record(dir: d, guard: g, space: "s", id: id) }
        d.write("guard-restore.json", GuardRestore(at: 1, space: "s", ids: ["a"]))
        d.write("guard-allow.json", GuardAllow(until: 99))
        rec.reset(dir: d)
        XCTAssertNil(d.read("guard-trip.json", as: GuardTrip.self)); XCTAssertNil(d.read("guard-refused.json", as: GuardRefused.self))
        XCTAssertNil(d.read("guard-restore.json", as: GuardRestore.self))
        XCTAssertNotNil(d.read("guard-allow.json", as: GuardAllow.self))
        rec.reset(dir: d); rec.reset(dir: nil)   // twice, and with no folder: nothing to fail
    }
    func testAfterAResetANewRunStartsFromZero() {
        let d = dir(); defer { try? FileManager.default.removeItem(at: d.url) }
        let rec = GuardRecorder(), g = DeleteGuard(policy: .init(window: 60, limit: 0))
        for id in ["a", "b", "c"] { _ = g.admit(weight: 1); rec.record(dir: d, guard: g, space: "s", id: id) }
        rec.reset(dir: d)
        _ = g.admit(weight: 1); rec.record(dir: d, guard: g, space: "s", id: "z")
        XCTAssertEqual(d.read("guard-trip.json", as: GuardTrip.self)?.refused, 1)
    }
}
