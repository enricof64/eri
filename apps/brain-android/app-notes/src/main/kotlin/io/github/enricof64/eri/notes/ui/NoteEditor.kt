package io.github.enricof64.eri.notes.ui

import android.content.Intent
import android.widget.Toast
import androidx.activity.compose.BackHandler
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.PickVisualMediaRequest
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.automirrored.rounded.FormatListBulleted
import androidx.compose.material.icons.outlined.Folder
import androidx.compose.material.icons.rounded.Alarm
import androidx.compose.material.icons.rounded.AutoAwesome
import androidx.compose.material.icons.rounded.CheckBox
import androidx.compose.material.icons.rounded.CloseFullscreen
import androidx.compose.material.icons.rounded.OpenInFull
import androidx.compose.material.icons.rounded.CheckCircle
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.Delete
import androidx.compose.material.icons.rounded.DoneAll
import androidx.compose.material.icons.rounded.DriveFileMove
import androidx.compose.material.icons.rounded.Edit
import androidx.compose.material.icons.rounded.Code
import androidx.compose.material.icons.rounded.FormatBold
import androidx.compose.material.icons.rounded.FormatClear
import androidx.compose.material.icons.rounded.Image
import androidx.compose.material.icons.rounded.LooksOne
import androidx.compose.material.icons.rounded.LooksTwo
import androidx.compose.material.icons.rounded.Looks3
import androidx.compose.material.icons.rounded.Title
import androidx.compose.material.icons.rounded.Mic
import androidx.compose.material.icons.rounded.MoreVert
import androidx.compose.material.icons.rounded.Share
import androidx.compose.material.icons.rounded.Star
import androidx.compose.material.icons.rounded.StarBorder
import androidx.compose.material.icons.rounded.Stop
import androidx.compose.material.icons.rounded.Visibility
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.shadow
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalResources
import androidx.compose.ui.platform.LocalView
import androidx.compose.ui.platform.LocalUriHandler
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.style.TextDecoration
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.lifecycle.compose.LifecycleStartEffect
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import io.github.enricof64.eri.notes.BuildConfig
import io.github.enricof64.eri.notes.NotesContainer
import io.github.enricof64.eri.notes.NotesPrefs
import io.github.enricof64.eri.notes.R
import io.github.enricof64.eri.notes.data.LocalNote
import io.github.enricof64.eri.notes.eri.AskEri
import io.github.enricof64.eri.notes.eri.EriState
import io.github.enricof64.eri.notes.eri.NoteEri
import io.github.enricof64.eri.notes.eri.RepositoryEriBackend
import io.github.enricof64.eri.notes.sync.SyncStatus
import io.github.enricof64.eri.shared.assist.voice.DictationError
import io.github.enricof64.eri.shared.assist.voice.DictationPhase
import io.github.enricof64.eri.shared.assist.voice.DictationState
import io.github.enricof64.eri.shared.nav.ChatLink
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.profile.Profile
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.components.BrainChip
import io.github.enricof64.eri.ui.components.EriOrb
import io.github.enricof64.eri.ui.components.rememberWithMic
import io.github.enricof64.eri.ui.components.MarkdownText
import io.github.enricof64.eri.ui.components.OrbMode
import io.github.enricof64.eri.ui.components.OrbStyle
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import androidx.compose.ui.graphics.asImageBitmap
import io.github.enricof64.eri.notes.ink.InkDoc
import io.github.enricof64.eri.notes.ink.InkFiles
import io.github.enricof64.eri.notes.ink.InkPaths
import io.github.enricof64.eri.notes.ink.InkRender
import androidx.compose.material.icons.rounded.Draw
import java.util.Locale

/** What the editor's format pill and ERI popup are doing (also drawn by the debug gallery). */
data class EditorChrome(
    val recording: Boolean = false,
    val transcribing: Boolean = false,
    val uploading: Boolean = false,
    /** Ticket #44: what was understood so far while recording (tentative, shown muted). */
    val partial: String = "",
    /** «Chiedi a ERI» may send the note to the server (Settings → ERI). */
    val eriEnabled: Boolean = true,
)

/**
 * Ticket #44: the dictation session's state as the editor's chrome shows it.
 * Pure (no Compose) so it is unit-testable: [EditorChrome.recording] is what
 * drives both the pill's stop icon and `View.keepScreenOn` (the screen must
 * not turn off while [recording] is true), and [EditorChrome.partial] is the
 * tentative text shown live instead of the static "listening" label.
 */
fun editorChromeForDictation(state: DictationState, uploading: Boolean, eriEnabled: Boolean): EditorChrome = EditorChrome(
    recording = state.phase == DictationPhase.RECORDING,
    transcribing = state.phase == DictationPhase.TRANSCRIBING,
    uploading = uploading,
    partial = state.partial,
    eriEnabled = eriEnabled,
)

