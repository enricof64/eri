// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.conversation.ChatSources
import io.github.enricof64.eri.chat.conversation.ConversationEvent
import io.github.enricof64.eri.chat.conversation.ConversationViewModel
import io.github.enricof64.eri.chat.conversation.MemoryChatPrefsStore
import io.github.enricof64.eri.chat.conversation.PdfView
import io.github.enricof64.eri.chat.data.AttachmentBytes
import io.github.enricof64.eri.chat.data.ConversationBus
import io.github.enricof64.eri.chat.data.InMemoryChatCache
import io.github.enricof64.eri.shared.history.BrainDocument
import io.github.enricof64.eri.shared.history.BrainDocumentChunk
import io.github.enricof64.eri.shared.history.ChatSource
import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.net.isDocumentFilePath
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.flow.toList
import kotlinx.coroutines.launch
import kotlinx.coroutines.test.UnconfinedTestDispatcher
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.setMain
import kotlin.test.AfterTest
import kotlin.test.BeforeTest
import kotlin.test.Test
import kotlin.test.assertContentEquals
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** SPEC §156: a cited PDF opens at the page of the passage. Fictional data. */
@OptIn(ExperimentalCoroutinesApi::class)
class PdfPagesTest {

    @BeforeTest fun setUp() { Dispatchers.setMain(UnconfinedTestDispatcher()) }
    @AfterTest fun tearDown() { Dispatchers.resetMain() }

    private val fileUrl = "/v1/app/document/file?doc_id=paperless%3A12&user_id=alice"
    private val src = ChatSource(n = 1, kind = ChatSource.KIND_BRAIN, title = "Contratto", docId = "paperless:12",
        source = "paperless", userId = "alice", quote = "canone mensile")
    private val doc = BrainDocument("Contratto", listOf(
        BrainDocumentChunk("Premesse", 0, pageStart = 1, pageEnd = 1),
        BrainDocumentChunk("Il canone mensile è 40 €", 1, pageStart = 3, pageEnd = 4)), fileUrl = fileUrl)

    @Test fun pagesAndFileUrlAreDecodedAndOptional() {
        val d = BrainJson.decodeFromString(BrainDocument.serializer(),
            """{"title":"T","file_url":"$fileUrl","chunks":[{"index":0,"text":"a","page_start":2,"page_end":3},{"index":1,"text":"b"}]}""")
        assertEquals(fileUrl, d.fileUrl)
        assertEquals(2, d.chunks[0].pageStart)
        assertEquals(3, d.chunks[0].pageEnd)
        assertNull(d.chunks[1].pageStart)
        val old = BrainJson.decodeFromString(BrainDocument.serializer(), """{"title":"T","chunks":[{"index":0,"text":"a"}]}""")
        assertNull(old.fileUrl)
        assertNull(old.chunks.single().pageStart)
    }

    @Test fun theEffectivePageIsTheSourcesElseTheChunkFound() {
        val at = ChatSources.locate(doc, src)
        assertEquals(3, at.page)
        assertEquals(3, ChatSources.effectivePage(src, at))
        assertEquals(7, ChatSources.effectivePage(src.copy(page = 7), at))
        assertEquals(1, ChatSources.locate(doc, src.copy(quote = null, chunk = 0)).page)
        assertNull(ChatSources.effectivePage(src.copy(page = 0), ChatSources.locate(doc, src.copy(quote = "assente"))))
    }

    @Test fun theChipShowsThePageOfABrainSourceOnly() {
        assertEquals(12, ChatSources.chipPage(src.copy(page = 12)))
        assertNull(ChatSources.chipPage(src))
        assertNull(ChatSources.chipPage(src.copy(page = 0)))
        assertNull(ChatSources.chipPage(ChatSource(n = 2, kind = ChatSource.KIND_WEB, url = "https://example.org", page = 3)))
    }

    @Test fun onlyTheDocumentFileRouteIsFollowed() {
        assertEquals(fileUrl, ChatSources.fileUrl(" $fileUrl "))
        assertTrue(isDocumentFilePath("/v1/app/document/file"))
        assertNull(ChatSources.fileUrl("https://evil.example/v1/app/document/file?x=1"))
        assertNull(ChatSources.fileUrl("/v1/app/documents/x"))
        assertNull(ChatSources.fileUrl("/v1/app/document/file/../../admin"))
        assertNull(ChatSources.fileUrl(null))
    }

    @Test fun thePageIndexIsClamped() {
        assertEquals(2, ChatSources.pageIndex(3, 10))
        assertEquals(9, ChatSources.pageIndex(40, 10))
        assertEquals(0, ChatSources.pageIndex(null, 10))
        assertEquals(0, ChatSources.pageIndex(0, 10))
        assertEquals(0, ChatSources.pageIndex(5, 0))
        assertEquals(4, PdfView("t", 5).startIndex(8))
    }

    private fun vm(history: FakeHistory) = ConversationViewModel(
        source = history, cache = InMemoryChatCache(), bus = ConversationBus(),
        connect = { h -> FakeSocket().also { it.send(h) } },
        hello = { sid -> ClientMessage.Hello(deviceId = "d", appVersion = "t", tts = false, sessionId = sid) },
        readAttachment = { a -> AttachmentBytes(a.name, a.mime, ByteArray(0)) },
        reasoningModel = null,
        texts = ConversationViewModel.Texts("closed", "no actions", "offline", sourceUnavailable = "Impossibile aprire la fonte."),
        describe = { it.message ?: "error" },
        chatPrefsStore = MemoryChatPrefsStore(),
    )

    @Test fun thePdfIsDownloadedAndOpenedAtThePage() = runTest {
        val pdf = "%PDF-1.4 finto".encodeToByteArray()
        val history = FakeHistory().apply {
            documents["paperless:12"] = doc
            files[fileUrl] = pdf
        }
        val v = vm(history)
        val events = mutableListOf<ConversationEvent>()
        val job = launch(UnconfinedTestDispatcher(testScheduler)) { v.events.toList(events) }

        v.openSource(src)
        val p = v.sourcePreview.value!!
        assertEquals(3, p.page)
        assertEquals(fileUrl, p.fileUrl)
        v.openPdf()
        assertEquals(listOf(fileUrl), history.fileCalls.toList())
        val view = v.pdfView.value!!
        assertFalse(view.loading)
        assertEquals(3, view.page)
        assertContentEquals(pdf, view.bytes)
        v.closePdf()
        assertNull(v.pdfView.value)

        // not served: a notice, the text preview stays
        history.files.clear()
        v.openPdf()
        assertNull(v.pdfView.value)
        assertEquals(ConversationEvent.Notice("Impossibile aprire la fonte."), events.last())
        assertEquals(p, v.sourcePreview.value)
        job.cancel()
    }

    @Test fun aDocumentWithoutAServableFileHasNoPdf() = runTest {
        val history = FakeHistory().apply {
            documents["paperless:12"] = doc.copy(fileUrl = "https://elsewhere.example/x.pdf")
        }
        val v = vm(history)
        v.openSource(src)
        assertNull(v.sourcePreview.value!!.fileUrl)
        v.openPdf()
        assertNull(v.pdfView.value)
        assertTrue(history.fileCalls.isEmpty())
    }
}
