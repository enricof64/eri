package io.github.enricof64.eri.notes

import android.content.Context
import androidx.core.content.edit
import io.github.enricof64.eri.appsettings.AppSettingsBinding
import io.github.enricof64.eri.shared.appsettings.AppSettingsFields as F
import io.github.enricof64.eri.shared.appsettings.AppSettingsValues
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow

/** «Dimensione testo» in Settings: the notes' text (list cards and editor), not the rest of the UI. */
enum class TextSize(val scale: Float) { SMALL(0.9f), NORMAL(1f), LARGE(1.15f) }

/**
 * The app's own choices (Settings): text size, whether ERI may read a note (the orb
 * in the editor sends the note to the server's model) and the hidden list. They are
 * the person's choice, on the server since SPEC brain-assist §182.5 (`notes_text_size`,
 * `notes_eri_reads`, `notes_list_hidden`, edited on the web too): here is the copy valid
 * offline; a change made here calls [onUserChange], the server's values come in through
 * [Binding] without it.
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

    /** Set by NotesApplication (the settings sync): a change made here, by field. */
    @Volatile var onUserChange: ((String) -> Unit)? = null

    private fun prefs(c: Context) = c.applicationContext.getSharedPreferences(PREFS, Context.MODE_PRIVATE)

    fun textSize(c: Context): StateFlow<TextSize?> {
        if (_size.value == null) _size.value = parseSize(prefs(c).getString(KEY_SIZE, null))
        return _size.asStateFlow()
    }

    fun setTextSize(c: Context, size: TextSize) {
        prefs(c).edit { putString(KEY_SIZE, size.name) }
        _size.value = size
        onUserChange?.invoke(F.NOTES_TEXT_SIZE)
    }

    /** Default on: asking is always the user's tap; off = the orb only offers ERI Chat. */
    fun eriReadsNotes(c: Context): StateFlow<Boolean?> {
        if (_eri.value == null) _eri.value = prefs(c).getBoolean(KEY_ERI, true)
        return _eri.asStateFlow()
    }

    fun setEriReadsNotes(c: Context, on: Boolean) {
        prefs(c).edit { putBoolean(KEY_ERI, on) }
        _eri.value = on
        onUserChange?.invoke(F.NOTES_ERI_READS)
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
        onUserChange?.invoke(F.NOTES_LIST_HIDDEN)
    }

    /** A stylus (S Pen) has drawn in this app: from then on a finger or a palm does not ink by default. */
    fun stylusSeen(c: Context): Boolean = prefs(c).getBoolean(KEY_STYLUS, false)

    fun setStylusSeen(c: Context) = prefs(c).edit { putBoolean(KEY_STYLUS, true) }

    fun parseSize(raw: String?): TextSize = TextSize.entries.firstOrNull { it.name == raw } ?: TextSize.NORMAL

    /** The mirror of these preferences with the server's fields (wire values: lowercase names). */
    class Binding(context: Context) : AppSettingsBinding {
        private val app = context.applicationContext

        override fun local(into: AppSettingsValues) = into.copy(
            notesTextSize = (textSize(app).value ?: TextSize.NORMAL).name.lowercase(),
            notesEriReads = eriReadsNotes(app).value ?: true,
            notesListHidden = listHidden(app).value ?: false,
        )

        override fun localSet() = buildSet {
            val p = prefs(app)
            if (p.contains(KEY_SIZE)) add(F.NOTES_TEXT_SIZE)
            if (p.contains(KEY_ERI)) add(F.NOTES_ERI_READS)
            if (p.contains(KEY_LIST_HIDDEN)) add(F.NOTES_LIST_HIDDEN)
        }

        override fun apply(v: AppSettingsValues) {
            val p = prefs(app)
            v.notesTextSize?.let { w -> TextSize.entries.firstOrNull { it.name.equals(w, ignoreCase = true) } }?.let { size ->
                p.edit { putString(KEY_SIZE, size.name) }
                _size.value = size
            }
            v.notesEriReads?.let { on -> p.edit { putBoolean(KEY_ERI, on) }; _eri.value = on }
            v.notesListHidden?.let { h -> p.edit { putBoolean(KEY_LIST_HIDDEN, h) }; _listHidden.value = h }
        }
    }
}
