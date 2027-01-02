// SPDX-License-Identifier: MPL-2.0
import XCTest
@testable import ERIFilesCore

private final class FakeThumbs: ThumbnailSource, @unchecked Sendable {
    private let lock = NSLock()
    private(set) var asked: [String] = []
    var missing = false
    var failNext: BackendErrorCode?
    func thumbnail(_ id: String, size: Int) throws -> Data {
        lock.lock(); defer { lock.unlock() }
        asked.append("\(id)@\(size)")
        if let f = failNext { failNext = nil; throw f }
        if missing { throw BackendErrorCode.notFound }
        return Data(repeating: UInt8(size % 251), count: 100)
    }
}

private func pic(_ id: String = "p1", name: String = "luna.JPG", version: String = "1") -> Item {
    Item(id: id, parent: "root", name: name, isDir: false, size: 10, hash: "h", contentVersion: version)
}

final class ThumbnailTests: XCTestCase {
    func testSizesSnapUpToWhatTheServerMakes() {
        XCTAssertEqual([1, 128, 129, 256, 300, 512, 2000].map(ThumbnailSize.snap), [128, 128, 256, 256, 512, 512, 512])
        XCTAssertEqual(ThumbnailRoute.of("p1", size: 200), ThumbnailRoute(path: "/items/p1/thumb", query: ["size=256"]))
    }
    func testOnlyPicturesWithAHashAreEligible() {
        XCTAssertTrue(isThumbnailable(pic()))
        XCTAssertFalse(isThumbnailable(pic(name: "notes.txt")))
        XCTAssertFalse(isThumbnailable(Item(id: "d", parent: "root", name: "a.png", isDir: true)))
        XCTAssertFalse(isThumbnailable(Item(id: "n", parent: "root", name: "a.png", isDir: false, hash: nil)))
    }
    func testASecondAskIsServedFromTheCacheAndAnEditMakesANewKey() throws {
        let src = FakeThumbs(), t = Thumbnailer(source: src)
        XCTAssertNotNil(try t.thumbnail(for: pic(), requested: 100))
        XCTAssertNotNil(try t.thumbnail(for: pic(), requested: 120))      // snaps to the same 128
        XCTAssertEqual(src.asked, ["p1@128"])
        _ = try t.thumbnail(for: pic(version: "2"), requested: 100)
        _ = try t.thumbnail(for: pic(), requested: 400)
        XCTAssertEqual(src.asked, ["p1@128", "p1@128", "p1@512"])
    }
    func testNotAPictureCostsNoRequest() throws {
        let src = FakeThumbs()
        XCTAssertNil(try Thumbnailer(source: src).thumbnail(for: pic(name: "a.pdf"), requested: 128))
        XCTAssertEqual(src.asked, [])
    }
    func testNoPictureFromTheServerIsRememberedForThatVersionButANetworkErrorIsNot() throws {
        let src = FakeThumbs(), t = Thumbnailer(source: src)
        src.missing = true
        XCTAssertNil(try t.thumbnail(for: pic(), requested: 128))
        XCTAssertNil(try t.thumbnail(for: pic(), requested: 128))
        XCTAssertEqual(src.asked.count, 1)
        src.missing = false
        XCTAssertNotNil(try t.thumbnail(for: pic(version: "2"), requested: 128))
        src.failNext = .offline
        XCTAssertThrowsError(try t.thumbnail(for: pic("p2"), requested: 128)) { XCTAssertEqual($0 as? BackendErrorCode, .offline) }
        XCTAssertNotNil(try t.thumbnail(for: pic("p2"), requested: 128))     // asked again, not remembered as "none"
    }
    func testTheCacheEvictsTheLeastRecentlyUsedWithinItsBudget() {
        let c = ThumbnailCache(byteBudget: 250)
        let k = { (i: Int) in ThumbnailKey(id: "p\(i)", contentVersion: "1", size: 128) }
        c.put(k(1), Data(count: 100)); c.put(k(2), Data(count: 100))
        XCTAssertNotNil(c.get(k(1)))                      // 1 is now the most recent
        c.put(k(3), Data(count: 100))                     // over budget: 2 goes
        XCTAssertNil(c.get(k(2))); XCTAssertNotNil(c.get(k(1))); XCTAssertNotNil(c.get(k(3)))
        XCTAssertEqual(c.bytes, 200); XCTAssertEqual(c.count, 2)
        c.put(k(4), Data(count: 1000))                    // larger than the whole budget: not stored
        XCTAssertNil(c.get(k(4)))
    }
}