@Composable
fun NoteEditorPane(
    app: NotesContainer,
    profile: Profile,
    localId: String,
    status: SyncStatus,
    online: Boolean,
    assistantName: String,
    folders: List<String>,
    showBack: Boolean,
    onClose: () -> Unit,
    modifier: Modifier = Modifier,
    listToggle: ListToggle? = null,
) {
    val context = LocalContext.current
    val localRes = LocalResources.current
    val notes = remember(profile.id) { app.notesFor(profile.id) }
    val vm = viewModel(key = "editor-${profile.id}-$localId") {
        EditorViewModel(notes.store, localId, { app.afterLocalChange(profile.id) }, { System.currentTimeMillis() / 1000 }, app.scope)
    }
    val st by vm.state.collectAsStateWithLifecycle()
    val n = st.note
    // Leaving the note (back, another note) saves it; leaving the app too.
    DisposableEffect(vm) { onDispose { vm.close() } }
    LifecycleStartEffect(vm) { onStopOrDispose { vm.flush() } }
    LaunchedEffect(st.gone) { if (st.gone) onClose() }

    // The fields own the text while typing; the view model's text replaces it only when it
    // changed for another reason (load, server, checkbox, dictation): see EditorState.externalRev.
    val text = rememberNoteTextState(localId, st.text) { vm.onText(it) }
    LaunchedEffect(st.externalRev) { if (st.note != null) text.external(st.text) }

    var confirmDelete by remember { mutableStateOf(false) }
    var reminderDialog by remember { mutableStateOf(false) }
    var folderDialog by remember { mutableStateOf(false) }
    var chatMissing by remember { mutableStateOf(false) }
    val untitled = stringResource(R.string.untitled)
    val scope = rememberCoroutineScope()
    val eriOn by NotesPrefs.eriReadsNotes(context).collectAsStateWithLifecycle()

    // ── dictation (server STT, online only; SPEC §91 live partials, ticket #44) ─
    val dictation = rememberNoteDictation(app) { said -> if (said.isNotBlank()) text.insertLines(listOf(said)) }
    val dictationState by dictation.state.collectAsStateWithLifecycle()
    val withMic = rememberWithMic { Toast.makeText(context, R.string.mic_denied, Toast.LENGTH_LONG).show() }
    LaunchedEffect(dictationState.error) {
        val msg = when (dictationState.error) {
            null -> return@LaunchedEffect
            DictationError.NO_SPEECH -> localRes.getString(R.string.dictation_no_speech)
            DictationError.MIC -> localRes.getString(R.string.mic_unavailable)
            DictationError.OFFLINE -> localRes.getString(R.string.dictation_offline)
            DictationError.FAILED -> localRes.getString(R.string.dictation_failed)
        }
        Toast.makeText(context, msg, Toast.LENGTH_LONG).show()
        dictation.clearError()
    }
    fun toggleDictation() {
        val recording = dictationState.phase == DictationPhase.RECORDING
        if (recording) dictation.toggle()
        else if (!online) Toast.makeText(context, R.string.dictation_offline, Toast.LENGTH_SHORT).show()
        else withMic { dictation.toggle() }
    }

    // ── images (stored next to the note on Nextcloud, SPEC §24.6) ──────────
    var uploading by remember { mutableStateOf(false) }
    val pickImage = rememberLauncherForActivityResult(ActivityResultContracts.PickVisualMedia()) { uri ->
        if (uri == null) return@rememberLauncherForActivityResult
        uploading = true
        scope.launch {
            try {
                val (bytes, mime) = NoteImages.forUpload(context, uri)
                    ?: return@launch Toast.makeText(context, R.string.image_unreadable, Toast.LENGTH_LONG).show()
                // the image lives next to the note on the server: a new note is sent first
                var remote = notes.store.get(localId)?.remoteId
                if (remote == null) {
                    vm.flush()
                    notes.sync.syncNow(force = true)
                    remote = notes.store.get(localId)?.remoteId
                }
                if (remote == null) return@launch Toast.makeText(context, R.string.image_needs_sync, Toast.LENGTH_LONG).show()
                val img = app.repository.notes().addImage(remote, bytes, mime)
                text.insertLines(listOf(img.markdown))
            } catch (e: BrainApiException) {
                Toast.makeText(context, localRes.getString(R.string.image_failed, e.message), Toast.LENGTH_LONG).show()
            } finally {
                uploading = false
            }
        }
    }
    fun addImage() {
        if (!online) Toast.makeText(context, R.string.image_offline, Toast.LENGTH_SHORT).show()
        else pickImage.launch(PickVisualMediaRequest(ActivityResultContracts.PickVisualMedia.ImageOnly))
    }

    // ── drawings (SPEC §24.7): PNG + strokes next to the note ───────────────
    val ink = remember(profile.id) { InkFiles(context.applicationContext, profile.id) }
    var drawing by remember(localId) { mutableStateOf<DrawingSession?>(null) }
    var drawingSaving by remember { mutableStateOf(false) }
    fun openDrawing(path: String?) {
        scope.launch {
            val id = path?.let { InkPaths.id(it) }
            val draft = ink.draft(localId, id)
            if (path == null) {
                drawing = DrawingSession(null, draft ?: InkDoc())
                return@launch
            }
            // an edited drawing: the draft of an unsaved edit, else its strokes (on the phone, else the server's)
            val doc = draft ?: id?.let { ink.saved(it) } ?: run {
                val remote = notes.store.get(localId)?.remoteId
                if (remote == null || !online) null
                else runCatching { InkDoc.parse(app.repository.notes().drawing(remote, path)) }.getOrNull()
            }
            if (doc == null) Toast.makeText(context, R.string.drawing_unavailable, Toast.LENGTH_LONG).show()
            else drawing = DrawingSession(path, doc)
        }
    }
    fun saveDrawing(session: DrawingSession, doc: InkDoc) {
        val oldId = session.path?.let { InkPaths.id(it) }
        if (doc.strokes.isEmpty() && session.path == null) {
            // nothing drawn: nothing to save
            scope.launch { ink.dropDraft(localId, null) }
            drawing = null
            return
        }
        if (!online) {
            Toast.makeText(context, R.string.drawing_offline, Toast.LENGTH_LONG).show()
            return
        }
        drawingSaving = true
        scope.launch {
            try {
                val png = withContext(Dispatchers.Default) { InkRender.png(doc) }
                // the drawing lives next to the note on the server: a new note is sent first
                var remote = notes.store.get(localId)?.remoteId
                if (remote == null) {
                    vm.flush()
                    notes.sync.syncNow(force = true)
                    remote = notes.store.get(localId)?.remoteId
                }
                if (remote == null) {
                    Toast.makeText(context, R.string.drawing_needs_sync, Toast.LENGTH_LONG).show()
                    return@launch
                }
                val json = doc.toJson()
                val saved = app.repository.notes().saveDrawing(remote, png, json)
                InkPaths.id(saved.path)?.let { ink.keep(it, json) }
                withContext(Dispatchers.Default) { NoteImages.decode(png)?.asImageBitmap() }
                    ?.let { NoteImages.put("${profile.id}:$remote:${saved.path}", it) }
                val swapped = session.path != null && text.replaceImage(session.path, saved.markdown)
                if (!swapped) text.insertLines(listOf(saved.markdown))
                ink.dropDraft(localId, oldId)
                drawing = null
            } catch (e: BrainApiException) {
                Toast.makeText(context, localRes.getString(R.string.drawing_failed, e.message), Toast.LENGTH_LONG).show()
            } finally {
                drawingSaving = false
            }
        }
    }
    drawing?.let { session ->
        val oldId = session.path?.let { InkPaths.id(it) }
        DrawingScreen(
            initial = session.doc,
            stylusKnown = remember { NotesPrefs.stylusSeen(context) },
            saving = drawingSaving,
            onStylusSeen = { NotesPrefs.setStylusSeen(context) },
            onChange = { doc -> scope.launch { ink.saveDraft(localId, oldId, doc) } },
            onDone = { doc -> saveDrawing(session, doc) },
            onDiscard = { scope.launch { ink.dropDraft(localId, oldId) }; drawing = null },
            modifier = modifier,
            backHandler = { onBack -> BackHandler(onBack = onBack) },
        )
        return
    }

    // ── ERI ─────────────────────────────────────────────────────────────────
    val eri = remember(localId) {
        NoteEri(
            scope = scope,
            backend = RepositoryEriBackend(app.repository) { Locale.getDefault().language },
            note = { (vm.state.value.note?.title?.ifBlank { untitled } ?: untitled) to text.content },
            taskDescription = { t -> localRes.getString(R.string.eri_task_from, t) },
            memoryText = { t, b -> localRes.getString(R.string.eri_memory_text, t, b) },
        )
    }
    val eriState by eri.state.collectAsStateWithLifecycle()

    fun askChat() {
        val note = n ?: return
        val draft = AskEri.draft(note.title.ifBlank { untitled }, text.content,
            localRes.getString(R.string.ask_header), localRes.getString(R.string.ask_truncated))
        if (!AskEri.isInstalled(context, BuildConfig.CHAT_PACKAGE) || !AskEri.open(context, BuildConfig.CHAT_PACKAGE, draft)) chatMissing = true
    }

    fun share() {
        val note = n ?: return
        val send = Intent(Intent.ACTION_SEND).setType("text/plain")
            .putExtra(Intent.EXTRA_SUBJECT, note.title.ifBlank { untitled })
            .putExtra(Intent.EXTRA_TEXT, text.content)
        runCatching { context.startActivity(Intent.createChooser(send, null).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)) }
    }

    NoteEditorContent(
        note = n,
        text = text,
        save = st.save,
        status = status,
        preview = st.preview,
        chrome = editorChromeForDictation(dictationState, uploading, eriOn != false),
        eri = eriState,
        assistantName = assistantName,
        showBack = showBack,
        listToggle = listToggle,
        onBack = onClose,
        onStar = vm::toggleFavorite,
        onShare = ::share,
        onTogglePreview = vm::togglePreview,
        onMoveFolder = { folderDialog = true },
        onAskChat = ::askChat,
        onDelete = { confirmDelete = true },
        onResolveConflict = vm::resolveConflict,
        onImage = ::addImage,
        onDraw = { openDrawing(null) },
        onRemind = n?.remoteId?.let { { reminderDialog = true } },
        onMic = ::toggleDictation,
        onOrb = { if (eriOn == false) eri.show() else eri.open() },
        eriActions = EriActions(
            summarize = eri::summarize,
            tasks = eri::proposeTasks,
            remember = eri::remember,
            toggleTask = eri::toggleTask,
            createTasks = eri::createTasks,
            addSummary = {
                eriState.summary?.let { s ->
                    text.insertLines(listOf("", localRes.getString(R.string.eri_summary_heading)) + s.lines())
                    eri.summaryAdded()
                }
            },
            retry = eri::retry,
            close = eri::close,
        ),
        image = { img, remove ->
            val remote = n?.remoteId
            val local = !img.path.contains("://") && remote != null
            NoteImageBlock(
                img,
                cacheKey = if (local) "${profile.id}:$remote:${img.path}" else null,
                load = if (local) ({ app.repository.notes().image(remote!!, android.net.Uri.decode(img.path)) }) else null,
                onRemove = remove,
                // a drawing of this note opens in the drawing editor (edit mode only: remove != null)
                onOpen = if (local && remove != null && InkPaths.isDrawing(img.path)) ({ openDrawing(img.path) }) else null,
            )
        },
        modifier = modifier,
    )

    val remindRemote = n?.remoteId
    if (reminderDialog && n != null && remindRemote != null) {
        NoteReminderDialog(app, remindRemote, n.title.ifBlank { untitled }, online, onDismiss = { reminderDialog = false })
    }

    if (confirmDelete) {
        AlertDialog(
            onDismissRequest = { confirmDelete = false },
            containerColor = BrainTheme.colors.s1,
            title = { Text(stringResource(R.string.delete_note)) },
            text = { Text(stringResource(R.string.delete_note_text, n?.title?.ifBlank { untitled } ?: untitled)) },
            confirmButton = {
                TextButton(onClick = { confirmDelete = false; vm.delete(); onClose() }) {
                    Text(stringResource(R.string.delete), color = BrainTheme.colors.rose)
                }
            },
            dismissButton = { TextButton(onClick = { confirmDelete = false }) { Text(stringResource(R.string.cancel), color = BrainTheme.colors.t2) } },
        )
    }
    if (folderDialog) {
        FolderDialog(
            title = stringResource(R.string.move_folder),
            initial = n?.category.orEmpty(),
            folders = folders,
            confirm = stringResource(R.string.save),
            onDismiss = { folderDialog = false },
            onSave = { folderDialog = false; vm.setCategory(it) },
        )
    }
    if (chatMissing) {
        val uri = LocalUriHandler.current
        val page = ChatLink.downloadPage(profile.serverUrl)
        AlertDialog(
            onDismissRequest = { chatMissing = false },
            containerColor = BrainTheme.colors.s1,
            title = { Text(stringResource(R.string.chat_missing_title, BuildConfig.CHAT_APP_NAME)) },
            text = { Text(if (page != null) stringResource(R.string.chat_missing_text, page) else stringResource(R.string.chat_missing_text_no_server)) },
            confirmButton = {
                if (page != null) TextButton(onClick = { chatMissing = false; runCatching { uri.openUri(page) } }) { Text(stringResource(R.string.open_download)) }
            },
            dismissButton = { TextButton(onClick = { chatMissing = false }) { Text(stringResource(R.string.cancel)) } },
        )
    }
}

