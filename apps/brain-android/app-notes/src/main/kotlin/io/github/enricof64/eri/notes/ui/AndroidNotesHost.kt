// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.notes.ui

import android.content.Context
import android.content.Intent
import android.graphics.Bitmap
import android.widget.Toast
import androidx.activity.compose.BackHandler
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.PickVisualMediaRequest
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.VerticalDivider
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.asAndroidBitmap
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalUriHandler
import androidx.compose.ui.platform.LocalView
import androidx.compose.ui.res.pluralStringResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.lifecycle.ViewModelStoreOwner
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.LocalViewModelStoreOwner
import io.github.enricof64.eri.notes.BuildConfig
import io.github.enricof64.eri.notes.NoteRequest
import io.github.enricof64.eri.notes.NoteRequests
import io.github.enricof64.eri.notes.NotesContainer
import io.github.enricof64.eri.notes.NotesPrefs
import io.github.enricof64.eri.notes.R
import io.github.enricof64.eri.notes.eri.AskEri
import io.github.enricof64.eri.notes.eri.RepositoryEriBackend
import io.github.enricof64.eri.notes.ink.InkFiles
import io.github.enricof64.eri.notes.ink.InkDoc
import io.github.enricof64.eri.notes.ink.InkRender
import io.github.enricof64.eri.notes.sync.ApiNotesRemote
import io.github.enricof64.eri.notes.wiki.androidNotesWiki
import io.github.enricof64.eri.shared.assist.voice.DictationError
import io.github.enricof64.eri.shared.assist.voice.DictationPhase
import io.github.enricof64.eri.shared.assist.voice.DictationState
import io.github.enricof64.eri.shared.nav.ChatLink
import io.github.enricof64.eri.shared.profile.Profile
import io.github.enricof64.eri.ui.account.AccountViewModel
import io.github.enricof64.eri.ui.account.WithTokenBanner
import io.github.enricof64.eri.ui.components.EriOrb
import io.github.enricof64.eri.ui.components.OrbMode
import io.github.enricof64.eri.ui.components.OrbStyle
import io.github.enricof64.eri.ui.components.rememberWithMic
import io.github.enricof64.eri.ui.theme.BrainTheme
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.filterNotNull
import kotlinx.coroutines.flow.mapNotNull
import kotlinx.coroutines.launch
import java.io.ByteArrayOutputStream
import java.util.Locale
import java.util.UUID

/**
 * ERI Note on Android: the shared [NotesApp] (`:core:notes`) with what only Android has (SPEC §623): the two panes of a tablet
 * or an unfolded foldable, the back gesture, the settings page with its notification channels, the live dictation, the drawing
 * drafts, «Ask ERI Chat», the server-pushed reminders, the widget and notification requests.
 */
@Composable
fun AndroidNotes(
    app: NotesContainer,
    profile: Profile,
    account: AccountViewModel,
    assistantName: String,
    shareRequests: StateFlow<String?>,
    onShareHandled: () -> Unit,
) {
    val pid = profile.id
    val context = LocalContext.current
    val notes = remember(pid) { app.notesFor(pid) }
    val tools = rememberAndroidNoteTools()
    val host = remember(pid, assistantName) { AndroidNotesHost(context.applicationContext, app, profile, account, assistantName) }
    val onHandled by rememberUpdatedState(onShareHandled)
    val env = remember(pid, tools, host) {
        NotesEnv(
            store = notes.store,
            sync = notes.sync,
            scope = app.scope,
            clock = { System.currentTimeMillis() / 1000 },
            newId = { UUID.randomUUID().toString() },
            // the cards say «yesterday», the settings line counts minutes at any age
            dates = AndroidNoteDates(relativeByCalendarDay = true),
            share = { title, text -> shareText(context, title, text) },
            remote = ApiNotesRemote(app.repository, pid),
            eri = RepositoryEriBackend(app.repository) { Locale.getDefault().language },
            tools = tools,
            reachability = app.reachability,
            // SPEC §185: a widget «+»/row or a notification asked for a note
            openRequests = noteRequestKeys(),
            // text shared from another app waits in `shareRequests`; it becomes a new note once
            shareDrain = { shareRequests.value?.let { text -> onHandled(); listOf(text) } ?: emptyList() },
            host = host,
            afterLocalChange = { app.afterLocalChange(pid) },
            wiki = androidNotesWiki(context.applicationContext, app, pid),
        )
    }
    NotesApp(env)
}

/** What a notification or the widget asked for, as the keys the shared app understands: `new`, `l:<local id>`, `r:<remote id>`. */
private fun noteRequestKeys(): Flow<String> = NoteRequests.pending.filterNotNull().mapNotNull {
    when (val r = NoteRequests.take()) {
        null -> null
        NoteRequest.New -> "new"
        is NoteRequest.Local -> "l:${r.localId}"
        is NoteRequest.Remote -> "r:${r.remoteId}"
    }
}

