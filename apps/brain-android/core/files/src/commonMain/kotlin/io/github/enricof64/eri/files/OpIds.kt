// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

import kotlin.random.Random

/**
 * Operation ids. The server refuses anything that is not a canonical UUID (`op_id must be a UUID`), and an operation sent under a
 * rejected id is worse than useless (no stored result to look up later), so the app has one generator, version 4, tested by shape.
 */
object OpIds {
    private val HEX = "0123456789abcdef"

    fun newId(random: Random = Random.Default): String {
        val b = random.nextBytes(16)
        b[6] = ((b[6].toInt() and 0x0f) or 0x40).toByte()
        b[8] = ((b[8].toInt() and 0x3f) or 0x80).toByte()
        val sb = StringBuilder(36)
        for (i in 0 until 16) {
            if (i == 4 || i == 6 || i == 8 || i == 10) sb.append('-')
            sb.append(HEX[(b[i].toInt() shr 4) and 0xf]).append(HEX[b[i].toInt() and 0xf])
        }
        return sb.toString()
    }

    val CANONICAL = Regex("^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
}
