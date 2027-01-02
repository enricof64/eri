// SPDX-License-Identifier: MPL-2.0
// BLAKE3 (the default 256-bit hash, no key, no derive) in plain Swift: the server names every file by it and a download is checked against it
// (docs/dev/eri-files-finder.md section 12). Streaming, Foundation only, so it builds and is tested on Linux and on the Mac. Checked against the
// official test vectors in `Blake3Tests`.
//
// Speed: the compression works on four SIMD lanes (the four columns, then the four diagonals, of the 4x4 state), the 7 rounds are unrolled
// with the message schedule written out (no permutation copies), and nothing is allocated per block: whole 1 KiB chunks are compressed
// straight from the caller's bytes and only a tail is buffered. Little-endian hosts only (arm64, x86_64): words are loaded as they lie.
import Foundation

public struct Blake3: Sendable {
    typealias V = SIMD4<UInt32>
    private static let iv0 = V(0x6A09E667, 0xBB67AE85, 0x3C6EF372, 0xA54FF53A), iv1 = V(0x510E527F, 0x9B05688C, 0x1F83D9AB, 0x5BE0CD19)
    private static let chunkStart: UInt32 = 1, chunkEnd: UInt32 = 2, parent: UInt32 = 4, root: UInt32 = 8
    private static let blockLen = 64, chunkLen = 1024

    /// A chaining value (8 words) as two lanes of four.
    struct CV: Sendable { var a: V, b: V }
    /// A 64-byte block as 16 words in four lanes.
    struct Block: Sendable { var w0: V, w1: V, w2: V, w3: V }

    @inline(__always) private static func rotr(_ x: V, _ n: UInt32) -> V { (x &>> V(repeating: n)) | (x &<< V(repeating: 32 - n)) }

    @inline(__always) private static func g(_ a: inout V, _ b: inout V, _ c: inout V, _ d: inout V, _ x: V, _ y: V) {
        a = a &+ b &+ x; d = rotr(d ^ a, 16)
        c = c &+ d; b = rotr(b ^ c, 12)
        a = a &+ b &+ y; d = rotr(d ^ a, 8)
        c = c &+ d; b = rotr(b ^ c, 7)
    }
    // the diagonals of the 4x4 state become the columns: row 1 turns by one lane, row 2 by two, row 3 by three
    @inline(__always) private static func diagonalize(_ b: inout V, _ c: inout V, _ d: inout V) {
        b = V(b[1], b[2], b[3], b[0]); c = V(c[2], c[3], c[0], c[1]); d = V(d[3], d[0], d[1], d[2])
    }
    @inline(__always) private static func undiagonalize(_ b: inout V, _ c: inout V, _ d: inout V) {
        b = V(b[3], b[0], b[1], b[2]); c = V(c[2], c[3], c[0], c[1]); d = V(d[1], d[2], d[3], d[0])
    }

