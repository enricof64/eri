// SPDX-License-Identifier: MPL-2.0
import XCTest
@testable import ERIFilesCore

private func entry(_ id: Int64, _ path: String, dir: Bool = false, at t: Double = 1_700_000_000) -> TrashEntry {
    TrashEntry(id: id, path: path, size: 10, isDir: dir, deletedAt: Date(timeIntervalSince1970: t + Double(id)))
}

final class TrashTests: XCTestCase {
    func testParsesTheServerPage() throws {
        let json = #"{"trash":[{"id":7,"path":"Recipes/soup.txt","size":4,"is_dir":false,"ts":1700000000},{"id":6,"path":"Old","size":0,"is_dir":true,"ts":1700000000000}],"next_offset":2}"#
        let p = try TrashWire.parse(Data(json.utf8))
        XCTAssertEqual(p.nextOffset, 2)
        XCTAssertEqual(p.entries.map(\.id), [7, 6])
        XCTAssertEqual(p.entries[0].name, "soup.txt")
        XCTAssertEqual(p.entries[0].formerFolder, "Recipes")
        XCTAssertEqual(p.entries[1].formerFolder, "")
        XCTAssertEqual(p.entries[1].deletedAt, Date(timeIntervalSince1970: 1_700_000_000), "milliseconds are read as such")
        XCTAssertThrowsError(try TrashWire.parse(Data("{}".utf8)))
    }

    func testIdentifiersRoundTripAndForeignOnesAreNotTrash() {
        XCTAssertEqual(TrashIdentifier.entry(TrashIdentifier.of(42)), 42)
        XCTAssertNil(TrashIdentifier.entry(TrashIdentifier.container))
        XCTAssertNil(TrashIdentifier.entry("root"))
        XCTAssertNil(TrashIdentifier.entry("eri.trash.-3"))
        XCTAssertTrue(TrashIdentifier.isTrash(TrashIdentifier.container))
        XCTAssertFalse(TrashIdentifier.isTrash("f1"))
    }

    func testRoutes() {
        XCTAssertEqual(TrashRoute.list(offset: 200, limit: 200), TrashRoute(method: "GET", path: "/trash", query: ["limit=200", "offset=200"]))
        XCTAssertEqual(TrashRoute.restore(7), TrashRoute(method: "POST", path: "/trash/7/restore", query: []))
        XCTAssertEqual(TrashRoute.purge(7), TrashRoute(method: "DELETE", path: "/trash/7", query: []))
    }

    func testNamesAreUniqueInAPageAndKeepTheExtension() {
        let items = trashItems([entry(1, "a/soup.txt"), entry(2, "b/soup.txt"), entry(3, "notes.md"), entry(4, "x/Photos.2024", dir: true), entry(5, "y/Photos.2024", dir: true)])
        XCTAssertEqual(items.map(\.displayName), ["soup (1).txt", "soup (2).txt", "notes.md", "Photos.2024 (4)", "Photos.2024 (5)"])
        XCTAssertEqual(Set(items.map(\.displayName)).count, 5)
        XCTAssertEqual(items[2].formerPlace, "/")
        XCTAssertEqual(items[0].formerPlace, "a")
    }

    func testListingPagesNewestFirstAndTheLastPageHasNoToken() throws {
        let fake = FakeTrashBackend((1...5).map { entry(Int64($0), "f\($0).txt") })
        let c = TrashContainer(fake, pageSize: 2)
        var ids: [Int64] = [], page: Data? = nil, pages = 0
        repeat {
            let l = try c.listing(page: page)
            ids += l.items.compactMap { TrashIdentifier.entry($0.identifier) }
            page = l.next; pages += 1
        } while page != nil
        XCTAssertEqual(ids, [5, 4, 3, 2, 1]); XCTAssertEqual(pages, 3)
    }

    func testRestoreAndPurgeGoThroughAndARestoredEntryLeavesTheTrash() throws {
        let fake = FakeTrashBackend([entry(1, "a.txt"), entry(2, "b.txt")])
        let c = TrashContainer(fake)
        try c.restore(TrashIdentifier.of(1))
        XCTAssertEqual(fake.restored, [1])
        try c.purge(TrashIdentifier.of(2))
        XCTAssertEqual(try c.listing(page: nil).items.count, 0)
        XCTAssertThrowsError(try c.restore(TrashIdentifier.of(1))) { XCTAssertEqual($0 as? BackendErrorCode, .notFound) }
        XCTAssertThrowsError(try c.restore("f1")) { XCTAssertEqual($0 as? BackendErrorCode, .notFound) }
    }

