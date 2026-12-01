// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.offline

import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.ServiceConnection
import android.content.pm.PackageManager
import android.os.Bundle
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.os.Message
import android.os.Messenger
import android.os.RemoteException
import android.util.Log
import io.github.enricof64.eri.shared.localbrain.CacheSearchRequest
import io.github.enricof64.eri.shared.localbrain.CacheSnippet
import io.github.enricof64.eri.shared.localbrain.LocalBrainError
import io.github.enricof64.eri.shared.localbrain.LocalBrainProtocol as P
import io.github.enricof64.eri.shared.localbrain.LocalGenerateDone
import io.github.enricof64.eri.shared.localbrain.LocalGenerateRequest
import io.github.enricof64.eri.shared.localbrain.LocalTranscribeRequest
import io.github.enricof64.eri.shared.assist.voice.Pcm
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.channels.awaitClose
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.buffer
import kotlinx.coroutines.flow.callbackFlow
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withTimeoutOrNull
import java.util.UUID
import java.util.concurrent.ConcurrentHashMap

/**
 * Client of Second Brain's `LocalBrainService` (SPEC §16.9): binds it on first
 * use (explicit intent to [providerPackage], which Android allows only because
 * we hold the provider's `signature` permission) and keeps the binding while
 * the app lives. Replies are routed to the waiting call by request id.
 */
class MessengerLocalBrain(private val context: Context, private val providerPackage: String) : LocalBrain {
    private val main = Handler(Looper.getMainLooper())
    private val bindLock = Mutex()
    @Volatile private var service: Messenger? = null
    @Volatile private var bound = false
    private var connected: CompletableDeferred<Messenger?>? = null
    private val waiting = ConcurrentHashMap<String, (Message) -> Unit>()

    /** Our end: every reply arrives here and goes to the request that waits for it. */
    private val replies = Messenger(Handler(Looper.getMainLooper()) { msg ->
        val id = msg.data?.getString(P.KEY_REQUEST)
        if (id != null) waiting[id]?.invoke(Message.obtain(msg))
        true
    })

    private val connection = object : ServiceConnection {
        override fun onServiceConnected(name: ComponentName?, binder: IBinder?) {
            service = binder?.let(::Messenger)
            connected?.complete(service)
        }
        override fun onServiceDisconnected(name: ComponentName?) {
            service = null   // the provider's process died: Android rebinds by itself
        }
        override fun onBindingDied(name: ComponentName?) {
            unbind()
        }
        override fun onNullBinding(name: ComponentName?) {
            connected?.complete(null)
        }
    }

    private fun installed(): Boolean = runCatching {
        context.packageManager.getPackageInfo(providerPackage, 0); true
    }.getOrDefault(false)

    private fun unbind() {
        if (bound) runCatching { context.unbindService(connection) }
        bound = false
        service = null
    }

    private suspend fun messenger(): Messenger? = bindLock.withLock {
        service?.let { return it }
        if (!installed()) return null
        val wait = CompletableDeferred<Messenger?>()
        connected = wait
        if (!bound) {
            val intent = Intent(P.ACTION).setPackage(providerPackage)
            bound = try {
                context.bindService(intent, connection, Context.BIND_AUTO_CREATE)
            } catch (e: SecurityException) {
                Log.w(TAG, "local brain refused: ${e.message}")   // other signing key
                false
            }
            if (!bound) return null
        }
        withTimeoutOrNull(BIND_TIMEOUT_MS) { wait.await() }
    }

    /** One request, one reply. */
    private suspend fun ask(what: Int, json: String?, timeoutMs: Long, pcm: ByteArray? = null): Message? {
        val m = messenger() ?: return null
        val id = UUID.randomUUID().toString()
        val reply = CompletableDeferred<Message>()
        waiting[id] = { reply.complete(it) }
        try {
            m.send(request(what, id, json).also { r -> pcm?.let { r.data.putByteArray(P.KEY_PCM, it) } })
            return withTimeoutOrNull(timeoutMs) { reply.await() }
        } catch (e: RemoteException) {
            service = null
            return null
        } finally {
            waiting.remove(id)
        }
    }

