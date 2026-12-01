// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.share

import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Bundle
import android.util.Log
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.runtime.getValue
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
import io.github.enricof64.eri.family.ShareIntake
import io.github.enricof64.eri.chat.data.PendingAttachment
import io.github.enricof64.eri.chat.describeError
import io.github.enricof64.eri.shared.assist.AssistTextSession
import io.github.enricof64.eri.shared.model.AssistContext
import io.github.enricof64.eri.shared.model.MemoryCreate
import io.github.enricof64.eri.shared.model.TaskCreate
import io.github.enricof64.eri.shared.net.AgentsApi
import io.github.enricof64.eri.shared.net.ConversationQuery
import io.github.enricof64.eri.shared.net.HistoryApi
import io.github.enricof64.eri.shared.share.FileUpload
import io.github.enricof64.eri.shared.share.ShareFile
import io.github.enricof64.eri.shared.share.ShareInput
import io.github.enricof64.eri.shared.share.ShareLimits
import io.github.enricof64.eri.shared.share.ShareParser
import io.github.enricof64.eri.shared.share.humanSize
import io.github.enricof64.eri.ui.theme.BrainAppTheme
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
        val input = ShareIntake.read(this, intent, TAG)
        val shortcut = AgentShortcutIds.decode(intent?.getStringExtra(ShortcutManagerCompat.EXTRA_SHORTCUT_ID))
        setContent {
            BrainAppTheme(systemBars = false) {
                val vm = viewModel { ShareSheetViewModel(chatContainer, applicationContext, input, shortcut) }
                val s by vm.state.collectAsStateWithLifecycle()
                ShareSheet(s, vm, onClose = { finish() }, onOpenChat = { openChat() })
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

    companion object {
        const val TAG = "ChatShare"
    }
}

class ShareSheetViewModel(
    private val app: ChatContainer,
    private val appContext: Context,
    input: ShareInput,
    shortcut: Pair<String, String>?,
) : ViewModel(), ShareSheetActions {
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

    override fun selectProfile(id: String) {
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
    override fun setContinueLast(on: Boolean) {
        _state.update { it.copy(continueLast = on && it.lastChat != null) }
    }

    private suspend fun agentsApi(profileId: String): AgentsApi? {
        val p = app.profiles.state.value.profiles.firstOrNull { it.id == profileId } ?: return null
        val token = app.profiles.token(p.id) ?: return null
        return AgentsApi(p.serverUrl, token, app.http)
    }

    /** «Chiedi a ERI» or an agent: copy the files, hand the request over, open the chat. */
    override fun openChat(d: ShareDestination, prompt: String) {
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
    override fun quick(d: ShareDestination, note: String) {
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
                ShareResult(describeError(appContext, e, io.github.enricof64.eri.shared.net.ChatErrorWhat.SHARE), true)
            }
            _state.update { it.copy(busy = false, results = it.results + listOfNotNull(line)) }
        }
    }

    /** «Sì» / «No» to the server's confirmation of an Assist quick action. */
    override fun answer(yes: Boolean) {
        val pid = _state.value.profileId ?: return
        if (_state.value.busy) return
        _state.update { it.copy(busy = true, confirm = null) }
        viewModelScope.launch {
            val line = try {
                assist(pid, if (yes) "sì" else "no, annulla", withFiles = false)
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                ShareResult(describeError(appContext, e, io.github.enricof64.eri.shared.net.ChatErrorWhat.SHARE), true)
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

    fun readCapped(inp: java.io.InputStream, name: String): ByteArray =
        ShareIntake.readCapped(inp) { "«$name» > ${humanSize(ShareLimits.MAX_FILE_BYTES)}" }

    /** Copies older than a day: their chat was sent (or abandoned) long ago. */
    fun sweep(context: Context, now: Long = System.currentTimeMillis()) {
        File(context.cacheDir, DIR).listFiles()?.filter { now - it.lastModified() > KEEP_MS }?.forEach { it.deleteRecursively() }
    }
}
