// SPDX-License-Identifier: MPL-2.0
import XCTest
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif
@testable import ERIFilesCore

private func tmp(_ s: String) -> URL {
    let u = FileManager.default.temporaryDirectory.appendingPathComponent("eri-w-\(UUID().uuidString)")
    try! Data(s.utf8).write(to: u)
    return u
}

private func space() -> FakeBackend {
    let b = FakeBackend()
    b.put(Item(id: "d1", parent: "root", name: "Recipes", isDir: true))
    b.put(Item(id: "f1", parent: "d1", name: "soup.txt", isDir: false, size: 4, hash: "h", contentVersion: "1"), content: Data("soup".utf8))
    return b
}

final class ConflictTests: XCTestCase {
    func testAnEditOnTheCurrentVersionJustLands() throws {
        let b = space()
        let out = try replaceOrConflictCopy(b, id: "f1", baseEtag: "1", file: tmp("soup v2"), device: "Mac")
        guard case let .done(i) = out else { return XCTFail() }
        XCTAssertEqual(i.contentVersion, "2")
        XCTAssertEqual(b.contentOf("f1"), Data("soup v2".utf8))
    }
    func testAStaleEditKeepsTheServerAndSavesTheLocalBytesAsAConflictCopy() throws {
        let b = space()
        b.serverEdit("f1", content: Data("server edit".utf8))   // someone else edited meanwhile: version 2
        let when = Date(timeIntervalSince1970: 1_800_000_000)
        let out = try replaceOrConflictCopy(b, id: "f1", baseEtag: "1", file: tmp("local edit"), device: "Mac", now: when)
        guard case let .conflicted(server, copy) = out else { return XCTFail() }
        XCTAssertEqual(b.contentOf("f1"), Data("server edit".utf8), "the server's version is never overwritten")
        XCTAssertEqual(server.contentVersion, "2")
        XCTAssertEqual(b.contentOf(copy.id), Data("local edit".utf8), "the local bytes survive")
        XCTAssertEqual(copy.parent, "d1")
        XCTAssertTrue(copy.name.hasPrefix("soup (conflict Mac ") && copy.name.hasSuffix(").txt"), copy.name)
    }
    func testARetryAfterALostReplyIsDoneNotAConflictCopyOfOurOwnBytes() throws {
        // the first write landed (version 2, our bytes) but its reply never arrived; the system sends the same change again on base 1
        let b = space()
        let mine = tmp("soup v2")
        guard case .done = try replaceOrConflictCopy(b, id: "f1", baseEtag: "1", file: mine, device: "Mac") else { return XCTFail() }
        let before = try b.children("d1", offset: 0, limit: 100).items.count
        guard case let .done(i) = try replaceOrConflictCopy(b, id: "f1", baseEtag: "1", file: mine, device: "Mac") else { return XCTFail("a retry of our own write is not a conflict") }
        XCTAssertEqual(i.contentVersion, "2")
        XCTAssertEqual(try b.children("d1", offset: 0, limit: 100).items.count, before, "no conflict copy was made")
    }
    func testAConflictNameUsesTheLocalTimeNotUTC() {
        // 2027-01-01 23:55:21 UTC is 00:55:21 on 2 January in Paris (UTC+1): the name says what the person's clock said
        let d = Date(timeIntervalSince1970: 1_798_847_721)
        let paris = TimeZone(identifier: "Europe/Paris")!, utc = TimeZone(identifier: "UTC")!
        XCTAssertEqual(conflictName("Notes.txt", device: "Mac", date: d, timeZone: paris), "Notes (conflict Mac 2027-01-02 005521).txt")
        XCTAssertEqual(conflictName("Notes.txt", device: "Mac", date: d, timeZone: utc), "Notes (conflict Mac 2027-01-01 235521).txt")
        let la = TimeZone(identifier: "America/Los_Angeles")!
        XCTAssertEqual(conflictName("Notes.txt", device: "Mac", date: d, timeZone: la), "Notes (conflict Mac 2027-01-01 155521).txt")
        // the default zone is the machine's own
        XCTAssertEqual(conflictName("a.txt", device: "Mac", date: d), conflictName("a.txt", device: "Mac", date: d, timeZone: .current))
    }
    func testAConflictNameKeepsTheExtensionAndHasNoPathCharacters() {
        let utc = TimeZone(identifier: "UTC")!
        let n = conflictName("report.final.pdf", device: "Nova's (Mac)/x", date: Date(timeIntervalSince1970: 0), timeZone: utc)
        XCTAssertEqual(n, "report.final (conflict Nova's Macx 1970-01-01 000000).pdf")
        XCTAssertEqual(conflictName("README", device: "Mac", date: Date(timeIntervalSince1970: 0), timeZone: utc), "README (conflict Mac 1970-01-01 000000)")
    }
    func testAnOfflineWriteChangesNothing() throws {
        let b = space()
        b.failNext = .offline
        XCTAssertThrowsError(try replaceOrConflictCopy(b, id: "f1", baseEtag: "1", file: tmp("x"), device: "Mac")) { XCTAssertEqual($0 as? BackendErrorCode, .offline) }
        XCTAssertEqual(b.contentOf("f1"), Data("soup".utf8))
        // and the same edit goes through once the network is back (the system retries)
        guard case .done = try replaceOrConflictCopy(b, id: "f1", baseEtag: "1", file: tmp("x"), device: "Mac") else { return XCTFail() }
    }
}

