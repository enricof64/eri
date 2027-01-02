// SPDX-License-Identifier: MPL-2.0
// The iOS host and the session minter (docs/dev/eri-files-ios-provider.md): the parts that need no Apple framework. Invented data only.
import XCTest
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif
@testable import ERIFilesCore

final class SessionMintTests: XCTestCase {
    let t0 = Date(timeIntervalSince1970: 1_800_000_000)
    func json(_ o: Any) -> Data { try! JSONSerialization.data(withJSONObject: o) }

    func testTheRequestGoesToBrainAssistWithTheEriToken() throws {
        let r = try XCTUnwrap(SessionMint.request(brainURL: "https://eri.example.org/", eriToken: "sbmcp_nova"))
        XCTAssertEqual(r.url?.absoluteString, "https://eri.example.org/v1/files/session")
        XCTAssertEqual(r.httpMethod, "POST")
        XCTAssertEqual(r.value(forHTTPHeaderField: "Authorization"), "Bearer sbmcp_nova")
        XCTAssertNil(SessionMint.request(brainURL: "ftp://eri.example.org", eriToken: "x"))
        XCTAssertNil(SessionMint.request(brainURL: "not a url", eriToken: "x"))
    }

    func testTheLifetimeCountsFromThisClock() throws {
        let s = try SessionMint.parse(status: 200, body: json(["token": "sess1", "expires_in": 900, "expires_at": 1]), now: t0)
        XCTAssertEqual(s, MintedSession(token: "sess1", expiresAt: t0.timeIntervalSince1970 + 900))
        XCTAssertTrue(s.isFresh(now: t0.addingTimeInterval(800)))
        XCTAssertFalse(s.isFresh(now: t0.addingTimeInterval(845)), "a session ending within a minute is renewed")
        let byAt = try SessionMint.parse(status: 200, body: json(["token": "s2", "expires_at": t0.timeIntervalSince1970 + 100]), now: t0)
        XCTAssertEqual(byAt.expiresAt, t0.timeIntervalSince1970 + 100)
    }

    func testRefusalsAreKeptApart() {
        XCTAssertThrowsError(try SessionMint.parse(status: 401, body: Data(), now: t0)) { XCTAssertEqual($0 as? BackendErrorCode, .unauthorized) }
        XCTAssertThrowsError(try SessionMint.parse(status: 403, body: Data(), now: t0)) { XCTAssertEqual($0 as? BackendErrorCode, .forbidden) }
        XCTAssertThrowsError(try SessionMint.parse(status: 503, body: Data(), now: t0)) { XCTAssertEqual($0 as? BackendErrorCode, .transport) }
        XCTAssertThrowsError(try SessionMint.parse(status: 200, body: Data("{}".utf8), now: t0)) { XCTAssertEqual($0 as? BackendErrorCode, .transport) }
        XCTAssertThrowsError(try SessionMint.parse(status: 200, body: json(["token": "s", "expires_in": 0, "expires_at": 5]), now: t0))
    }

    func minter(now: @escaping @Sendable () -> Date) -> SessionMinter {
        let c = URLSessionConfiguration.ephemeral
        c.protocolClasses = [StubProtocol.self]
        return SessionMinter(brainURL: "https://eri.example.org", eriToken: "sbmcp_nova", session: URLSession(configuration: c), now: now)
    }

    func testOneMintServesUntilTheSessionIsAboutToEnd() throws {
        final class Box: @unchecked Sendable { var now: Date; var calls = 0; init(_ d: Date) { now = d } }
        let box = Box(t0)
        StubProtocol.handler = { r in
            box.calls += 1
            XCTAssertEqual(r.url?.path, "/v1/files/session")
            return (200, [:], self.json(["token": "sess\(box.calls)", "expires_in": 900]))
        }
        let m = minter(now: { box.now })
        XCTAssertEqual(try m.token(), "sess1")
        box.now = t0.addingTimeInterval(600)
        XCTAssertEqual(try m.token(), "sess1")
        XCTAssertEqual(box.calls, 1)
        box.now = t0.addingTimeInterval(850)
        XCTAssertEqual(try m.token(), "sess2")
        XCTAssertEqual(box.calls, 2)
    }

    func testAFailedMintIsNotRetriedAtOnce() throws {
        final class Box: @unchecked Sendable { var now: Date; var calls = 0; init(_ d: Date) { now = d } }
        let box = Box(t0)
        StubProtocol.handler = { _ in box.calls += 1; return (401, [:], Data()) }
        let m = minter(now: { box.now })
        XCTAssertThrowsError(try m.token()) { XCTAssertEqual($0 as? BackendErrorCode, .unauthorized) }
        XCTAssertThrowsError(try m.token())
        XCTAssertEqual(box.calls, 1, "brain-assist is not asked again within 10 s")
        box.now = t0.addingTimeInterval(11)
        XCTAssertThrowsError(try m.token())
        XCTAssertEqual(box.calls, 2)
        XCTAssertTrue(m.serves(brainURL: "https://eri.example.org", eriToken: "sbmcp_nova"))
        XCTAssertFalse(m.serves(brainURL: "https://eri.example.org", eriToken: "sbmcp_other"))
    }

    func testPlainHttpOnlyOnTheLocalNetwork() {
        for ok in ["http://192.168.1.20:8770", "http://10.0.0.5", "http://172.20.1.1", "http://100.100.1.2", "http://nas.local", "http://box.tail0000.ts.net", "http://localhost:8770"] {   // privacy-guard: allow (the private ranges ARE the test)
            XCTAssertTrue(cleartextAllowed(ok), ok)
        }
        for no in ["http://files.example.org", "http://172.32.0.1", "http://100.128.0.1", "https://192.168.1.20", "http://8.8.8.8", "http://192.168.1"] {   // privacy-guard: allow
            XCTAssertFalse(cleartextAllowed(no), no)
        }
        XCTAssertTrue(isDeviceToken("erif_abc"))
        XCTAssertFalse(isDeviceToken("sbmcp_abc"))
    }
}

