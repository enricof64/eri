// SPDX-License-Identifier: MPL-2.0
import XCTest
@testable import ERIFilesCore

/// A server that keeps what it is sent, piece by piece, and checks the hash at commit.
private final class FakeUploads: UploadTransport, @unchecked Sendable {
    struct Upload { var data = Data(); var hash: String; var size: Int64 }
    private let lock = NSLock()
    var uploads: [String: Upload] = [:]
    private(set) var opened = 0, bytesReceived: Int64 = 0, committed = 0
    var dieAfterPieces: Int?            // the process "is killed": this many pieces are accepted, then every call fails offline
    var refuseOpen: BackendErrorCode?
    var forgetSessions = false          // the server dropped its sessions (404/410 on HEAD)
    var lieAboutOffsetOnce: Int64?      // the next piece gets a 409 naming this offset
    private var accepted = 0

    func open(path: String, size: Int64, hash: String, opId: String, createOnly: Bool, baseRev: Int64?) throws -> String {
        lock.lock(); defer { lock.unlock() }
        if let r = refuseOpen { throw r }
        opened += 1
        let id = "up\(opened)"
        uploads[id] = Upload(hash: hash, size: size)
        return id
    }
    func offset(_ id: String) throws -> Int64? {
        lock.lock(); defer { lock.unlock() }
        if forgetSessions { return nil }
        return uploads[id].map { Int64($0.data.count) }
    }
    func send(_ id: String, at offset: Int64, piece: Data) throws -> Int64 {
        lock.lock(); defer { lock.unlock() }
        if let d = dieAfterPieces, accepted >= d { throw BackendErrorCode.offline }
        if let o = lieAboutOffsetOnce { lieAboutOffsetOnce = nil; throw UploadOffsetMismatch(current: o) }
        guard var u = uploads[id] else { throw BackendErrorCode.notFound }
        if Int64(u.data.count) != offset { throw UploadOffsetMismatch(current: Int64(u.data.count)) }
        u.data += piece; uploads[id] = u
        bytesReceived += Int64(piece.count); accepted += 1
        return Int64(u.data.count)
    }
    func commit(_ id: String) throws -> Item {
        lock.lock(); defer { lock.unlock() }
        guard let u = uploads[id] else { throw BackendErrorCode.notFound }
        guard Int64(u.data.count) == u.size, Blake3.hex(of: u.data) == u.hash else { throw BackendErrorCode.integrity }
        committed += 1
        return Item(id: "n1", parent: "root", name: "big.bin", isDir: false, size: u.size, hash: u.hash, contentVersion: "1")
    }
}

private func makeFile(_ n: Int, seed: UInt8 = 0) -> (URL, Data) {
    let d = Data((0..<n).map { UInt8(($0 &* 7 &+ Int(seed)) % 251) })
    let u = FileManager.default.temporaryDirectory.appendingPathComponent("eri-up-\(UUID().uuidString)")
    try! d.write(to: u)
    return (u, d)
}

private func storeDir() -> URL { FileManager.default.temporaryDirectory.appendingPathComponent("eri-sessions-\(UUID().uuidString)") }

final class ResumableUploadTests: XCTestCase {
    func testAWholeUploadOpensOnceSendsEveryByteOnceAndForgetsTheSession() throws {
        let (f, data) = makeFile(1000), server = FakeUploads(), store = MemoryUploadSessionStore()
        var states: [UploadState] = []
        let item = try ResumableUploader(transport: server, store: store, pieceSize: 300)
            .upload(file: f, path: "Docs/big.bin", createOnly: true, progress: { states.append($0.state) })
        XCTAssertEqual(item.size, 1000)
        XCTAssertEqual(server.uploads["up1"]?.data, data)
        XCTAssertEqual(server.opened, 1); XCTAssertEqual(server.bytesReceived, 1000)
        XCTAssertEqual(store.count, 0)
        XCTAssertEqual(states.first, .queued); XCTAssertEqual(states.last, .done)
    }

    func testAKillInTheMiddleThenANewProcessSendsOnlyTheRestWithNoDoubleBytes() throws {
        let (f, data) = makeFile(1000, seed: 3), server = FakeUploads(), dir = storeDir()
        defer { try? FileManager.default.removeItem(at: dir) }
        server.dieAfterPieces = 3
        XCTAssertThrowsError(try ResumableUploader(transport: server, store: FileUploadSessionStore(directory: dir), pieceSize: 100)
            .upload(file: f, path: "Docs/big.bin", createOnly: true)) { XCTAssertEqual($0 as? BackendErrorCode, .offline) }
        XCTAssertEqual(server.bytesReceived, 300)
        XCTAssertEqual((try FileManager.default.contentsOfDirectory(atPath: dir.path)).count, 1, "the session is on disk")
        // a new process: new uploader, new store object on the same folder, the server is back
        server.dieAfterPieces = nil
        let item = try ResumableUploader(transport: server, store: FileUploadSessionStore(directory: dir), pieceSize: 100)
            .upload(file: f, path: "Docs/big.bin", createOnly: true)
        XCTAssertEqual(item.hash, Blake3.hex(of: data))
        XCTAssertEqual(server.opened, 1, "the same upload continued")
        XCTAssertEqual(server.bytesReceived, 1000, "300 + 700: no byte went twice")
        XCTAssertEqual(server.uploads["up1"]?.data, data)
        XCTAssertEqual((try FileManager.default.contentsOfDirectory(atPath: dir.path)).count, 0)
    }

