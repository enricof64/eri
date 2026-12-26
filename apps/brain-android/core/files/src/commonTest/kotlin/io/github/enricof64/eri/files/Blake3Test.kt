// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

import kotlin.test.Test
import kotlin.test.assertEquals

/** BLAKE3 against the values the Rust `blake3` crate (the one the Files server uses) gives for the same bytes: `i % 251` repeated. */
class Blake3Test {
    private fun input(n: Int) = ByteArray(n) { (it % 251).toByte() }

    private val vectors = mapOf(
        0 to "af1349b9f5f9a1a6a0404dea36dcc9499bcb25c9adc112b7cc9a93cae41f3262",
        1 to "2d3adedff11b61f14c886e35afa036736dcd87a74d27b5c1510225d0f592e213",
        2 to "7b7015bb92cf0b318037702a6cdd81dee41224f734684c2c122cd6359cb1ee63",
        63 to "e9bc37a594daad83be9470df7f7b3798297c3d834ce80ba85d6e207627b7db7b",
        64 to "4eed7141ea4a5cd4b788606bd23f46e212af9cacebacdc7d1f4c6dc7f2511b98",
        65 to "de1e5fa0be70df6d2be8fffd0e99ceaa8eb6e8c93a63f2d8d1c30ecb6b263dee",
        127 to "d81293fda863f008c09e92fc382a81f5a0b4a1251cba1634016a0f86a6bd640d",
        128 to "f17e570564b26578c33bb7f44643f539624b05df1a76c81f30acd548c44b45ef",
        129 to "683aaae9f3c5ba37eaaf072aed0f9e30bac0865137bae68b1fde4ca2aebdcb12",
        1023 to "10108970eeda3eb932baac1428c7a2163b0e924c9a9e25b35bba72b28f70bd11",
        1024 to "42214739f095a406f3fc83deb889744ac00df831c10daa55189b5d121c855af7",
        1025 to "d00278ae47eb27b34faecf67b4fe263f82d5412916c1ffd97c8cb7fb814b8444",
        2047 to "58830fbf51a4423c573b164471690570e544cfe793bead46225664796b4b1467",
        2048 to "e776b6028c7cd22a4d0ba182a8bf62205d2ef576467e838ed6f2529b85fba24a",
        2049 to "5f4d72f40d7a5f82b15ca2b2e44b1de3c2ef86c426c95c1af0b6879522563030",
        3072 to "b98cb0ff3623be03326b373de6b9095218513e64f1ee2edd2525c7ad1e5cffd2",
        3073 to "7124b49501012f81cc7f11ca069ec9226cecb8a2c850cfe644e327d22d3e1cd3",
        7168 to "61da957ec2499a95d6b8023e2b0e604ec7f6b50e80a9678b89d2628e99ada77a",
        102400 to "bc3e3d41a1146b069abffad3c0d44860cf664390afce4d9661f7902e7943e085",
        1048577 to "2f053cd7472cf0cd2f9adaf45c1180255b91b9a865404a63671a0ee5f792ed33",
    )

    @Test fun matchesTheServersHashAtEveryBoundary() {
        for ((n, want) in vectors) assertEquals(want, Blake3.hex(Blake3.hash(input(n))), "length $n")
    }

    @Test fun theSplitOfTheInputDoesNotMatter() {
        for ((n, want) in vectors) {
            if (n > 110_000) continue
            val data = input(n)
            for (step in listOf(1, 7, 63, 64, 65, 1000, 1024, 4099)) {
                val h = Blake3()
                var o = 0
                while (o < n) { val k = minOf(step, n - o); h.update(data, o, k); o += k }
                assertEquals(want, h.hexDigest(), "length $n in pieces of $step")
            }
        }
    }

    @Test fun readingTheDigestDoesNotSpendTheState() {
        val data = input(5000)
        val h = Blake3()
        h.update(data, 0, 2500)
        val half = h.hexDigest()
        assertEquals(half, h.hexDigest())
        h.update(data, 2500, 2500)
        assertEquals(Blake3.hex(Blake3.hash(data)), h.hexDigest())
        assertEquals(Blake3.hex(Blake3.hash(data.copyOf(2500))), half)
    }
}
