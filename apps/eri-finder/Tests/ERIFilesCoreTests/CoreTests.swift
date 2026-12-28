// SPDX-License-Identifier: MPL-2.0
import XCTest
@testable import ERIFilesCore

private func space() -> FakeBackend {
    let b = FakeBackend()
    b.put(Item(id: "d1", parent: "root", name: "Recipes", isDir: true))
    for i in 0..<5 { b.put(Item(id: "f\(i)", parent: "d1", name: "dish-\(i).txt", isDir: false, size: 3, hash: "ab\(i)"), content: Data("x\(i)".utf8)) }
    b.put(Item(id: "f9", parent: "root", name: "Notes.txt", isDir: false, size: 5, hash: "cd"), content: Data("hello".utf8))
    return b
}

final class PagingTests: XCTestCase {
    func testAFolderOfFiveInPagesOfTwoGivesThreePagesThenEnds() throws {
        let b = space()
        var page: Data? = nil, seen: [String] = [], pages = 0
        repeat {
            let s = try listingStep(b, folder: "d1", page: page, pageSize: 2)
            seen += s.items.map(\.name); page = s.next; pages += 1
        } while page != nil
        XCTAssertEqual(pages, 3)
        XCTAssertEqual(seen, ["dish-0.txt", "dish-1.txt", "dish-2.txt", "dish-3.txt", "dish-4.txt"])
    }
    func testAnEmptyFolderIsOnePageAndAForeignTokenReadsAsTheStart() throws {
        let b = space(); b.put(Item(id: "e", parent: "root", name: "Empty", isDir: true))
        XCTAssertNil(try listingStep(b, folder: "e", page: nil).next)
        XCTAssertEqual(PageToken.decode(Data([1, 2, 3])), 0)
        XCTAssertEqual(PageToken.decode(PageToken.encode(40)), 40)
        let s = try listingStep(b, folder: "root", page: Data("junk".utf8))
        XCTAssertEqual(s.items.count, 3)
    }
    func testAMissingFolderIsNotFound() {
        XCTAssertThrowsError(try listingStep(space(), folder: "nope", page: nil)) { XCTAssertEqual($0 as? BackendErrorCode, .notFound) }
    }
}

final class ChangeTests: XCTestCase {
    func testTheAnchorRoundTripsAndABadOneExpires() throws {
        XCTAssertEqual(AnchorCodec.decode(AnchorCodec.encode(123456789)), 123456789)
        XCTAssertNil(AnchorCodec.decode(Data([1])))
        XCTAssertEqual(try changeReport(space(), from: Data([1])), .expired)
    }
    func testNothingSinceNowThenWhatChanged() throws {
        let b = space()
        let now = AnchorCodec.encode(try b.currentAnchor())
        guard case let .changes(u0, d0, _, _) = try changeReport(b, from: now) else { return XCTFail() }
        XCTAssertTrue(u0.isEmpty && d0.isEmpty)
        b.put(Item(id: "f9", parent: "root", name: "Notes v2.txt", isDir: false, size: 9, contentVersion: "2"))
        b.put(Item(id: "n1", parent: "root", name: "New", isDir: true))
        b.remove("f0")
        guard case let .changes(u, d, next, _) = try changeReport(b, from: now) else { return XCTFail() }
        XCTAssertEqual(Set(u.map(\.id)), ["f9", "n1"])
        XCTAssertEqual(d, ["f0"])
        XCTAssertEqual(u.first { $0.id == "f9" }?.name, "Notes v2.txt")
        // from the new anchor: quiet again
        guard case let .changes(u2, d2, _, _) = try changeReport(b, from: next) else { return XCTFail() }
        XCTAssertTrue(u2.isEmpty && d2.isEmpty)
    }
    func testAnItemChangedTwiceIsReportedOnceWithItsLastState() throws {
        let b = space(); let a = AnchorCodec.encode(try b.currentAnchor())
        b.put(Item(id: "x", parent: "root", name: "Draft", isDir: false)); b.remove("x")
        guard case let .changes(u, d, _, _) = try changeReport(b, from: a) else { return XCTFail() }
        XCTAssertTrue(u.isEmpty); XCTAssertEqual(d, ["x"])
    }
    func testAForgottenLogOrAFutureAnchorExpires() throws {
        let b = space(); let old = AnchorCodec.encode(1)
        b.compactLog()
        XCTAssertEqual(try changeReport(b, from: old), .expired)
        XCTAssertEqual(try changeReport(b, from: AnchorCodec.encode(10_000)), .expired)
    }
}