/** The editor's widest text column (and format pill): ~80 characters of body text. */
internal val ReadingWidth = 760.dp

/** The drawing being edited: [path] = its PNG in the note (null = a new one), [doc] = its strokes. */
class DrawingSession(val path: String?, val doc: InkDoc)

/** Wide screens: hide / show the notes list next to the editor (focus mode). */
class ListToggle(val hidden: Boolean, val toggle: () -> Unit)

/** The ERI popup's buttons. */
class EriActions(
    val summarize: () -> Unit = {},
    val tasks: () -> Unit = {},
    val remember: () -> Unit = {},
    val toggleTask: (Int) -> Unit = {},
    val createTasks: () -> Unit = {},
    val addSummary: () -> Unit = {},
    val retry: () -> Unit = {},
    val close: () -> Unit = {},
)

/**
 * The editor (redesign v1): back · star · share · more; folder chip + date;
 * title 600 28; body with checklists and images; the format pill with the
 * 44 dp orb; the «Chiedi a ERI» popup above it.
 */
@Composable
internal fun NoteEditorContent(
    note: LocalNote?,
    text: NoteTextState,
    save: SaveState,
    status: SyncStatus,
    preview: Boolean,
    chrome: EditorChrome,
    eri: EriState,
    assistantName: String,
    showBack: Boolean,
    listToggle: ListToggle?,
    onBack: () -> Unit,
    onStar: () -> Unit,
    onShare: () -> Unit,
    onTogglePreview: () -> Unit,
    onMoveFolder: () -> Unit,
    onAskChat: () -> Unit,
    onDelete: () -> Unit,
    onResolveConflict: () -> Unit,
    onImage: () -> Unit,
    onMic: () -> Unit,
    onOrb: () -> Unit,
    eriActions: EriActions,
    onDraw: () -> Unit = {},
    image: @Composable (NoteDoc.Image, (() -> Unit)?) -> Unit,
    modifier: Modifier = Modifier,
    nowSeconds: Long = System.currentTimeMillis() / 1000,
    /** SPEC brain-assist §188.2 «Ricordamelo»: null when the note is not on the server yet. */
    onRemind: (() -> Unit)? = null,
) {
    val c = BrainTheme.colors
    val readOnly = note?.readonly == true
    var menu by remember { mutableStateOf(false) }
    BackHandler(enabled = eri.open) { eriActions.close() }

    // Ticket #44: the screen must not turn off while dictating.
    val view = LocalView.current
    LaunchedEffect(view, chrome.recording) { view.keepScreenOn = chrome.recording }
    DisposableEffect(view) { onDispose { view.keepScreenOn = false } }

    // The orb: thinks while ERI works, speaks for a moment when an answer arrives.
    var speaking by remember { mutableStateOf(false) }
    LaunchedEffect(eri.answers) {
        if (eri.answers > 0) {
            speaking = true
            delay(2400)
            speaking = false
        }
    }
    val orbMode = when {
        eri.busy -> OrbMode.THINKING
        eri.failure != null -> OrbMode.ERROR
        speaking -> OrbMode.SPEAKING
        else -> OrbMode.IDLE
    }

    Box(modifier.background(c.bg).statusBarsPadding()) {
        // imePadding: with edge-to-edge the window is not resized for the keyboard, so the
        // scrolling area must end above it, or the text it believes visible is under the keys.
        Column(Modifier.fillMaxSize().imePadding()) {
            // top bar
            Row(Modifier.fillMaxWidth().height(56.dp).padding(horizontal = 8.dp), verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(2.dp)) {
                if (showBack) TopIcon(Icons.AutoMirrored.Rounded.ArrowBack, stringResource(R.string.back), onClick = onBack)
                if (listToggle != null) {
                    TopIcon(if (listToggle.hidden) Icons.Rounded.CloseFullscreen else Icons.Rounded.OpenInFull,
                        stringResource(if (listToggle.hidden) R.string.list_show else R.string.list_hide), onClick = listToggle.toggle)
                }
                Spacer(Modifier.weight(1f))
                if (note != null && !readOnly) {
                    TopIcon(if (note.favorite) Icons.Rounded.Star else Icons.Rounded.StarBorder,
                        stringResource(if (note.favorite) R.string.favorite_remove else R.string.favorite_add),
                        tint = if (note.favorite) c.amber else c.t1, onClick = onStar)
                }
                TopIcon(Icons.Rounded.Share, stringResource(R.string.share), onClick = onShare)
                Box {
                    TopIcon(Icons.Rounded.MoreVert, stringResource(R.string.more), onClick = { menu = true })
                    DropdownMenu(expanded = menu, onDismissRequest = { menu = false }, containerColor = c.s1) {
                        DropdownMenuItem(text = { Text(stringResource(if (preview) R.string.edit else R.string.preview)) },
                            leadingIcon = { Icon(if (preview) Icons.Rounded.Edit else Icons.Rounded.Visibility, null) },
                            onClick = { menu = false; onTogglePreview() })
                        DropdownMenuItem(text = { Text(stringResource(R.string.ask_eri, assistantName)) },
                            leadingIcon = { Icon(Icons.Rounded.AutoAwesome, null) },
                            onClick = { menu = false; onAskChat() })
                        if (note != null && onRemind != null) {
                            DropdownMenuItem(text = { Text(stringResource(R.string.remind_me)) },
                                leadingIcon = { Icon(Icons.Rounded.Alarm, null) },
                                onClick = { menu = false; onRemind() })
                        }
                        if (note != null && !readOnly) {
                            DropdownMenuItem(text = { Text(stringResource(R.string.move_folder)) },
                                leadingIcon = { Icon(Icons.Rounded.DriveFileMove, null) },
                                onClick = { menu = false; onMoveFolder() })
                            DropdownMenuItem(text = { Text(stringResource(R.string.delete_note)) },
                                leadingIcon = { Icon(Icons.Rounded.Delete, null) },
                                onClick = { menu = false; onDelete() })
                        }
                    }
                }
            }
            Box(Modifier.weight(1f).fillMaxWidth().verticalScroll(rememberScrollState()), contentAlignment = Alignment.TopCenter) {
            // a readable line length when the note has the whole unfolded screen (focus mode)
            Column(
                Modifier.widthIn(max = ReadingWidth).fillMaxWidth()
                    .padding(start = 22.dp, end = 22.dp, top = 4.dp, bottom = 120.dp),
                verticalArrangement = Arrangement.spacedBy(14.dp),
            ) {
                if (note?.conflict == true) ConflictBanner(onResolve = onResolveConflict)
                if (note != null) MetaRow(note, save, status, nowSeconds, readOnly, onMoveFolder)
                if (preview || readOnly) {
                    NoteTitleField(text, readOnly = true, placeholder = stringResource(R.string.title_hint))
                    Preview(text.parts.body, enabled = !readOnly, onToggle = { i -> text.toggleCheck(i) }, image = image)
                } else {
                    NoteTitleField(text, readOnly = false, placeholder = stringResource(R.string.title_hint))
                    NoteBodyBlocks(text, readOnly = false, placeholder = stringResource(R.string.editor_hint), image = image)
                }
            }
            }
        }
        Column(Modifier.align(Alignment.BottomCenter).widthIn(max = ReadingWidth).fillMaxWidth().navigationBarsPadding().imePadding()) {
            if (eri.open) {
                EriPopup(eri, orbMode, assistantName, chrome.eriEnabled, eriActions, onAskChat,
                    Modifier.padding(start = 14.dp, end = 14.dp, bottom = 10.dp))
            }
            val hint = when {
                // Ticket #44: what was understood so far, live, instead of the static "listening" label.
                chrome.recording -> chrome.partial.ifBlank { stringResource(R.string.dictating) }
                chrome.transcribing -> stringResource(R.string.transcribing)
                chrome.uploading -> stringResource(R.string.image_uploading)
                else -> null
            }
            if (hint != null) {
                Row(Modifier.padding(start = 26.dp, end = 26.dp, bottom = 6.dp), verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    if (!chrome.recording) CircularProgressIndicator(Modifier.size(12.dp), color = c.t3, strokeWidth = 1.5.dp)
                    Text(hint, style = BrainType.mono.copy(fontSize = 11.5.sp), color = c.t3,
                        maxLines = if (chrome.recording) 2 else 1, overflow = TextOverflow.Ellipsis)
                }
            }
            FormatPill(
                tools = !readOnly && !preview,
                recording = chrome.recording,
                busy = chrome.transcribing || chrome.uploading,
                orbMode = orbMode,
                onBold = text::bold,
                onBullet = text::bullet,
                onCheck = text::checklist,
                onImage = onImage,
                onDraw = onDraw,
                onMic = onMic,
                onOrb = onOrb,
                onHeading = text::heading,
                onCodeInline = text::code,
                onCodeBlock = text::codeBlock,
                modifier = Modifier.padding(start = 12.dp, end = 12.dp, bottom = 16.dp),
            )
        }
    }
}

