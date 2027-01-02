// SPDX-License-Identifier: MPL-2.0
import XCTest
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif
@testable import ERIFilesCore

final class DeleteGuardTests: XCTestCase {
    private final class Clock: @unchecked Sendable { var t = Date(timeIntervalSince1970: 1_800_000_000) }

    func testAFewDeletesPassAndAMassDeleteTripsAndStaysTripped() {
        let c = Clock()
        let g = DeleteGuard(policy: .init(window: 60, limit: 5), now: { c.t })
        for _ in 0..<5 { XCTAssertEqual(g.admit(weight: 1), .allow) }
        XCTAssertEqual(g.admit(weight: 1), .block(tripped: 1))
        XCTAssertTrue(g.isTripped)
        c.t.addTimeInterval(3600)   // the window long gone: the system's retry must NOT slip through
        XCTAssertEqual(g.admit(weight: 1), .block(tripped: 2))
    }
    func testAFolderCountsForWhatIsBelowIt() {
        let g = DeleteGuard(policy: .init(window: 60, limit: 5))
        XCTAssertEqual(g.admit(weight: 6), .block(tripped: 1), "one call that removes six things is a mass delete")
    }
    func testSlowDeletesNeverTrip() {
        let c = Clock()
        let g = DeleteGuard(policy: .init(window: 60, limit: 3), now: { c.t })
        for _ in 0..<20 { XCTAssertEqual(g.admit(weight: 1), .allow); c.t.addTimeInterval(30) }
    }
    func testThePersonsAllowanceClearsTheLatch() {
        let c = Clock()
        let g = DeleteGuard(policy: .init(window: 60, limit: 2), now: { c.t })
        _ = g.admit(weight: 3)
        XCTAssertTrue(g.isTripped)
        XCTAssertEqual(g.admit(weight: 3, allowedUntil: c.t.addingTimeInterval(600)), .allow)
        XCTAssertFalse(g.isTripped)
        c.t.addTimeInterval(61)
        XCTAssertEqual(g.admit(weight: 1, allowedUntil: c.t.addingTimeInterval(-1)), .allow, "an expired allowance counts for nothing, but a quiet minute later the window is clear")
    }
    func testARestoredTripStaysTripped() {
        let g = DeleteGuard()
        g.restoreTrip(since: Date(), refused: 4)
        XCTAssertEqual(g.admit(weight: 1), .block(tripped: 5))
    }
    func testCountingBelowAFolderStopsAtTheCap() {
        let b = FakeBackend()
        b.put(Item(id: "d", parent: "root", name: "D", isDir: true))
        for i in 0..<300 { b.put(Item(id: "f\(i)", parent: "d", name: "f\(i).txt", isDir: false)) }
        XCTAssertGreaterThan(try countBelow(b, folder: "d", cap: 25), 25)
        XCTAssertLessThan(try countBelow(b, folder: "d", cap: 25), 301)
        XCTAssertEqual(try countBelow(b, folder: "root", cap: 1000), 301)
    }
    func testAListingThatFailsIsAnErrorNotAWeightOfOne() {
        // fail closed: a big folder whose listing did not arrive must not slip under the guard as "1 entry"
        let b = FakeBackend()
        b.put(Item(id: "d", parent: "root", name: "D", isDir: true))
        for i in 0..<300 { b.put(Item(id: "f\(i)", parent: "d", name: "f\(i).txt", isDir: false)) }
        b.failNext = .offline
        XCTAssertThrowsError(try countBelow(b, folder: "d", cap: 25)) { XCTAssertEqual($0 as? BackendErrorCode, .offline) }
    }
}

final class PollMachineTests: XCTestCase {
    func heads(_ a: Int64) -> PollResult { .heads([SpaceHead(name: "nova-docs", anchor: a, role: .editor)]) }

