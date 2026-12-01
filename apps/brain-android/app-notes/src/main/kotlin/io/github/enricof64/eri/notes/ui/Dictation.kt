// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.notes.ui

import android.content.Context
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.ui.platform.LocalContext
import io.github.enricof64.eri.assist.voice.ServerDictation
import io.github.enricof64.eri.notes.NotesContainer
import io.github.enricof64.eri.shared.net.BrainApiException
import java.util.Locale

/**
 * Ticket #44: dictation into a note's body with the server's speech-to-text,
 * built on the shared [ServerDictation] (the same streamed session as ERI
 * Chat's composer, SPEC §91, and ERI Task's orb, SPEC 445): partials while it
 * is spoken. A live socket (`/v1/app/transcribe/ws`) carries them;
 * `/v1/notes/transcribe` (POST, the note-specific endpoint) is the fallback.
 * Online only (never add a cloud service for this: both endpoints exist).
 */
fun noteDictation(context: Context, app: NotesContainer, onText: (String) -> Unit) = ServerDictation(
    context = context,
    online = { app.reachability.online() },
    transcribeWav = { wav, lang -> app.repository.notes().transcribe(wav, "audio/wav", lang) },
    openLive = { lang ->
        try {
            app.repository.transcribe().openLive(lang)
        } catch (e: BrainApiException) {
            null // an older server without the socket, or no network: falls back without partials
        }
    },
    lang = { Locale.getDefault().language.takeIf { it.length == 2 } },
    onText = onText,
)

/** Dictation for one editor: lives as long as it, ends when it leaves the screen. */
@Composable
fun rememberNoteDictation(app: NotesContainer, onText: (String) -> Unit): ServerDictation {
    val context = LocalContext.current
    val latest by rememberUpdatedState(onText)
    val d = remember { noteDictation(context, app) { t -> latest(t) } }
    DisposableEffect(d) { onDispose { d.close() } }
    return d
}