    func testErrorsPassThrough() {
        let fake = FakeTrashBackend([entry(1, "a.txt")])
        fake.failNext = .forbidden
        XCTAssertThrowsError(try TrashContainer(fake).purge(TrashIdentifier.of(1))) { XCTAssertEqual($0 as? BackendErrorCode, .forbidden) }
    }

    func testMovesOutOfTheTrashRestoreAndIntoItAreRefused() {
        let c = TrashContainer(FakeTrashBackend())
        XCTAssertEqual(c.interpretMove(identifier: TrashIdentifier.of(9), toParent: "d1"), .restore(9))
        XCTAssertEqual(c.interpretMove(identifier: TrashIdentifier.of(9), toParent: TrashIdentifier.container), .refuse)
        XCTAssertEqual(c.interpretMove(identifier: "f1", toParent: TrashIdentifier.container), .refuse)
        XCTAssertEqual(c.interpretMove(identifier: "f1", toParent: "d1"), .notTrash)
    }
}

final class DecorationTests: XCTestCase {
    func testAQuietItemIsSynced() {
        let d = decoration(for: ItemSyncInfo())
        XCTAssertEqual(d.badge, .synced); XCTAssertEqual(d.identifier, "eri.sync.synced"); XCTAssertNil(d.fraction)
    }
    func testProgressHasAFractionOnlyWhenTheTotalIsKnown() {
        let d = decoration(for: ItemSyncInfo(uploading: true, bytesDone: 25, bytesTotal: 100))
        XCTAssertEqual(d.badge, .inProgress); XCTAssertEqual(d.fraction, 0.25); XCTAssertEqual(d.label, "Syncing, 25 percent")
        XCTAssertNil(decoration(for: ItemSyncInfo(downloading: true)).fraction)
        XCTAssertEqual(decoration(for: ItemSyncInfo(uploading: true, bytesDone: 500, bytesTotal: 100)).fraction, 1)
        XCTAssertEqual(decoration(for: ItemSyncInfo(pendingOperations: 2)).badge, .inProgress)
    }
    func testAnErrorBeatsProgressAndSpeaksPlainly() {
        let d = decoration(for: ItemSyncInfo(uploading: true, failure: .insufficientSpace))
        XCTAssertEqual(d.badge, .error); XCTAssertEqual(d.message, "There is not enough disk space.")
        XCTAssertEqual(d.label, "There is not enough disk space.")
    }
    func testEveryFailureHasAMessageWithoutTechnicalWords() {
        let all: [ProviderFailure] = [.serverUnreachable, .noSuchItem, .disconnectDomain, .refreshThenRetry, .insufficientSpace, .cannotSynchronize, .notPermitted, .nameRefused]
        for f in all {
            let m = readableMessage(for: f)
            XCTAssertFalse(m.isEmpty)
            for bad in ["HTTP", "412", "403", "401", "token", "BackendErrorCode"] { XCTAssertFalse(m.contains(bad), "\(f): \(m)") }
        }
        XCTAssertEqual(Set(all.map(readableMessage)).count, all.count)
    }
    func testAFolderWearsTheWorstBadge() {
        let ok = decoration(for: ItemSyncInfo()), busy = decoration(for: ItemSyncInfo(uploading: true)), bad = decoration(for: ItemSyncInfo(failure: .notPermitted))
        XCTAssertEqual(folderDecoration(children: []).badge, .synced)
        XCTAssertEqual(folderDecoration(children: [ok, busy]).badge, .inProgress)
        XCTAssertEqual(folderDecoration(children: [ok, busy, bad]).badge, .error)
    }
    func testTheQueueSummaryCountsAndSkipsFailedBytes() {
        let s = summarize([ItemSyncInfo(uploading: true, bytesDone: 10, bytesTotal: 100), ItemSyncInfo(downloading: true, bytesDone: 5, bytesTotal: 50),
                           ItemSyncInfo(failure: .cannotSynchronize), ItemSyncInfo()])
        XCTAssertEqual(s, QueueSummary(uploading: 1, downloading: 1, errors: 1, bytesDone: 15, bytesTotal: 150))
        XCTAssertTrue(summarize([ItemSyncInfo()]).isIdle); XCTAssertFalse(s.isIdle)
    }
}