    func testAMovedHeadIsSignalledAndAnUnmovedOneIsNot() {
        var m = PollMachine()
        XCTAssertEqual(m.ingest(heads(5)).moved, ["nova-docs"], "the first answer after the agent started looks at everything once: the server may have moved while nobody polled")
        XCTAssertEqual(m.state, .connected)
        XCTAssertEqual(m.ingest(heads(5)).moved, [])
        XCTAssertEqual(m.ingest(heads(6)).moved, ["nova-docs"])
        XCTAssertEqual(m.ingest(heads(6)).nextDelay, PollMachine.normal)
    }
    func testOfflineBacksOffUpToFiveMinutesAndRecoveryResolvesAndSignalsEverything() {
        var m = PollMachine()
        _ = m.ingest(heads(5))
        var last: TimeInterval = 0
        for _ in 0..<12 {
            let o = m.ingest(.failed(.offline), jitter: 0.5)
            let d = o.nextDelay!
            XCTAssertGreaterThanOrEqual(d, last * 0.99 - 1, "never faster than before")
            XCTAssertLessThanOrEqual(d, PollMachine.maxBackoff * 1.25 + 1)
            last = d
        }
        XCTAssertGreaterThan(last, 200, "settles near the cap, a request every few minutes")
        guard case .offline = m.state else { return XCTFail() }
        let back = m.ingest(heads(5))
        XCTAssertTrue(back.recovered)
        XCTAssertEqual(back.moved, ["nova-docs"], "after an outage everything is looked at again, moved or not")
        XCTAssertEqual(back.nextDelay, PollMachine.normal)
        XCTAssertEqual(m.failures, 0)
    }
    func testJitterSpreadsTheRetries() {
        var a = PollMachine(), b = PollMachine()
        let x = a.ingest(.failed(.offline), jitter: 0.0).nextDelay!, y = b.ingest(.failed(.offline), jitter: 0.99).nextDelay!
        XCTAssertLessThan(x, y)
    }
    func testARevokedTokenStopsPollingUntilSignInAgain() {
        var m = PollMachine()
        let o = m.ingest(.failed(.unauthorized))
        XCTAssertNil(o.nextDelay)
        XCTAssertEqual(m.state, .authFailed)
        m.reset()
        XCTAssertEqual(m.state, .starting)
    }
    func testOtherFailuresAreShownAsErrors() {
        var m = PollMachine()
        _ = m.ingest(.failed(.internal))
        XCTAssertEqual(m.state, .error("internal"))
        XCTAssertEqual(LinkState.offline(retryInSeconds: 30).label, "offline, next try in 30 s")
    }
    func testThePollerRunsRoundsSignalsAndStops() {
        let moved = expectation(description: "moved"), states = expectation(description: "connected")
        // The poller also fires on its own timer, so a callback can run more than once: count the first only.
        states.assertForOverFulfill = false
        moved.assertForOverFulfill = false
        final class Box: @unchecked Sendable { var n: Int64 = 0 }
        let box = Box()
        let p = Poller(fetch: { box.n += 1; return [SpaceHead(name: "s", anchor: box.n >= 2 ? 9 : 1, role: .editor)] },
                       onMoved: { if $0 == ["s"] { moved.fulfill() } },
                       onState: { if $0 == .connected { states.fulfill() } })
        p.start()
        wait(for: [states], timeout: 3)
        p.pollNow()
        wait(for: [moved], timeout: 3)
        p.stop()
    }
}

final class SettingsTests: XCTestCase {
    func testSettingsRoundTripAndBuildAConfigWithTheDomainsSpace() throws {
        let s = SharedSettings(server: "https://files.example.org", keepDownloaded: ["Trips"], guardLimit: 40)
        let d = try JSONEncoder().encode(s)
        let back = try JSONDecoder().decode(SharedSettings.self, from: d)
        XCTAssertEqual(back, s)
        XCTAssertTrue(String(decoding: d, as: UTF8.self).contains("keep_downloaded"))
        let c = back.config(token: "erif_x", space: "nova-docs")
        XCTAssertEqual(c.space, "nova-docs"); XCTAssertEqual(c.keepDownloaded, ["Trips"])
    }
    func testTheTokenStoreKeepsReplacesAndForgets() throws {
        let t = MemoryTokenStore()
        XCTAssertNil(try t.read())
        try t.write("a"); try t.write("b")
        XCTAssertEqual(try t.read(), "b")
        try t.delete()
        XCTAssertNil(try t.read())
    }
    func testStateFilesRoundTripThroughAFolder() {
        let d = StateDir(FileManager.default.temporaryDirectory.appendingPathComponent("eri-state-\(UUID().uuidString)"))
        defer { try? FileManager.default.removeItem(at: d.url) }
        XCTAssertNil(d.read("guard-allow.json", as: GuardAllow.self))
        d.write("guard-allow.json", GuardAllow(until: 5))
        XCTAssertEqual(d.read("guard-allow.json", as: GuardAllow.self), GuardAllow(until: 5))
        d.remove("guard-allow.json")
        XCTAssertNil(d.read("guard-allow.json", as: GuardAllow.self))
    }
}

