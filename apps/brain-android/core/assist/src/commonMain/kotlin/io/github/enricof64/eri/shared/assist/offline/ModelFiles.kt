// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.assist.offline

import io.github.enricof64.eri.shared.download.DownloadError
import io.github.enricof64.eri.shared.download.DownloadState
import io.github.enricof64.eri.shared.download.FileDownload

// File di modello scaricabili a richiesta (SPEC §4.C): LLM locale (P4a).
// Generico di proposito: un file è URL + SHA-256 + dimensione + nome, niente di
// specifico di LiteRT. Lo scaricamento vero (ripresa, tentativi, rete, verifica)
// sta nello scaricatore unico `io.github.enricof64.eri.shared.download.FileDownloader`,
// lo stesso dei pacchetti voce di P4b: qui restano il descrittore, lo stato per
// la UI e la traduzione fra i due.

/** Un file scaricabile. */
data class ModelFileSpec(
    /** Identificativo stabile (chiave nelle impostazioni). */
    val id: String,
    val url: String,
    /** SHA-256 esadecimale minuscolo del file completo. */
    val sha256: String,
    val sizeBytes: Long,
    /** Nome del file sul telefono (nella cartella dei modelli dell'app). */
    val fileName: String,
) {
    /** Il download per lo scaricatore unico, nella cartella [dir]. */
    fun toDownload(dir: String): FileDownload = FileDownload(url, sha256, sizeBytes, "$dir/$fileName")
}

/** Stato di un file sul telefono. */
sealed class ModelFileState {
    data object Absent : ModelFileState()
    /** Download interrotto: si riprende da [bytes]. */
    data class Partial(val bytes: Long, val total: Long) : ModelFileState()
    data class Downloading(val bytes: Long, val total: Long) : ModelFileState() {
        val fraction: Float get() = if (total > 0) (bytes.toDouble() / total).toFloat().coerceIn(0f, 1f) else 0f
    }
    /** In pausa da sola (rete, Wi-Fi, prossimo tentativo): riparte senza toccare nulla. */
    data class Waiting(val bytes: Long, val total: Long, val message: String) : ModelFileState()
    data object Verifying : ModelFileState()
    data class Ready(val path: String) : ModelFileState()
    data class Failed(val reason: FailReason, val message: String, val resumeFrom: Long = 0) : ModelFileState()

    companion object {
        /** Stato su disco: file finale della dimensione giusta = pronto (si verifica solo prima di rinominare). */
        fun onDisk(spec: ModelFileSpec, finalSize: Long?, partSize: Long?, path: String): ModelFileState = when {
            finalSize == spec.sizeBytes -> Ready(path)
            partSize != null && partSize > 0 -> Partial(partSize, spec.sizeBytes)
            else -> Absent
        }

        /** Lo stato dello scaricatore unico tradotto per la scheda del modello. */
        fun from(st: DownloadState, resumeFrom: Long): ModelFileState = when (st) {
            is DownloadState.Running -> Downloading(st.done, st.total)
            is DownloadState.Waiting -> Waiting(st.done, st.total, st.message)
            DownloadState.Verifying -> Verifying
            is DownloadState.Done -> Ready(st.path)
            is DownloadState.Failed -> Failed(
                when (st.reason) {
                    DownloadError.NO_SPACE -> FailReason.NO_SPACE
                    DownloadError.METERED -> FailReason.BLOCKED
                    DownloadError.NO_NETWORK, DownloadError.HTTP, DownloadError.IO -> FailReason.NETWORK
                    DownloadError.HASH_MISMATCH -> FailReason.CHECKSUM
                    DownloadError.SIZE -> FailReason.SIZE
                },
                st.message,
                resumeFrom,
            )
        }
    }
}

enum class FailReason { NO_SPACE, NETWORK, CHECKSUM, SIZE, BLOCKED, IO }

/** SHA-256 incrementale (Android: MessageDigest; comune: [Sha256]). */
interface Hasher {
    fun update(bytes: ByteArray, length: Int)
    fun hex(): String
}

/** SHA-256 in Kotlin puro (FIPS 180-4), per commonMain e i test. Su Android si usa MessageDigest. */
class Sha256 : Hasher {
    private val h = intArrayOf(
        0x6a09e667, -0x4498517b, 0x3c6ef372, -0x5ab00ac6, 0x510e527f, -0x64fa9774, 0x1f83d9ab, 0x5be0cd19,
    )
    private val block = ByteArray(64)
    private var blockLen = 0
    private var total = 0L
    private val w = IntArray(64)

    override fun update(bytes: ByteArray, length: Int) {
        for (i in 0 until length) {
            block[blockLen++] = bytes[i]
            if (blockLen == 64) { compress(); blockLen = 0 }
        }
        total += length
    }

    override fun hex(): String {
        val bitLen = total * 8
        val one = byteArrayOf(0x80.toByte())
        update(one, 1)
        val zero = ByteArray(1)
        while (blockLen != 56) update(zero, 1)
        val len = ByteArray(8) { i -> (bitLen ushr (56 - 8 * i)).toByte() }
        update(len, 8)
        return h.joinToString("") { it.toUInt().toString(16).padStart(8, '0') }
    }

    private fun compress() {
        for (i in 0 until 16) {
            w[i] = ((block[4 * i].toInt() and 0xff) shl 24) or ((block[4 * i + 1].toInt() and 0xff) shl 16) or
                ((block[4 * i + 2].toInt() and 0xff) shl 8) or (block[4 * i + 3].toInt() and 0xff)
        }
        for (i in 16 until 64) {
            val s0 = w[i - 15].rotateRight(7) xor w[i - 15].rotateRight(18) xor (w[i - 15] ushr 3)
            val s1 = w[i - 2].rotateRight(17) xor w[i - 2].rotateRight(19) xor (w[i - 2] ushr 10)
            w[i] = w[i - 16] + s0 + w[i - 7] + s1
        }
        var a = h[0]; var b = h[1]; var c = h[2]; var d = h[3]
        var e = h[4]; var f = h[5]; var g = h[6]; var hh = h[7]
        for (i in 0 until 64) {
            val s1 = e.rotateRight(6) xor e.rotateRight(11) xor e.rotateRight(25)
            val ch = (e and f) xor (e.inv() and g)
            val t1 = hh + s1 + ch + K[i] + w[i]
            val s0 = a.rotateRight(2) xor a.rotateRight(13) xor a.rotateRight(22)
            val maj = (a and b) xor (a and c) xor (b and c)
            val t2 = s0 + maj
            hh = g; g = f; f = e; e = d + t1; d = c; c = b; b = a; a = t1 + t2
        }
        h[0] += a; h[1] += b; h[2] += c; h[3] += d; h[4] += e; h[5] += f; h[6] += g; h[7] += hh
    }

    private companion object {
        val K = longArrayOf(
            0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
            0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
            0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
            0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967,
            0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
            0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
            0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
            0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2,
        ).map { it.toInt() }.toIntArray()
    }
}
