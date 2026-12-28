// SPDX-License-Identifier: MPL-2.0
// BLAKE3 (the default 256-bit hash, no key, no derive) in plain Swift: the server names every file by it and a download is checked against it
// (docs/dev/eri-files-finder.md section 12). Streaming, Foundation only, so it builds and is tested on Linux and on the Mac. Checked against the
// official test vectors in `Blake3Tests`.
import Foundation

public struct Blake3: Sendable {
    private static let iv: [UInt32] = [0x6A09E667, 0xBB67AE85, 0x3C6EF372, 0xA54FF53A, 0x510E527F, 0x9B05688C, 0x1F83D9AB, 0x5BE0CD19]
    private static let perm: [Int] = [2, 6, 3, 10, 7, 0, 4, 13, 1, 11, 12, 5, 9, 14, 15, 8]
    private static let chunkStart: UInt32 = 1, chunkEnd: UInt32 = 2, parent: UInt32 = 4, root: UInt32 = 8
    private static let blockLen = 64, chunkLen = 1024

    /// One compression: the 16 words of state, of which the first 8 (xor the second 8) are the chaining value.
    private static func compress(_ cv: [UInt32], _ m: [UInt32], counter: UInt64, len: UInt32, flags: UInt32) -> [UInt32] {
        var s: [UInt32] = [cv[0], cv[1], cv[2], cv[3], cv[4], cv[5], cv[6], cv[7], iv[0], iv[1], iv[2], iv[3],
                           UInt32(truncatingIfNeeded: counter), UInt32(truncatingIfNeeded: counter >> 32), len, flags]
        var w = m
        @inline(__always) func rotr(_ x: UInt32, _ n: UInt32) -> UInt32 { (x >> n) | (x << (32 - n)) }
        @inline(__always) func g(_ a: Int, _ b: Int, _ c: Int, _ d: Int, _ x: UInt32, _ y: UInt32) {
            s[a] = s[a] &+ s[b] &+ x; s[d] = rotr(s[d] ^ s[a], 16)
            s[c] = s[c] &+ s[d]; s[b] = rotr(s[b] ^ s[c], 12)
            s[a] = s[a] &+ s[b] &+ y; s[d] = rotr(s[d] ^ s[a], 8)
            s[c] = s[c] &+ s[d]; s[b] = rotr(s[b] ^ s[c], 7)
        }
        for round in 0..<7 {
            g(0, 4, 8, 12, w[0], w[1]); g(1, 5, 9, 13, w[2], w[3]); g(2, 6, 10, 14, w[4], w[5]); g(3, 7, 11, 15, w[6], w[7])
            g(0, 5, 10, 15, w[8], w[9]); g(1, 6, 11, 12, w[10], w[11]); g(2, 7, 8, 13, w[12], w[13]); g(3, 4, 9, 14, w[14], w[15])
            if round < 6 { var n = w; for i in 0..<16 { n[i] = w[perm[i]] }; w = n }
        }
        for i in 0..<8 { s[i] ^= s[i + 8]; s[i + 8] ^= cv[i] }
        return s
    }

    private static func words(_ block: [UInt8], _ count: Int) -> [UInt32] {
        var w = [UInt32](repeating: 0, count: 16)
        for i in 0..<16 {
            let o = i * 4
            if o >= count { break }
            var v: UInt32 = 0
            for k in 0..<4 where o + k < count { v |= UInt32(block[o + k]) << (8 * UInt32(k)) }
            w[i] = v
        }
        return w
    }

    /// What is left to compress of a node: the inputs of its final compression, so it can be the root or not.
    private struct Output {
        let cv: [UInt32], block: [UInt32], counter: UInt64, len: UInt32, flags: UInt32
        func chainingValue() -> [UInt32] { Array(Blake3.compress(cv, block, counter: counter, len: len, flags: flags)[0..<8]) }
        func rootBytes() -> [UInt8] {
            let s = Blake3.compress(cv, block, counter: 0, len: len, flags: flags | Blake3.root)
            var out = [UInt8](); out.reserveCapacity(32)
            for i in 0..<8 { for k in 0..<4 { out.append(UInt8(truncatingIfNeeded: s[i] >> (8 * UInt32(k)))) } }
            return out
        }
    }

    private struct Chunk {
        var cv = Blake3.iv, counter: UInt64, buf = [UInt8](repeating: 0, count: 64), bufLen = 0, blocks = 0
        init(counter: UInt64) { self.counter = counter }
        var length: Int { blocks * Blake3.blockLen + bufLen }
        private var startFlag: UInt32 { blocks == 0 ? Blake3.chunkStart : 0 }
        mutating func update(_ p: UnsafeRawBufferPointer) {
            var i = 0
            while i < p.count {
                if bufLen == Blake3.blockLen {
                    cv = Array(Blake3.compress(cv, Blake3.words(buf, 64), counter: counter, len: 64, flags: startFlag)[0..<8])
                    blocks += 1; bufLen = 0
                }
                let take = min(Blake3.blockLen - bufLen, p.count - i)
                for k in 0..<take { buf[bufLen + k] = p[i + k] }
                bufLen += take; i += take
            }
        }
        func output() -> Output {
            Output(cv: cv, block: Blake3.words(buf, bufLen), counter: counter, len: UInt32(bufLen), flags: startFlag | Blake3.chunkEnd)
        }
    }

    private var chunk = Chunk(counter: 0)
    private var stack: [[UInt32]] = []

    public init() {}

    private static func parentOutput(_ l: [UInt32], _ r: [UInt32]) -> Output { Output(cv: iv, block: l + r, counter: 0, len: 64, flags: parent) }

    private mutating func push(_ cvIn: [UInt32], totalChunks: UInt64) {
        var cv = cvIn, total = totalChunks
        while total & 1 == 0 { cv = Blake3.parentOutput(stack.removeLast(), cv).chainingValue(); total >>= 1 }
        stack.append(cv)
    }

    public mutating func update(_ data: Data) {
        data.withUnsafeBytes { raw in
            var i = 0
            while i < raw.count {
                if chunk.length == Blake3.chunkLen {
                    let cv = chunk.output().chainingValue()
                    let total = chunk.counter + 1
                    push(cv, totalChunks: total)
                    chunk = Chunk(counter: total)
                }
                let take = min(Blake3.chunkLen - chunk.length, raw.count - i)
                chunk.update(UnsafeRawBufferPointer(rebasing: raw[i..<(i + take)]))
                i += take
            }
        }
    }

    /// The 32 bytes. The hasher stays usable.
    public func finalize() -> [UInt8] {
        var out = chunk.output()
        var s = stack
        while let left = s.popLast() {
            out = Blake3.parentOutput(left, out.chainingValue())
        }
        return out.rootBytes()
    }

    public func hexDigest() -> String { finalize().map { String(format: "%02x", $0) }.joined() }

    public static func hex(of data: Data) -> String { var h = Blake3(); h.update(data); return h.hexDigest() }

    /// Hash a file without reading it whole (1 MiB at a time).
    public static func hex(ofFile url: URL) throws -> String {
        let f = try FileHandle(forReadingFrom: url)
        defer { try? f.close() }
        var h = Blake3()
        while true {
            let d = try f.read(upToCount: 1 << 20) ?? Data()
            if d.isEmpty { break }
            h.update(d)
        }
        return h.hexDigest()
    }
}
