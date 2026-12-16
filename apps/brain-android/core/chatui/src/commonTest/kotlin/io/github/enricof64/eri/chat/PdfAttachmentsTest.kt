// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.conversation.PdfAttachments
import io.github.enricof64.eri.shared.history.HistoryAttachment
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

class PdfAttachmentsTest {
    @Test fun recognisesAPdfByKindMimeOrName() {
        assertTrue(PdfAttachments.isPdf("x", null, "pdf"))
        assertTrue(PdfAttachments.isPdf("x", "application/pdf; charset=binary", null))
        assertTrue(PdfAttachments.isPdf("Fattura.PDF", null, null))
        assertTrue(PdfAttachments.isPdf(HistoryAttachment(id = "a", name = "a.pdf", mime = "application/pdf", available = true)))
    }

    @Test fun anImageOrAMislabelledNameIsNotAPdf() {
        assertFalse(PdfAttachments.isPdf("foto.png", "image/png", "image"))
        assertFalse(PdfAttachments.isPdf("a.pdf", "image/png", null))
        assertFalse(PdfAttachments.isPdf(null, null, null))
    }

    @Test fun acceptsOnlyRealPdfBytesWithinTheCap() {
        assertTrue(PdfAttachments.acceptable("%PDF-1.7\n...".encodeToByteArray()))
        assertTrue(PdfAttachments.acceptable("\n\n  %PDF-1.4".encodeToByteArray()))
        assertFalse(PdfAttachments.acceptable(null))
        assertFalse(PdfAttachments.acceptable(ByteArray(0)))
        assertFalse(PdfAttachments.acceptable("%PD".encodeToByteArray()))
        assertFalse(PdfAttachments.acceptable("<html>no</html>".encodeToByteArray()))
        assertFalse(PdfAttachments.acceptable(ByteArray(PdfAttachments.MAX_BYTES + 1) { 0 }))
        assertEquals(50 * 1024 * 1024, PdfAttachments.MAX_BYTES)
    }
}