final class TransferTests: XCTestCase {
    let root = "00000000-0000-7000-8000-000000000001"
    func backend(state: URL? = nil) throws -> HTTPBackend {
        let c = URLSessionConfiguration.ephemeral
        c.protocolClasses = [StubProtocol.self]
        return try HTTPBackend(ServerConfig(server: "https://files.example.org", space: "nova-docs", token: "erif_test"), session: URLSession(configuration: c), stateDir: state)
    }
    func json(_ o: Any) -> Data { try! JSONSerialization.data(withJSONObject: o) }
    func spaces() -> Data { json(["spaces": [["name": "nova-docs", "epoch": 1, "head": 1, "root": root, "writable": true, "manage": true]]]) }
    func tmp(_ d: Data) -> URL { let u = FileManager.default.temporaryDirectory.appendingPathComponent("eri-t-\(UUID().uuidString)"); try! d.write(to: u); return u }
    /// A body handed to `uploadTask(from:)` reaches a URLProtocol as a stream.
    func bodyOf(_ r: URLRequest) -> Data {
        if let b = r.httpBody { return b }
        guard let s = r.httpBodyStream else { return Data() }
        s.open(); defer { s.close() }
        var d = Data(); var buf = [UInt8](repeating: 0, count: 4096)
        while s.hasBytesAvailable { let n = s.read(&buf, maxLength: buf.count); if n <= 0 { break }; d.append(buf, count: n) }
        return d
    }
    func query(_ r: URLRequest, _ n: String) -> String? { URLComponents(url: r.url!, resolvingAgainstBaseURL: false)?.queryItems?.first { $0.name == n }?.value }

    func testACreateOnATakenNameIsNameExistsNotStale() throws {
        StubProtocol.handler = { r in
            let p = r.url!.path
            if p.hasSuffix("/spaces") { return (200, [:], self.spaces()) }
            if p.contains("/items/") { return (200, [:], self.json(["id": "d1", "parent": self.root, "name": "Docs", "is_dir": true, "etag": "d1", "place_rev": 1])) }
            XCTAssertEqual(r.value(forHTTPHeaderField: "If-None-Match"), "*")
            return (412, [:], self.json(["error": ["code": "stale_revision"]]))
        }
        XCTAssertThrowsError(try backend().createFile(parent: "root", name: "Notes.txt", from: tmp(Data("x".utf8)))) { XCTAssertEqual($0 as? BackendErrorCode, .nameExists) }
    }

    func testAFolderOnlyShareIsNotOfferedAsADomain() throws {
        StubProtocol.handler = { _ in
            (200, [:], self.json(["spaces": [["name": "nova-docs", "epoch": 1, "head": 3, "root": self.root, "writable": true, "manage": true],
                                             ["name": "luna-home", "role": "folder", "root": NSNull(), "shared_roots": ["00000000-0000-7000-8000-0000000000aa"]]]]))
        }
        XCTAssertEqual(try backend().heads().map(\.name), ["nova-docs"], "a space without a root cannot be listed: no domain that says 'sign in' for ever")
    }

    func testMoveAndDeleteNameTheItemTheyMeanSoARecreatedPathIsRefused() throws {
        nonisolated(unsafe) var ops: [[String: Any]] = []
        StubProtocol.handler = { r in
            let p = r.url!.path
            if p.hasSuffix("/spaces") { return (200, [:], self.spaces()) }
            if p.hasSuffix("/ops") {
                let body = (try? JSONSerialization.jsonObject(with: self.bodyOf(r))) as? [String: Any]
                ops += body?["ops"] as? [[String: Any]] ?? []
                return (200, [:], self.json(["results": [["ok": true]]]))
            }
            return (200, [:], self.json(["id": "0000000f-0000-7000-8000-000000000001", "parent": self.root, "name": "a.txt", "is_dir": false, "etag": "3-aa", "content_rev": 3, "place_rev": 1]))
        }
        let b = try backend()
        _ = try b.move("0000000f-0000-7000-8000-000000000001", toParent: "root", name: "b.txt")
        try b.delete("0000000f-0000-7000-8000-000000000001", baseEtag: "3-aa")
        XCTAssertEqual(ops.count, 2)
        XCTAssertEqual(ops.map { $0["expected_item"] as? String }, ["0000000f-0000-7000-8000-000000000001", "0000000f-0000-7000-8000-000000000001"])
        XCTAssertEqual(ops[1]["base_content_rev"] as? Int, 3)
    }

    // MARK: a replaced token

    func testA401WithANewStoredTokenRetriesOnceWithItAndTheSameTokenDoesNot() throws {
        nonisolated(unsafe) var seen: [String] = []
        StubProtocol.handler = { r in
            let auth = r.value(forHTTPHeaderField: "Authorization") ?? ""
            seen.append(auth)
            if auth != "Bearer erif_new" { return (401, [:], Data()) }
            return (200, [:], self.spaces())
        }
        let b = try backend()
        nonisolated(unsafe) var stored = "erif_test"
        b.tokenSource = { stored }
        XCTAssertThrowsError(try b.heads()) { XCTAssertEqual($0 as? BackendErrorCode, .unauthorized, "the same token stored: no retry") }
        XCTAssertEqual(seen.count, 1)
        stored = "erif_new"     // the person signed in again in the host app
        XCTAssertEqual(try b.heads().map(\.name), ["nova-docs"])
        XCTAssertEqual(seen, ["Bearer erif_test", "Bearer erif_test", "Bearer erif_new"], "one retry, with the new token")
        _ = try b.heads()
        XCTAssertEqual(seen.last, "Bearer erif_new", "and it stays")
    }

