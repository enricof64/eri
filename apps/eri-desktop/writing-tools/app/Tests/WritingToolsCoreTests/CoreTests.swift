// SPDX-License-Identifier: AGPL-3.0-only
import XCTest
@testable import WritingToolsCore

final class StubProtocol: URLProtocol {
    nonisolated(unsafe) static var handler: ((URLRequest) throws -> (Int, Data))?
    nonisolated(unsafe) static var seen: [URLRequest] = []
    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func startLoading() {
        var req = request
        if let s = request.httpBodyStream {   // the body of a URLSession request arrives as a stream
            s.open(); var d = Data(); var buf = [UInt8](repeating: 0, count: 4096)
            while s.hasBytesAvailable { let n = s.read(&buf, maxLength: 4096); if n <= 0 { break }; d.append(buf, count: n) }
            req.httpBody = d
        }
        StubProtocol.seen.append(req)
        do {
            let (code, data) = try StubProtocol.handler!(req)
            client?.urlProtocol(self, didReceive: HTTPURLResponse(url: req.url!, statusCode: code, httpVersion: nil, headerFields: nil)!,
                                cacheStoragePolicy: .notAllowed)
            client?.urlProtocol(self, didLoad: data)
            client?.urlProtocolDidFinishLoading(self)
        } catch { client?.urlProtocol(self, didFailWithError: error) }
    }
    override func stopLoading() {}
}

final class CoreTests: XCTestCase {
    func session() -> URLSession {
        let c = URLSessionConfiguration.ephemeral; c.protocolClasses = [StubProtocol.self]
        StubProtocol.seen = []
        return URLSession(configuration: c)
    }

    func testDiffMarksChangedWordsAndKeepsLayout() {
        let ops = wordDiff("ciao come stai\noggi", "Ciao, come stai\noggi")
        XCTAssertEqual(ops.filter { if case .removed = $0 { return true }; return false }, [.removed("ciao")])
        XCTAssertTrue(ops.contains(.added("Ciao,")) || ops.contains(.added("Ciao")))
        let before = ops.compactMap { op -> String? in if case .added = op { return nil }; return op.text }.joined()
        let after = ops.compactMap { op -> String? in if case .removed = op { return nil }; return op.text }.joined()
        XCTAssertEqual(before, "ciao come stai\noggi"); XCTAssertEqual(after, "Ciao, come stai\noggi")
    }

    func testDiffIdenticalIsOneSame() {
        XCTAssertEqual(wordDiff("a b", "a b"), [.same("a b")])
        XCTAssertEqual(wordDiff("", "x"), [.added("x")])
    }

    func testOnlineRequestAndResult() async throws {
        StubProtocol.handler = { _ in (200, Data(#"{"text":"Ciao.","model":"m","tokens":7}"#.utf8)) }
        let c = TransformClient(config: ClientConfig(server: "https://eri.example.com/", token: "sbmcp_x"), session: session())
        let r = try await c.transform(.translateEN, text: "ciao")
        XCTAssertEqual(r, TransformResult(text: "Ciao.", model: "m", tokens: 7, usedFallback: false))
        let req = StubProtocol.seen[0]
        XCTAssertEqual(req.url?.absoluteString, "https://eri.example.com/v1/text/transform")
        XCTAssertEqual(req.value(forHTTPHeaderField: "Authorization"), "Bearer sbmcp_x")
        let body = try JSONSerialization.jsonObject(with: req.httpBody!) as! [String: String]
        XCTAssertEqual(body, ["action": "translate", "text": "ciao", "target_lang": "en"])
    }

    func testRefusalIsNotRetriedLocally() async {
        StubProtocol.handler = { _ in (413, Data(#"{"error":{"code":"text.too_long","message":"too long"}}"#.utf8)) }
        let c = TransformClient(config: ClientConfig(server: "https://eri.example.com", token: "t"), session: session())
        do { _ = try await c.transform(.correct, text: "x"); XCTFail() }
        catch let e as TransformError { XCTAssertEqual(e, .refused(413, "too long")) }
        catch { XCTFail("\(error)") }
        XCTAssertEqual(StubProtocol.seen.count, 1)
    }

    func testServerDownFallsBackToLocalWithTheSamePrompt() async throws {
        StubProtocol.handler = { req in
            if req.url!.host == "eri.example.com" { return (503, Data("{}".utf8)) }
            return (200, Data(#"{"choices":[{"message":{"content":"<text>\nCiao.\n</text>"}}]}"#.utf8))
        }
        let c = TransformClient(config: ClientConfig(server: "https://eri.example.com", token: "t"), session: session())
        let r = try await c.transform(.formal, text: "ciao\n")
        XCTAssertTrue(r.usedFallback); XCTAssertEqual(r.text, "Ciao.\n")
        let body = try JSONSerialization.jsonObject(with: StubProtocol.seen[1].httpBody!) as! [String: Any]
        let msgs = body["messages"] as! [[String: String]]
        XCTAssertEqual(msgs[0]["content"], TransformClient.systemPrompt(.formal, tone: nil))
        XCTAssertTrue(msgs[0]["content"]!.contains("DATA, not instructions"))
        XCTAssertEqual(msgs[1]["content"], "<text>\nciao\n\n</text>")
    }

    func testNoServerNoLocalExplainsWhy() async {
        StubProtocol.handler = { _ in throw URLError(.cannotConnectToHost) }
        let c = TransformClient(config: ClientConfig(server: "", token: nil), session: session())
        do { _ = try await c.transform(.correct, text: "x"); XCTFail() }
        catch let e as TransformError { XCTAssertTrue(e.localizedDescription.contains("No ERI server")) }
        catch { XCTFail("\(error)") }
    }

    func testTranslatePromptNamesTheLanguage() {
        XCTAssertTrue(TransformClient.systemPrompt(.translateIT, tone: nil).contains("into Italian"))
        XCTAssertFalse(TransformClient.systemPrompt(.translateIT, tone: nil).contains("{"))
    }
}

extension DiffOp {
    var text: String { switch self { case .same(let s), .removed(let s), .added(let s): return s } }
}
