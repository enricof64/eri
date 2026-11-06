package io.github.enricof64.eri.chat.share

import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.provider.OpenableColumns
import android.util.Log
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.AddTask
import androidx.compose.material.icons.rounded.AttachFile
import androidx.compose.material.icons.rounded.AutoAwesome
import androidx.compose.material.icons.rounded.Description
import androidx.compose.material.icons.rounded.Image
import androidx.compose.material.icons.rounded.Link
import androidx.compose.material.icons.rounded.MusicNote
import androidx.compose.material.icons.rounded.PictureAsPdf
import androidx.compose.material.icons.rounded.Psychology
import androidx.compose.material3.AssistChip
import androidx.compose.material3.Button
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Icon
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.style.TextOverflow
import androidx.core.content.FileProvider
import androidx.core.content.pm.ShortcutManagerCompat
import androidx.lifecycle.ViewModel
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewModelScope
import androidx.lifecycle.viewmodel.compose.viewModel
import io.github.enricof64.eri.chat.ChatContainer
import io.github.enricof64.eri.chat.MainActivity
import io.github.enricof64.eri.chat.R
import io.github.enricof64.eri.chat.chatContainer
import io.github.enricof64.eri.chat.data.PendingAttachment
import io.github.enricof64.eri.chat.describeError
import io.github.enricof64.eri.shared.assist.AssistTextSession
import io.github.enricof64.eri.shared.history.ChatAgent
import io.github.enricof64.eri.shared.model.AssistContext
import io.github.enricof64.eri.shared.model.MemoryCreate
import io.github.enricof64.eri.shared.model.ServerConfirm
import io.github.enricof64.eri.shared.model.TaskCreate
import io.github.enricof64.eri.shared.net.AgentsApi
import io.github.enricof64.eri.shared.net.ConversationQuery
import io.github.enricof64.eri.shared.net.HistoryApi
import io.github.enricof64.eri.shared.history.HistoryConversation
import io.github.enricof64.eri.shared.profile.Profile
import io.github.enricof64.eri.shared.share.FileKind
import io.github.enricof64.eri.shared.share.FileUpload
import io.github.enricof64.eri.shared.share.ShareFile
import io.github.enricof64.eri.shared.share.ShareInput
import io.github.enricof64.eri.shared.share.ShareLimits
import io.github.enricof64.eri.shared.share.ShareMessage
import io.github.enricof64.eri.shared.share.ShareParser
import io.github.enricof64.eri.shared.share.SharePayload
import io.github.enricof64.eri.shared.share.SharedItemInfo
import io.github.enricof64.eri.shared.share.humanSize
import io.github.enricof64.eri.ui.theme.BrainAppTheme
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.Space
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.File
import java.io.IOException
import java.time.OffsetDateTime
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.util.UUID

/**
 * «Condividi con ERI» in ERI Chat: target of `ACTION_SEND` / `ACTION_SEND_MULTIPLE`
 * (text, links, images, PDFs, audio, any file) and of the Direct Share
 * shortcuts of the recent agents ([AgentShortcuts]).
 *
 * A light sheet over the sharing app: preview, an optional prompt, then a
 * destination — «Chiedi a ERI» or an agent (a new chat with the content
 * attached), or the quick actions «Salva nel Second Brain» / «Aggiungi come
 * attività», answered here. The profile is chosen here when there are several.
 *
 * Files for a chat are copied into the app cache first (`cache/shared/`,
 * served by our FileProvider): the URI grant of the sharing app ends with this
 * Activity, while the chat reads them only when the turn is sent.
 */