    // MARK: round trips

    func testAWriteDeepInTheTreeCostsOneLookupNotOnePerFolder() throws {
        nonisolated(unsafe) var gets = 0, putPath: String?
        StubProtocol.handler = { r in
            let p = r.url!.path
            if p.hasSuffix("/spaces") { XCTAssertEqual(r.url!.query, "heads=1"); return (200, [:], self.spaces()) }
            if p.contains("/items/") {
                gets += 1
                return (200, [:], self.json(["id": "0000000d-0000-7000-8000-000000000003", "parent": "0000000d-0000-7000-8000-000000000002", "name": "c",
                                             "is_dir": true, "etag": "d4", "place_rev": 1, "path": "a/b/c"]))
            }
            putPath = self.query(r, "path")
            return (201, [:], self.json(["id": "0000000f-0000-7000-8000-000000000009", "parent": "0000000d-0000-7000-8000-000000000003", "name": "new.txt",
                                         "is_dir": false, "etag": "1-aa", "place_rev": 1]))
        }
        _ = try backend().createFile(parent: "0000000d-0000-7000-8000-000000000003", name: "new.txt", from: tmp(Data("x".utf8)))
        XCTAssertEqual(putPath, "a/b/c/new.txt")
        XCTAssertEqual(gets, 1, "the server's `path` replaces one request per folder level")
    }

    func changes(_ n: Int) -> Data {
        json(["epoch": 1, "cursor": "1.\(n)", "head": n, "more": false,
              "changes": (0..<n).map { ["seq": $0 + 1, "op": "put", "id": String(format: "0000%04d-0000-7000-8000-00000000000f", $0)] as [String: Any] }])
    }
    func fileJSON(_ id: String) -> [String: Any] { ["id": id, "parent": root, "name": "\(id).txt", "is_dir": false, "etag": "1-aa", "place_rev": 1] }

    func testChangesAreDescribedInOneLookupNotOnePerChange() throws {
        nonisolated(unsafe) var lookups = 0, gets = 0
        StubProtocol.handler = { r in
            let p = r.url!.path
            if p.hasSuffix("/spaces") { return (200, [:], self.spaces()) }
            if p.hasSuffix("/changes") { return (200, [:], self.changes(50)) }
            if p.hasSuffix("/lookup") {
                lookups += 1
                let ids = ((try? JSONSerialization.jsonObject(with: self.bodyOf(r))) as? [String: Any])?["ids"] as? [String] ?? []
                // the last one vanished meanwhile: absent from the answer, so it is reported deleted
                return (200, [:], self.json(["items": ids.dropLast().map(self.fileJSON), "missing": [ids.last!]]))
            }
            gets += 1
            return (500, [:], Data())
        }
        guard case let .changes(updated, deleted, _, _) = try changeReport(backend(), from: AnchorCodec.encode(ServerCursor.pack(epoch: 1, seq: 0))) else { return XCTFail() }
        XCTAssertEqual(updated.count, 49)
        XCTAssertEqual(deleted, [String(format: "0000%04d-0000-7000-8000-00000000000f", 49)])
        XCTAssertEqual(lookups, 1)
        XCTAssertEqual(gets, 0, "no GET /items per change")
    }

    func testAnOlderServerWithoutLookupIsAskedOneByOneAndOnlyProbedOnce() throws {
        nonisolated(unsafe) var lookups = 0, gets = 0
        StubProtocol.handler = { r in
            let p = r.url!.path
            if p.hasSuffix("/spaces") { return (200, [:], self.spaces()) }
            if p.hasSuffix("/changes") { return (200, [:], self.changes(3)) }
            if p.hasSuffix("/lookup") { lookups += 1; return (404, [:], Data("not found".utf8)) }
            gets += 1
            return (200, [:], self.json(self.fileJSON(String(r.url!.lastPathComponent))))
        }
        let b = try backend()
        let a = AnchorCodec.encode(ServerCursor.pack(epoch: 1, seq: 0))
        guard case let .changes(u1, _, _, _) = try changeReport(b, from: a) else { return XCTFail() }
        guard case let .changes(u2, _, _, _) = try changeReport(b, from: a) else { return XCTFail() }
        XCTAssertEqual(u1.count, 3); XCTAssertEqual(u2.count, 3)
        XCTAssertEqual(lookups, 1, "the missing route is remembered")
        XCTAssertEqual(gets, 6)
    }

    // MARK: pagination

