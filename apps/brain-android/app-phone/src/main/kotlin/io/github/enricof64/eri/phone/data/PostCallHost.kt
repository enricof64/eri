// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.phone.data

import android.content.Context
import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import io.github.enricof64.eri.assist.voice.ServerDictation
import io.github.enricof64.eri.phone.PhoneContainer
import io.github.enricof64.eri.phone.domain.NoteMode
import io.github.enricof64.eri.phone.domain.NotePayload
import io.github.enricof64.eri.phone.domain.OutboxItem
import io.github.enricof64.eri.shared.net.BrainApiException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import java.io.File
import java.util.Locale

/** The call the popup is about. [startedAtMillis] is when it connected (0 = unknown → the end time). */
data class NoteCall(val number: String, val name: String?, val outgoing: Boolean, val startedAtMillis: Long, val endedAtMillis: Long)

/**
 * Everything the after-call popup needs from the app, in one place: dictation (the SAME streamed session ERI Note and ERI Task use:
 * [ServerDictation], ERI's own speech-to-text; never the phone's recogniser), the audio note recorder, and the offline outbox. The
 * popup never touches the network: «Save» writes to the outbox and returns at once.
 */
class PostCallHost(private val app: PhoneContainer, private val scope: CoroutineScope = app.scope) {
    private val context: Context = app.context

    /** True when a network is up (best effort: used only to word the confirmation; the outbox does not depend on it). */
    fun online(): Boolean = runCatching {
        val cm = context.getSystemService(ConnectivityManager::class.java)
        val caps = cm.getNetworkCapabilities(cm.activeNetwork)
        caps?.hasCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET) == true &&
            caps.hasCapability(NetworkCapabilities.NET_CAPABILITY_VALIDATED)
    }.getOrDefault(false)

    fun connected(): Boolean = app.profiles.state.value.active != null

    fun newDictation(onText: (String) -> Unit): ServerDictation = ServerDictation(
        context = context,
        online = { online() && connected() },
        transcribeWav = { wav, lang -> app.repository.transcribe().transcribe(wav, lang) },
        openLive = { lang ->
            try {
                app.repository.transcribe().openLive(lang)
            } catch (e: BrainApiException) {
                null // an older server without the socket, or no network: the dictation falls back to text at the end
            }
        },
        lang = { Locale.getDefault().language.takeIf { it.length == 2 } },
        onText = onText,
    )

    fun newRecorder() = AudioNoteRecorder(context)
    fun newAudioFile(): File = app.noteOutbox.newAudioFile()

    /** Drops an audio file that was recorded but not saved. */
    fun discardAudio(f: File?) { f?.let { scope.launch(Dispatchers.IO) { runCatching { it.delete() } } } }

    /**
     * Puts the note in the outbox and asks WorkManager to send it. [audio] is the recorded file (already inside the outbox folder).
     * [done] runs on the calling dispatcher's scope (main) with whether the phone looked online, to word «saved» honestly.
     */
    fun save(call: NoteCall, payload: NotePayload, audio: Pair<File, Long>?, done: (online: Boolean) -> Unit) {
        scope.launch(Dispatchers.IO) {
            val now = System.currentTimeMillis()
            val item = OutboxItem(
                clientId = app.noteOutbox.newClientId(),
                number = call.number, name = call.name, direction = if (call.outgoing) "out" else "in",
                startedAtMillis = call.startedAtMillis.takeIf { it > 0 } ?: call.endedAtMillis,
                durationS = audio?.second?.let { it / 1000.0 },
                mode = when (payload.mode) { NoteMode.TYPE -> "typed"; NoteMode.DICTATE -> "dictated"; NoteMode.AUDIO -> "audio" },
                outcome = payload.outcome?.code, text = payload.text, audioFile = if (payload.hasAudio) audio?.first?.name else null,
                createdAtMillis = now,
            )
            app.noteOutbox.enqueue(item)
            NoteUploadWorker.schedule(context)
            val online = online()
            kotlinx.coroutines.withContext(Dispatchers.Main) { done(online) }
        }
    }
}