    private fun request(what: Int, id: String, json: String?) = Message.obtain(null, what).apply {
        replyTo = replies
        data = Bundle().apply {
            putString(P.KEY_REQUEST, id)
            json?.let { putString(P.KEY_JSON, it) }
        }
    }

    override suspend fun availability(): LocalAvailability {
        val r = ask(P.MSG_STATUS, null, STATUS_TIMEOUT_MS) ?: return LocalAvailability.NotInstalled
        val status = P.decodeStatus(r.data?.getString(P.KEY_JSON)) ?: return LocalAvailability.NotInstalled
        return if (status.modelReady) LocalAvailability.Ready(status) else LocalAvailability.NoModel
    }

    override suspend fun search(request: CacheSearchRequest): List<CacheSnippet> {
        val r = ask(P.MSG_SEARCH, P.encodeSearch(request), SEARCH_TIMEOUT_MS) ?: return emptyList()
        if (r.what != P.REPLY_SEARCH) return emptyList()
        return P.decodeSearchResult(r.data?.getString(P.KEY_JSON))?.snippets.orEmpty()
    }

    override suspend fun transcribe(pcm: ShortArray, lang: String?): String? {
        val st = ask(P.MSG_STATUS, null, STATUS_TIMEOUT_MS) ?: return null
        if (P.decodeStatus(st.data?.getString(P.KEY_JSON))?.sttReady != true) return null
        val clip = if (pcm.size > P.MAX_TRANSCRIBE_SAMPLES) pcm.copyOfRange(pcm.size - P.MAX_TRANSCRIBE_SAMPLES, pcm.size) else pcm
        val r = ask(P.MSG_TRANSCRIBE, P.encodeTranscribe(LocalTranscribeRequest(lang = lang)), TRANSCRIBE_TIMEOUT_MS, Pcm.toBytes(clip))
            ?: throw IllegalStateException("local transcription timed out")
        return when (r.what) {
            P.REPLY_TRANSCRIPT -> r.data?.getString(P.KEY_TEXT).orEmpty()
            else -> {
                val e = P.decodeError(r.data?.getString(P.KEY_JSON))
                if (e?.code == LocalBrainError.Codes.NO_MODEL) null else throw IllegalStateException(e?.message ?: "local transcription failed")
            }
        }
    }

    override fun generate(request: LocalGenerateRequest): Flow<LocalGenEvent> = callbackFlow {
        val m = messenger()
        if (m == null) {
            send(LocalGenEvent.Failed(LocalBrainError(LocalBrainError.Codes.FAILED, "local brain not reachable")))
            close()
            return@callbackFlow
        }
        val id = UUID.randomUUID().toString()
        var finished = false
        waiting[id] = { msg ->
            val data = msg.data
            when (msg.what) {
                P.REPLY_TOKEN -> trySend(LocalGenEvent.Text(data?.getString(P.KEY_TEXT).orEmpty()))
                P.REPLY_DONE -> {
                    finished = true
                    trySend(LocalGenEvent.Done(P.decodeDone(data?.getString(P.KEY_JSON)) ?: LocalGenerateDone()))
                    close()
                }
                P.REPLY_ERROR -> {
                    finished = true
                    trySend(LocalGenEvent.Failed(P.decodeError(data?.getString(P.KEY_JSON))
                        ?: LocalBrainError(LocalBrainError.Codes.FAILED)))
                    close()
                }
            }
        }
        try {
            m.send(request(P.MSG_GENERATE, id, P.encodeGenerate(request)))
        } catch (e: RemoteException) {
            service = null
            send(LocalGenEvent.Failed(LocalBrainError(LocalBrainError.Codes.FAILED, "local brain gone")))
            close()
        }
        awaitClose {
            waiting.remove(id)
            if (!finished) main.post { runCatching { m.send(request(P.MSG_CANCEL, id, null)) } }
        }
    }.buffer(Channel.UNLIMITED)

    private companion object {
        const val TAG = "ChatLocalBrain"
        const val BIND_TIMEOUT_MS = 5_000L
        const val STATUS_TIMEOUT_MS = 5_000L
        const val SEARCH_TIMEOUT_MS = 5_000L
        /** First use loads the model (a few seconds), then ~0.3 s per utterance. */
        const val TRANSCRIBE_TIMEOUT_MS = 30_000L
    }
}