class ShareActivity : ComponentActivity() {

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val input = readIntent(intent)
        val shortcut = AgentShortcutIds.decode(intent?.getStringExtra(ShortcutManagerCompat.EXTRA_SHORTCUT_ID))
        setContent {
            BrainAppTheme(systemBars = false) {
                val vm = viewModel { ShareSheetViewModel(chatContainer, applicationContext, input, shortcut) }
                ShareSheet(vm, onClose = { finish() }, onOpenChat = { openChat() })
            }
        }
    }

    private fun openChat() {
        startActivity(
            Intent(this, MainActivity::class.java)
                .setAction(MainActivity.ACTION_OPEN_REQUEST)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_SINGLE_TOP),
        )
        finish()
    }

    private fun readIntent(intent: Intent?): ShareInput {
        val action = intent?.action ?: ""
        val uris = buildList {
            if (action == Intent.ACTION_SEND) intent?.streamExtra()?.let(::add)
            if (action == Intent.ACTION_SEND_MULTIPLE) intent?.streamExtras()?.let(::addAll)
            // some apps put the files only in the ClipData
            if (isEmpty()) intent?.clipData?.let { c -> for (i in 0 until c.itemCount) c.getItemAt(i).uri?.let(::add) }
        }.filter {
            // content:// of OTHER apps only: no file:// (private paths, tokens included), not our own provider
            it.scheme == "content" && it.authority?.startsWith(packageName) != true
        }
        return ShareInput(
            action = action,
            type = intent?.type,
            text = intent?.getCharSequenceExtra(Intent.EXTRA_TEXT)?.toString(),
            subject = intent?.getStringExtra(Intent.EXTRA_SUBJECT),
            items = uris.map { describe(it) },
            from = referrerLabel(),
        )
    }

    /** SPEC §165: the label of the app that shared (Activity referrer), best effort; never our own. */
    private fun referrerLabel(): String? = runCatching {
        val pkg = referrer?.takeIf { it.scheme == "android-app" }?.host
        if (pkg.isNullOrEmpty() || pkg == packageName) null
        else {
            val info = if (Build.VERSION.SDK_INT >= 33) packageManager.getApplicationInfo(pkg, PackageManager.ApplicationInfoFlags.of(0))
            else @Suppress("DEPRECATION") packageManager.getApplicationInfo(pkg, 0)
            packageManager.getApplicationLabel(info).toString()
        }
    }.getOrNull()

    private fun describe(uri: Uri): SharedItemInfo {
        var name: String? = null
        var size: Long? = null
        runCatching {
            contentResolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE), null, null, null)?.use { c ->
                if (c.moveToFirst()) {
                    c.getColumnIndex(OpenableColumns.DISPLAY_NAME).takeIf { it >= 0 && !c.isNull(it) }?.let { name = c.getString(it) }
                    c.getColumnIndex(OpenableColumns.SIZE).takeIf { it >= 0 && !c.isNull(it) }?.let { size = c.getLong(it) }
                }
            }
        }.onFailure { Log.w(TAG, "metadata not readable: ${it.javaClass.simpleName}") }
        return SharedItemInfo(uri.toString(), name ?: uri.lastPathSegment, runCatching { contentResolver.getType(uri) }.getOrNull(), size)
    }

    @Suppress("DEPRECATION")
    private fun Intent.streamExtra(): Uri? =
        if (Build.VERSION.SDK_INT >= 33) getParcelableExtra(Intent.EXTRA_STREAM, Uri::class.java)
        else getParcelableExtra(Intent.EXTRA_STREAM) as? Uri

    @Suppress("DEPRECATION")
    private fun Intent.streamExtras(): List<Uri>? =
        if (Build.VERSION.SDK_INT >= 33) getParcelableArrayListExtra(Intent.EXTRA_STREAM, Uri::class.java)
        else getParcelableArrayListExtra<Uri>(Intent.EXTRA_STREAM)

    companion object {
        const val TAG = "ChatShare"
    }
}

/** A line of the quick actions' answer. */
data class ShareResult(val text: String, val isError: Boolean = false)

