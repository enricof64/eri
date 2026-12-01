// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.notes

import io.github.enricof64.eri.notes.sync.ContentHash
import kotlin.test.Test
import kotlin.test.assertEquals

/** The hashes are stored in users' databases: they must stay bit-identical on every platform (SHA-256, first 16 bytes). */
class ContentHashTest {
    @Test fun knownVectors() {
        assertEquals("ba7816bf8f01cfea414140de5dae2223", ContentHash.of("abc"))
        assertEquals("e3b0c44298fc1c149afbf4c8996fb924", ContentHash.of(""))
        // two blocks: the length padding spills into a second 64-byte chunk
        assertEquals("248d6a61d20638b8e5c026930c3e6039", ContentHash.of("abcdbcdecdefdefgefghfghighijhijkijkljklmklmnlmnomnopnopq"))
    }

    @Test fun utf8AndLongInputs() {
        assertEquals("97c916cd94785d7b9b52ae7013c26785", ContentHash.of("è"))          // UTF-8 bytes c3 a8
        assertEquals("41edece42d63e8d9bf515a9ba6932e1c", ContentHash.of("a".repeat(1000)))     // many chunks
    }
}
