// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.notes.ui

import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.lifecycle.ViewModelStoreOwner
import io.github.enricof64.eri.notes.data.LocalNote
import io.github.enricof64.eri.notes.ink.InkDoc

/**
 * What a host app adds on top of [NotesEnv] (SPEC §623): the two-pane layout of a tablet or an unfolded foldable, the system
 * back gesture, its own settings page, the dictation with live partials, the drawing drafts, «Ask ERI Chat», the reminder
 * dialog. Every member has the answer iOS has always had (nothing, or the shared piece), so an app that passes no host
 * gets exactly the single-pane notes it had. Android's implementation lives in `:app-notes` (`AndroidNotesHost`).
 */
interface NotesHost {
    /** The layout of the list and the editor. Null = one pane at a time, the list first (iOS). */
    val panes: NotesPanes? get() = null

    /** The name of the assistant in the editor's menu and popup (the server decides on Android); null = «ERI». */
    val assistantName: String? get() = null

    /** Name and orb at the top of the drawer; null = «ERI Note», no orb. */
    val drawerTitle: String? get() = null
    val drawerOrb: (@Composable () -> Unit)? get() = null

    /** Android's wording and edge-to-edge list: «0 minutes ago» instead of «now», content scrolling under the bars. */
    val androidLists: Boolean get() = false

    /** Key of the person's profile: a fresh screen state per profile (the open note, the view models). */
    val scopeKey: String get() = ""

    /** Prefix of the image cache keys of this profile (the same key the drawing editor writes the new picture under). */
    val cacheScope: String? get() = null

    /** The view models live here (Android: the activity's, so a fold / unfold that recreates it keeps the open note); null = per screen. */
    @Composable fun viewModelStoreOwner(): ViewModelStoreOwner? = null

    /** The system back gesture: [onBack] runs on back while [enabled]. */
    @Composable fun BackHandler(enabled: Boolean, onBack: () -> Unit) {}

    /** The screen stays on while [awake] (dictating). */
    @Composable fun KeepScreenOn(awake: Boolean) {}

    /** Wraps the content inside the drawer: the banner of a token the server rejected. */
    @Composable fun Wrap(content: @Composable () -> Unit) = content()

    /** The notice «N notes changed in two places»; [at] changes for every notice, so the same count twice shows again. */
    @Composable fun ConflictNotice(count: Int, at: Long, modifier: Modifier, onDismiss: () -> Unit) =
        ConflictNoticeBar(ConflictNotice(count, at), modifier, onDismiss)

    /** The settings page of the host, in place of the shared one (which needs [NotesEnv.settings]); null = the shared one. */
    val settingsScreen: (@Composable (onBack: () -> Unit) -> Unit)? get() = null

    /** «ERI may read the notes» when the host keeps it elsewhere than [NotesEnv.settings]; null = [NotesEnv.settings]. */
    @Composable fun eriReads(): Boolean? = null

    /** Dictation with live partials (the server's stream); null = [NoteTools] records, then transcribes. */
    @Composable fun dictation(online: Boolean, onText: (String) -> Unit): NoteDictationUi? = null

    /** A line to the person (Android: a toast; [long] = the longer one). Null = the editor's notice line. */
    val toast: ((String, Boolean) -> Unit)? get() = null

    /** Drafts of the drawing being drawn and the strokes of the saved ones; null = none kept. */
    val inkDrafts: NoteInkDrafts? get() = null

    /** A stylus was seen on this device before (a finger then no longer draws), and the call that remembers it. */
    val stylusKnown: Boolean get() = false
    fun stylusSeen() {}

    /** Bytes to bitmap for the pictures of a note (downsampled); null = the shared decoder. */
    val decodeImage: ((ByteArray) -> androidx.compose.ui.graphics.ImageBitmap?)? get() = null

    /** «Ask ERI» opens the chat app with the note (and says so when it is not installed) instead of the popup: returns the opener. */
    @Composable fun askChat(): ((title: String, text: String) -> Unit)? = null

    /** The «Remind me» dialog of a note on the server; null = the shared one over [NotesEnv.reminders]. */
    val reminderDialog: (@Composable (remoteId: Long, title: String, online: Boolean, onDismiss: () -> Unit) -> Unit)? get() = null
}

/**
 * The layout of the notes list and the open note (SPEC §623). [Layout] draws [list] and [editor] side by side, or one at a
 * time, as it sees fit; the host owns the width rules and the focus mode. [select] is what a tap in the list does.
 */
interface NotesPanes {
    @Composable
    fun Layout(
        openId: String?,
        /** The list; [selected] is drawn as the open note. */
        list: @Composable (modifier: Modifier, selected: String?) -> Unit,
        /** The editor of [id]: [showBack] when it is alone on the screen, [listToggle] when it sits next to the list. */
        editor: @Composable (id: String, modifier: Modifier, showBack: Boolean, listToggle: ListToggle?) -> Unit,
        /** What the editor's place shows while no note is open. */
        empty: @Composable (modifier: Modifier) -> Unit,
        /** Back from the open note (phone): the list again. */
        onClose: () -> Unit,
    )
}

/** What the person sees and presses while dictating (Android's live stream). */
class NoteDictationUi(
    val recording: Boolean,
    val transcribing: Boolean,
    /** What was understood so far, shown muted. */
    val partial: String,
    val toggle: () -> Unit,
)

/** Drafts of drawings and the strokes of the saved ones, on the phone (Android: files next to the app). */
interface NoteInkDrafts {
    suspend fun draft(noteLocalId: String, drawingId: String?): InkDoc?
    suspend fun saveDraft(noteLocalId: String, drawingId: String?, doc: InkDoc)
    suspend fun dropDraft(noteLocalId: String, drawingId: String?)
    suspend fun saved(drawingId: String): InkDoc?
    suspend fun keep(drawingId: String, json: String)
}

/** Whether the note has a «Remind me» item for the host's dialog: it is on the server. */
internal fun NotesHost.canRemind(note: LocalNote?): Boolean = reminderDialog != null && note?.remoteId != null