private fun shareText(context: Context, title: String, text: String) {
    val send = Intent(Intent.ACTION_SEND).setType("text/plain")
        .putExtra(Intent.EXTRA_SUBJECT, title)
        .putExtra(Intent.EXTRA_TEXT, text)
    runCatching { context.startActivity(Intent.createChooser(send, null).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)) }
}

/** The host of one profile on this phone. */
private class AndroidNotesHost(
    private val context: Context,
    private val app: NotesContainer,
    private val profile: Profile,
    private val account: AccountViewModel,
    override val assistantName: String,
) : NotesHost {
    private val notes = app.notesFor(profile.id)
    override val panes: NotesPanes = AndroidNotesPanes(context)
    override val drawerTitle: String = context.getString(R.string.app_name)
    override val drawerOrb: (@Composable () -> Unit) = { EriOrb(size = 28.dp, mode = OrbMode.IDLE, style = OrbStyle.TopBar) }
    override val androidLists: Boolean = true
    override val scopeKey: String = profile.id
    override val cacheScope: String = profile.id
    override val inkDrafts = InkFiles(context, profile.id)
    override val stylusKnown: Boolean get() = NotesPrefs.stylusSeen(context)
    override fun stylusSeen() = NotesPrefs.setStylusSeen(context)
    override val decodeImage: (ByteArray) -> ImageBitmap? = { NoteImages.decode(it)?.asImageBitmap() }
    override val toast: (String, Boolean) -> Unit = { line, long ->
        Toast.makeText(context, line, if (long) Toast.LENGTH_LONG else Toast.LENGTH_SHORT).show()
    }

    @Composable override fun viewModelStoreOwner(): ViewModelStoreOwner? = LocalViewModelStoreOwner.current

    @Composable override fun BackHandler(enabled: Boolean, onBack: () -> Unit) = androidx.activity.compose.BackHandler(enabled = enabled, onBack = onBack)

    @Composable override fun KeepScreenOn(awake: Boolean) {
        // Ticket #44: the screen must not turn off while dictating.
        val view = LocalView.current
        LaunchedEffect(view, awake) { view.keepScreenOn = awake }
        DisposableEffect(view) { onDispose { view.keepScreenOn = false } }
    }

    // The server rejected the token (401 anywhere): say so and offer the fix, instead of failing silently.
    @Composable override fun Wrap(content: @Composable () -> Unit) = WithTokenBanner(account) { content() }

    @Composable override fun ConflictNotice(count: Int, at: Long, modifier: Modifier, onDismiss: () -> Unit) {
        val state = remember { SnackbarHostState() }
        val line = pluralStringResource(R.plurals.conflicts_made, count, count)
        LaunchedEffect(at) { state.showSnackbar(line); onDismiss() }
        SnackbarHost(state, modifier.navigationBarsPadding().padding(bottom = 88.dp))
    }

    override val settingsScreen: @Composable (onBack: () -> Unit) -> Unit = { onBack ->
        val status by notes.sync.status.collectAsStateWithLifecycle()
        val online by app.reachability.onlineFlow.collectAsStateWithLifecycle()
        SettingsScreen(app, profile, account, notes.sync, status, online, onBack = onBack)
    }

    @Composable override fun eriReads(): Boolean {
        val on by NotesPrefs.eriReadsNotes(context).collectAsStateWithLifecycle()
        return on != false
    }

    @Composable override fun dictation(online: Boolean, onText: (String) -> Unit): NoteDictationUi {
        // ticket #44: the server's speech-to-text with live partials; online only
        val dictation = rememberNoteDictation(app, onText)
        val state by dictation.state.collectAsStateWithLifecycle()
        val withMic = rememberWithMic { Toast.makeText(context, R.string.mic_denied, Toast.LENGTH_LONG).show() }
        LaunchedEffect(state.error) {
            val msg = when (state.error) {
                null -> return@LaunchedEffect
                DictationError.NO_SPEECH -> context.getString(R.string.dictation_no_speech)
                DictationError.MIC -> context.getString(R.string.mic_unavailable)
                DictationError.OFFLINE -> context.getString(R.string.dictation_offline)
                DictationError.FAILED -> context.getString(R.string.dictation_failed)
            }
            Toast.makeText(context, msg, Toast.LENGTH_LONG).show()
            dictation.clearError()
        }
        val onlineNow by rememberUpdatedState(online)
        return noteDictationUi(state) {
            val recording = state.phase == DictationPhase.RECORDING
            if (recording) dictation.toggle()
            else if (!onlineNow) Toast.makeText(context, R.string.dictation_offline, Toast.LENGTH_SHORT).show()
            else withMic { dictation.toggle() }
        }
    }

    @Composable override fun askChat(): (String, String) -> Unit {
        var missing by remember { mutableStateOf(false) }
        if (missing) {
            val uri = LocalUriHandler.current
            val page = ChatLink.downloadPage(profile.serverUrl)
            AlertDialog(
                onDismissRequest = { missing = false },
                containerColor = BrainTheme.colors.s1,
                title = { Text(stringResource(R.string.chat_missing_title, BuildConfig.CHAT_APP_NAME)) },
                text = { Text(if (page != null) stringResource(R.string.chat_missing_text, page) else stringResource(R.string.chat_missing_text_no_server)) },
                confirmButton = {
                    if (page != null) TextButton(onClick = { missing = false; runCatching { uri.openUri(page) } }) { Text(stringResource(R.string.open_download)) }
                },
                dismissButton = { TextButton(onClick = { missing = false }) { Text(stringResource(R.string.cancel)) } },
            )
        }
        return remember {
            { title, text ->
                val draft = AskEri.draft(title, text, context.getString(R.string.ask_header), context.getString(R.string.ask_truncated))
                if (!AskEri.isInstalled(context, BuildConfig.CHAT_PACKAGE) || !AskEri.open(context, BuildConfig.CHAT_PACKAGE, draft)) missing = true
            }
        }
    }

    // Android delivers reminders by the server's push (SPEC §504.4), not by local notifications
    override val reminderDialog: @Composable (Long, String, Boolean, () -> Unit) -> Unit = { remoteId, title, online, onDismiss ->
        NoteReminderDialog(app, remoteId, title, online, onDismiss = onDismiss)
    }
}