data class ShareSheetUi(
    val payload: SharePayload,
    val profiles: List<Profile> = emptyList(),
    val profileId: String? = null,
    val agents: List<SuggestedAgent> = emptyList(),
    val agentsLoading: Boolean = false,
    /** The agent of the Direct Share shortcut used (pre-selected). */
    val preselected: String? = null,
    val busy: Boolean = false,
    val results: List<ShareResult> = emptyList(),
    val confirm: ServerConfirm? = null,
    /** The chat request is ready: the Activity opens the chat. */
    val openChat: Boolean = false,
    /** SPEC §165: the person's most recent writable personal conversation («Continua l'ultima»). */
    val lastChat: HistoryConversation? = null,
    /** «Chiedi a ERI» continues [lastChat] instead of starting a new conversation (default: new). */
    val continueLast: Boolean = false,
)

class ShareSheetViewModel(
    private val app: ChatContainer,
    private val appContext: Context,
    input: ShareInput,
    shortcut: Pair<String, String>?,
) : ViewModel() {
    private val payload = ShareParser.parse(input)
    private val _state = MutableStateFlow(ShareSheetUi(payload))
    val state: StateFlow<ShareSheetUi> = _state.asStateFlow()
    private var session: AssistTextSession? = null
    private var sessionProfile: String? = null

    init {
        val st = app.profiles.state.value
        val fromShortcut = shortcut?.first?.takeIf { id -> st.profiles.any { it.id == id } }
        val pid = fromShortcut ?: st.active?.id
        _state.update { it.copy(profiles = st.profiles, profileId = pid, preselected = shortcut?.second.takeIf { fromShortcut != null }) }
        pid?.let(::loadAgents)
        pid?.let(::loadLastChat)
        viewModelScope.launch(Dispatchers.IO) { runCatching { SharedFiles.sweep(appContext) } }
    }

    fun selectProfile(id: String) {
        if (id == _state.value.profileId || _state.value.busy) return
        session = null
        _state.update { it.copy(profileId = id, agents = emptyList(), preselected = null, results = emptyList(), confirm = null,
            lastChat = null, continueLast = false) }
        loadAgents(id)
        loadLastChat(id)
    }

    private fun loadAgents(profileId: String) {
        _state.update { it.copy(agentsLoading = true) }
        viewModelScope.launch {
            val list = try {
                agentsApi(profileId)?.list().orEmpty()
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                Log.i(ShareActivity.TAG, "agents not loaded: ${e.javaClass.simpleName}")
                emptyList()
            }
            if (_state.value.profileId != profileId) return@launch
            val pre = _state.value.preselected
            var sug = ShareRouter.suggestions(list, payload)
            // the Direct Share agent is always offered, first
            list.firstOrNull { it.id == pre }?.let { a -> sug = (listOf(SuggestedAgent(a, true)) + sug.filter { it.agent.id != a.id }).take(ShareRouter.SUGGESTED_MAX) }
            _state.update { it.copy(agents = sug, agentsLoading = false) }
            // keep the Direct Share targets fresh for this profile while we have the list
            if (profileId == app.profiles.state.value.active?.id) AgentShortcuts.publish(appContext, profileId, list)
        }
    }

    /** SPEC §165: the last personal conversation, for «Continua l'ultima» (none offered when it fails). */
    private fun loadLastChat(profileId: String) {
        viewModelScope.launch {
            val last = try {
                val p = app.profiles.state.value.profiles.firstOrNull { it.id == profileId } ?: return@launch
                val token = app.profiles.token(p.id) ?: return@launch
                HistoryApi(p.serverUrl, token, app.http)
                    .conversations(ConversationQuery(everywhere = true, space = "personal", limit = 5)).results
                    .let(ShareRouter::lastWritable)
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                Log.i(ShareActivity.TAG, "last chat not loaded: ${e.javaClass.simpleName}")
                null
            }
            if (_state.value.profileId == profileId) _state.update { it.copy(lastChat = last) }
        }
    }

    /** «Nuova conversazione» (false) or «Continua l'ultima» (true). */
    fun setContinueLast(on: Boolean) {
        _state.update { it.copy(continueLast = on && it.lastChat != null) }
    }

    private suspend fun agentsApi(profileId: String): AgentsApi? {
        val p = app.profiles.state.value.profiles.firstOrNull { it.id == profileId } ?: return null
        val token = app.profiles.token(p.id) ?: return null
        return AgentsApi(p.serverUrl, token, app.http)
    }

    /** «Chiedi a ERI» or an agent: copy the files, hand the request over, open the chat. */
    fun openChat(d: ShareDestination, prompt: String) {
        val s = _state.value
        val pid = s.profileId ?: return noProfile()
        if (s.busy) return
        _state.update { it.copy(busy = true) }
        viewModelScope.launch {
            try {
                val attachments = withContext(Dispatchers.IO) { SharedFiles.copy(appContext, payload.files) }
                if (app.profiles.state.value.active?.id != pid) app.profiles.setActive(pid)
                if (d is ShareDestination.Agent) {
                    // «Recent» order, best effort (a turn records it too)
                    app.appScope.launch { runCatching { agentsApi(pid)?.markUsed(d.agentId) } }
                    // launchers rank Direct Share targets by use
                    runCatching { ShortcutManagerCompat.reportShortcutUsed(appContext, AgentShortcutIds.encode(pid, d.agentId)) }
                }
                val continueId = s.lastChat?.id?.takeIf { s.continueLast }
                ChatRequestInbox.post(ShareRouter.chatRequest(d, prompt, payload, pid, attachments, continueId) ?: return@launch)
                _state.update { it.copy(openChat = true) }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _state.update { it.copy(busy = false, results = it.results + ShareResult(fileError(e), true)) }
            }
        }
    }

    /** «Salva nel Second Brain» / «Aggiungi come attività», answered in the sheet. */
    fun quick(d: ShareDestination, note: String) {
        val s = _state.value
        val pid = s.profileId ?: return noProfile()
        if (s.busy) return
        val plan = ShareRouter.quickPlan(d, note, payload)
        if (plan == QuickPlan.Nothing) return
        _state.update { it.copy(busy = true, confirm = null) }
        viewModelScope.launch {
            val line = try {
                val api = app.repository.apiFor(pid)
                when (plan) {
                    is QuickPlan.Memory -> {
                        api.addMemory(MemoryCreate(text = plan.text, tags = listOf("condiviso")))
                        ShareResult(appContext.getString(R.string.share_saved_memory))
                    }
                    is QuickPlan.Task -> {
                        api.addTask(TaskCreate(title = plan.title, description = plan.description))
                        ShareResult(appContext.getString(R.string.share_saved_task, plan.title))
                    }
                    is QuickPlan.Assist -> assist(pid, plan.text, withFiles = true)
                    QuickPlan.Nothing -> null
                }
            } catch (e: CancellationException) {
                throw e
            } catch (e: IOException) {
                ShareResult(fileError(e), true)
            } catch (e: Exception) {
                ShareResult(describeError(appContext, e), true)
            }
            _state.update { it.copy(busy = false, results = it.results + listOfNotNull(line)) }
        }
    }

    /** «Sì» / «No» to the server's confirmation of an Assist quick action. */
    fun answer(yes: Boolean) {
        val pid = _state.value.profileId ?: return
        if (_state.value.busy) return
        _state.update { it.copy(busy = true, confirm = null) }
        viewModelScope.launch {
            val line = try {
                assist(pid, if (yes) "sì" else "no, annulla", withFiles = false)
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                ShareResult(describeError(appContext, e), true)
            }
            _state.update { it.copy(busy = false, results = it.results + line) }
        }
    }

    private suspend fun assist(pid: String, text: String, withFiles: Boolean): ShareResult {
        val files = if (withFiles) withContext(Dispatchers.IO) { readFiles(payload.files) } else emptyList()
        val sess = session.takeIf { sessionProfile == pid } ?: AssistTextSession(app.repository.apiFor(pid)).also {
            session = it
            sessionProfile = pid
        }
        val turn = sess.send(text, context(), files = files)
        _state.update { it.copy(confirm = turn.confirm) }
        return ShareResult(turn.text.ifBlank { "…" })
    }

    private fun noProfile() {
        _state.update { it.copy(results = it.results + ShareResult(appContext.getString(R.string.error_no_profile), true)) }
    }

    private fun fileError(e: Exception) = appContext.getString(R.string.share_file_error, e.message ?: e.javaClass.simpleName)

    /** Bytes for an Assist turn (at most [ShareLimits.MAX_FILE_BYTES] each). */
    private fun readFiles(files: List<ShareFile>): List<FileUpload> = files.map { f ->
        val bytes = appContext.contentResolver.openInputStream(Uri.parse(f.uri))?.use { inp -> SharedFiles.readCapped(inp, f.name) }
            ?: throw IOException("«${f.name}»")
        FileUpload(f.name, f.mime, bytes)
    }

    private fun context() = AssistContext(
        foregroundApp = appContext.packageName,
        localTime = OffsetDateTime.now().format(DateTimeFormatter.ISO_OFFSET_DATE_TIME),
        timezone = ZoneId.systemDefault().id,
    )
}