final class FailureTests: XCTestCase {
    func testEveryCodeMapsAndForbiddenDisconnectsWithoutDeleting() {
        XCTAssertEqual(failure(for: .offline), .serverUnreachable)
        XCTAssertEqual(failure(for: .transport), .serverUnreachable)
        XCTAssertEqual(failure(for: .notFound), .noSuchItem)
        XCTAssertEqual(failure(for: .unauthorized), .disconnectDomain)
        XCTAssertEqual(failure(for: .forbidden), .notPermitted, "a refused operation must not disconnect the domain")
        XCTAssertEqual(failure(for: .changed), .refreshThenRetry)
        XCTAssertEqual(failure(for: .io), .insufficientSpace)
        XCTAssertEqual(failure(for: .internal), .cannotSynchronize)
    }
    func testAFetchWritesTheBytesAndAMissingItemIsNotFound() throws {
        let b = space(); let url = FileManager.default.temporaryDirectory.appendingPathComponent("eri-core-\(UUID().uuidString)")
        defer { try? FileManager.default.removeItem(at: url) }
        let r = try b.fetch("f9", to: url)
        XCTAssertEqual(r.size, 5); XCTAssertEqual(try Data(contentsOf: url), Data("hello".utf8))
        XCTAssertThrowsError(try b.fetch("d1", to: url)) { XCTAssertEqual($0 as? BackendErrorCode, .notAFile) }
        b.failNext = .offline
        XCTAssertThrowsError(try b.item("f9")) { XCTAssertEqual($0 as? BackendErrorCode, .offline) }
    }
}

final class CapabilityAndDomainTests: XCTestCase {
    func testSliceOneIsReadOnlyForEveryoneAndSliceTwoKeepsViewersReadOnly() {
        XCTAssertEqual(capabilities(role: .owner, slice: .one), .readOnly)
        XCTAssertEqual(capabilities(role: .viewer, slice: .two), .readOnly)
        XCTAssertTrue(capabilities(role: .editor, slice: .two).contains(.writing))
    }
    func testOneDomainPerSpaceWithUniqueNames() {
        let plans = planDomains([
            SpaceInfo(id: "personal-nova", name: "Nova", owner: "Nova"),
            SpaceInfo(id: "team-a", name: "Recipes", owner: "Luna"),
            SpaceInfo(id: "team-b", name: "recipes", owner: "Nova"),
            SpaceInfo(id: "team-c", name: "Recipes", owner: "Nova"),
            SpaceInfo(id: "odd", name: "a/b:c", owner: "x"),
            SpaceInfo(id: "blank", name: "  ", owner: "x"),
        ])
        XCTAssertEqual(plans.map(\.identifier), ["personal-nova", "team-a", "team-b", "team-c", "odd", "blank"])
        XCTAssertEqual(plans.map(\.displayName), ["Nova", "Recipes", "recipes (Nova)", "Recipes (Nova 2)", "a-b-c", "ERI Files"])
        XCTAssertEqual(Set(plans.map { $0.displayName.lowercased() }).count, plans.count)
    }
    func testAShortcutNeverOverwritesAnExistingName() {
        XCTAssertEqual(shortcutName("Recipes", existing: []), "Recipes")
        XCTAssertEqual(shortcutName("Recipes", existing: ["Recipes", "Recipes 2"]), "Recipes 3")
    }
}
