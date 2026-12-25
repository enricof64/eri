// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared.assist.voice.wake

/** Turns a phrase into the BPE pieces of the keyword-spotter model, or null when it cannot. */
fun interface KwsTokenizer {
    /** [text]: upper-case Latin words separated by single spaces (see [WakeWordText]). */
    fun encode(text: String): List<String>?
}

/**
 * The vocabulary of a SentencePiece model (`bpe.model` shipped in the KWS pack), read straight from its
 * protobuf, and the unigram (Viterbi) segmentation SentencePiece uses with it. Only normal pieces are kept.
 * No dependency: this runs on the phone, on any platform, and is checked against the pack's own reference
 * keyword lines in the tests.
 */
class SentencePieceVocab(pieces: List<Piece>) : KwsTokenizer {
    data class Piece(val text: String, val score: Float)

    private val scores: Map<String, Float> = pieces.associate { it.text to it.score }
    private val maxLen: Int = pieces.maxOfOrNull { it.text.length } ?: 0

    val size: Int get() = scores.size

    override fun encode(text: String): List<String>? {
        if (text.isEmpty() || scores.isEmpty()) return null
        val t = SPACE + text.replace(' ', SPACE)
        val n = t.length
        val best = DoubleArray(n + 1) { Double.NEGATIVE_INFINITY }
        val back = IntArray(n + 1) { -1 }
        best[0] = 0.0
        for (i in 0 until n) {
            if (best[i] == Double.NEGATIVE_INFINITY) continue
            for (j in i + 1..minOf(n, i + maxLen)) {
                val s = scores[t.substring(i, j)] ?: continue
                val v = best[i] + s
                if (v > best[j]) { best[j] = v; back[j] = i }
            }
        }
        if (back[n] < 0) return null
        val out = ArrayList<String>()
        var j = n
        while (j > 0) { val i = back[j]; out.add(t.substring(i, j)); j = i }
        out.reverse()
        return out
    }

    companion object {
        private const val SPACE = '▁'
        private const val TYPE_NORMAL = 1

        /** Reads the pieces of a serialized SentencePiece `ModelProto`. Throws [IllegalArgumentException] if it is not one. */
        fun parse(model: ByteArray): SentencePieceVocab {
            val out = ArrayList<Piece>()
            val r = Reader(model)
            while (!r.done) {
                val key = r.varint().toInt()
                val field = key ushr 3
                val wire = key and 7
                if (field == 1 && wire == 2) {
                    parsePiece(r.bytes())?.let { out.add(it) }
                } else r.skip(wire)
            }
            require(out.isNotEmpty()) { "no pieces in the model" }
            return SentencePieceVocab(out)
        }

        private fun parsePiece(b: ByteArray): Piece? {
            val r = Reader(b)
            var text: String? = null
            var score = 0f
            var type = TYPE_NORMAL
            while (!r.done) {
                val key = r.varint().toInt()
                when {
                    key == (1 shl 3 or 2) -> text = r.bytes().decodeToString()
                    key == (2 shl 3 or 5) -> score = r.float32()
                    key == (3 shl 3 or 0) -> type = r.varint().toInt()
                    else -> r.skip(key and 7)
                }
            }
            return if (type == TYPE_NORMAL && !text.isNullOrEmpty()) Piece(text, score) else null
        }
    }

    private class Reader(private val b: ByteArray) {
        private var i = 0
        val done: Boolean get() = i >= b.size

        fun varint(): Long {
            var r = 0L
            var shift = 0
            while (true) {
                require(i < b.size && shift < 64) { "truncated model" }
                val c = b[i++].toInt() and 0xff
                r = r or ((c and 0x7f).toLong() shl shift)
                if (c and 0x80 == 0) return r
                shift += 7
            }
        }

        fun bytes(): ByteArray {
            val n = varint().toInt()
            require(n >= 0 && i + n <= b.size) { "truncated model" }
            return b.copyOfRange(i, i + n).also { i += n }
        }

        fun float32(): Float {
            require(i + 4 <= b.size) { "truncated model" }
            var bits = 0
            for (k in 0 until 4) bits = bits or ((b[i + k].toInt() and 0xff) shl (8 * k))
            i += 4
            return Float.fromBits(bits)
        }

        fun skip(wire: Int) {
            when (wire) {
                0 -> varint()
                1 -> advance(8)
                2 -> advance(varint().toInt())
                5 -> advance(4)
                else -> throw IllegalArgumentException("unsupported wire type $wire")
            }
        }

        private fun advance(n: Int) {
            require(n >= 0 && i + n <= b.size) { "truncated model" }
            i += n
        }
    }
}
