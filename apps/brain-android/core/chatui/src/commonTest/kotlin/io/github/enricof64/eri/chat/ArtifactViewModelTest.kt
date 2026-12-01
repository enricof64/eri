// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chatui.artifacts.ArtifactFileNames
import io.github.enricof64.eri.chatui.artifacts.ArtifactSource
import io.github.enricof64.eri.chatui.artifacts.ArtifactViewMode
import io.github.enricof64.eri.chatui.artifacts.ArtifactViewerModel
import kotlinx.coroutines.CoroutineScope
import io.github.enricof64.eri.shared.history.ArtifactContent
import io.github.enricof64.eri.shared.history.ArtifactList
import io.github.enricof64.eri.shared.history.ArtifactRef
import io.github.enricof64.eri.shared.history.ArtifactSummary
import io.github.enricof64.eri.shared.history.ArtifactVersion
import io.github.enricof64.eri.shared.net.BrainApiException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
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

/** A fictional artifacts server: one chart with three versions, one code file, binary files (a PDF, an unknown type). */
class FakeArtifacts : ArtifactSource {
    val gets = mutableListOf<Pair<String, Int?>>()
    val renders = mutableListOf<String>()
    var failRender = false

    private fun versions(n: Int) = (1..n).map { ArtifactVersion(it, "chart", "Rainfall v$it", size = 10 * it, createdAt = it.toDouble()) }

    override suspend fun list(conversationId: String) = ArtifactList(conversationId, listOf(
        ArtifactSummary("chart-1", "chart", title = "Rainfall", latestVersion = 3, versions = versions(3), conversationId = conversationId),
        ArtifactSummary("code-1", "code", "kotlin", "Sorter", latestVersion = 1, versions = emptyList(), conversationId = conversationId),
    ))

    override suspend fun all(before: Double?): io.github.enricof64.eri.shared.history.ArtifactPage {
        allRequests += before
        val rows = listOf(
            ArtifactSummary("chart-1", "chart", title = "Rainfall", latestVersion = 3, conversationId = "c1", updatedAt = 30.0, conversationTitle = "Garden"),
            ArtifactSummary("code-1", "code", "kotlin", "Sorter", latestVersion = 1, conversationId = "c2", updatedAt = 20.0),
            ArtifactSummary("page-1", "html", title = "Timer", latestVersion = 1, conversationId = "c3", updatedAt = 10.0),
        ).filter { before == null || it.updatedAt < before }
        val page = rows.take(2)
        return io.github.enricof64.eri.shared.history.ArtifactPage(page, if (rows.size > 2) page.last().updatedAt else null)
    }
    val allRequests = mutableListOf<Double?>()

    override suspend fun get(id: String, version: Int?): ArtifactContent {
        gets += id to version
        if (id == "missing") throw BrainApiException(404, "artifact.not_found", "artifact not found")
        if (id == "report-1" || id == "blob-1") {
            val type = if (id == "report-1") "pdf" else "hologram"
            return ArtifactContent(id = id, type = type, title = "Report", version = version ?: 1, conversationId = "c1",
                content = "PDF, 2 pages: Report", size = PDF_BYTES.size, binary = true, filename = "report.pdf", mime = "application/pdf")
        }
        val v = version ?: 3
        return ArtifactContent(id = id, type = "chart", title = "Rainfall", latestVersion = 3, versions = versions(3).reversed(),
            conversationId = "c1", version = v, content = """{"kind":"bar","labels":["Mon"],"series":[{"name":"mm","values":[$v]}]}""",
            versionTitle = "Rainfall v$v", filename = "rainfall.json", mime = "application/json")
    }

    override suspend fun render(id: String, version: Int?, theme: String, lang: String): String {
        renders += "$id@$version/$theme/$lang"
        if (failRender) throw BrainApiException(0, "network", "offline")
        return "<!doctype html><p>$id v$version</p>"
    }

    val downloads = mutableListOf<Pair<String, Int?>>()
    override suspend fun download(id: String, version: Int?): ByteArray {
        downloads += id to version
        return PDF_BYTES
    }