@Composable
private fun TopIcon(icon: ImageVector, label: String, tint: Color = BrainTheme.colors.t1, onClick: () -> Unit) {
    IconButton(onClick = onClick, modifier = Modifier.size(44.dp)) { Icon(icon, label, tint = tint, modifier = Modifier.size(22.dp)) }
}

/** Folder chip (outline, tap = move) + date (Mono) + the autosave state. */
@Composable
private fun MetaRow(n: LocalNote, save: SaveState, status: SyncStatus, nowSeconds: Long, readOnly: Boolean, onFolder: () -> Unit) {
    val c = BrainTheme.colors
    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        Row(
            Modifier.height(26.dp).clip(CircleShape).border(1.dp, c.line2, CircleShape)
                .clickable(enabled = !readOnly, role = Role.Button, onClick = onFolder).padding(horizontal = 10.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(4.dp),
        ) {
            Icon(Icons.Outlined.Folder, null, tint = c.t2, modifier = Modifier.size(15.dp))
            Text(n.category.ifEmpty { stringResource(R.string.no_folder) }, style = BrainType.label.copy(fontSize = 12.sp), color = c.t2,
                maxLines = 1, overflow = TextOverflow.Ellipsis)
        }
        Text(cardDate(n.modified, nowSeconds), style = BrainType.mono.copy(fontSize = 11.5.sp), color = c.t3, maxLines = 1)
        Spacer(Modifier.weight(1f))
        Text(saveLabel(n, save, status), style = BrainType.mono.copy(fontSize = 11.sp), color = c.t3, maxLines = 1)
    }
}