    func testABigFolderIsReadAPageAtATimeAndNeverWhole() throws {
        nonisolated(unsafe) var tree = 0
        StubProtocol.handler = { r in
            let p = r.url!.path
            if p.hasSuffix("/spaces") { return (200, [:], self.spaces()) }
            tree += 1
            let after = self.query(r, "after")
            let start = after.flatMap { Int($0.dropFirst(1)) }.map { $0 + 1 } ?? 0
            let end = min(start + 500, 3000)
            let items = (start..<end).map { ["id": "i\($0)", "parent": self.root, "name": "f\($0)", "is_dir": false, "size": 1, "etag": "1-aa", "place_rev": 1] as [String: Any] }
            return (200, [:], self.json(["items": items, "next": (end < 3000 ? "f\(end - 1)" : NSNull()) as Any]))
        }
        let b = try backend()
        let first = try listingStep(b, folder: "root", page: nil)
        XCTAssertEqual(first.items.count, 200)
        XCTAssertEqual(tree, 1, "one request for the first page of a 3000-entry folder")
        XCTAssertNotNil(first.next)
        var seen = first.items.count, page = first.next, steps = 1
        while let p = page { let s = try listingStep(b, folder: "root", page: p); seen += s.items.count; page = s.next; steps += 1 }
        XCTAssertEqual(seen, 3000)
        XCTAssertEqual(tree, 6, "3000 entries, 500 per request")
        XCTAssertEqual(steps, 15)
    }

    // MARK: download integrity

    func item(hash: String, etag: String) -> Data { json(["id": "f1", "parent": root, "name": "a.txt", "is_dir": false, "size": 5, "etag": etag, "hash": hash, "place_rev": 1]) }

    func testADownloadIsCheckedAgainstTheServersHash() throws {
        #if canImport(FoundationNetworking)
        throw XCTSkip("swift-corelibs-foundation does not route download and upload tasks through a custom URLProtocol: covered on the Mac")
        #endif
        let body = Data("hello".utf8)
        let good = Blake3.hex(of: body)
        StubProtocol.handler = { r in
            let p = r.url!.path
            if p.hasSuffix("/spaces") { return (200, [:], self.spaces()) }
            if p.hasSuffix("/content") { return (200, ["ETag": "\"1-aa\"", "Content-Length": "5"], body) }
            return (200, [:], self.item(hash: good, etag: "1-aa"))
        }
        let b = try backend()
        let dest = FileManager.default.temporaryDirectory.appendingPathComponent("eri-dl-\(UUID().uuidString)")
        defer { try? FileManager.default.removeItem(at: dest) }
        let r = try b.fetch("f1", to: dest)
        XCTAssertEqual(r.hash, good)
        XCTAssertEqual(try Data(contentsOf: dest), body)
    }
    func testACorruptDownloadIsRefusedAndNothingIsInstalled() throws {
        #if canImport(FoundationNetworking)
        throw XCTSkip("swift-corelibs-foundation does not route download and upload tasks through a custom URLProtocol: covered on the Mac")
        #endif
        let body = Data("hellp".utf8), wrong = Blake3.hex(of: Data("hello".utf8))
        StubProtocol.handler = { r in
            let p = r.url!.path
            if p.hasSuffix("/spaces") { return (200, [:], self.spaces()) }
            if p.hasSuffix("/content") { return (200, ["ETag": "\"1-aa\"", "Content-Length": "5"], body) }
            return (200, [:], self.item(hash: wrong, etag: "1-aa"))
        }
        let b = try backend()
        let dest = FileManager.default.temporaryDirectory.appendingPathComponent("eri-dl-\(UUID().uuidString)")
        XCTAssertThrowsError(try b.fetch("f1", to: dest)) { XCTAssertEqual($0 as? BackendErrorCode, .integrity) }
        XCTAssertFalse(FileManager.default.fileExists(atPath: dest.path))
        XCTAssertEqual(failure(for: .integrity), .serverUnreachable, "the system retries")
    }
    func testAVersionThatMovedOnMeanwhileIsNotCalledCorrupt() throws {
        #if canImport(FoundationNetworking)
        throw XCTSkip("swift-corelibs-foundation does not route download and upload tasks through a custom URLProtocol: covered on the Mac")
        #endif
        let body = Data("old bytes".utf8)
        StubProtocol.handler = { r in
            let p = r.url!.path
            if p.hasSuffix("/spaces") { return (200, [:], self.spaces()) }
            if p.hasSuffix("/content") { return (200, ["ETag": "\"1-aa\"", "Content-Length": "9"], body) }
            return (200, [:], self.item(hash: Blake3.hex(of: Data("new".utf8)), etag: "2-bb"))   // someone edited while it travelled
        }
        let dest = FileManager.default.temporaryDirectory.appendingPathComponent("eri-dl-\(UUID().uuidString)")
        defer { try? FileManager.default.removeItem(at: dest) }
        let r = try backend().fetch("f1", to: dest)
        XCTAssertEqual(r.etag, "1-aa"); XCTAssertEqual(r.hash, "")
    }

