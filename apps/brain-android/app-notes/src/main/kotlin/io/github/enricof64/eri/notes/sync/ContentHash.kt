package io.github.enricof64.eri.notes.sync

import java.security.MessageDigest

/**
 * A short fingerprint of a note's text (SHA-256, first 16 bytes as hex): what the
 * sync engine remembers of the server's text and of writes in doubt, without
 * keeping a second copy of every note.
 */
object ContentHash {
    /** How many writes in doubt a note remembers (older ones are forgotten). */
    const val MAX_SENT = 8

    fun of(text: String): String {
        val d = MessageDigest.getInstance("SHA-256").digest(text.toByteArray(Charsets.UTF_8))
        return buildString(32) { for (i in 0 until 16) append("%02x".format(d[i])) }
    }

    /** [hashes] plus [h], at most [MAX_SENT], newest last. */
    fun remember(hashes: List<String>, h: String): List<String> =
        (hashes.filter { it != h } + h).takeLast(MAX_SENT)
}
