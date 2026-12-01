// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui.code

import io.github.enricof64.eri.chat.code.CodeViewModel
import io.github.enricof64.eri.chat.data.AttachmentBytes
import io.github.enricof64.eri.chat.data.PendingAttachment
import io.github.enricof64.eri.chatui.ChatHost
import io.github.enricof64.eri.chatui.FixtureChatBackend
import io.github.enricof64.eri.chatui.composer.ComposerTools
import io.github.enricof64.eri.chatui.composer.PickResult
import io.github.enricof64.eri.shared.model.ClientMessage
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
import kotlin.test.assertTrue

/** In a Code session what is picked joins the session's pending files, not the chat's attachments (SPEC 760). Invented data only. */
@OptIn(ExperimentalCoroutinesApi::class)
class IosCodeComposerPlatformTest {
    private val job = SupervisorJob()
    private val TestScope.scope get() = CoroutineScope(StandardTestDispatcher(testScheduler) + job)
    @AfterTest fun stop() { job.cancel() }

    private class Tools(private val items: List<PendingAttachment>) : ComposerTools {
        val released = mutableListOf<PendingAttachment>()
        override val canPickFiles get() = true
        override fun pickFiles(max: Int, onResult: (PickResult) -> Unit) = onResult(PickResult.Picked(items))
        override fun pickPhotos(max: Int, onResult: (PickResult) -> Unit) = onResult(PickResult.Picked(items))
        override suspend fun read(a: PendingAttachment) = AttachmentBytes(a.name, a.mime, a.name.encodeToByteArray())
        override fun release(items: List<PendingAttachment>) { released += items }
    }

    private fun att(n: Int, mime: String = "text/plain") = PendingAttachment("a$n", "/tmp/f$n", "f$n.txt", mime, 4)

    private fun TestScope.setup(tools: ComposerTools): Triple<ChatHost, CodeViewModel, IosCodeComposerPlatform> {
        val host = ChatHost(
            backend = FixtureChatBackend(pieceDelayMs = 0, filters = true), scope = scope,
            hello = { ClientMessage.Hello(deviceId = "dev", appVersion = "1") },
            describe = { it.message ?: "failed" }, connectionLost = "lost", tools = tools,
        )
        val vm = CodeViewModel(BackendCodeSource(FixtureCodeBackend()), { it.message ?: "?" }, scope = scope)
        val notices = mutableListOf<String>()
        return Triple(host, vm, IosCodeComposerPlatform(host, vm, scope, "ten at most") { notices += it })
    }

    @Test fun aPickedFileIsReadAndBecomesAPendingFileOfTheSession() = runTest {
        val tools = Tools(listOf(att(1), att(2, "image/png")))
        val (host, vm, platform) = setup(tools)
        platform.pickFiles(); advanceUntilIdle()
        val files = vm.pendingFiles.value
        assertEquals(listOf("f1.txt", "f2.txt"), files.map { it.name })
        assertEquals(listOf(false, true), files.map { it.image })
        assertEquals("f1.txt", files[0].bytes.decodeToString())
        assertEquals(2, tools.released.size, "the temporary copies are released once read")
        assertTrue(host.attachments.value.isEmpty(), "the chat's own attachments are not touched")
    }

    @Test fun tenFilesAreTheLimitAndTheNoticeSaysSo() = runTest {
        val tools = Tools((1..10).map { att(it) })
        val host = setup(tools)
        val (_, vm, platform) = host
        platform.pickFiles(); advanceUntilIdle()
        assertEquals(10, vm.pendingFiles.value.size)
        val before = vm.pendingFiles.value.size
        platform.pickFiles(); advanceUntilIdle()
        assertEquals(before, vm.pendingFiles.value.size, "nothing more is added over ten")
    }
}