    // MARK: resumable upload

    func testAnUploadCutInTheMiddleResumesWhereTheServerHolds() throws {
        #if canImport(FoundationNetworking)
        throw XCTSkip("swift-corelibs-foundation does not route download and upload tasks through a custom URLProtocol: covered on the Mac")
        #endif
        let state = FileManager.default.temporaryDirectory.appendingPathComponent("eri-up-\(UUID().uuidString)")
        defer { try? FileManager.default.removeItem(at: state) }
        let data = Data((0..<10).map { UInt8($0) })
        let src = tmp(data)
        nonisolated(unsafe) var held = Data(), opened = 0, patches = 0, cut = true, headSeen = 0
        var openBody: [String: Any] = [:]
        StubProtocol.handler = { r in
            let p = r.url!.path
            if p.hasSuffix("/spaces") { return (200, [:], self.spaces()) }
            if p.hasSuffix("/uploads") && r.httpMethod == "POST" {
                opened += 1
                openBody = (try? JSONSerialization.jsonObject(with: self.bodyOf(r))) as? [String: Any] ?? [:]
                return (201, [:], self.json(["id": "u1", "offset": 0]))
            }
            if r.httpMethod == "HEAD" { headSeen += 1; return (204, ["Upload-Offset": String(held.count)], Data()) }
            if r.httpMethod == "PATCH" {
                patches += 1
                let off = Int(r.value(forHTTPHeaderField: "Upload-Offset")!)!
                if off != held.count { return (409, [:], self.json(["error": ["code": "offset", "current": ["offset": held.count]]])) }
                if cut && patches == 3 { throw URLError(.networkConnectionLost) }
                held.append(self.bodyOf(r))
                return (204, ["Upload-Offset": String(held.count)], Data())
            }
            if p.hasSuffix("/commit") { return (200, [:], self.json(["id": "n1", "parent": self.root, "name": "big.bin", "is_dir": false, "size": 10, "etag": "1-aa", "hash": Blake3.hex(of: held), "place_rev": 1])) }
            return (404, [:], Data())
        }
        let b = try backend(state: state)
        b.resumableThreshold = 4; b.pieceSize = 4
        XCTAssertThrowsError(try b.createFile(parent: "root", name: "big.bin", from: src)) { XCTAssertEqual($0 as? BackendErrorCode, .offline) }
        XCTAssertEqual(held.count, 8, "two pieces arrived before the cut")
        let sessions = try FileManager.default.contentsOfDirectory(atPath: state.appendingPathComponent("uploads").path)
        XCTAssertEqual(sessions.count, 1, "the session is on disk for the retry")
        cut = false
        let made = try b.createFile(parent: "root", name: "big.bin", from: src)   // the system's retry
        XCTAssertEqual(opened, 1, "no second upload was opened")
        XCTAssertEqual(headSeen, 1)
        XCTAssertEqual(held, data)
        XCTAssertEqual(made.name, "big.bin")
        XCTAssertEqual(try FileManager.default.contentsOfDirectory(atPath: state.appendingPathComponent("uploads").path).count, 0, "committed: the session is gone")
        XCTAssertEqual(openBody["create_only"] as? Bool, true)
        XCTAssertEqual(openBody["hash"] as? String, Blake3.hex(of: data), "the server verifies the hash at commit")
    }
}

final class GuardResponseTests: XCTestCase {
    let t0 = Date(timeIntervalSince1970: 1_800_000_000)
    func dir() -> StateDir { StateDir(FileManager.default.temporaryDirectory.appendingPathComponent("eri-resp-\(UUID().uuidString)")) }