/** Shared files copied for a chat turn: `cache/shared/<share>/<name>`, swept after a day. */
object SharedFiles {
    private const val DIR = "shared"
    private const val KEEP_MS = 24L * 3600 * 1000

    fun copy(context: Context, files: List<ShareFile>): List<PendingAttachment> {
        if (files.isEmpty()) return emptyList()
        val dir = File(context.cacheDir, "$DIR/${UUID.randomUUID()}").apply { mkdirs() }
        return files.mapIndexed { i, f ->
            val safe = f.name.replace(Regex("[^A-Za-z0-9._ -]"), "_").trim('.', ' ').ifEmpty { "file-$i" }
            val out = File(dir, "$i-$safe")
            context.contentResolver.openInputStream(Uri.parse(f.uri))?.use { inp ->
                out.outputStream().use { o -> o.write(readCapped(inp, f.name)) }
            } ?: throw IOException("«${f.name}»")
            val uri = FileProvider.getUriForFile(context, "${context.packageName}.files", out)
            PendingAttachment(id = UUID.randomUUID().toString(), uri = uri.toString(), name = f.name, mime = f.mime, size = out.length())
        }
    }

    fun readCapped(inp: java.io.InputStream, name: String): ByteArray {
        val out = java.io.ByteArrayOutputStream()
        val buf = ByteArray(64 * 1024)
        var total = 0L
        while (true) {
            val n = inp.read(buf)
            if (n < 0) break
            total += n
            if (total > ShareLimits.MAX_FILE_BYTES) throw IOException("«$name» > ${humanSize(ShareLimits.MAX_FILE_BYTES)}")
            out.write(buf, 0, n)
        }
        return out.toByteArray()
    }

