package io.github.enricof64.eri.notes

import android.content.Context
import androidx.core.content.edit
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow

/** «Dimensione testo» in Settings: the notes' text (list cards and editor), not the rest of the UI. */
enum class TextSize(val scale: Float) { SMALL(0.9f), NORMAL(1f), LARGE(1.15f) }

/**
 * The app's own choices (Settings), on the phone: text size, and whether ERI
 * may read a note (the orb in the editor sends the note to the server's model).
 * The theme is [io.github.enricof64.eri.ui.theme.ThemeSettings] (core:designsystem).
 */
object NotesPrefs {
    private const val PREFS = "notes_ui"
    private const val KEY_SIZE = "text_size"
    private const val KEY_ERI = "eri_reads_notes"
    private const val KEY_LIST_HIDDEN = "list_hidden"
    private const val KEY_STYLUS = "stylus_seen"

    private val _size = MutableStateFlow<TextSize?>(null)
    private val _eri = MutableStateFlow<Boolean?>(null)
    private val _listHidden = MutableStateFlow<Boolean?>(null)

    private fun prefs(c: Context) = c.applicationContext.getSharedPreferences(PREFS, Context.MODE_PRIVATE)

    fun textSize(c: Context): StateFlow<TextSize?> {
        if (_size.value == null) _size.value = parseSize(prefs(c).getString(KEY_SIZE, null))
        return _size.asStateFlow()
    }

    fun setTextSize(c: Context, size: TextSize) {
        prefs(c).edit { putString(KEY_SIZE, size.name) }
        _size.value = size
    }

    /** Default on: asking is always the user's tap; off = the orb only offers ERI Chat. */
    fun eriReadsNotes(c: Context): StateFlow<Boolean?> {
        if (_eri.value == null) _eri.value = prefs(c).getBoolean(KEY_ERI, true)
        return _eri.asStateFlow()
    }

    fun setEriReadsNotes(c: Context, on: Boolean) {
        prefs(c).edit { putBoolean(KEY_ERI, on) }
        _eri.value = on
    }

    /**
     * Focus mode on a wide screen (unfolded foldable, tablet): the open note takes
     * the whole width, the list is hidden. Remembered until the user shows it again.
     */
    fun listHidden(c: Context): StateFlow<Boolean?> {
        if (_listHidden.value == null) _listHidden.value = prefs(c).getBoolean(KEY_LIST_HIDDEN, false)
        return _listHidden.asStateFlow()
    }

    fun setListHidden(c: Context, hidden: Boolean) {
        prefs(c).edit { putBoolean(KEY_LIST_HIDDEN, hidden) }
        _listHidden.value = hidden
    }

    /** A stylus (S Pen) has drawn in this app: from then on a finger or a palm does not ink by default. */
    fun stylusSeen(c: Context): Boolean = prefs(c).getBoolean(KEY_STYLUS, false)

    fun setStylusSeen(c: Context) = prefs(c).edit { putBoolean(KEY_STYLUS, true) }

    fun parseSize(raw: String?): TextSize = TextSize.entries.firstOrNull { it.name == raw } ?: TextSize.NORMAL
}
