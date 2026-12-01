// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.notes.ui

import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import io.github.enricof64.eri.shared.profile.KeyValueStorage
import io.github.enricof64.eri.ui.theme.ThemeMode

/** «Text size»: the notes' text (list cards and editor), not the rest of the UI. Same scales as Android. */
enum class NoteTextSize(val scale: Float) { SMALL(0.9f), NORMAL(1f), LARGE(1.15f) }

/** The person's choices on this phone (theme, text size), kept in [storage]; Compose state, so screens follow at once. */
class NoteSettings(private val storage: KeyValueStorage) {
    var textSize by mutableStateOf(runCatching { NoteTextSize.valueOf(storage.getString(KEY_SIZE).orEmpty()) }.getOrDefault(NoteTextSize.NORMAL))
        private set
    var theme by mutableStateOf(runCatching { ThemeMode.valueOf(storage.getString(KEY_THEME).orEmpty()) }.getOrDefault(ThemeMode.SYSTEM))
        private set

    /** «ERI»: may ERI read a note to answer (the orb's «Ask ERI»)? On by default, like Android. Not synced with the web setting on iOS. */
    var eriReads by mutableStateOf(storage.getString(KEY_ERI) != "false")
        private set

    fun chooseEriReads(v: Boolean) { eriReads = v; storage.putString(KEY_ERI, v.toString()) }
    fun chooseTextSize(v: NoteTextSize) { textSize = v; storage.putString(KEY_SIZE, v.name) }
    fun chooseTheme(v: ThemeMode) { theme = v; storage.putString(KEY_THEME, v.name) }

    private companion object {
        const val KEY_SIZE = "notes_text_size"
        const val KEY_ERI = "notes_eri_reads"
        const val KEY_THEME = "notes_theme"
    }
}