    /** Copies older than a day: their chat was sent (or abandoned) long ago. */
    fun sweep(context: Context, now: Long = System.currentTimeMillis()) {
        File(context.cacheDir, DIR).listFiles()?.filter { now - it.lastModified() > KEEP_MS }?.forEach { it.deleteRecursively() }
    }
}

@OptIn(ExperimentalMaterial3Api::class, ExperimentalLayoutApi::class)
@Composable
private fun ShareSheet(vm: ShareSheetViewModel, onClose: () -> Unit, onOpenChat: () -> Unit) {
    val s by vm.state.collectAsStateWithLifecycle()
    val sheet = rememberModalBottomSheetState(skipPartiallyExpanded = true)
    var prompt by rememberSaveable { mutableStateOf("") }
    val p = s.payload
    LaunchedEffect(s.openChat) { if (s.openChat) onOpenChat() }
    if (s.openChat) return

    ModalBottomSheet(onDismissRequest = onClose, sheetState = sheet, containerColor = MaterialTheme.colorScheme.surfaceContainerLow) {
        Column(
            Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).navigationBarsPadding().imePadding()
                .padding(horizontal = Space.xl).padding(bottom = Space.lg),
        ) {
            Text(stringResource(R.string.share_title), style = MaterialTheme.typography.titleLarge)
            Text(ShareMessage.summary(p), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            Spacer(Modifier.height(Space.md))

            if (p.isEmpty) {
                Text(stringResource(R.string.share_nothing), color = MaterialTheme.colorScheme.error)
                TextButton(onClick = onClose) { Text(stringResource(R.string.share_close)) }
                return@Column
            }
            if (s.profileId == null) {
                Text(stringResource(R.string.error_no_profile), color = MaterialTheme.colorScheme.error)
                TextButton(onClick = onClose) { Text(stringResource(R.string.share_close)) }
                return@Column
            }

            // preview
            p.files.forEach { f -> FileLine(f) }
            p.rejected.forEach { r ->
                Text(stringResource(R.string.share_rejected, r.name, r.reason), style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.error)
            }
            p.text?.let { t ->
                Surface(color = MaterialTheme.colorScheme.surfaceContainer, shape = MaterialTheme.shapes.medium,
                    modifier = Modifier.fillMaxWidth().padding(vertical = Space.xs)) {
                    Row(Modifier.padding(Space.md), verticalAlignment = Alignment.Top) {
                        Icon(if (p.url != null) Icons.Rounded.Link else Icons.Rounded.Description, null)
                        Spacer(Modifier.width(Space.sm))
                        Text(t, maxLines = 3, overflow = TextOverflow.Ellipsis, style = MaterialTheme.typography.bodyMedium)
                    }
                }
            }

            // profiles (several accounts on this phone)
            if (s.profiles.size > 1) {
                Spacer(Modifier.height(Space.sm))
                FlowRow(horizontalArrangement = Arrangement.spacedBy(Space.sm)) {
                    s.profiles.forEach { pr ->
                        FilterChip(selected = pr.id == s.profileId, onClick = { vm.selectProfile(pr.id) }, enabled = !s.busy,
                            label = { Text(pr.displayName ?: pr.name, maxLines = 1) })
                    }
                }
            }

            OutlinedTextField(
                value = prompt, onValueChange = { prompt = it }, enabled = !s.busy, maxLines = 4,
                placeholder = { Text(stringResource(R.string.share_prompt_hint)) },
                modifier = Modifier.fillMaxWidth().padding(top = Space.sm),
            )

            // destinations: SPEC §165 — a new conversation (default) or the last one
            s.lastChat?.let { last ->
                Spacer(Modifier.height(Space.sm))
                FlowRow(horizontalArrangement = Arrangement.spacedBy(Space.sm)) {
                    FilterChip(selected = !s.continueLast, onClick = { vm.setContinueLast(false) }, enabled = !s.busy,
                        label = { Text(stringResource(R.string.share_new_chat)) })
                    FilterChip(selected = s.continueLast, onClick = { vm.setContinueLast(true) }, enabled = !s.busy,
                        label = {
                            Text(stringResource(R.string.share_continue_chat, last.title.ifBlank { stringResource(R.string.share_untitled_chat) }),
                                maxLines = 1, overflow = TextOverflow.Ellipsis)
                        })
                }
            }
            Spacer(Modifier.height(Space.md))
            Button(onClick = { vm.openChat(ShareDestination.AskEri, prompt) }, enabled = !s.busy, modifier = Modifier.fillMaxWidth()) {
                Icon(Icons.Rounded.AutoAwesome, null)
                Spacer(Modifier.width(Space.sm))
                Text(stringResource(R.string.share_ask_eri))
            }
            if (s.agentsLoading) LinearProgressIndicator(Modifier.fillMaxWidth().padding(top = Space.sm))
            if (s.agents.isNotEmpty()) {
                Text(stringResource(R.string.share_agents), style = MaterialTheme.typography.labelLarge,
                    color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(top = Space.md, bottom = Space.xs))
                FlowRow(horizontalArrangement = Arrangement.spacedBy(Space.sm)) {
                    s.agents.forEach { sa -> AgentChip(sa.agent, sa.hinted, enabled = !s.busy) { vm.openChat(ShareDestination.Agent(sa.agent.id), prompt) } }
                }
            }
            Text(stringResource(R.string.share_quick), style = MaterialTheme.typography.labelLarge,
                color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(top = Space.md, bottom = Space.xs))
            Row(horizontalArrangement = Arrangement.spacedBy(Space.sm)) {
                OutlinedButton(onClick = { vm.quick(ShareDestination.SaveToBrain, prompt) }, enabled = !s.busy, modifier = Modifier.weight(1f)) {
                    Icon(Icons.Rounded.Psychology, null)
                    Spacer(Modifier.width(Space.xs))
                    Text(stringResource(R.string.share_save_brain), maxLines = 2)
                }
                OutlinedButton(onClick = { vm.quick(ShareDestination.AddTask, prompt) }, enabled = !s.busy, modifier = Modifier.weight(1f)) {
                    Icon(Icons.Rounded.AddTask, null)
                    Spacer(Modifier.width(Space.xs))
                    Text(stringResource(R.string.share_add_task), maxLines = 2)
                }
            }

            if (s.busy) LinearProgressIndicator(Modifier.fillMaxWidth().padding(top = Space.md))
            s.results.forEach { r ->
                Text(r.text, color = if (r.isError) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurface,
                    style = MaterialTheme.typography.bodyMedium, modifier = Modifier.padding(top = Space.sm))
            }
            s.confirm?.let { c ->
                Surface(color = MaterialTheme.colorScheme.secondaryContainer, shape = MaterialTheme.shapes.large,
                    modifier = Modifier.fillMaxWidth().padding(top = Space.md)) {
                    Column(Modifier.padding(Space.lg)) {
                        Text(c.text.ifBlank { stringResource(R.string.share_confirm_default) }, style = MaterialTheme.typography.bodyMedium)
                        Row(horizontalArrangement = Arrangement.spacedBy(Space.sm), modifier = Modifier.padding(top = Space.sm)) {
                            Button(onClick = { vm.answer(true) }, enabled = !s.busy) { Text(stringResource(R.string.share_confirm_yes)) }
                            OutlinedButton(onClick = { vm.answer(false) }, enabled = !s.busy) { Text(stringResource(R.string.share_confirm_no)) }
                        }
                    }
                }
            }
            if (s.results.isNotEmpty() && !s.busy) {
                TextButton(onClick = onClose, modifier = Modifier.align(Alignment.End)) { Text(stringResource(R.string.share_done)) }
            }
        }
    }
}

