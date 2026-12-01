// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui.phone

import io.github.enricof64.eri.chatui.ChatBackend
import io.github.enricof64.eri.chatui.FixtureChatBackend
import io.github.enricof64.eri.chatui.sources.SourceViewerModel
import io.github.enricof64.eri.shared.history.BrainDocument
import io.github.enricof64.eri.shared.history.ChatSource
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.runTest
import kotlin.test.AfterTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** SPEC §400: the cited document's sheet and the PDF at the page of the passage (the rules are the shared `ChatSources`). */
@OptIn(ExperimentalCoroutinesApi::class)
class SourceViewerModelTest {
    private val job = SupervisorJob()
    private val TestScope.scope get() = CoroutineScope(StandardTestDispatcher(testScheduler) + job)
    @AfterTest fun stop() { job.cancel() }

    private open class Docs(val failDoc: Boolean = false, val pdfSize: Int? = null) : ChatBackend by FixtureChatBackend(pieceDelayMs = 0, filters = true) {
        override suspend fun document(docId: String, userId: String?): BrainDocument =
            if (failDoc) throw IllegalStateException("down") else PhoneFixtures.document()
        override suspend fun documentFile(fileUrl: String): ByteArray = ByteArray(pdfSize ?: 10) { 1 }
    }

    private fun TestScope.model(b: ChatBackend) = SourceViewerModel(scope, b, { it.message ?: "x" }, "unavailable")

    @Test fun aBrainDocumentOpensAtThePassageWithItsPdfPage() = runTest {
        val m = model(Docs())
        m.open(PhoneFixtures.SOURCE); advanceUntilIdle()
        val p = assertNotNull(m.state.value.preview)
        assertTrue(!p.loading)
        assertEquals("Lease agreement (example)", p.title)
        assertEquals(2, p.page)
        assertEquals(PhoneFixtures.FILE_URL, p.fileUrl)
        assertTrue(p.atQuote)
        assertTrue(p.text.substring(p.hitStart, p.hitEnd).contains("deposit is returned within two months"))
    }

    @Test fun aWebSourceOpensNoSheet() = runTest {
        val m = model(Docs())
        m.open(ChatSource(n = 1, title = "Web", url = "https://example.org/x")); advanceUntilIdle()
        assertNull(m.state.value.preview)
    }

    @Test fun aFailedFetchKeepsTheSheetWithAReasonInsteadOfVanishing() = runTest {
        val m = model(Docs(failDoc = true))
        m.open(PhoneFixtures.SOURCE); advanceUntilIdle()
        assertEquals("unavailable", m.state.value.notice)
        assertTrue(!m.state.value.preview!!.loading)
    }

    @Test fun thePdfOpensAtThePageAndIsRefusedAboveTheCap() = runTest {
        val m = model(Docs())
        m.open(PhoneFixtures.SOURCE); advanceUntilIdle()
        m.openPdf(); advanceUntilIdle()
        val v = assertNotNull(m.state.value.pdf)
        assertTrue(!v.loading && v.bytes != null)
        assertEquals(1, v.startIndex(PhoneFixtures.PDF_PAGES)) // page 2, zero-based
        assertEquals(0, v.startIndex(1), "clamped to the last page of a one-page file")
        m.closePdf()
        assertNull(m.state.value.pdf)

        val big = model(Docs(pdfSize = SourceViewerModel.PDF_MAX_BYTES + 1))
        big.open(PhoneFixtures.SOURCE); advanceUntilIdle()
        big.openPdf(); advanceUntilIdle()
        assertNull(big.state.value.pdf)
        assertNotNull(big.state.value.notice)
        assertNotNull(big.state.value.preview, "the text stays open")
    }
}