final class NameTests: XCTestCase {
    func testTheServerNameKeyIgnoresCaseAndNormalisationLikeAPFS() {
        XCTAssertEqual(nameKey("Notes.TXT"), nameKey("notes.txt"))
        XCTAssertEqual(nameKey("Caf\u{E9}"), nameKey("Cafe\u{301}"), "NFC and NFD are one name")
        XCTAssertNotEqual(nameKey("a.txt"), nameKey("b.txt"))
    }
    func testAFolderOnANameAFileHoldsBecomesAConflictFolderAndTheFileStays() throws {
        let b = space()
        let when = Date(timeIntervalSince1970: 1_800_000_000)
        let f = try createFolderTolerant(b, parent: "d1", name: "soup.txt", device: "Mac", now: when)
        XCTAssertTrue(f.isDir)
        XCTAssertEqual(f.name, conflictName("soup.txt", device: "Mac", date: when, keepExtension: false))
        XCTAssertTrue(f.name.hasPrefix("soup.txt (conflict Mac "), f.name)
        XCTAssertEqual(try b.item("f1").name, "soup.txt", "the server's file keeps its name")
    }
    func testAFolderThatExistsIsAdoptedWhateverItsCase() throws {
        let b = space()
        XCTAssertEqual(try createFolderTolerant(b, parent: "root", name: "Recipes", device: "Mac").id, "d1")
    }
    func testARenameOntoATakenNameKeepsTheServersItemAndRenamesOursToAConflictName() throws {
        let b = space()
        b.put(Item(id: "f2", parent: "d1", name: "stew.txt", isDir: false, size: 1, hash: "x", contentVersion: "1"), content: Data("s".utf8))
        let when = Date(timeIntervalSince1970: 1_800_000_000)
        let moved = try moveTolerant(b, id: "f1", toParent: "d1", name: "stew.txt", isDir: false, device: "Mac", now: when)
        XCTAssertEqual(moved.name, conflictName("stew.txt", device: "Mac", date: when))
        XCTAssertEqual(try b.item("f2").name, "stew.txt", "never the server's item renamed")
    }
    func testAFreeNameIsJustAMove() throws {
        let b = space()
        XCTAssertEqual(try moveTolerant(b, id: "f1", toParent: "root", name: "soup.txt", isDir: false, device: "Mac").parent, "root")
    }
}

