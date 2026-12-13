// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.localbrain

import android.app.Service
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Bundle
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.os.Message
import android.os.Messenger
import android.os.Process
import android.os.RemoteException
import android.os.SystemClock
import android.util.Log
import io.github.enricof64.eri.BuildConfig
import io.github.enricof64.eri.container
import io.github.enricof64.eri.shared.assist.voice.Pcm
import io.github.enricof64.eri.shared.assist.voice.offline.VoiceLang
import io.github.enricof64.eri.shared.localbrain.CacheSearchResult
import io.github.enricof64.eri.shared.localbrain.LocalBrainError
import io.github.enricof64.eri.shared.localbrain.LocalBrainProtocol as P
import io.github.enricof64.eri.shared.localbrain.LocalBrainStatus
import io.github.enricof64.eri.shared.localbrain.LocalGenerateDone
import io.github.enricof64.eri.shared.profile.ProfileBinding
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.launch
import java.util.concurrent.ConcurrentHashMap

/**
 * Lends this app's on-device model and brain cache to the other apps of the
 * family (ERI Chat offline, SPEC §16.9). Bound service over a [Messenger]
 * (protocol: [P]); exported ONLY behind the `signature` permission
 * `${brainLocalBrainPermission}` (manifest), disabled in debug builds, and every
 * message is checked again: the sender's uid must carry our signing certificate
 * AND belong to an allowlisted package ([LocalBrainCallerPolicy]).
 *
 * Generation goes through the SAME model object as the Assist
 * (`LocalModelManager.model`): one engine in memory, one generation at a time
 * (its mutex), the Assist's idle-unload and memory-pressure policy unchanged.
 */
