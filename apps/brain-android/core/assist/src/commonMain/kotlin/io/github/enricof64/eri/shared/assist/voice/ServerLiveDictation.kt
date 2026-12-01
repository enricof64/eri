// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.assist.voice

import io.github.enricof64.eri.shared.net.LiveSttChannel
import io.github.enricof64.eri.shared.net.LiveSttEvent
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.launch
import kotlinx.coroutines.withTimeoutOrNull

/**
 * SPEC §91: a [LiveDictation] on the server's `/v1/app/transcribe/ws`. One
 * reader turns the socket's events into partials (to [onPartial]) and the
 * final; a socket that closes or errors before the final makes [finish] throw,
 * and [DictationSession] then transcribes its own copy of the audio.
 */
class ServerLiveDictation(
    private val channel: LiveSttChannel,
    private val scope: CoroutineScope,
    private val onPartial: (String) -> Unit,
) : LiveDictation {
    private val final = CompletableDeferred<String>()
    private val reader = scope.launch {
        try {
            while (true) {
                when (val e = channel.next()) {
                    null -> break
                    is LiveSttEvent.Partial -> if (!final.isCompleted && e.text.isNotBlank()) onPartial(e.text)
                    is LiveSttEvent.Final -> { final.complete(e.text); break }
                    is LiveSttEvent.Error -> { final.completeExceptionally(IllegalStateException(e.code)); break }
                    is LiveSttEvent.Ready -> Unit
                }
            }
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            final.completeExceptionally(e)
        }
        final.completeExceptionally(IllegalStateException("live dictation closed"))
    }

    override suspend fun send(pcm: ShortArray) = channel.sendPcm(Pcm.toBytes(pcm))

    override suspend fun finish(): String {
        channel.end()
        return final.await()
    }

    override fun cancel() {
        reader.cancel()
        scope.launch { channel.close() }
    }

    companion object {
        /**
         * The [LiveDictationOpener] for a composer: [open] connects (null when
         * it should not even try: offline, private), within [connectTimeoutMs]
         * so a dead network never delays the dictation's own path.
         */
        fun opener(
            scope: CoroutineScope,
            connectTimeoutMs: Long = 4_000,
            open: suspend () -> LiveSttChannel?,
        ): LiveDictationOpener = { _, onPartial ->
            withTimeoutOrNull(connectTimeoutMs) { open() }?.let { ServerLiveDictation(it, scope, onPartial) }
        }
    }
}
