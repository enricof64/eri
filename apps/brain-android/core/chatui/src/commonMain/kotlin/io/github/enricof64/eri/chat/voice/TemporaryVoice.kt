// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.voice

import io.github.enricof64.eri.chat.conversation.TemporaryRefused
import io.github.enricof64.eri.chat.temporary.TemporaryEnd
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.model.ServerMessage
import io.github.enricof64.eri.shared.net.AssistFrame
import io.github.enricof64.eri.shared.net.AssistTransport
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.flow
import kotlinx.coroutines.flow.receiveAsFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.withTimeout

/**
 * The hands-free voice of a temporary chat (SPEC §713.8, plan block B9b).
 *
 * The voice talks on its OWN socket, which takes up the temporary chat's session by the id the text socket got from `ready`. Nothing is
 * spoken before the server has said `ephemeral: true` on THIS socket too: an older server ignores the flag and would store the
 * conversation, so the microphone must never start on it ([connectTemporaryVoice] throws before handing the transport over).
 */
fun temporaryVoiceHello(base: ClientMessage.Hello, sessionId: String): ClientMessage.Hello =
    base.copy(ephemeral = true, client = "chat", sessionId = sessionId, conversationId = null, spaceId = null,
        deviceTools = emptyList(), cards = null, partials = null, tts = true)

/** Opens [connect] with [hello] and waits for its `ready`: only `ephemeral: true` passes; anything else closes the socket and throws. */
suspend fun connectTemporaryVoice(
    hello: ClientMessage.Hello,
    connect: suspend (ClientMessage.Hello) -> AssistTransport,
    timeoutMs: Long = 15_000L,
): AssistTransport {
    val inner = connect(hello)
    val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default)
    val buffer = Channel<AssistFrame>(Channel.UNLIMITED)
    scope.launch {
        try { inner.incoming.collect { buffer.send(it) } } catch (e: CancellationException) { throw e } catch (_: Exception) { } finally { buffer.close() }
    }
    val first = try {
        withTimeout(timeoutMs) {
            var f: AssistFrame
            do { f = buffer.receive() } while (f !is AssistFrame.Message)
            f
        }
    } catch (e: CancellationException) {
        runCatching { inner.close() }; scope.cancel(); throw e
    } catch (e: Exception) {
        runCatching { inner.close() }; scope.cancel()
        throw TemporaryRefused(TemporaryEnd.CONNECTION_LOST, null)
    }
    val m = (first as AssistFrame.Message).message
    if (m is ServerMessage.Error) { runCatching { inner.close() }; scope.cancel(); throw TemporaryRefused(TemporaryEnd.REFUSED, m.code) }
    if (m !is ServerMessage.Ready || !m.ephemeral) {
        runCatching { inner.close() }; scope.cancel()
        throw TemporaryRefused(TemporaryEnd.SERVER_CANNOT, null)
    }
    return object : AssistTransport {
        override val incoming: Flow<AssistFrame> = flow { emit(first); emitAll(buffer.receiveAsFlow()) }
        override suspend fun send(message: ClientMessage) = inner.send(message)
        override suspend fun sendAudio(pcm: ByteArray) = inner.sendAudio(pcm)
        override suspend fun close() { try { inner.close() } finally { scope.cancel() } }
    }
}

private suspend fun <T> kotlinx.coroutines.flow.FlowCollector<T>.emitAll(c: Flow<T>) = c.collect { emit(it) }