    /// The four rows after the 7 rounds; the chaining value is `r0 ^ r2, r1 ^ r3`.
    @inline(__always) private static func rounds(_ cv: CV, _ m: Block, counter: UInt64, len: UInt32, flags: UInt32) -> (V, V, V, V) {
        let m0 = m.w0[0], m1 = m.w0[1], m2 = m.w0[2], m3 = m.w0[3], m4 = m.w1[0], m5 = m.w1[1], m6 = m.w1[2], m7 = m.w1[3]
        let m8 = m.w2[0], m9 = m.w2[1], m10 = m.w2[2], m11 = m.w2[3], m12 = m.w3[0], m13 = m.w3[1], m14 = m.w3[2], m15 = m.w3[3]
        var r0 = cv.a, r1 = cv.b, r2 = iv0
        var r3 = V(UInt32(truncatingIfNeeded: counter), UInt32(truncatingIfNeeded: counter >> 32), len, flags)
        // round 0
        g(&r0, &r1, &r2, &r3, SIMD4(m0, m2, m4, m6), SIMD4(m1, m3, m5, m7))
        diagonalize(&r1, &r2, &r3)
        g(&r0, &r1, &r2, &r3, SIMD4(m8, m10, m12, m14), SIMD4(m9, m11, m13, m15))
        undiagonalize(&r1, &r2, &r3)
        // round 1
        g(&r0, &r1, &r2, &r3, SIMD4(m2, m3, m7, m4), SIMD4(m6, m10, m0, m13))
        diagonalize(&r1, &r2, &r3)
        g(&r0, &r1, &r2, &r3, SIMD4(m1, m12, m9, m15), SIMD4(m11, m5, m14, m8))
        undiagonalize(&r1, &r2, &r3)
        // round 2
        g(&r0, &r1, &r2, &r3, SIMD4(m3, m10, m13, m7), SIMD4(m4, m12, m2, m14))
        diagonalize(&r1, &r2, &r3)
        g(&r0, &r1, &r2, &r3, SIMD4(m6, m9, m11, m8), SIMD4(m5, m0, m15, m1))
        undiagonalize(&r1, &r2, &r3)
        // round 3
        g(&r0, &r1, &r2, &r3, SIMD4(m10, m12, m14, m13), SIMD4(m7, m9, m3, m15))
        diagonalize(&r1, &r2, &r3)
        g(&r0, &r1, &r2, &r3, SIMD4(m4, m11, m5, m1), SIMD4(m0, m2, m8, m6))
        undiagonalize(&r1, &r2, &r3)
        // round 4
        g(&r0, &r1, &r2, &r3, SIMD4(m12, m9, m15, m14), SIMD4(m13, m11, m10, m8))
        diagonalize(&r1, &r2, &r3)
        g(&r0, &r1, &r2, &r3, SIMD4(m7, m5, m0, m6), SIMD4(m2, m3, m1, m4))
        undiagonalize(&r1, &r2, &r3)
        // round 5
        g(&r0, &r1, &r2, &r3, SIMD4(m9, m11, m8, m15), SIMD4(m14, m5, m12, m1))
        diagonalize(&r1, &r2, &r3)
        g(&r0, &r1, &r2, &r3, SIMD4(m13, m0, m2, m4), SIMD4(m3, m10, m6, m7))
        undiagonalize(&r1, &r2, &r3)
        // round 6
        g(&r0, &r1, &r2, &r3, SIMD4(m11, m5, m1, m8), SIMD4(m15, m0, m9, m6))
        diagonalize(&r1, &r2, &r3)
        g(&r0, &r1, &r2, &r3, SIMD4(m14, m2, m3, m7), SIMD4(m10, m12, m4, m13))
        undiagonalize(&r1, &r2, &r3)
        return (r0, r1, r2, r3)
    }

    @inline(__always) private static func compress(_ cv: CV, _ m: Block, counter: UInt64, len: UInt32, flags: UInt32) -> CV {
        let (r0, r1, r2, r3) = rounds(cv, m, counter: counter, len: len, flags: flags)
        return CV(a: r0 ^ r2, b: r1 ^ r3)
    }

    @inline(__always) private static func load(_ p: UnsafeRawPointer) -> Block {
        Block(w0: p.loadUnaligned(as: V.self), w1: p.loadUnaligned(fromByteOffset: 16, as: V.self),
              w2: p.loadUnaligned(fromByteOffset: 32, as: V.self), w3: p.loadUnaligned(fromByteOffset: 48, as: V.self))
    }

    private static func parentCV(_ l: CV, _ r: CV) -> CV { compress(CV(a: iv0, b: iv1), Block(w0: l.a, w1: l.b, w2: r.a, w3: r.b), counter: 0, len: 64, flags: parent) }

    // the chunk being hashed
    private var cv = CV(a: iv0, b: iv1)
    private var chunkCounter: UInt64 = 0
    private var blocks = 0                  // blocks of this chunk already compressed (0...15)
    private var buf = Block(w0: .zero, w1: .zero, w2: .zero, w3: .zero)
    private var bufLen = 0
    private var stack: [CV] = []

    public init() { stack.reserveCapacity(54) }

    @inline(__always) private var startFlag: UInt32 { blocks == 0 ? Self.chunkStart : 0 }

    /// The chunk is complete and more input follows: its chaining value joins the tree.
    private mutating func pushChunk(_ c: CV) {
        var c = c, total = chunkCounter + 1
        while total & 1 == 0 { c = Self.parentCV(stack.removeLast(), c); total >>= 1 }
        stack.append(c)
        chunkCounter += 1; cv = CV(a: Self.iv0, b: Self.iv1); blocks = 0
    }

