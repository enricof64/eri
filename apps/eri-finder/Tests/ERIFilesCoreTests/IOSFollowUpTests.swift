// SPDX-License-Identifier: MPL-2.0
// Follow-ups of the iOS File Provider (docs/dev/eri-files-ios-provider.md): memory, sign-out, refresh throttle, offline latch. Invented data only.
import XCTest
@testable import ERIFilesCore

final class MemoryTests: XCTestCase {
    // The pool itself only exists on Apple platforms and its effect (peak footprint) can only be measured there: the Mac run of the
    // download and upload checks does that. What is tested here is that the wrapper is transparent: value, error, and the piecewise hash.
    func testTheWrapperReturnsAndRethrows() {
        XCTAssertEqual(inAutoreleasePool { 41 + 1 }, 42)
        struct Boom: Error {}
        XCTAssertThrowsError(try inAutoreleasePool { throw Boom() }) { XCTAssertTrue($0 is Boom) }
    }

    func testAFileLargerThanOnePieceKeepsItsHash() throws {
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent("eri-mem-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: dir) }
        var bytes = Data(count: (3 << 20) + 12345)          // three pieces of 1 MiB and a tail
        for i in 0..<bytes.count { bytes[i] = UInt8(truncatingIfNeeded: i &* 31 &+ 7) }
        let f = dir.appendingPathComponent("nova.bin")
        try bytes.write(to: f)
        XCTAssertEqual(try Blake3.hex(ofFile: f), Blake3.hex(of: bytes))
        let empty = dir.appendingPathComponent("empty.bin")
        try Data().write(to: empty)
        XCTAssertEqual(try Blake3.hex(ofFile: empty), Blake3.hex(of: Data()))
    }
}

final class SignOutTests: XCTestCase {
    func testASignOutRemovesEveryDomainAndTheAccountFilesOnly() {
        let plan = planSignOut(registered: ["nova-docs", "family"],
                               stateFiles: ["settings.json", "ios-heads.json", "guard-trip.json", "guard-allow.json", "role-nova-docs.json", "ext-last-error.json", "notes.txt"])
        XCTAssertEqual(plan.removeDomains, ["family", "nova-docs"])
        XCTAssertEqual(plan.removeFiles, ["ext-last-error.json", "guard-allow.json", "guard-trip.json", "ios-heads.json", "role-nova-docs.json", "settings.json"])
    }

    func testTheFilesGoFromTheStateFolder() throws {
        let dir = StateDir(FileManager.default.temporaryDirectory.appendingPathComponent("eri-state-\(UUID().uuidString)"))
        defer { try? FileManager.default.removeItem(at: dir.url) }
        dir.write("settings.json", SharedSettings(server: "https://files.example.org"))
        dir.write("ios-heads.json", RememberedHeads(heads: ["nova-docs": 3]))
        dir.write("keep.txt", "x")
        XCTAssertEqual(Set(dir.names()), ["settings.json", "ios-heads.json", "keep.txt"])
        for n in planSignOut(registered: [], stateFiles: dir.names()).removeFiles { dir.remove(n) }
        XCTAssertEqual(dir.names(), ["keep.txt"])
        XCTAssertNil(dir.read("settings.json", as: SharedSettings.self))
    }

    func testASignedOutLoginIsTheOnlyOneThatRemoves() {
        XCTAssertEqual(ProviderLogin.parse(#"{"state":"signed_out"}"#), .signedOut)
        XCTAssertEqual(ProviderLogin.parse(#"{"state":"unknown"}"#), .unknown)
        XCTAssertEqual(ProviderLogin.parse("not json"), .unknown)
        XCTAssertEqual(ProviderLogin.parse(nil), .unknown)
    }
}

final class ThrottleAndLatchTests: XCTestCase {
    final class Clock: @unchecked Sendable { var t = Date(timeIntervalSince1970: 1_800_000_000) }

    func testOneRefreshPerInterval() {
        let c = Clock()
        let th = RefreshThrottle(interval: 20, now: { c.t })
        XCTAssertTrue(th.admit())
        c.t = c.t.addingTimeInterval(5)
        XCTAssertFalse(th.admit())
        c.t = c.t.addingTimeInterval(16)
        XCTAssertTrue(th.admit())
        XCTAssertFalse(th.admit())
    }

    func testTheLatchStartsOneProbeChainAndClearsOnce() {
        let l = OfflineLatch()
        XCTAssertFalse(l.noteFailure(BackendErrorCode.unauthorized), "a refusal means the server is there")
        XCTAssertFalse(l.clear())
        XCTAssertTrue(l.noteFailure(BackendErrorCode.offline))
        XCTAssertFalse(l.noteFailure(BackendErrorCode.transport), "one chain at a time")
        XCTAssertTrue(l.isFailing)
        XCTAssertTrue(l.clear(), "the system is told the error is resolved")
        XCTAssertFalse(l.clear())
        XCTAssertTrue(l.noteFailure(BackendErrorCode.transport), "a later outage starts a new chain")
    }

    func testTheProbePausesGrowThenStop() {
        XCTAssertEqual((0..<OfflineLatch.maxAttempts).map(OfflineLatch.delay(attempt:)), [5, 10, 20, 60, 60, 60, 60, 60, 60, 60])
    }
}

final class TrashViewTests: XCTestCase {
    func entry(_ id: Int64, _ path: String) -> TrashEntry { TrashEntry(id: id, path: path, size: 3, isDir: false, deletedAt: Date(timeIntervalSince1970: 1_800_000_000 + Double(id))) }

    func testTheWholeTrashIsReadAcrossPagesWithOneNamingAndACap() throws {
        let fake = FakeTrashBackend((1...5).map { entry(Int64($0), $0 <= 2 ? "a/soup.txt" : "n\($0).txt") })
        let all = try loadTrash(fake, pageSize: 2)
        XCTAssertEqual(all.count, 5)
        XCTAssertEqual(Set(all.map(\.displayName)).count, 5, "names are unique across pages")
        XCTAssertEqual(try loadTrash(fake, pageSize: 2, cap: 3).count, 3)
    }

    func testChangesAreDiffedAndNoBaselineMeansStartAgain() throws {
        let fake = FakeTrashBackend([entry(1, "a.txt"), entry(2, "b.txt")])
        let v = TrashView()
        XCTAssertFalse(v.hasBaseline)
        XCTAssertNil(v.replace(with: try loadTrash(fake)), "first time: no baseline")
        XCTAssertNotNil(v.item(TrashIdentifier.of(1)))
        try fake.purgeTrash(1)
        let d = try XCTUnwrap(v.replace(with: try loadTrash(fake)))
        XCTAssertEqual(d.deleted, [TrashIdentifier.of(1)])
        XCTAssertTrue(d.updated.isEmpty)
        let again = try XCTUnwrap(v.replace(with: try loadTrash(fake)))
        XCTAssertTrue(again.updated.isEmpty && again.deleted.isEmpty)
    }

    func testARestoreOrPurgeThroughTheContainer() throws {
        let fake = FakeTrashBackend([entry(1, "a.txt")])
        let c = TrashContainer(fake)
        XCTAssertEqual(c.interpretMove(identifier: TrashIdentifier.of(1), toParent: "folder-1"), .restore(1))
        XCTAssertEqual(c.interpretMove(identifier: TrashIdentifier.of(1), toParent: TrashIdentifier.container), .refuse)
    }
}