final class CreateTests: XCTestCase {
    func testATakenNameKeepsItsFileAndTheNewBytesBecomeAConflictCopy() throws {
        let b = space()
        let first = try createFileTolerant(b, parent: "d1", name: "new.txt", file: tmp("abc"), mayAlreadyExist: false, device: "Mac")
        let when = Date(timeIntervalSince1970: 1_800_000_000)
        let second = try createFileTolerant(b, parent: "d1", name: "new.txt", file: tmp("xyz"), mayAlreadyExist: false, device: "Mac", now: when)
        XCTAssertNotEqual(second.id, first.id)
        XCTAssertTrue(second.name.hasPrefix("new (conflict Mac ") && second.name.hasSuffix(").txt"), second.name)
        XCTAssertEqual(b.contentOf(first.id), Data("abc".utf8), "the file that held the name is untouched")
        XCTAssertEqual(b.contentOf(second.id), Data("xyz".utf8), "the new bytes survive")
        XCTAssertEqual(try b.item(first.id).name, "new.txt", "and it keeps its name")
    }
    func testARetryAdoptsItsOwnEarlierUploadByHashAndSameSizeIsNotEnough() throws {
        let b = space()
        let first = try createFileTolerant(b, parent: "d1", name: "new.txt", file: tmp("abc"), mayAlreadyExist: false, device: "Mac")
        let again = try createFileTolerant(b, parent: "d1", name: "new.txt", file: tmp("abc"), mayAlreadyExist: true, device: "Mac")
        XCTAssertEqual(again.id, first.id, "same bytes: our own upload, adopted")
        let sameSizeOtherBytes = try createFileTolerant(b, parent: "d1", name: "new.txt", file: tmp("xyz"), mayAlreadyExist: true, device: "Mac")
        XCTAssertNotEqual(sameSizeOtherBytes.id, first.id, "same size, different bytes: not ours")
        XCTAssertTrue(sameSizeOtherBytes.name.contains("(conflict"))
        XCTAssertEqual(b.contentOf(first.id), Data("abc".utf8))
    }
    func testADeleteOfAFileThatChangedOnTheServerIsRefused() throws {
        let b = space()
        b.serverEdit("f1", content: Data("newer".utf8))
        XCTAssertThrowsError(try b.delete("f1", baseEtag: "1")) { XCTAssertEqual($0 as? BackendErrorCode, .stale) }
        XCTAssertNotNil(b.contentOf("f1"), "edit beats delete")
        try b.delete("f1", baseEtag: "2")
        XCTAssertNil(b.contentOf("f1"))
    }
    func testFailuresMapToWhatTheFinderShows() {
        XCTAssertEqual(failure(for: .stale), .refreshThenRetry)
        XCTAssertEqual(failure(for: .nameExists), .nameRefused)
        XCTAssertEqual(failure(for: .noSpace), .insufficientSpace)
    }
}

