// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

/**
 * The end check of a download made in pieces: the BLAKE3 of every byte written is compared with the item's `hash`. An item without a
 * hash (a folder, an adopted file the server never hashed) is not checked. Feed the bytes in order; [feedExisting] first when a
 * partial file from an earlier try is continued.
 */
class ContentCheck(private val expected: String?) {
    private val hasher = if (expected.isNullOrBlank()) null else Blake3()

    fun feed(bytes: ByteArray) { hasher?.update(bytes) }

    /** The first [size] bytes of a partial file, read in pieces with [read] (offset, max). Stops early if the file is shorter. */
    fun feedExisting(size: Long, read: (Long, Int) -> ByteArray) {
        if (hasher == null) return
        var offset = 0L
        while (offset < size) {
            val b = read(offset, minOf(PIECE.toLong(), size - offset).toInt())
            if (b.isEmpty()) return
            hasher.update(b); offset += b.size
        }
    }

    /** Throws [FilesError.HashMismatch] when the bytes are not the ones the server hashed. Call once, at the end. */
    fun verify() {
        val h = hasher ?: return
        if (!h.hexDigest().equals(expected, ignoreCase = true)) throw FilesError.HashMismatch("the downloaded bytes do not match the file's hash")
    }

    private companion object { const val PIECE = 1 shl 20 }
}

/** Compares the revision a download started with against the `ETag` header of a piece. */
object ContentRevision {
    /** True only when both are known and differ; a missing header or an empty [expected] is never a reason to stop. Quotes and a weak prefix are ignored. */
    fun differs(expected: String, header: String?): Boolean {
        if (expected.isEmpty() || header.isNullOrBlank()) return false
        return header.trim().removePrefix("W/").trim('"') != expected
    }
}