    func testTheTripFileKeepsItsFormat() throws {
        let d = try JSONEncoder().encode(GuardTrip(since: 5, refused: 3, space: "nova-docs"))
        let keys = try XCTUnwrap(JSONSerialization.jsonObject(with: d) as? [String: Any]).keys.sorted()
        XCTAssertEqual(keys, ["refused", "since", "space"])
    }
    func testRestoreAnswersTheTripAndKeepsTheRefusedIds() {
        let d = dir(); defer { try? FileManager.default.removeItem(at: d.url) }
        d.write("guard-trip.json", GuardTrip(since: 1, refused: 4, space: "nova-docs"))
        d.write("guard-allow.json", GuardAllow(until: 9))
        GuardAnswers.restore(d, space: "nova-docs", now: t0)
        XCTAssertNil(d.read("guard-trip.json", as: GuardTrip.self))
        XCTAssertNil(d.read("guard-allow.json", as: GuardAllow.self))
        XCTAssertEqual(d.read("guard-restore.json", as: GuardRestore.self), GuardRestore(at: t0.timeIntervalSince1970, space: "nova-docs"))
    }
    func testAllowVoidsAnEarlierRestore() {
        let d = dir(); defer { try? FileManager.default.removeItem(at: d.url) }
        GuardAnswers.restore(d, space: "nova-docs", now: t0)
        d.write("guard-refused.json", GuardRefused(space: "nova-docs", ids: ["a"]))
        GuardAnswers.allow(d, now: t0)
        XCTAssertNil(d.read("guard-restore.json", as: GuardRestore.self))
        XCTAssertNil(d.read("guard-refused.json", as: GuardRefused.self))
        XCTAssertEqual(d.read("guard-allow.json", as: GuardAllow.self)?.until, t0.timeIntervalSince1970 + 600)
    }
    func testNoRestoreMeansTheGuardDecides() {
        XCTAssertEqual(GuardResponse.decide(id: "a", tripSince: t0, restore: nil, space: "s", now: t0), .evaluate)
    }
    func testAfterARestoreOnlyTheSnapshotIsRejectedAndTheLatchIsCleared() {
        let r = GuardRestore(at: t0.timeIntervalSince1970 + 10, space: "s", ids: ["a", "b"])
        let now = t0.addingTimeInterval(20)
        XCTAssertEqual(GuardResponse.decide(id: "a", tripSince: t0, restore: r, space: "s", now: now), .refuseRestored)
        XCTAssertEqual(GuardResponse.decide(id: "z", tripSince: t0, restore: r, space: "s", now: now), .clearLatchThenEvaluate)
        XCTAssertEqual(GuardResponse.decide(id: "z", tripSince: nil, restore: r, space: "s", now: now), .evaluate, "latch already cleared")
        XCTAssertEqual(GuardResponse.decide(id: "z", tripSince: now, restore: r, space: "s", now: now), .evaluate, "a NEW trip is not cleared by the old answer")
    }
    func testOneRejectionPerIdThenADeliberateDeleteOfTheRestoredFilePasses() {
        let d = dir(); defer { try? FileManager.default.removeItem(at: d.url) }
        let rec = GuardRecorder(), g = DeleteGuard(policy: .init(window: 60, limit: 0))
        for id in ["a", "b"] { _ = g.admit(weight: 1); rec.record(dir: d, guard: g, space: "s", id: id) }
        GuardAnswers.restore(d, space: "s", now: t0)
        XCTAssertNil(d.read("guard-trip.json", as: GuardTrip.self)); XCTAssertNil(d.read("guard-refused.json", as: GuardRefused.self))
        let now = t0.addingTimeInterval(5)
        func step(_ id: String) -> GuardStep { GuardResponse.decide(id: id, tripSince: nil, restore: d.read("guard-restore.json", as: GuardRestore.self), space: "s", now: now) }
        XCTAssertEqual(step("a"), .refuseRestored)
        rec.delivered(dir: d, id: "a")
        XCTAssertEqual(step("a"), .evaluate, "the person deletes the restored file on purpose: a normal delete")
        XCTAssertEqual(step("b"), .refuseRestored, "the other one has not had its rejection yet")
    }
    func testNewDeletionsAfterARestoreAreAFreshRunWithItsOwnCount() {
        let d = dir(); defer { try? FileManager.default.removeItem(at: d.url) }
        let rec = GuardRecorder(), g = DeleteGuard(policy: .init(window: 60, limit: 0))
        for id in ["a", "b"] { _ = g.admit(weight: 1); rec.record(dir: d, guard: g, space: "s", id: id) }
        GuardAnswers.restore(d, space: "s", now: t0)
        g.reset()
        for i in 0..<40 { _ = g.admit(weight: 1); rec.record(dir: d, guard: g, space: "s", id: "n\(i)") }
        XCTAssertEqual(d.read("guard-trip.json", as: GuardTrip.self)?.refused, 40, "only the new ones")
        let r = d.read("guard-restore.json", as: GuardRestore.self)
        for i in 0..<40 { XCTAssertEqual(GuardResponse.decide(id: "n\(i)", tripSince: nil, restore: r, space: "s", now: t0.addingTimeInterval(5)), .evaluate) }
        GuardAnswers.allow(d, now: t0)
        XCTAssertNil(d.read("guard-trip.json", as: GuardTrip.self), "the notice resets with Allow")
        XCTAssertNil(d.read("guard-refused.json", as: GuardRefused.self))
    }
    func testTheRestoreFileOfAnOlderVersionStillReads() throws {
        let r = try JSONDecoder().decode(GuardRestore.self, from: Data(#"{"at":5,"space":"s"}"#.utf8))
        XCTAssertEqual(r.ids, [])
    }
    func testTheMenuWordsAreEnglishAndItalian() {
        XCTAssertEqual(MenuTexts.forLanguage("it-IT").quit, "Esci"); XCTAssertEqual(MenuTexts.forLanguage("en").quit, "Quit")
        XCTAssertEqual(MenuTexts.head(.connected, preferred: ["it"]), "ERI Files: collegato")
        XCTAssertEqual(MenuTexts.head(.connected, preferred: ["en"]), "ERI Files: connected")
        XCTAssertEqual(MenuTexts.state(.offline(retryInSeconds: 30), language: "it"), "non raggiungibile, riprovo fra 30 s")
    }
    func testRefusedIdsAreUniqueAndBounded() {
        var f = GuardRefused(space: "s")
        f.add("a"); f.add("a")
        XCTAssertEqual(f.ids, ["a"])
        for i in 0..<(GuardRefused.cap + 10) { f.add("id\(i)") }
        XCTAssertEqual(f.ids.count, GuardRefused.cap)
        XCTAssertTrue(f.contains("id\(GuardRefused.cap + 9)"))
        XCTAssertFalse(f.contains("a"))
    }
    func testParallelRefusalsLeaveTheCountAndTheIdsConsistent() {
        let d = dir(); defer { try? FileManager.default.removeItem(at: d.url) }
        let g = DeleteGuard(policy: .init(window: 60, limit: 1)), rec = GuardRecorder()
        _ = g.admit(weight: 1)
        DispatchQueue.concurrentPerform(iterations: 40) { i in
            if case .block = g.admit(weight: 1) { rec.record(dir: d, guard: g, space: "s", id: "id\(i % 15)") }   // every id refused several times
        }
        let trip = d.read("guard-trip.json", as: GuardTrip.self), f = d.read("guard-refused.json", as: GuardRefused.self)
        XCTAssertEqual(f?.ids.count, 15)
        XCTAssertEqual(trip?.refused, 15, "the count is the number of DISTINCT ids, not of refusals")
        XCTAssertGreaterThan(g.refusedCount, 15)
        XCTAssertEqual(trip?.space, "s")
    }
    func testTheSameIdRefusedTwiceCountsOnce() {
        let d = dir(); defer { try? FileManager.default.removeItem(at: d.url) }
        let g = DeleteGuard(policy: .init(window: 60, limit: 0)), rec = GuardRecorder()
        for _ in 0..<2 { _ = g.admit(weight: 1); rec.record(dir: d, guard: g, space: "s", id: "a") }
        XCTAssertEqual(d.read("guard-trip.json", as: GuardTrip.self)?.refused, 1)
        _ = g.admit(weight: 1); rec.record(dir: d, guard: g, space: "s", id: "b")
        XCTAssertEqual(d.read("guard-trip.json", as: GuardTrip.self)?.refused, 2)
    }
    func testTheGuardResetClearsTheLatchAndTheWindow() {
        let g = DeleteGuard(policy: .init(window: 60, limit: 2))
        _ = g.admit(weight: 2); XCTAssertEqual(g.admit(weight: 1), .block(tripped: 1))
        g.reset()
        XCTAssertFalse(g.isTripped); XCTAssertEqual(g.refusedCount, 0)
        XCTAssertEqual(g.admit(weight: 2), .allow, "the window starts empty")
    }
    func testTheWordsAreEnglishAndItalianAndRepeatTheNumber() {
        let en = GuardTexts.forLanguage("en-GB", count: 15), it = GuardTexts.forLanguage("it-IT", count: 15)
        XCTAssertEqual(en.restore, "Restore the files"); XCTAssertEqual(it.restore, "Ripristina i file")
        XCTAssertEqual(it.allow, "Consenti la cancellazione...")
        for t in [en, it] { XCTAssertTrue(t.notice.contains("15")); XCTAssertTrue(t.confirmTitle.contains("15")); XCTAssertTrue(t.confirmAllow.contains("15")) }
        XCTAssertTrue(GuardTexts.forLanguage("it", count: 1).notice.hasPrefix("È stata fermata 1 cancellazione"))
        XCTAssertTrue(GuardTexts.forLanguage("en", count: 1).notice.hasPrefix("1 deletion was stopped"))
        XCTAssertEqual(GuardTexts.forLanguage("fr", count: 2), GuardTexts.forLanguage("en", count: 2), "other languages read English")
        XCTAssertEqual(GuardTexts.current(count: 3, preferred: ["it-IT", "en"]), GuardTexts.forLanguage("it", count: 3))
        XCTAssertEqual(GuardTexts.current(count: 3, preferred: []), GuardTexts.forLanguage("en", count: 3))
    }
}
