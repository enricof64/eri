// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

/**
 * BLAKE3 (the plain 32-byte hash, no key and no derivation), streaming and in common code: the Files server names every content by it,
 * so an upload can say what it is sending and the server can check it (docs/dev/eri-files-app.md). Follows the reference implementation
 * of the specification; the tests pin it against the vectors of the Rust `blake3` crate the server uses.
 *
 * Not thread safe (it keeps scratch arrays so that hashing a gigabyte does not allocate per block). One instance per hash.
 */
class Blake3 {
    private val cvStack = Array(MAX_DEPTH) { IntArray(8) }
    private var stackLen = 0

    // the chunk being filled
    private var chunkCv = IV.copyOf(8)
    private var chunkCounter = 0L
    private val block = ByteArray(BLOCK_LEN)
    private var blockLen = 0
    private var blocksCompressed = 0

    private val state = IntArray(16)
    private val words = IntArray(16)
    private val msg = IntArray(16)
    private val tmp = IntArray(16)

    private fun chunkLen() = BLOCK_LEN * blocksCompressed + blockLen
    private fun startFlag() = if (blocksCompressed == 0) CHUNK_START else 0

    fun update(data: ByteArray, offset: Int = 0, length: Int = data.size - offset) {
        require(offset >= 0 && length >= 0 && offset + length <= data.size) { "range" }
        var pos = offset
        val end = offset + length
        while (pos < end) {
            if (chunkLen() == CHUNK_LEN) {
                val cv = chunkOutput().chainingValue()
                val total = chunkCounter + 1
                addChunkCv(cv, total)
                chunkCv = IV.copyOf(8); chunkCounter = total; block.fill(0); blockLen = 0; blocksCompressed = 0
            }
            if (blockLen == BLOCK_LEN) {
                loadWords(block, words)
                compress(chunkCv, words, chunkCounter, BLOCK_LEN, startFlag())
                for (i in 0 until 8) chunkCv[i] = state[i]
                blocksCompressed++
                block.fill(0); blockLen = 0
            }
            val take = minOf(BLOCK_LEN - blockLen, end - pos, CHUNK_LEN - chunkLen())
            data.copyInto(block, blockLen, pos, pos + take)
            blockLen += take; pos += take
        }
    }

    /** The 32 bytes. Does not change the state: more can be added afterwards. */
    fun digest(): ByteArray {
        var out = chunkOutput()
        var i = stackLen
        while (i > 0) { i--; out = parentOutput(cvStack[i], out.chainingValue()) }
        return out.root()
    }

    fun hexDigest(): String = hex(digest())

    // ---- tree ----

    private fun addChunkCv(cv0: IntArray, totalChunks0: Long) {
        var cv = cv0
        var total = totalChunks0
        while (total and 1L == 0L) {
            cv = parentOutput(cvStack[--stackLen], cv).chainingValue()
            total = total shr 1
        }
        cv.copyInto(cvStack[stackLen++])
    }

    /** What compressing a block would produce, kept to be run as a chaining value or as the root. */
    private inner class Output(val cv: IntArray, val m: IntArray, val counter: Long, val len: Int, val flags: Int) {
        fun chainingValue(): IntArray { compress(cv, m, counter, len, flags); return state.copyOf(8) }
        fun root(): ByteArray {
            compress(cv, m, 0, len, flags or ROOT)
            val out = ByteArray(32)
            for (i in 0 until 8) for (b in 0 until 4) out[i * 4 + b] = (state[i] ushr (8 * b)).toByte()
            return out
        }
    }

    private fun chunkOutput(): Output {
        val m = IntArray(16)
        loadWords(block, m)
        return Output(chunkCv.copyOf(), m, chunkCounter, blockLen, startFlag() or CHUNK_END)
    }

    private fun parentOutput(left: IntArray, right: IntArray): Output {
        val m = IntArray(16)
        left.copyInto(m, 0); right.copyInto(m, 8)
        return Output(IV.copyOf(8), m, 0, BLOCK_LEN, PARENT)
    }

    // ---- compression function: the result is left in `state` ----

    private fun compress(cv: IntArray, m: IntArray, counter: Long, len: Int, flags: Int) {
        val s = state
        for (i in 0 until 8) s[i] = cv[i]
        for (i in 0 until 4) s[8 + i] = IV[i]
        s[12] = counter.toInt(); s[13] = (counter ushr 32).toInt(); s[14] = len; s[15] = flags
        m.copyInto(msg)
        for (r in 0 until 7) {
            round(s, msg)
            if (r < 6) {
                for (i in 0 until 16) tmp[i] = msg[PERMUTATION[i]]
                tmp.copyInto(msg)
            }
        }
        for (i in 0 until 8) { s[i] = s[i] xor s[i + 8]; s[i + 8] = s[i + 8] xor cv[i] }
    }

    private fun round(s: IntArray, m: IntArray) {
        g(s, 0, 4, 8, 12, m[0], m[1]); g(s, 1, 5, 9, 13, m[2], m[3]); g(s, 2, 6, 10, 14, m[4], m[5]); g(s, 3, 7, 11, 15, m[6], m[7])
        g(s, 0, 5, 10, 15, m[8], m[9]); g(s, 1, 6, 11, 12, m[10], m[11]); g(s, 2, 7, 8, 13, m[12], m[13]); g(s, 3, 4, 9, 14, m[14], m[15])
    }

    private fun g(s: IntArray, a: Int, b: Int, c: Int, d: Int, mx: Int, my: Int) {
        s[a] = s[a] + s[b] + mx; s[d] = (s[d] xor s[a]).rotateRight(16)
        s[c] = s[c] + s[d]; s[b] = (s[b] xor s[c]).rotateRight(12)
        s[a] = s[a] + s[b] + my; s[d] = (s[d] xor s[a]).rotateRight(8)
        s[c] = s[c] + s[d]; s[b] = (s[b] xor s[c]).rotateRight(7)
    }

    private fun loadWords(b: ByteArray, into: IntArray) {
        for (i in 0 until 16) {
            val o = i * 4
            into[i] = (b[o].toInt() and 0xff) or ((b[o + 1].toInt() and 0xff) shl 8) or ((b[o + 2].toInt() and 0xff) shl 16) or ((b[o + 3].toInt() and 0xff) shl 24)
        }
    }

    companion object {
        private const val BLOCK_LEN = 64
        private const val CHUNK_LEN = 1024
        private const val MAX_DEPTH = 54
        private const val CHUNK_START = 1
        private const val CHUNK_END = 2
        private const val PARENT = 4
        private const val ROOT = 8
        private val IV = intArrayOf(0x6A09E667, 0xBB67AE85.toInt(), 0x3C6EF372, 0xA54FF53A.toInt(), 0x510E527F, 0x9B05688C.toInt(), 0x1F83D9AB, 0x5BE0CD19)
        private val PERMUTATION = intArrayOf(2, 6, 3, 10, 7, 0, 4, 13, 1, 11, 12, 5, 9, 14, 15, 8)

        fun hash(data: ByteArray): ByteArray = Blake3().also { it.update(data) }.digest()

        fun hex(bytes: ByteArray): String {
            val d = "0123456789abcdef"
            val sb = StringBuilder(bytes.size * 2)
            for (b in bytes) { sb.append(d[(b.toInt() shr 4) and 15]); sb.append(d[b.toInt() and 15]) }
            return sb.toString()
        }
    }
}