    companion object {
        /** Not valid UTF-8 on purpose: a text round trip would change it. */
        val PDF_BYTES = byteArrayOf(0x25, 0x50, 0x44, 0x46, 0x2D, 0xE2.toByte(), 0xFF.toByte(), 0x00)
    }
}

@OptIn(ExperimentalCoroutinesApi::class)
class ArtifactViewModelTest {

    private val server = FakeArtifacts()

    @BeforeTest fun setUp() { Dispatchers.setMain(UnconfinedTestDispatcher()) }
    @AfterTest fun tearDown() { Dispatchers.resetMain() }

    private fun vm(lang: String = "it") = ArtifactViewerModel(CoroutineScope(UnconfinedTestDispatcher()), server, { it.message ?: "error" }, lang = lang)
    private val chart = ArtifactRef("chart-1", 2, "chart", "Rainfall", conversationId = "c1")

    @Test fun openingLoadsThatVersionItsVersionsAndThePreview() = runTest {
        val v = vm()
        v.open(chart)
        val s = v.state.value
        assertTrue(s.open)
        assertEquals(2, s.version)
        assertEquals(listOf(1, 2, 3), s.versions.map { it.version }, "sorted oldest first")
        assertEquals(3, s.latestVersion)
        assertEquals("Rainfall v2", s.title)
        assertEquals("<!doctype html><p>chart-1 v2</p>", s.html)
        assertEquals(listOf("chart-1@2/dark/it"), server.renders)
        assertEquals(listOf("chart-1", "code-1"), s.others.map { it.id })
        assertFalse(s.loading)
        assertTrue(s.canExport)
    }

    @Test fun switchingVersionLoadsThatVersion() = runTest {
        val v = vm()
        v.open(chart)
        v.selectVersion(1)
        val s = v.state.value
        assertEquals(1, s.version)
        assertEquals(1, s.content?.version)
        assertTrue("[1]" in s.content!!.content)
        assertEquals("chart-1" to 1, server.gets.last())
        assertEquals("chart-1@1/dark/it", server.renders.last())
        // same version again: nothing reloaded
        val calls = server.gets.size
        v.selectVersion(1)
        assertEquals(calls, server.gets.size)
    }

    @Test fun codeViewNeedsNoRenderAndPreviewRendersOnDemand() = runTest {
        val v = vm()
        v.setMode(ArtifactViewMode.CODE)
        v.open(chart)
        assertTrue(server.renders.isEmpty(), "the code view shows the content, no render")
        assertEquals(ArtifactViewMode.CODE, v.state.value.mode)
        assertTrue(v.state.value.content!!.content.startsWith("{"))
        v.setMode(ArtifactViewMode.PREVIEW)
        assertEquals(listOf("chart-1@2/dark/it"), server.renders)
        // back and forth: the document is kept
        v.setMode(ArtifactViewMode.CODE); v.setMode(ArtifactViewMode.PREVIEW)
        assertEquals(1, server.renders.size)
    }

    @Test fun themeChangeRendersAgainAndLangIsSanitized() = runTest {
        val v = vm(lang = "pt-BR")
        v.open(chart)
        v.setTheme(dark = false)
        assertEquals(listOf("chart-1@2/dark/en", "chart-1@2/light/en"), server.renders)
    }

    @Test fun errorsAreShownAndRetried() = runTest {
        server.failRender = true
        val v = vm()
        v.open(chart)
        assertEquals("offline", v.state.value.error)
        assertNull(v.state.value.html)
        server.failRender = false
        v.retry()
        assertNull(v.state.value.error)
        assertEquals("<!doctype html><p>chart-1 v2</p>", v.state.value.html)
    }

