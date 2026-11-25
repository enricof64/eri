package io.github.enricof64.eri.notes.ui

import androidx.compose.runtime.getValue
import androidx.compose.runtime.setValue
import android.content.Intent
import android.widget.Toast
import androidx.activity.compose.BackHandler
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.PickVisualMediaRequest
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalResources
import androidx.compose.ui.platform.LocalView
import androidx.compose.ui.platform.LocalUriHandler
import androidx.compose.ui.res.stringResource
import androidx.lifecycle.compose.LifecycleStartEffect
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import io.github.enricof64.eri.notes.BuildConfig
import io.github.enricof64.eri.notes.NotesContainer
import io.github.enricof64.eri.notes.NotesPrefs
import io.github.enricof64.eri.notes.R
import io.github.enricof64.eri.notes.eri.AskEri
import io.github.enricof64.eri.notes.eri.NoteEri
import io.github.enricof64.eri.notes.eri.RepositoryEriBackend
import io.github.enricof64.eri.notes.sync.SyncStatus
import io.github.enricof64.eri.shared.assist.voice.DictationError
import io.github.enricof64.eri.shared.assist.voice.DictationPhase
import io.github.enricof64.eri.shared.assist.voice.DictationState
import io.github.enricof64.eri.shared.nav.ChatLink
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.profile.Profile
import io.github.enricof64.eri.ui.components.rememberWithMic
import io.github.enricof64.eri.ui.theme.BrainTheme
import kotlinx.coroutines.launch
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import androidx.compose.ui.graphics.asImageBitmap
import io.github.enricof64.eri.notes.ink.InkDoc
import io.github.enricof64.eri.notes.ink.InkFiles
import io.github.enricof64.eri.notes.ink.InkPaths
import io.github.enricof64.eri.notes.ink.InkRender
import java.util.Locale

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

    val dates = remember { AndroidNoteDates(relativeByCalendarDay = true) }
    NoteEditorContent(
        note = n,
        text = text,
        save = st.save,
        syncing = status.running,
        preview = st.preview,
        chrome = editorChromeForDictation(dictationState, uploading, eriOn != false),
        eri = eriState,
        eriActions = NoteEriActions(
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
        assistantName = assistantName,
        nowSeconds = System.currentTimeMillis() / 1000,
        dates = dates,
        onBack = onClose,
        onStar = vm::toggleFavorite,
        onTogglePreview = vm::togglePreview,
        onMoveFolder = { folderDialog = true },
        onDelete = { vm.delete(); onClose() },
        onResolveConflict = vm::resolveConflict,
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
        showBack = showBack,
        listToggle = listToggle,
        onShare = ::share,
        onAskEri = ::askChat,
        onAskChat = ::askChat,
        onRemind = n?.remoteId?.let { { reminderDialog = true } },
        onImage = ::addImage,
        onDraw = { openDrawing(null) },
        onMic = ::toggleDictation,
        onOrb = { if (eriOn == false) eri.show() else eri.open() },
        // «0 minutes ago» where iOS says «now»: the card's wording on Android
        justNow = "",
        justNowSeconds = 0,
        backHandler = { enabled, onBack -> BackHandler(enabled = enabled, onBack = onBack) },
        keepScreenOn = { awake ->
            // Ticket #44: the screen must not turn off while dictating.
            val view = LocalView.current
            LaunchedEffect(view, awake) { view.keepScreenOn = awake }
            DisposableEffect(view) { onDispose { view.keepScreenOn = false } }
        },
    )

    val remindRemote = n?.remoteId
    if (reminderDialog && n != null && remindRemote != null) {
        NoteReminderDialog(app, remindRemote, n.title.ifBlank { untitled }, online, onDismiss = { reminderDialog = false })
    }

    if (folderDialog) {
        NoteFolderDialog(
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

/** The drawing being edited: [path] = its PNG in the note (null = a new one), [doc] = its strokes. */
class DrawingSession(val path: String?, val doc: InkDoc)