    func testTheSessionIsWrittenBeforeTheFirstByte() throws {
        let (f, _) = makeFile(500), server = FakeUploads(), store = MemoryUploadSessionStore()
        server.dieAfterPieces = 0
        XCTAssertThrowsError(try ResumableUploader(transport: server, store: store, pieceSize: 100).upload(file: f, path: "a", createOnly: true))
        XCTAssertEqual(store.count, 1); XCTAssertEqual(server.bytesReceived, 0)
    }

    func testAKillAfterTheLastByteButBeforeCommitOnlyCommits() throws {
        let (f, _) = makeFile(400), server = FakeUploads(), store = MemoryUploadSessionStore()
        let up = ResumableUploader(transport: server, store: store, pieceSize: 100)
        // all bytes arrive, then the client dies before commit: simulate by uploading fully on the server side with the same session
        _ = try? up.upload(file: f, path: "a", createOnly: true, isCancelled: nil)     // completes; now fake "session kept, bytes there"
        XCTAssertEqual(server.committed, 1)
        let key = ResumableUploader.sessionKey(path: "b", size: 400, hash: (try Blake3.hex(ofFile: f)), createOnly: true, baseRev: nil)
        server.uploads["upX"] = FakeUploads.Upload(data: try Data(contentsOf: f), hash: try Blake3.hex(ofFile: f), size: 400)
        store.save(UploadSessionRecord(id: "upX", opId: "op", path: "b", size: 400, hash: try Blake3.hex(ofFile: f)), key: key)
        let before = server.bytesReceived
        _ = try up.upload(file: f, path: "b", createOnly: true)
        XCTAssertEqual(server.bytesReceived, before, "nothing re-sent")
        XCTAssertEqual(server.committed, 2)
    }

    func testAServerThatDroppedTheSessionStartsOverFromZero() throws {
        let (f, data) = makeFile(300), server = FakeUploads(), store = MemoryUploadSessionStore()
        server.dieAfterPieces = 1
        XCTAssertThrowsError(try ResumableUploader(transport: server, store: store, pieceSize: 100).upload(file: f, path: "a", createOnly: true))
        server.dieAfterPieces = nil; server.forgetSessions = true
        _ = try ResumableUploader(transport: server, store: store, pieceSize: 100).upload(file: f, path: "a", createOnly: true)
        XCTAssertEqual(server.opened, 2)
        XCTAssertEqual(server.uploads["up2"]?.data, data)
    }

    func testAnEditedFileIsANewSessionNotAResume() throws {
        let (f, _) = makeFile(300), server = FakeUploads(), store = MemoryUploadSessionStore()
        server.dieAfterPieces = 1
        XCTAssertThrowsError(try ResumableUploader(transport: server, store: store, pieceSize: 100).upload(file: f, path: "a", createOnly: true))
        server.dieAfterPieces = nil
        try Data(repeating: 9, count: 300).write(to: f)        // same path and size, different bytes
        _ = try ResumableUploader(transport: server, store: store, pieceSize: 100).upload(file: f, path: "a", createOnly: true)
        XCTAssertEqual(server.opened, 2)
        XCTAssertEqual(server.uploads["up2"]?.data, Data(repeating: 9, count: 300))
    }

    func testTheServerOffsetWinsOnA409() throws {
        let (f, data) = makeFile(400), server = FakeUploads(), store = MemoryUploadSessionStore()
        server.lieAboutOffsetOnce = 0          // says 0 while we are at 0: no progress, so it is a transport error, not a loop
        XCTAssertThrowsError(try ResumableUploader(transport: server, store: store, pieceSize: 100).upload(file: f, path: "a", createOnly: true)) {
            XCTAssertEqual($0 as? BackendErrorCode, .transport)
        }
        // a real disagreement: the server already holds 200 (another attempt sent them)
        let server2 = FakeUploads(), store2 = MemoryUploadSessionStore()
        let hash = try Blake3.hex(ofFile: f)
        server2.uploads["upZ"] = FakeUploads.Upload(data: data.prefix(200), hash: hash, size: 400)
        store2.save(UploadSessionRecord(id: "upZ", opId: "o", path: "a", size: 400, hash: hash), key: ResumableUploader.sessionKey(path: "a", size: 400, hash: hash, createOnly: true, baseRev: nil))
        _ = try ResumableUploader(transport: server2, store: store2, pieceSize: 100).upload(file: f, path: "a", createOnly: true)
        XCTAssertEqual(server2.bytesReceived, 200)
    }