final class ConfigAndCursorTests: XCTestCase {
    func testAPlainHttpAddressIsRefusedExceptOnThisMachineOrByTheTestSwitch() {
        func c(_ s: String, _ t: Bool = false) -> String? { ServerConfig(server: s, space: "s", token: "t", allowPlainHTTP: t).refusal() }
        XCTAssertNil(c("https://files.example.org"))
        XCTAssertNil(c("http://127.0.0.1:8795"))
        XCTAssertNil(c("http://localhost:8795"))
        XCTAssertNotNil(c("http://192.0.2.7:8795"))
        XCTAssertNil(c("http://192.0.2.7:8795", true))
        XCTAssertNil(c("http://127.1.2.3:8795"))
        XCTAssertNotNil(c("http://127.0.0.1.example.org/"), "a NAME that starts with 127. is a public host")
        XCTAssertNotNil(c("http://127.example.org/"))
        XCTAssertNotNil(c("ftp://files.example.org"))
        XCTAssertNotNil(c("not a url"))
        XCTAssertThrowsError(try HTTPBackend(ServerConfig(server: "http://192.0.2.7", space: "s", token: "t")))
    }
    func testTheConfigFileParsesAndATokenIsRequired() throws {
        let ok = try ServerConfig.parse(Data(#"{"server":"https://files.example.org","space":"nova-docs","token":"erif_x","allow_plain_http":true,"request_timeout":5,"keep_downloaded":["Trips"]}"#.utf8))
        XCTAssertEqual(ok.space, "nova-docs"); XCTAssertTrue(ok.allowPlainHTTP); XCTAssertEqual(ok.requestTimeout, 5); XCTAssertEqual(ok.keepDownloaded, ["Trips"])
        XCTAssertThrowsError(try ServerConfig.parse(Data(#"{"server":"https://x","space":"s"}"#.utf8)))
    }
    func testTheServerCursorSurvivesTheAnchorRoundTrip() {
        let a = ServerCursor.pack(epoch: 3, seq: 123_456)
        XCTAssertEqual(AnchorCodec.decode(AnchorCodec.encode(a)), a)
        let u = ServerCursor.unpack(a)
        XCTAssertEqual(u.epoch, 3); XCTAssertEqual(u.seq, 123_456)
        XCTAssertLessThan(ServerCursor.pack(epoch: 1, seq: 999), ServerCursor.pack(epoch: 2, seq: 0))
    }
}

/// The HTTP backend against stubbed answers: the shape of the real API (seen on a test server), no network.
final class StubProtocol: URLProtocol {
    nonisolated(unsafe) static var handler: ((URLRequest) throws -> (Int, [String: String], Data))?
    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func startLoading() {
        do {
            let (status, headers, body) = try StubProtocol.handler!(request)
            let r = HTTPURLResponse(url: request.url!, statusCode: status, httpVersion: "HTTP/1.1", headerFields: headers)!
            client?.urlProtocol(self, didReceive: r, cacheStoragePolicy: .notAllowed)
            client?.urlProtocol(self, didLoad: body)
            client?.urlProtocolDidFinishLoading(self)
        } catch { client?.urlProtocol(self, didFailWithError: error) }
    }
    override func stopLoading() {}
}

final class HTTPBackendTests: XCTestCase {
    let root = "00000000-0000-7000-8000-000000000001"
    func backend() throws -> HTTPBackend {
        let c = URLSessionConfiguration.ephemeral
        c.protocolClasses = [StubProtocol.self]
        return try HTTPBackend(ServerConfig(server: "https://files.example.org", space: "nova-docs", token: "erif_test"), session: URLSession(configuration: c))
    }
    func json(_ o: Any) -> Data { try! JSONSerialization.data(withJSONObject: o) }
    func spacesAnswer(head: Int = 7, epoch: Int = 1, writable: Bool = true) -> Data {
        json(["spaces": [["name": "nova-docs", "epoch": epoch, "head": head, "root": root, "writable": writable, "manage": writable]]])
    }

    func testTheRootIsRootAndAFolderListsInTheServersOrder() throws {
        StubProtocol.handler = { r in
            let p = r.url!.path
            if p.hasSuffix("/spaces") { return (200, [:], self.spacesAnswer()) }
            XCTAssertEqual(r.value(forHTTPHeaderField: "Authorization"), "Bearer erif_test")
            XCTAssertTrue(p.hasSuffix("/nova-docs/tree"))
            return (200, [:], self.json(["items": [
                ["id": "b", "parent": self.root, "name": "zeta.txt", "is_dir": false, "size": 3, "etag": "1-aa", "place_rev": 1],
                ["id": "a", "parent": self.root, "name": "Alpha", "is_dir": true, "etag": "d2", "place_rev": 1, "dir_rev": 2]], "next": NSNull()]))
        }
        let b = try backend()
        let page = try b.children("root", offset: 0, limit: 10)
        XCTAssertEqual(page.items.map(\.name), ["zeta.txt", "Alpha"], "the server orders by name and pages by cursor: the client does not re-sort")
        XCTAssertEqual(page.items.map(\.parent), ["root", "root"], "the server root id never leaks")
        XCTAssertEqual(page.items[0].contentVersion, "1-aa")
        XCTAssertEqual(page.items[1].dirRev, 2)
        XCTAssertEqual(try b.children("root", offset: 1, limit: 10).items.count, 1)
    }
    func testChangesFoldPerItemAndAnOldCursorOrANewEpochExpires() throws {
        StubProtocol.handler = { r in
            let p = r.url!.path
            if p.hasSuffix("/spaces") { return (200, [:], self.spacesAnswer()) }
            let cursor = URLComponents(url: r.url!, resolvingAgainstBaseURL: false)!.queryItems!.first { $0.name == "cursor" }!.value!
            if cursor.hasPrefix("9.") { return (410, [:], self.json(["error": ["code": "cursor_gone", "message": "old"]])) }
            if cursor.hasPrefix("2.") { return (200, [:], self.json(["changes": [], "cursor": "3.0", "epoch": 3, "head": 0, "more": false])) }
            return (200, [:], self.json(["changes": [["id": "a", "op": "create", "seq": 8], ["id": "a", "op": "delete", "seq": 9], ["id": "b", "op": "update", "seq": 10]],
                                         "cursor": "1.10", "epoch": 1, "head": 10, "more": false]))
        }
        let b = try backend()
        guard case let .changes(list, anchor, more) = try b.changesSince(ServerCursor.pack(epoch: 1, seq: 7)) else { return XCTFail() }
        XCTAssertEqual(list, [Change(id: "a", kind: .delete), Change(id: "b", kind: .upsert)])
        XCTAssertEqual(ServerCursor.unpack(anchor).seq, 10); XCTAssertFalse(more)
        XCTAssertEqual(try b.changesSince(ServerCursor.pack(epoch: 9, seq: 1)), .expired)
        XCTAssertEqual(try b.changesSince(ServerCursor.pack(epoch: 2, seq: 1)), .expired, "a new epoch invalidates every old anchor")
    }
    func testRefusalsAndANetworkThatIsGoneMapToTheRightCodes() throws {
        let b = try backend()
        func code(_ status: Int, _ body: [String: Any]) -> BackendErrorCode? {
            StubProtocol.handler = { r in r.url!.path.hasSuffix("/spaces") ? (200, [:], self.spacesAnswer()) : (status, [:], self.json(body)) }
            do { _ = try b.item("x"); return nil } catch { return error as? BackendErrorCode }
        }
        XCTAssertEqual(code(404, ["error": ["code": "not_found", "message": "no such item"]]), .notFound)
        XCTAssertEqual(code(404, ["error": ["code": "not_found", "message": "no such space"]]), .unauthorized)
        XCTAssertEqual(code(403, [:]), .forbidden)
        XCTAssertEqual(code(401, [:]), .unauthorized)
        XCTAssertEqual(code(412, [:]), .stale)
        XCTAssertEqual(code(409, ["error": ["code": "name_exists"]]), .nameExists)
        XCTAssertEqual(code(507, [:]), .noSpace)
        XCTAssertEqual(code(503, [:]), .transport)
        for e in [URLError(.notConnectedToInternet), URLError(.cannotConnectToHost), URLError(.timedOut), URLError(.networkConnectionLost)] {
            StubProtocol.handler = { _ in throw e }
            XCTAssertThrowsError(try b.item("x")) { XCTAssertEqual($0 as? BackendErrorCode, .offline, "\(e.code)") }
        }
    }
    func testAConditionalPutSendsIfMatchAndAStaleAnswerIsStale() throws {
        var seen: URLRequest?
        StubProtocol.handler = { r in
            let p = r.url!.path
            if p.hasSuffix("/spaces") { return (200, [:], self.spacesAnswer()) }
            if p.contains("/items/") { return (200, [:], self.json(["id": "f1", "parent": self.root, "name": "soup.txt", "is_dir": false, "etag": "1-aa", "place_rev": 1])) }
            seen = r
            return (412, [:], self.json(["error": ["code": "stale"]]))
        }
        let b = try backend()
        XCTAssertThrowsError(try b.replaceContent("f1", from: tmp("x"), baseEtag: "1-aa")) { XCTAssertEqual($0 as? BackendErrorCode, .stale) }
        XCTAssertEqual(seen?.value(forHTTPHeaderField: "If-Match"), "\"1-aa\"")
        XCTAssertEqual(seen?.httpMethod, "PUT")
        XCTAssertTrue(seen?.url?.query?.contains("path=soup.txt") ?? false, seen?.url?.absoluteString ?? "")
    }
}
