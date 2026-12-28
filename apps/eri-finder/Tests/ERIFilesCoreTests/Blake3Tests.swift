// SPDX-License-Identifier: MPL-2.0
import XCTest
@testable import ERIFilesCore

/// Vectors made with the reference `b3sum` over the official input pattern (byte i is i mod 251).
final class Blake3Tests: XCTestCase {
    private func input(_ n: Int) -> Data { Data((0..<n).map { UInt8($0 % 251) }) }
    static let vectors: [(Int, String)] = [
        (0, "af1349b9f5f9a1a6a0404dea36dcc9499bcb25c9adc112b7cc9a93cae41f3262"),
        (1, "2d3adedff11b61f14c886e35afa036736dcd87a74d27b5c1510225d0f592e213"),
        (2, "7b7015bb92cf0b318037702a6cdd81dee41224f734684c2c122cd6359cb1ee63"),
        (3, "e1be4d7a8ab5560aa4199eea339849ba8e293d55ca0a81006726d184519e647f"),
        (63, "e9bc37a594daad83be9470df7f7b3798297c3d834ce80ba85d6e207627b7db7b"),
        (64, "4eed7141ea4a5cd4b788606bd23f46e212af9cacebacdc7d1f4c6dc7f2511b98"),
        (65, "de1e5fa0be70df6d2be8fffd0e99ceaa8eb6e8c93a63f2d8d1c30ecb6b263dee"),
        (127, "d81293fda863f008c09e92fc382a81f5a0b4a1251cba1634016a0f86a6bd640d"),
        (128, "f17e570564b26578c33bb7f44643f539624b05df1a76c81f30acd548c44b45ef"),
        (129, "683aaae9f3c5ba37eaaf072aed0f9e30bac0865137bae68b1fde4ca2aebdcb12"),
        (1023, "10108970eeda3eb932baac1428c7a2163b0e924c9a9e25b35bba72b28f70bd11"),
        (1024, "42214739f095a406f3fc83deb889744ac00df831c10daa55189b5d121c855af7"),
        (1025, "d00278ae47eb27b34faecf67b4fe263f82d5412916c1ffd97c8cb7fb814b8444"),
        (2048, "e776b6028c7cd22a4d0ba182a8bf62205d2ef576467e838ed6f2529b85fba24a"),
        (2049, "5f4d72f40d7a5f82b15ca2b2e44b1de3c2ef86c426c95c1af0b6879522563030"),
        (3072, "b98cb0ff3623be03326b373de6b9095218513e64f1ee2edd2525c7ad1e5cffd2"),
        (3073, "7124b49501012f81cc7f11ca069ec9226cecb8a2c850cfe644e327d22d3e1cd3"),
        (4096, "015094013f57a5277b59d8475c0501042c0b642e531b0a1c8f58d2163229e969"),
        (4097, "9b4052b38f1c5fc8b1f9ff7ac7b27cd242487b3d890d15c96a1c25b8aa0fb995"),
        (5120, "9cadc15fed8b5d854562b26a9536d9707cadeda9b143978f319ab34230535833"),
        (5121, "628bd2cb2004694adaab7bbd778a25df25c47b9d4155a55f8fbd79f2fe154cff"),
        (8192, "aae792484c8efe4f19e2ca7d371d8c467ffb10748d8a5a1ae579948f718a2a63"),
        (8193, "bab6c09cb8ce8cf459261398d2e7aef35700bf488116ceb94a36d0f5f1b7bc3b"),
        (31744, "62b6960e1a44bcc1eb1a611a8d6235b6b4b78f32e7abc4fb4c6cdcce94895c47"),
        (102400, "bc3e3d41a1146b069abffad3c0d44860cf664390afce4d9661f7902e7943e085"),
    ]
    func testOfficialLengths() {
        for (n, want) in Self.vectors { XCTAssertEqual(Blake3.hex(of: input(n)), want, "length \(n)") }
    }
    func testFeedingInUnevenPiecesGivesTheSameDigest() {
        let data = input(102400)
        var h = Blake3()
        var i = 0, step = 1
        while i < data.count { let e = min(data.count, i + step); h.update(data.subdata(in: i..<e)); i = e; step = (step * 7 + 3) % 3000 + 1 }
        XCTAssertEqual(h.hexDigest(), "bc3e3d41a1146b069abffad3c0d44860cf664390afce4d9661f7902e7943e085")
    }
    func testPiecesThatSplitBlocksAndChunksAtEveryBoundaryGiveTheSameDigest() {
        // the fast paths (a whole chunk, a whole block, straight from the caller's bytes) and the buffered tail must agree at every split
        let data = input(5121)
        let want = Blake3.hex(of: data)
        for cut in [1, 63, 64, 65, 1023, 1024, 1025, 2048, 2049, 4096, 5120] {
            var h = Blake3()
            h.update(data.subdata(in: 0..<cut)); h.update(data.subdata(in: cut..<data.count))
            XCTAssertEqual(h.hexDigest(), want, "split at \(cut)")
        }
        var h = Blake3(); for b in data { h.update(Data([b])) }
        XCTAssertEqual(h.hexDigest(), want, "one byte at a time")
    }
    func testAFileIsHashedWithoutReadingItWhole() throws {
        let u = FileManager.default.temporaryDirectory.appendingPathComponent("eri-b3-\(UUID().uuidString)")
        defer { try? FileManager.default.removeItem(at: u) }
        try input(3_000_000).write(to: u)
        XCTAssertEqual(try Blake3.hex(ofFile: u), Blake3.hex(of: input(3_000_000)))
    }
}