    @Test fun liveVersionsFollowTheOpenArtifactAndAutoOpenOnlyWhenAsked() = runTest {
        val v = vm()
        v.onStored(ArtifactRef("chart-1", 1, "chart", "Rainfall", conversationId = "c1"), autoOpen = false)
        assertFalse(v.state.value.open, "phones: no automatic full screen")
        v.onStored(ArtifactRef("chart-1", 1, "chart", "Rainfall", conversationId = "c1"), autoOpen = true)
        assertEquals(1, v.state.value.version)
        // a new version of the artifact being shown is followed even without autoOpen
        v.onStored(ArtifactRef("chart-1", 3, "chart", "Rainfall", conversationId = "c1"), autoOpen = false)
        assertEquals(3, v.state.value.version)
    }

    @Test fun otherConversationClosesTheViewerAndCloseKeepsTheMode() = runTest {
        val v = vm()
        v.open(chart)
        v.setMode(ArtifactViewMode.CODE)
        v.conversationChanged("c1")
        assertTrue(v.state.value.open)
        v.conversationChanged("c2")
        assertFalse(v.state.value.open)
        assertEquals(ArtifactViewMode.CODE, v.state.value.mode)
    }

    @Test fun openOtherUsesItsLatestVersion() = runTest {
        val v = vm()
        v.open(chart)
        v.openOther(v.state.value.others.last())
        assertEquals("code-1" to 1, server.gets.last())
    }

    @Test fun missingArtifactShowsTheError() = runTest {
        val v = vm()
        v.open(ArtifactRef("missing", 1, "html", "Gone", conversationId = "c1"))
        assertEquals("artifact not found", v.state.value.error)
        assertFalse(v.state.value.canExport)
    }

    @Test fun fileNamesAreOneSafeSegment() {
        assertEquals("rainfall.json", ArtifactFileNames.safe("rainfall.json"))
        assertEquals("passwd", ArtifactFileNames.safe("../../etc/passwd"))
        assertEquals("my_chart_.svg", ArtifactFileNames.safe("my chart?.svg"))
        assertEquals("artifact.txt", ArtifactFileNames.safe("..."))
        assertEquals("artifact.txt", ArtifactFileNames.safe(null))
        assertTrue(ArtifactFileNames.safe("x".repeat(500)).length <= 96)
    }

    @Test fun pdfHasNoCodeViewAndRendersTheCardEvenFromCodeMode() = runTest {
        val v = vm()
        v.setMode(ArtifactViewMode.CODE)
        v.open(ArtifactRef("report-1", 1, "pdf", "Report", conversationId = "c1"))
        val s = v.state.value
        assertTrue(s.binary)
        assertEquals(ArtifactViewMode.PREVIEW, s.shownMode)
        assertEquals(ArtifactViewMode.CODE, s.mode, "the user's choice is kept for the next text artifact")
        assertEquals(listOf("report-1@1/dark/it"), server.renders)
        assertTrue(s.canExport)
    }

    @Test fun binaryFlagFromTheServerHidesCodeForUnknownTypes() = runTest {
        val v = vm()
        v.setMode(ArtifactViewMode.CODE)
        v.open(ArtifactRef("blob-1", 1, "hologram", "Blob", conversationId = "c1"))
        assertTrue(v.state.value.binary)
        assertEquals(ArtifactViewMode.PREVIEW, v.state.value.shownMode)
        assertEquals(listOf("blob-1@1/dark/it"), server.renders, "rendered once the JSON said binary")
    }

    @Test fun binaryFileBytesComeFromDownloadNotTheSummary() = runTest {
        val v = vm()
        v.open(ArtifactRef("report-1", 1, "pdf", "Report", conversationId = "c1"))
        val bytes = v.fileBytes(v.state.value.content!!)
        assertContentEquals(FakeArtifacts.PDF_BYTES, bytes)
        assertEquals(listOf<Pair<String, Int?>>("report-1" to 1), server.downloads)
    }

    @Test fun textFileBytesAreTheUtf8ContentWithoutDownload() = runTest {
        val v = vm()
        v.open(chart)
        val c = v.state.value.content!!
        assertFalse(v.state.value.binary)
        assertEquals(ArtifactViewMode.PREVIEW, v.state.value.shownMode)
        assertContentEquals(c.content.encodeToByteArray(), v.fileBytes(c))
        assertTrue(server.downloads.isEmpty())
    }
}