@Composable
private fun saveLabel(n: LocalNote, save: SaveState, status: SyncStatus): String = when {
    n.readonly -> stringResource(R.string.read_only)
    save == SaveState.EDITING -> stringResource(R.string.save_editing)
    save == SaveState.PENDING && status.running -> stringResource(R.string.syncing)
    save == SaveState.PENDING -> stringResource(R.string.save_pending)
    else -> stringResource(R.string.save_synced)
}

/** Pill 56 (s1, line2 border, soft shadow): bold, bullet list, checkbox, image, mic + the 44 dp orb. */
@Composable
internal fun FormatPill(
    tools: Boolean,
    recording: Boolean,
    busy: Boolean,
    orbMode: OrbMode,
    onBold: () -> Unit,
    onBullet: () -> Unit,
    onCheck: () -> Unit,
    onImage: () -> Unit,
    onMic: () -> Unit,
    onOrb: () -> Unit,
    modifier: Modifier = Modifier,
    onDraw: () -> Unit = {},
    // Ticket #47: headings (1-3, 0 = Normale) and code, behind one "text format" menu (the pill has no
    // room for six more icons).
    onHeading: (Int) -> Unit = {},
    onCodeInline: () -> Unit = {},
    onCodeBlock: () -> Unit = {},
) {
    val c = BrainTheme.colors
    var formatMenu by remember { mutableStateOf(false) }
    Row(
        modifier.fillMaxWidth().height(56.dp)
            .shadow(16.dp, CircleShape, ambientColor = Color.Black.copy(alpha = 0.25f), spotColor = Color.Black.copy(alpha = 0.4f))
            .clip(CircleShape).background(c.s1).border(1.dp, c.line2, CircleShape)
            .padding(start = 8.dp, end = 6.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(2.dp),
    ) {
        if (tools) {
            PillTool(Icons.Rounded.FormatBold, stringResource(R.string.fmt_bold), onClick = onBold)
            Box {
                PillTool(Icons.Rounded.Title, stringResource(R.string.fmt_heading), onClick = { formatMenu = true })
                DropdownMenu(expanded = formatMenu, onDismissRequest = { formatMenu = false }, containerColor = c.s1) {
                    DropdownMenuItem(text = { Text(stringResource(R.string.fmt_heading_1)) },
                        leadingIcon = { Icon(Icons.Rounded.LooksOne, null) },
                        onClick = { formatMenu = false; onHeading(1) })
                    DropdownMenuItem(text = { Text(stringResource(R.string.fmt_heading_2)) },
                        leadingIcon = { Icon(Icons.Rounded.LooksTwo, null) },
                        onClick = { formatMenu = false; onHeading(2) })
                    DropdownMenuItem(text = { Text(stringResource(R.string.fmt_heading_3)) },
                        leadingIcon = { Icon(Icons.Rounded.Looks3, null) },
                        onClick = { formatMenu = false; onHeading(3) })
                    DropdownMenuItem(text = { Text(stringResource(R.string.fmt_heading_normal)) },
                        leadingIcon = { Icon(Icons.Rounded.FormatClear, null) },
                        onClick = { formatMenu = false; onHeading(0) })
                    HorizontalDivider(color = c.line2)
                    DropdownMenuItem(text = { Text(stringResource(R.string.fmt_code_inline)) },
                        leadingIcon = { Icon(Icons.Rounded.Code, null) },
                        onClick = { formatMenu = false; onCodeInline() })
                    DropdownMenuItem(text = { Text(stringResource(R.string.fmt_code_block)) },
                        leadingIcon = { Icon(Icons.Rounded.Code, null) },
                        onClick = { formatMenu = false; onCodeBlock() })
                }
            }
            PillTool(Icons.AutoMirrored.Rounded.FormatListBulleted, stringResource(R.string.fmt_bullet), onClick = onBullet)
            PillTool(Icons.Rounded.CheckBox, stringResource(R.string.add_checklist), onClick = onCheck)
            PillTool(Icons.Rounded.Image, stringResource(R.string.fmt_image), enabled = !busy, onClick = onImage)
            PillTool(Icons.Rounded.Draw, stringResource(R.string.drawing_new), onClick = onDraw)
            if (recording) {
                Box(Modifier.size(40.dp).clip(CircleShape).background(c.t1).clickable(role = Role.Button, onClick = onMic),
                    contentAlignment = Alignment.Center) {
                    Icon(Icons.Rounded.Stop, stringResource(R.string.dictate_stop), tint = c.bg, modifier = Modifier.size(21.dp))
                }
            } else PillTool(Icons.Rounded.Mic, stringResource(R.string.dictate), enabled = !busy, onClick = onMic)
        }
        Spacer(Modifier.weight(1f))
        Box(Modifier.size(44.dp).clip(CircleShape).clickable(role = Role.Button, onClickLabel = stringResource(R.string.eri_ask), onClick = onOrb),
            contentAlignment = Alignment.Center) {
            EriOrb(size = 44.dp, mode = orbMode, style = OrbStyle(core = 0.62f))
        }
    }
}

@Composable
private fun PillTool(icon: ImageVector, label: String, enabled: Boolean = true, onClick: () -> Unit) {
    val c = BrainTheme.colors
    IconButton(onClick = onClick, enabled = enabled, modifier = Modifier.size(40.dp)) {
        Icon(icon, label, tint = if (enabled) c.t1 else c.t3, modifier = Modifier.size(21.dp))
    }
}

/** «Chiedi a ERI»: radius 22, s1, line2 border, above the pill. */
@OptIn(ExperimentalLayoutApi::class)
@Composable
internal fun EriPopup(
    s: EriState,
    orbMode: OrbMode,
    assistantName: String,
    enabled: Boolean,
    a: EriActions,
    onAskChat: () -> Unit,
    modifier: Modifier = Modifier,
) {
    val c = BrainTheme.colors
    val shape = RoundedCornerShape(22.dp)
    Column(
        modifier.fillMaxWidth().shadow(24.dp, shape, ambientColor = Color.Black.copy(alpha = 0.3f), spotColor = Color.Black.copy(alpha = 0.55f))
            .clip(shape).background(c.s1).border(1.dp, c.line2, shape)
            .heightIn(max = 380.dp).verticalScroll(rememberScrollState())
            .padding(horizontal = 16.dp, vertical = 14.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
            EriOrb(size = 26.dp, mode = orbMode, style = OrbStyle.Avatar)
            Text(assistantName, style = BrainType.cardTitle.copy(fontSize = 14.sp), color = c.t1, modifier = Modifier.weight(1f))
            Box(Modifier.size(30.dp).clip(CircleShape).clickable(role = Role.Button, onClick = a.close), contentAlignment = Alignment.Center) {
                Icon(Icons.Rounded.Close, stringResource(R.string.close), tint = c.t3, modifier = Modifier.size(18.dp))
            }
        }
        val body = BrainType.bodySmall.copy(fontSize = 14.sp, lineHeight = 21.sp)
        if (!enabled) {
            Text(stringResource(R.string.eri_disabled), style = body, color = c.t2)
            BrainChip(stringResource(R.string.eri_open_chat), selected = false, onClick = onAskChat)
            return@Column
        }
        val f = s.failure
        when {
            f != null -> {
                Text(if (f.offline) stringResource(R.string.eri_offline) else stringResource(R.string.eri_failed, f.message), style = body, color = c.t2)
                BrainChip(stringResource(R.string.eri_retry), selected = false, onClick = a.retry)
            }
            s.busy -> Text(stringResource(when (s.step) {
                EriState.Step.BRIEF -> if (s.brief == null) R.string.eri_reading else R.string.eri_working
                EriState.Step.SUMMARY -> R.string.eri_summarizing
                EriState.Step.TASKS -> if (s.tasks.isEmpty()) R.string.eri_finding_tasks else R.string.eri_creating_tasks
            }), style = body, color = c.t3)
            s.step == EriState.Step.SUMMARY && s.summary != null -> MarkdownText(s.summary!!)
            s.step == EriState.Step.TASKS -> {
                if (s.tasks.isNotEmpty()) {
                    Text(stringResource(if (s.tasksFromChecklist) R.string.eri_tasks_from_checklist else R.string.eri_tasks_proposed),
                        style = BrainType.meta, color = c.t3)
                    s.tasks.forEachIndexed { i, t ->
                        Row(Modifier.fillMaxWidth().clip(RoundedCornerShape(10.dp)).clickable { a.toggleTask(i) }.padding(vertical = 6.dp),
                            verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                            CheckBox20(i in s.picked, enabled = true, onToggle = { a.toggleTask(i) })
                            Text(t, style = body, color = c.t1)
                        }
                    }
                }
            }
            s.brief != null -> Text(s.brief!!, style = body, color = c.t1)
        }
        s.done?.let { d ->
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                Icon(Icons.Rounded.CheckCircle, null, tint = c.t2, modifier = Modifier.size(16.dp))
                Text(when (d) {
                    is EriState.Done.TasksCreated -> androidx.compose.ui.res.pluralStringResource(R.plurals.eri_tasks_created, d.count, d.count)
                    EriState.Done.Remembered -> stringResource(R.string.eri_remembered)
                    EriState.Done.SummaryAdded -> stringResource(R.string.eri_summary_added)
                    EriState.Done.NoTasks -> stringResource(R.string.eri_no_tasks)
                }, style = BrainType.meta.copy(fontSize = 13.sp), color = c.t2)
            }
        }
        if (f == null && !s.busy) {
            FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                if (s.step == EriState.Step.TASKS && s.picked.isNotEmpty()) {
                    BrainButton(androidx.compose.ui.res.pluralStringResource(R.plurals.eri_create_n_tasks, s.picked.size, s.picked.size),
                        onClick = a.createTasks, height = 32.dp)
                }
                if (s.step == EriState.Step.SUMMARY && s.summary != null && s.done != EriState.Done.SummaryAdded) {
                    BrainButton(stringResource(R.string.eri_add_summary), onClick = a.addSummary, height = 32.dp)
                }
                if (s.step != EriState.Step.SUMMARY) BrainChip(stringResource(R.string.eri_summarize), selected = false, onClick = a.summarize)
                if (s.step != EriState.Step.TASKS) BrainChip(stringResource(R.string.eri_create_task), selected = false, onClick = a.tasks)
                if (s.done != EriState.Done.Remembered) BrainChip(stringResource(R.string.eri_remember), selected = false, onClick = a.remember)
            }
        }
    }
}