@Composable
private fun AgentChip(a: ChatAgent, hinted: Boolean, enabled: Boolean, onClick: () -> Unit) {
    AssistChip(
        onClick = onClick, enabled = enabled,
        label = { Text(listOfNotNull(a.emoji?.takeIf { it.isNotBlank() }, a.name).joinToString(" ") + if (hinted) " ★" else "", maxLines = 1) },
    )
}

@Composable
private fun FileLine(f: ShareFile) {
    Row(Modifier.fillMaxWidth().padding(vertical = Space.xs), verticalAlignment = Alignment.CenterVertically) {
        Icon(
            when {
                f.kind == FileKind.IMAGE -> Icons.Rounded.Image
                f.kind == FileKind.PDF -> Icons.Rounded.PictureAsPdf
                f.mime.startsWith("audio/") -> Icons.Rounded.MusicNote
                f.kind == FileKind.TEXT -> Icons.Rounded.Description
                else -> Icons.Rounded.AttachFile
            },
            null,
        )
        Spacer(Modifier.width(Space.md))
        Column(Modifier.weight(1f)) {
            Text(f.name, maxLines = 1, overflow = TextOverflow.Ellipsis, style = MaterialTheme.typography.bodyMedium)
            Text(listOfNotNull(f.size?.let { humanSize(it) }, f.mime).joinToString(" · "), maxLines = 1,
                style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
    }
}