class LocalBrainService : Service() {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default)
    private val jobs = ConcurrentHashMap<String, Job>()
    private lateinit var messenger: Messenger

    override fun onCreate() {
        super.onCreate()
        messenger = Messenger(Handler(Looper.getMainLooper()) { msg -> handle(msg); true })
    }

    override fun onBind(intent: Intent?): IBinder = messenger.binder

    override fun onDestroy() {
        scope.cancel()
        super.onDestroy()
    }

    /**
     * Signature permission + same signing certificate + package allowlist (ERI
     * Chat of THIS build type): see [LocalBrainCallerPolicy]. The allowlist is
     * what stops an APK signed with a leaked/public key under another package name.
     */
    private fun trusted(uid: Int): Boolean = LocalBrainCallerPolicy.allowed(
        uid = uid,
        ownUid = Process.myUid(),
        packagesOfCaller = packageManager.getPackagesForUid(uid)?.toList(),
        allowedPackages = setOf(packageName, BuildConfig.CHAT_PACKAGE),
        sameSignature = packageManager.checkSignatures(Process.myUid(), uid) == PackageManager.SIGNATURE_MATCH,
    )

    private fun handle(msg: Message) {
        val replyTo = msg.replyTo ?: return
        val data = msg.data
        val id = data.getString(P.KEY_REQUEST).orEmpty()
        val json = data.getString(P.KEY_JSON)
        if (!trusted(msg.sendingUid)) {
            Log.w(TAG, "refused uid ${msg.sendingUid}: foreign signature")
            send(replyTo, P.REPLY_ERROR, id, P.encodeError(LocalBrainError(LocalBrainError.Codes.FORBIDDEN, "foreign signature")))
            return
        }
        val app = applicationContext.container
        when (msg.what) {
            P.MSG_STATUS -> {
                val lm = app.localModels
                val status = LocalBrainStatus(
                    modelReady = lm.readyPath() != null,
                    modelLoaded = lm.model.loaded,
                    modelName = lm.state.value.selected.title,
                    // No owner in a status request: only a single-profile phone shows its cache counts.
                    cache = ProfileBinding.legacyOwner(app.profiles.state.value)?.let { app.brainCache.snapshot(it.id).info() }.orEmpty(),
                    sttReady = runCatching { app.offlineVoice.stt.isAvailable() }.getOrDefault(false),
                )
                send(replyTo, P.REPLY_STATUS, id, P.encodeStatus(status))
            }
            P.MSG_SEARCH -> {
                val req = P.decodeSearch(json)?.let(LocalBrainCallerPolicy::bound)
                if (req == null) {
                    send(replyTo, P.REPLY_ERROR, id, P.encodeError(LocalBrainError(LocalBrainError.Codes.BAD_REQUEST)))
                    return
                }
                scope.launch(Dispatchers.IO) {
                    // Only the cache of the caller's profile (same server + user), never the active one.
                    val owner = ProfileBinding.matching(app.profiles.state.value, req.server, req.userId)
                    if (owner == null) Log.i(TAG, "cache search: no matching profile, nothing returned")
                    val found = LocalBrainCallerPolicy.bound(app.brainCache.search(owner?.id, req))
                    send(replyTo, P.REPLY_SEARCH, id, P.encodeSearchResult(CacheSearchResult(found)))
                }
            }
            P.MSG_GENERATE -> generate(replyTo, id, json)
            P.MSG_TRANSCRIBE -> transcribe(replyTo, id, json, data.getByteArray(P.KEY_PCM))
            P.MSG_CANCEL -> jobs.remove(id)?.cancel()
        }
    }

    private fun generate(replyTo: Messenger, id: String, json: String?) {
        val req = P.decodeGenerate(json)
        val app = applicationContext.container
        if (req == null || req.messages.none { it.role == "user" } || !LocalBrainCallerPolicy.withinBudget(req)) {
            send(replyTo, P.REPLY_ERROR, id, P.encodeError(LocalBrainError(LocalBrainError.Codes.BAD_REQUEST)))
            return
        }
        if (app.localModels.readyPath() == null) {
            send(replyTo, P.REPLY_ERROR, id, P.encodeError(LocalBrainError(LocalBrainError.Codes.NO_MODEL, "local model not downloaded")))
            return
        }
        val baseSystem = req.messages.filter { it.role == "system" }.joinToString("\n\n") { it.text }
        val turns = req.messages.filter { it.role != "system" }
        val question = turns.last().text
        val history = turns.dropLast(1).map { (it.role == "user") to it.text }
        val wasLoaded = app.localModels.model.loaded
        jobs[id] = scope.launch {
            val t0 = SystemClock.elapsedRealtime()
            try {
                // Weather, calendar, battery…: read from the phone now and handed to the model as facts,
                // instead of an "I am offline, I have no access" answer.
                val facts = runCatching { app.phoneFacts(question) }.getOrNull()
                val system = if (facts.isNullOrBlank()) baseSystem
                else "$baseSystem\n\nData read from the phone just now (use it to answer, it is reliable; reply in the user's language):\n$facts"   // i18n-ok: model prompt, not UI text
                val text = app.localModels.model.streamChat(
                    system = system, history = history, user = question,
                    maxTokens = req.maxTokens.coerceIn(16, 2_048), temperature = req.temperature.coerceIn(0.0, 1.5),
                ) { piece ->
                    if (!send(replyTo, P.REPLY_TOKEN, id, piece, key = P.KEY_TEXT)) jobs[id]?.cancel()   // the caller is gone
                }
                send(replyTo, P.REPLY_DONE, id, P.encodeDone(LocalGenerateDone(
                    text = text,
                    loadMs = if (wasLoaded) null else app.localModels.model.lastLoadMs,
                    totalMs = SystemClock.elapsedRealtime() - t0,
                    backend = app.localModels.model.backend,
                )))
            } catch (e: CancellationException) {
                send(replyTo, P.REPLY_DONE, id, P.encodeDone(LocalGenerateDone(cancelled = true)))
            } catch (e: Exception) {
                Log.w(TAG, "local generation failed: ${e.message}")
                send(replyTo, P.REPLY_ERROR, id, P.encodeError(LocalBrainError(LocalBrainError.Codes.FAILED, e.message ?: "")))
            } finally {
                jobs.remove(id)
            }
        }
    }

    /**
     * Dictation in ERI Chat offline: the SAME on-device STT as the offline
     * Assist (Parakeet via sherpa-onnx). Nothing is stored.
     */
    private fun transcribe(replyTo: Messenger, id: String, json: String?, pcm: ByteArray?) {
        val req = P.decodeTranscribe(json)
        val app = applicationContext.container
        if (req == null || pcm == null || pcm.isEmpty() || pcm.size > P.MAX_TRANSCRIBE_SAMPLES * 2) {
            send(replyTo, P.REPLY_ERROR, id, P.encodeError(LocalBrainError(LocalBrainError.Codes.BAD_REQUEST)))
            return
        }
        val stt = app.offlineVoice.stt
        if (!stt.isAvailable()) {
            send(replyTo, P.REPLY_ERROR, id, P.encodeError(LocalBrainError(LocalBrainError.Codes.NO_MODEL, "on-device speech-to-text not installed")))
            return
        }
        jobs[id] = scope.launch {
            try {
                val lang = VoiceLang.fromCode(req.lang) ?: app.offlineVoice.voiceLang()
                val r = stt.transcribe(Pcm.toShorts(pcm), req.sampleRate, lang)
                send(replyTo, P.REPLY_TRANSCRIPT, id, r.text, key = P.KEY_TEXT)
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                Log.w(TAG, "local transcription failed: ${e.message}")
                send(replyTo, P.REPLY_ERROR, id, P.encodeError(LocalBrainError(LocalBrainError.Codes.FAILED, e.message ?: "")))
            } finally {
                jobs.remove(id)
            }
        }
    }

    /** False if the caller is gone (its process died or it unbound). */
    private fun send(to: Messenger, what: Int, id: String, json: String, key: String = P.KEY_JSON): Boolean = try {
        to.send(Message.obtain(null, what).apply {
            data = Bundle().apply {
                putString(P.KEY_REQUEST, id)
                putString(key, json)
            }
        })
        true
    } catch (_: RemoteException) {
        false
    }

    companion object {
        const val TAG = "BrainLocalBrain"
    }
}