final class HostSyncTests: XCTestCase {
    func testTheLoginTheAppHandsOver() {
        XCTAssertEqual(ProviderLogin.parse(#"{"state":"signed_in","brain_url":"https://eri.example.org","files_url":"https://files.example.org","token":"sbmcp_nova"}"#),
                       .signedIn(brainURL: "https://eri.example.org", filesURL: "https://files.example.org", token: "sbmcp_nova"))
        XCTAssertEqual(ProviderLogin.parse(#"{"state":"signed_out"}"#), .signedOut)
        // a profile still loading, or without a files address: change nothing (never remove domains on a doubt)
        XCTAssertEqual(ProviderLogin.parse(nil), .unknown)
        XCTAssertEqual(ProviderLogin.parse("{nope"), .unknown)
        XCTAssertEqual(ProviderLogin.parse(#"{"state":"loading"}"#), .unknown)
        XCTAssertEqual(ProviderLogin.parse(#"{"state":"signed_in","brain_url":"https://eri.example.org","files_url":"","token":"sbmcp_nova"}"#), .unknown)
        // a Files-only profile: the device token needs no ERI server
        XCTAssertEqual(ProviderLogin.parse(#"{"state":"signed_in","brain_url":"","files_url":"https://files.example.org","token":"erif_luna"}"#),
                       .signedIn(brainURL: "", filesURL: "https://files.example.org", token: "erif_luna"))
    }

    func testWhatIsStoredForTheExtension() throws {
        let eri = ProviderLogin.signedIn(brainURL: "https://eri.example.org", filesURL: "https://files.example.org", token: "sbmcp_nova")
        let a = try XCTUnwrap(eri.settings(deviceName: "iPhone"))
        XCTAssertEqual(a.settings.server, "https://files.example.org")
        XCTAssertEqual(a.settings.sessionURL, "https://eri.example.org")
        XCTAssertEqual(a.settings.deviceName, "iPhone")
        XCTAssertFalse(a.settings.allowPlainHTTP)
        XCTAssertEqual(a.token, "sbmcp_nova")

        let dev = ProviderLogin.signedIn(brainURL: "https://eri.example.org", filesURL: "http://192.168.1.20:8770", token: "erif_luna")   // privacy-guard: allow
        let old = SharedSettings(server: "x", keepDownloaded: ["Trips"], guardLimit: 40)
        let b = try XCTUnwrap(dev.settings(deviceName: "iPad", keeping: old))
        XCTAssertNil(b.settings.sessionURL, "a device token goes to the Files host as it is")
        XCTAssertTrue(b.settings.allowPlainHTTP)
        XCTAssertEqual(b.settings.keepDownloaded, ["Trips"])
        XCTAssertEqual(b.settings.guardLimit, 40)
        XCTAssertNil(ProviderLogin.signedOut.settings(deviceName: "iPhone"))
    }

    func testSettingsWithoutTheNewFieldStillRead() throws {
        // what a Mac host wrote before `session_url` existed
        let d = Data(#"{"server":"https://files.example.org","device_name":"Mac","keep_downloaded":[],"allow_plain_http":false,"guard_limit":25}"#.utf8)
        let s = try JSONDecoder().decode(SharedSettings.self, from: d)
        XCTAssertNil(s.sessionURL)
        let back = try JSONDecoder().decode(SharedSettings.self, from: JSONEncoder().encode(SharedSettings(server: "s", sessionURL: "https://eri.example.org")))
        XCTAssertEqual(back.sessionURL, "https://eri.example.org")
    }

    func testAForegroundRound() {
        let heads = [SpaceHead(name: "nova-docs", anchor: 7, role: .editor), SpaceHead(name: "family", anchor: 3, role: .viewer)]
        // first round: register both, look at both once
        let first = planHostRound(registered: [], heads: heads, last: nil)
        XCTAssertEqual(first.add, ["family", "nova-docs"])
        XCTAssertEqual(first.signal, ["family", "nova-docs"])
        XCTAssertEqual(first.heads, ["nova-docs": 7, "family": 3])
        // nothing moved: nothing to do
        let same = planHostRound(registered: ["nova-docs", "family"], heads: heads, last: first.heads)
        XCTAssertEqual(same, HostPlan(add: [], signal: [], heads: first.heads))
        // one head moved, one domain was removed by hand in the Files app: it is registered again and signalled only if it moved
        let moved = planHostRound(registered: ["family"], heads: [SpaceHead(name: "nova-docs", anchor: 9, role: .editor), heads[1]], last: first.heads)
        XCTAssertEqual(moved.add, ["nova-docs"])
        XCTAssertEqual(moved.signal, ["nova-docs"])
        // a space gone from the list is never removed by a round
        let gone = planHostRound(registered: ["nova-docs", "family", "old"], heads: heads, last: first.heads)
        XCTAssertEqual(gone.add, [])
    }

    func testTheConflictLabelIsTheModelNotThePersonsName() {
        XCTAssertEqual(conflictDeviceLabel(model: "iPhone"), "iPhone")
        XCTAssertEqual(conflictDeviceLabel(model: "iPad"), "iPad")
        XCTAssertEqual(conflictDeviceLabel(model: ""), "iPhone")
    }
}