@Composable
private fun ConflictBanner(onResolve: () -> Unit) {
    val c = BrainTheme.colors
    val shape = RoundedCornerShape(16.dp)
    Column(Modifier.fillMaxWidth().clip(shape).background(c.roseContainer).padding(14.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Text(stringResource(R.string.conflict_banner), style = BrainType.bodySmall, color = c.t1)
        Row(Modifier.align(Alignment.End).clip(CircleShape).clickable(onClick = onResolve).padding(horizontal = 10.dp, vertical = 6.dp),
            verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            Icon(Icons.Rounded.DoneAll, null, tint = c.t1, modifier = Modifier.size(18.dp))
            Text(stringResource(R.string.conflict_resolve), style = BrainType.label, color = c.t1)
        }
    }
}

/** Rendered Markdown (preview / read-only): checklist items are real boxes, images drawn inline. */
@Composable
private fun Preview(body: String, enabled: Boolean, onToggle: (Int) -> Unit, image: @Composable (NoteDoc.Image, (() -> Unit)?) -> Unit) {
    val c = BrainTheme.colors
    val scale = LocalNoteScale.current
    val blocks = remember(body) { NoteDoc.blocks(body) }
    Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
        blocks.forEachIndexed { i, b ->
            when (b) {
                is NoteDoc.Text -> if (b.text.isNotBlank()) MarkdownText(b.text)
                is NoteDoc.Check -> Row(Modifier.fillMaxWidth().padding(start = (b.depth * 22).dp, top = 4.dp, bottom = 4.dp),
                    verticalAlignment = Alignment.Top, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                    CheckBox20(b.checked, enabled = enabled, onToggle = { onToggle(i) })
                    Text(b.text, style = BrainType.body.copy(fontSize = 15.5.sp * scale, lineHeight = 21.7.sp * scale),
                        textDecoration = if (b.checked) TextDecoration.LineThrough else null,
                        color = if (b.checked) c.t3 else c.t1)
                }
                is NoteDoc.Image -> image(b, null)
            }
        }
        HorizontalDivider(Modifier.padding(top = 16.dp), color = Color.Transparent)
    }
}