    /// The buffered block is full and more input follows: compress it.
    private mutating func flushBuffer() {
        if blocks == 15 {
            pushChunk(Self.compress(cv, buf, counter: chunkCounter, len: 64, flags: startFlag | Self.chunkEnd))
        } else {
            cv = Self.compress(cv, buf, counter: chunkCounter, len: 64, flags: startFlag); blocks += 1
        }
        bufLen = 0
    }

    public mutating func update(_ data: Data) { data.withUnsafeBytes { update($0) } }

    public mutating func update(_ raw: UnsafeRawBufferPointer) {
        guard let base = raw.baseAddress, raw.count > 0 else { return }
        var i = 0
        let n = raw.count
        while i < n {
            if bufLen == Self.blockLen { flushBuffer() }
            // a whole chunk with more input after it (so it is neither the last chunk nor the root): straight from the caller's bytes
            if bufLen == 0 && blocks == 0 && n - i > Self.chunkLen {
                var c = cv
                for k in 0..<15 { c = Self.compress(c, Self.load(base + i + k * 64), counter: chunkCounter, len: 64, flags: k == 0 ? Self.chunkStart : 0) }
                pushChunk(Self.compress(c, Self.load(base + i + 15 * 64), counter: chunkCounter, len: 64, flags: Self.chunkEnd))
                i += Self.chunkLen
                continue
            }
            // a whole block with more input after it, buffer empty: compress it in place
            if bufLen == 0 && blocks < 15 && n - i > Self.blockLen {
                cv = Self.compress(cv, Self.load(base + i), counter: chunkCounter, len: 64, flags: startFlag); blocks += 1
                i += Self.blockLen
                continue
            }
            let take = min(Self.blockLen - bufLen, n - i)
            withUnsafeMutableBytes(of: &buf) { b in b.baseAddress!.advanced(by: bufLen).copyMemory(from: base + i, byteCount: take) }
            bufLen += take; i += take
        }
    }

    /// The 32 bytes. The hasher stays usable.
    public func finalize() -> [UInt8] {
        var last = buf
        withUnsafeMutableBytes(of: &last) { b in for k in bufLen..<Self.blockLen { b[k] = 0 } }
        // the node still to compress: the chunk's last block, then each parent up the stack
        var ncv = cv, nblock = last, ncounter = chunkCounter, nlen = UInt32(bufLen), nflags = startFlag | Self.chunkEnd
        var s = stack
        while let left = s.popLast() {
            let right = Self.compress(ncv, nblock, counter: ncounter, len: nlen, flags: nflags)
            ncv = CV(a: Self.iv0, b: Self.iv1); nblock = Block(w0: left.a, w1: left.b, w2: right.a, w3: right.b)
            ncounter = 0; nlen = 64; nflags = Self.parent
        }
        let (r0, r1, r2, r3) = Self.rounds(ncv, nblock, counter: 0, len: nlen, flags: nflags | Self.root)
        let a = r0 ^ r2, b = r1 ^ r3
        var out = [UInt8](); out.reserveCapacity(32)
        for v in [a, b] { for i in 0..<4 { let w = v[i]; for k in 0..<4 { out.append(UInt8(truncatingIfNeeded: w >> (8 * UInt32(k)))) } } }
        return out
    }

    public func hexDigest() -> String {
        let hex: [UInt8] = Array("0123456789abcdef".utf8)
        var s = [UInt8](); s.reserveCapacity(64)
        for b in finalize() { s.append(hex[Int(b >> 4)]); s.append(hex[Int(b & 15)]) }
        return String(decoding: s, as: UTF8.self)
    }

    public static func hex(of data: Data) -> String { var h = Blake3(); h.update(data); return h.hexDigest() }

    /// Hash a file without reading it whole (1 MiB at a time).
    public static func hex(ofFile url: URL) throws -> String {
        let f = try FileHandle(forReadingFrom: url)
        defer { try? f.close() }
        var h = Blake3()
        while true {
            // one autorelease pool per piece: the pieces are freed as we go, not when the whole file has been read (see `inAutoreleasePool`)
            let finished: Bool = try inAutoreleasePool {
                let d = try f.read(upToCount: 1 << 20) ?? Data()
                if d.isEmpty { return true }
                h.update(d)
                return false
            }
            if finished { break }
        }
        return h.hexDigest()
    }
}
