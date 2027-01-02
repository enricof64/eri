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
        XCTAssertEqual((0..<OfflineLatch.maxAttempts).map(OfflineLatch.delay(attempt:)), [2, 5, 5, 5, 5, 5, 5, 5, 5, 5, 5, 5, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30])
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

final class TrashIdMapTests: XCTestCase {
    func entry(_ id: Int64, _ path: String, _ t: Double) -> TrashEntry { TrashEntry(id: id, path: path, size: 1, isDir: false, deletedAt: Date(timeIntervalSince1970: t)) }

    func testOriginalIdAndEntryIdBothResolveAndTheMapSurvivesARestart() {
        let dir = StateDir(FileManager.default.temporaryDirectory.appendingPathComponent("eri-tmap-\(UUID().uuidString)"))
        defer { try? FileManager.default.removeItem(at: dir.url) }
        XCTAssertEqual(TrashIdMap.resolve(TrashIdentifier.of(9), in: dir), 9)
        XCTAssertNil(TrashIdMap.resolve("file-nova", in: dir))
        TrashIdMap.record("file-nova", trashId: 9, in: dir)
        XCTAssertEqual(TrashIdMap.resolve("file-nova", in: dir), 9, "read back from disk: a new process sees it")
        XCTAssertNil(TrashIdMap.resolve("other", in: dir))
        TrashIdMap.forget(trashId: 9, in: dir)
        XCTAssertNil(TrashIdMap.resolve("file-nova", in: dir))
        XCTAssertNil(TrashIdMap.resolve("file-nova", in: nil))
    }

    func testTheMapIsBounded() {
        var m = TrashIdMap()
        for i in 0..<(TrashIdMap.cap + 5) { m.set("f\(i)", trashId: Int64(i)) }
        XCTAssertNil(m.lookup("f0"))
        XCTAssertEqual(m.lookup("f\(TrashIdMap.cap + 4)"), Int64(TrashIdMap.cap + 4))
        XCTAssertEqual(m.ids.count, TrashIdMap.cap)
    }

    func testTheEntryOfADeleteIsTheNewestAtThatPathAndRecoverAndDeleteUseIt() throws {
        let fake = FakeTrashBackend([entry(1, "Docs/a.txt", 100), entry(2, "Docs/a.txt", 200), entry(3, "Docs/b.txt", 300)])
        let items = try loadTrash(fake)
        let mine = try XCTUnwrap(TrashIdMap.entry(forPath: "Docs/a.txt", in: items))
        XCTAssertEqual(mine.identifier, TrashIdentifier.of(2))
        XCTAssertNil(TrashIdMap.entry(forPath: "Docs/none.txt", in: items))
        // the two paths of the extension, on the core types: Recover is a restore of the mapped entry, Delete a purge of it
        var map = TrashIdMap(); map.set("file-a", trashId: 2)
        let c = TrashContainer(fake)
        XCTAssertEqual(c.interpretMove(identifier: TrashIdentifier.of(try XCTUnwrap(map.lookup("file-a"))), toParent: "folder-docs"), .restore(2))
        try c.restore(TrashIdentifier.of(2))
        XCTAssertEqual(fake.restored, [2])
        try c.purge(TrashIdentifier.of(3))
        XCTAssertEqual(try loadTrash(fake).map(\.identifier), [TrashIdentifier.of(1)])
    }
}

final class TrashIdentityTests: XCTestCase {
    func item(_ id: Int64, _ path: String) -> TrashItem {
        trashItems([TrashEntry(id: id, path: path, size: 1, isDir: false, deletedAt: Date(timeIntervalSince1970: 1_800_000_000))])[0]
    }

    func testTheEntryShowsTheOriginalIdAndVersionsWhenKnown() {
        var m = TrashIdMap()
        m.set("file-nova", trashId: 4, content: "7-abc", metadata: "12")
        XCTAssertEqual(m.original(forTrashId: 4), "file-nova")
        XCTAssertNil(m.original(forTrashId: 5))
        let known = TrashIdMap.identity(of: item(4, "Docs/nova.txt"), in: m)
        XCTAssertEqual(known.id, "file-nova"); XCTAssertEqual(known.content, "7-abc"); XCTAssertEqual(known.metadata, "12")
        let unknown = TrashIdMap.identity(of: item(5, "Docs/luna.txt"), in: m)
        XCTAssertEqual(unknown.id, TrashIdentifier.of(5), "the entry's own id is the fallback")
        m.remove(trashId: 4)
        XCTAssertNil(m.original(forTrashId: 4)); XCTAssertNil(m.itemVersions("file-nova"))
    }

    func testTheSameVersionsComeBackFromDisk() {
        let dir = StateDir(FileManager.default.temporaryDirectory.appendingPathComponent("eri-tid-\(UUID().uuidString)"))
        defer { try? FileManager.default.removeItem(at: dir.url) }
        TrashIdMap.record("file-nova", trashId: 4, content: "7-abc", metadata: "12", in: dir)
        let m = TrashIdMap.load(dir)
        XCTAssertEqual(m.itemVersions("file-nova")?.content, "7-abc")
        XCTAssertEqual(TrashIdMap.identity(of: item(4, "Docs/nova.txt"), in: m).id, "file-nova")
    }

    func testARemovalIsReportedWithTheIdTheSystemKnows() {
        let v = TrashView()
        v.noteDisplay(TrashIdentifier.of(4), as: "file-nova")
        XCTAssertEqual(v.shownID(TrashIdentifier.of(4)), "file-nova")
        XCTAssertEqual(v.shownID(TrashIdentifier.of(9)), TrashIdentifier.of(9))
    }
}
