// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.assist.local.LocalModelCatalog
import io.github.enricof64.eri.shared.assist.offline.FailReason
import io.github.enricof64.eri.shared.assist.offline.ModelFileSpec
import io.github.enricof64.eri.shared.assist.offline.ModelFileState
import io.github.enricof64.eri.shared.assist.offline.Sha256
import io.github.enricof64.eri.shared.download.DownloadError
import io.github.enricof64.eri.shared.download.DownloadState
import io.github.enricof64.eri.shared.download.FileDownload
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertIs
import kotlin.test.assertTrue

private fun sha(b: ByteArray) = Sha256().apply { update(b, b.size) }.hex()

class ModelFilesTest {
    private val content = ByteArray(103) { (it * 7 + 3).toByte() }
    private val spec = ModelFileSpec("m", "https://x/m.litertlm", sha(content), content.size.toLong(), "m.litertlm")

    @Test fun sha256KnownVectors() {
        assertEquals("e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855", sha(ByteArray(0)))
        assertEquals("ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad", sha("abc".encodeToByteArray()))
        // 56 byte: il padding passa a un secondo blocco
        assertEquals(
            "248d6a61d20638b8e5c026930c3e6039a33ce45964ff2167f6ecedd419db06c1",
            sha("abcdbcdecdefdefgefghfghighijhijkijkljklmklmnlmnomnopnopq".encodeToByteArray()),
        )
        // a pezzi = in un colpo
        val h = Sha256(); val b = "abc".encodeToByteArray()
        h.update(b, 1); h.update(byteArrayOf(b[1], b[2]), 2)
        assertEquals(sha(b), h.hex())
    }

    @Test fun stateOnDisk() {
        assertEquals(ModelFileState.Ready("/models/m.litertlm"), ModelFileState.onDisk(spec, 103, null, "/models/m.litertlm"))
        assertEquals(ModelFileState.Partial(40, 103), ModelFileState.onDisk(spec, null, 40, "/models/m.litertlm"))
        assertEquals(ModelFileState.Absent, ModelFileState.onDisk(spec, null, 0, "/models/m.litertlm"))
        // un file finale di dimensione sbagliata non è «pronto»
        assertEquals(ModelFileState.Absent, ModelFileState.onDisk(spec, 50, null, "/models/m.litertlm"))
        assertEquals(FileDownload(spec.url, spec.sha256, 103, "/models/m.litertlm"), spec.toDownload("/models"))
    }

    @Test fun downloaderStatesMapToTheCard() {
        assertEquals(ModelFileState.Downloading(10, 103), ModelFileState.from(DownloadState.Running(10, 103), 10))
        assertEquals(ModelFileState.Waiting(10, 103, "In pausa: solo Wi-Fi"), ModelFileState.from(DownloadState.Waiting(10, 103, DownloadError.METERED, "In pausa: solo Wi-Fi"), 10))
        assertEquals(ModelFileState.Verifying, ModelFileState.from(DownloadState.Verifying, 0))
        val f = ModelFileState.from(DownloadState.Failed(DownloadError.IO, "Interrotto a 1 di 2 MB: timeout"), 40)
        assertIs<ModelFileState.Failed>(f)
        assertEquals(FailReason.NETWORK, f.reason)
        assertEquals("Interrotto a 1 di 2 MB: timeout", f.message) // il testo vero arriva alla scheda
        assertEquals(40L, f.resumeFrom)
        assertEquals(FailReason.CHECKSUM, (ModelFileState.from(DownloadState.Failed(DownloadError.HASH_MISMATCH, "x"), 0) as ModelFileState.Failed).reason)
        assertEquals(FailReason.NO_SPACE, (ModelFileState.from(DownloadState.Failed(DownloadError.NO_SPACE, "x"), 0) as ModelFileState.Failed).reason)
    }

    @Test fun catalogIsPinned() {
        for (o in LocalModelCatalog.ALL) {
            assertTrue(o.file.url.startsWith("https://huggingface.co/litert-community/"), o.file.url)
            assertFalse(o.file.url.contains("/resolve/main/"), "URL fissato a una revisione: ${o.file.url}")
            assertEquals(64, o.file.sha256.length)
            assertTrue(o.file.url.endsWith(o.file.fileName))
        }
        assertEquals(LocalModelCatalog.GEMMA4_E2B, LocalModelCatalog.ALL.single { it.default })
    }
}