/** What the dictation of Android's editor shows: the muted partial while recording, the transcribing state. */
fun noteDictationUi(state: DictationState, toggle: () -> Unit) = NoteDictationUi(
    recording = state.phase == DictationPhase.RECORDING,
    transcribing = state.phase == DictationPhase.TRANSCRIBING,
    partial = state.partial,
    toggle = toggle,
)

/**
 * Wide screens (>= 600 dp: unfolded foldable, tablet): the list (40% of the width, 320..440 dp) next to the editor, with the
 * focus mode that hides the list; a phone shows one of them at a time.
 */
internal class AndroidNotesPanes(private val context: Context) : NotesPanes {
    @Composable
    override fun Layout(
        openId: String?,
        list: @Composable (Modifier, String?) -> Unit,
        editor: @Composable (String, Modifier, Boolean, ListToggle?) -> Unit,
        empty: @Composable (Modifier) -> Unit,
        onClose: () -> Unit,
    ) {
        val listHidden by NotesPrefs.listHidden(context).collectAsStateWithLifecycle()
        BoxWithConstraints(Modifier.fillMaxSize()) {
            val wide = maxWidth >= 600.dp
            val listWidth: Dp = (maxWidth * 0.4f).coerceIn(320.dp, 440.dp)
            if (wide) {
                // Focus mode (wide only): the open note alone, full width; the choice is remembered.
                val focus = openId != null && listHidden == true
                // Back in focus mode brings the list back (instead of leaving the app).
                BackHandler(enabled = focus) { NotesPrefs.setListHidden(context, false) }
                Row(Modifier.fillMaxSize()) {
                    if (!focus) {
                        list(Modifier.width(listWidth).fillMaxHeight(), openId)
                        VerticalDivider(color = BrainTheme.colors.line)
                    }
                    if (openId != null) {
                        editor(openId, Modifier.weight(1f).fillMaxHeight(), false, ListToggle(hidden = focus) { NotesPrefs.setListHidden(context, !focus) })
                    } else empty(Modifier.weight(1f).fillMaxHeight())
                }
            } else if (openId != null) {
                BackHandler { onClose() }
                editor(openId, Modifier.fillMaxSize(), true, null)
            } else list(Modifier.fillMaxSize(), null)
        }
    }
}

/** The photo picker and the PNG of a drawing, for the shared editor. */
@Composable
private fun rememberAndroidNoteTools(): NoteTools {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    var pending by remember { mutableStateOf<((PickedImage?) -> Unit)?>(null) }
    val picker = rememberLauncherForActivityResult(ActivityResultContracts.PickVisualMedia()) { uri ->
        val done = pending
        pending = null
        if (uri == null) { done?.invoke(null); return@rememberLauncherForActivityResult }
        scope.launch {
            val picked = NoteImages.forUpload(context, uri)
            if (picked == null) Toast.makeText(context, R.string.image_unreadable, Toast.LENGTH_LONG).show()
            done?.invoke(picked?.let { (bytes, mime) -> PickedImage(bytes, mime) })
        }
    }
    return remember(picker) {
        object : NoteTools {
            override val canPickImage: Boolean = true
            override fun pickImage(onResult: (PickedImage?) -> Unit) {
                pending = onResult
                picker.launch(PickVisualMediaRequest(ActivityResultContracts.PickVisualMedia.ImageOnly))
            }
            override val ink: NoteInk = object : NoteInk {
                override fun encodePng(bitmap: ImageBitmap): ByteArray? {
                    val out = ByteArrayOutputStream()
                    return if (bitmap.asAndroidBitmap().compress(Bitmap.CompressFormat.PNG, 100, out)) out.toByteArray() else null
                }
                // the server and the web see the PNG of Android's own painter
                override fun png(doc: InkDoc, sheet: ImageBitmap): ByteArray = InkRender.png(doc)
            }
            override val language: String get() = Locale.getDefault().language
        }
    }
}