    func testAPermanentRefusalEndsTheSessionATransientOneKeepsIt() throws {
        let (f, _) = makeFile(200)
        let refused = FakeUploads(), s1 = MemoryUploadSessionStore()
        refused.refuseOpen = .forbidden
        XCTAssertThrowsError(try ResumableUploader(transport: refused, store: s1).upload(file: f, path: "a", createOnly: true))
        XCTAssertEqual(s1.count, 0)
        XCTAssertFalse(keepsUploadSession(after: .stale)); XCTAssertFalse(keepsUploadSession(after: .nameExists))
        XCTAssertTrue(keepsUploadSession(after: .offline)); XCTAssertTrue(keepsUploadSession(after: .noSpace))
    }

    func testACancelKeepsTheSessionAndALaterCallResumes() throws {
        let (f, data) = makeFile(500), server = FakeUploads(), store = MemoryUploadSessionStore()
        var pieces = 0
        let up = ResumableUploader(transport: server, store: store, pieceSize: 100)
        XCTAssertThrowsError(try up.upload(file: f, path: "a", createOnly: true, isCancelled: { pieces += 1; return pieces > 2 })) { XCTAssertTrue($0 is CancellationError) }
        XCTAssertEqual(server.bytesReceived, 200); XCTAssertEqual(store.count, 1)
        _ = try up.upload(file: f, path: "a", createOnly: true)
        XCTAssertEqual(server.bytesReceived, 500); XCTAssertEqual(server.uploads["up1"]?.data, data)
    }

    func testAnEmptyFileStillOpensAndCommits() throws {
        let (f, _) = makeFile(0), server = FakeUploads()
        let item = try ResumableUploader(transport: server, store: MemoryUploadSessionStore()).upload(file: f, path: "empty", createOnly: true)
        XCTAssertEqual(item.size, 0); XCTAssertEqual(server.bytesReceived, 0); XCTAssertEqual(server.committed, 1)
    }

    func testSessionKeysDependOnPathSizeHashAndMode() {
        let a = ResumableUploader.sessionKey(path: "a", size: 1, hash: "h", createOnly: true, baseRev: nil)
        XCTAssertEqual(a.count, 32)
        XCTAssertNotEqual(a, ResumableUploader.sessionKey(path: "b", size: 1, hash: "h", createOnly: true, baseRev: nil))
        XCTAssertNotEqual(a, ResumableUploader.sessionKey(path: "a", size: 2, hash: "h", createOnly: true, baseRev: nil))
        XCTAssertNotEqual(a, ResumableUploader.sessionKey(path: "a", size: 1, hash: "h", createOnly: false, baseRev: 3))
        XCTAssertNotEqual(ResumableUploader.sessionKey(path: "a", size: 1, hash: "h", createOnly: false, baseRev: 3), ResumableUploader.sessionKey(path: "a", size: 1, hash: "h", createOnly: false, baseRev: 4))
    }

    func testTheTrackerFeedsTheBadge() {
        let t = UploadTracker()
        XCTAssertEqual(decoration(for: t.syncInfo(path: "a")).badge, .synced)
        t.record("a", UploadProgress(state: .uploading, bytesSent: 50, total: 100))
        XCTAssertEqual(decoration(for: t.syncInfo(path: "a")).fraction, 0.5)
        t.record("a", UploadProgress(state: .failed, bytesSent: 0, total: 100))
        XCTAssertEqual(decoration(for: t.syncInfo(path: "a")).badge, .error)
        t.record("a", UploadProgress(state: .done, bytesSent: 100, total: 100))
        XCTAssertEqual(decoration(for: t.syncInfo(path: "a")).badge, .synced)
    }

    func testPruneRemovesOnlyOldSessions() throws {
        let dir = storeDir(); defer { try? FileManager.default.removeItem(at: dir) }
        let s = FileUploadSessionStore(directory: dir)
        s.save(UploadSessionRecord(id: "1", opId: "o", path: "a", size: 1, hash: "h"), key: "k1")
        s.prune(olderThan: 3600); XCTAssertNotNil(s.load("k1"))
        s.prune(olderThan: 3600, now: Date().addingTimeInterval(7200)); XCTAssertNil(s.load("k1"))
    }
}
