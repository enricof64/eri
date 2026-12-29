// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat

import android.content.Context
import android.content.Intent
import android.os.Bundle
import android.widget.Toast
import androidx.activity.ComponentActivity
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import io.github.enricof64.eri.chatui.resources.Res
import io.github.enricof64.eri.chatui.resources.secret_card_sent
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalResources
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.LifecycleStartEffect
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import io.github.enricof64.eri.chatui.artifacts.ApiArtifactSource
import io.github.enricof64.eri.chat.artifacts.ArtifactLibraryViewModel
import io.github.enricof64.eri.chat.artifacts.ArtifactViewHolder
import io.github.enricof64.eri.chat.data.PrefsReasoningStore
import io.github.enricof64.eri.chat.data.PrefsSeenStore
import io.github.enricof64.eri.chat.agents.AgentsViewModel
import io.github.enricof64.eri.chat.automation.ApiAutomationSource
import io.github.enricof64.eri.chat.automation.McpViewModel
import io.github.enricof64.eri.chat.automation.SchedulesViewModel
import io.github.enricof64.eri.chat.conversation.ConversationViewModel
import io.github.enricof64.eri.chat.history.HistoryViewModel
import io.github.enricof64.eri.chat.offline.OfflineChat
import io.github.enricof64.eri.shared.localbrain.CacheKinds
import io.github.enricof64.eri.chat.projects.ProjectFoldersViewModel
import io.github.enricof64.eri.chat.data.ApiProjectFolderSource
import io.github.enricof64.eri.chat.ui.ChatHome
import io.github.enricof64.eri.chat.ui.ProvideAndroidCodeHost
import io.github.enricof64.eri.chat.ui.readAttachment
import io.github.enricof64.eri.chat.share.ChatRequest
import io.github.enricof64.eri.chat.share.ChatRequestInbox
import androidx.lifecycle.lifecycleScope
import kotlinx.coroutines.launch
import io.github.enricof64.eri.profileshare.ImportSharedProfile
import io.github.enricof64.eri.profileshare.ProfileSharePlatform
import io.github.enricof64.eri.shared.model.AssistMode
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.nav.BrainRoute
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.spaces.SpaceRules
import io.github.enricof64.eri.shared.profile.InviteParse
import io.github.enricof64.eri.shared.profile.ProfileInvite
import io.github.enricof64.eri.ui.OnboardingViewModel
import io.github.enricof64.eri.ui.account.AccountDialogs
import io.github.enricof64.eri.ui.account.AccountSection
import io.github.enricof64.eri.ui.account.AccountViewModel
import io.github.enricof64.eri.ui.account.WithTokenBanner
import io.github.enricof64.eri.ui.onboarding.OnboardingScreen
import io.github.enricof64.eri.ui.onboarding.QrScanResult
import io.github.enricof64.eri.ui.onboarding.rememberQrScanner
import io.github.enricof64.eri.ui.theme.BrainAppTheme
import io.github.enricof64.eri.ui.theme.BrainTheme
import kotlinx.coroutines.flow.MutableStateFlow
import java.util.Locale
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.chatui.resources.*

class MainActivity : ComponentActivity() {
    /** Conversation to open (deep link `brain://chat/<id>`, notification). */
    private val openRequests = MutableStateFlow<String?>(null)
    /** A new chat with this text in the composer (`brain://chat` + EXTRA_TEXT, from ERI Note). */
    private val draftRequests = MutableStateFlow<String?>(null)
    /** SPEC §832: the Projects area, from `brain://projects/invites` (an invitation notification) or an older shared-folder link. */
    private val projectsRequests = MutableStateFlow<BrainRoute.Projects?>(null)
    /** brain-assist SPEC §854: the Crew page or one run (`brain://crews[/<crew>/runs/<job>]`, the push of a human gate). */
    private val crewsRequests = MutableStateFlow<BrainRoute.Crews?>(null)
    /** Code session to open (`brain://code/<id>`, the end-of-run notification). */
    private val codeRequests = MutableStateFlow<String?>(null)
    /** A new chat from the share sheet, a widget or a shortcut. */
    private val chatRequests = MutableStateFlow<ChatRequest?>(null)
    /** A deep link naming a space (`?space=`, SPEC §54.6): switch first, then open what it points at. */
    private val spaceRequests = MutableStateFlow<SpaceJump?>(null)

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        io.github.enricof64.eri.chat.voice.VoiceDoor.shared.onReturn = { moveTaskToBack(true) }
        if (savedInstanceState == null) handle(intent)
        setContent {
            BrainAppTheme {
                Surface(color = MaterialTheme.colorScheme.background) {
                    ProvideAndroidCodeHost {
                        // the composer's pickers, camera and dictation are this app's (SPEC 513)
                        androidx.compose.runtime.CompositionLocalProvider(
                            io.github.enricof64.eri.chat.ui.LocalComposerPlatform provides io.github.enricof64.eri.chat.ui.AndroidComposerPlatformProvider,
                        ) {
                            ChatApp(chatContainer, openRequests, draftRequests, codeRequests, chatRequests, spaceRequests, projectsRequests, crewsRequests) { openRequests.value = null }
                        }
                    }
                }
            }
        }
    }

    override fun onStart() {
        super.onStart()
        // opening the app is looking at what is not about one conversation (a ticket, a task): it stops counting in the launcher badge
        io.github.enricof64.eri.chat.push.ChatNotifier.clearGeneral(this)
    }

    override fun onResume() {
        super.onResume()
        // SPEC brain-assist §182: the settings changed on the web reach this phone
        chatContainer.appSettings.syncInBackground()
    }

    override fun onDestroy() {
        io.github.enricof64.eri.chat.voice.VoiceDoor.shared.onReturn = null
        super.onDestroy()
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        handle(intent)
    }

    private fun handle(intent: Intent?) {
        // Back from «Accedi con <provider>»: the onboarding finishes it (SPEC §94.6).
        if (io.github.enricof64.eri.ui.oidc.OidcRedirects.offer(intent?.dataString)) return
        when (intent?.action) {
            ACTION_OPEN_REQUEST -> { ChatRequestInbox.take()?.let { chatRequests.value = it }; return }
            ACTION_NEW_CHAT -> { newChat(intent); return }
        }
        val parsed = BrainRoute.parse(intent?.dataString)
        val space = SpaceRules.spaceOfLink(intent?.dataString)
        if (space != null && (parsed is BrainRoute.Code || parsed is BrainRoute.Chat)) {
            // SPEC §78: `brain://chat?space=&project=&visibility=` (+ EXTRA_TEXT) = a new chat in that work project
            val u = io.github.enricof64.eri.shared.nav.BrainUri.parse(intent?.dataString ?: "")
            val project = u?.query?.get("project")?.takeIf { PROJECT_ID.matches(it) }
            val draft = intent?.getCharSequenceExtra(Intent.EXTRA_TEXT)?.toString()?.takeIf { it.isNotBlank() }?.take(MAX_DRAFT_CHARS)
            spaceRequests.value = SpaceJump(
                space, (parsed as? BrainRoute.Chat)?.conversationId, (parsed as? BrainRoute.Code)?.sessionId,
                projectId = project.takeIf { parsed is BrainRoute.Chat },
                codeProjectId = project.takeIf { parsed is BrainRoute.Code },
                private = u?.query?.get("visibility") == "private",
                draft = draft.takeIf { parsed is BrainRoute.Chat },
                announce = true,
            )
            return
        }
        if (parsed is BrainRoute.Code) {
            parsed.sessionId?.let {
                codeRequests.value = it
                // «Apri» (an action button) does not cancel its notification the way a tap does
                io.github.enricof64.eri.chat.push.ChatNotifier.clearKey(this, "code:$it")
            }
            return
        }
        if (parsed is BrainRoute.Projects) { projectsRequests.value = parsed; return }
        if (parsed is BrainRoute.Crews) { crewsRequests.value = parsed; return }
        val route = parsed as? BrainRoute.Chat ?: return
        val id = route.conversationId
        if (id != null) {
            openRequests.value = id
            return
        }
        // Only put in the composer, never sent: the user reads it and writes the question.
        intent?.getCharSequenceExtra(Intent.EXTRA_TEXT)?.toString()?.takeIf { it.isNotBlank() }
            ?.let { draftRequests.value = it.take(MAX_DRAFT_CHARS) }
    }

    /** The new chat a widget or a shortcut asks for; switches to its profile first when it names another one. */
    private fun newChat(intent: Intent) {
        // The activity is exported: only the intents this app built (widgets, shortcuts) may start a chat or the voice mode.
        if (!NewChatGuard.matches(NewChatGuard.nonce(this), intent.getStringExtra(EXTRA_NONCE))) return
        val req = ChatRequest(
            profileId = intent.getStringExtra(EXTRA_PROFILE_ID),
            agentId = intent.getStringExtra(EXTRA_AGENT_ID),
            voice = intent.getBooleanExtra(EXTRA_VOICE, false),
            // an urgent call that was answered: the first thing said in the voice chat (same guard as the rest of this intent)
            text = intent.getStringExtra(EXTRA_SEED_TEXT)?.take(MAX_SEED_CHARS).orEmpty(),
            send = !intent.getStringExtra(EXTRA_SEED_TEXT).isNullOrBlank(),
        )
        if (req.voice && intent.getBooleanExtra(EXTRA_FROM_DOOR, false)) io.github.enricof64.eri.chat.voice.VoiceDoor.shared.arm()
        else io.github.enricof64.eri.chat.voice.VoiceDoor.shared.disarm()
        val profiles = chatContainer.profiles
        val target = req.profileId?.takeIf { id -> profiles.state.value.profiles.any { it.id == id } }
        lifecycleScope.launch {
            if (target != null && profiles.state.value.active?.id != target) profiles.setActive(target)
            chatRequests.value = req
        }
    }

    companion object {
        /** From the share sheet: take the request waiting in [ChatRequestInbox]. */
        const val ACTION_OPEN_REQUEST = "io.github.enricof64.eri.chat.action.OPEN_SHARED"
        /** From a widget or a shortcut: a new chat, optionally with an agent, a profile, the voice mode. */
        const val ACTION_NEW_CHAT = "io.github.enricof64.eri.chat.action.NEW_CHAT"
        const val EXTRA_PROFILE_ID = "io.github.enricof64.eri.chat.extra.PROFILE_ID"
        const val EXTRA_AGENT_ID = "io.github.enricof64.eri.chat.extra.AGENT_ID"
        const val EXTRA_VOICE = "io.github.enricof64.eri.chat.extra.VOICE"
        /** With [EXTRA_VOICE]: the call was asked by another app of the family; hanging up goes back to it ([io.github.enricof64.eri.chat.voice.VoiceDoor]). */
        const val EXTRA_FROM_DOOR = "io.github.enricof64.eri.chat.extra.FROM_DOOR"
        /** With [EXTRA_VOICE]: a first message sent as the voice chat opens (the answered urgent call says why it rang). */
        const val EXTRA_SEED_TEXT = "io.github.enricof64.eri.chat.extra.SEED_TEXT"
        private const val MAX_SEED_CHARS = 300
        /** Per-install secret that proves an `ACTION_NEW_CHAT` intent was built by this app ([NewChatGuard]). */
        const val EXTRA_NONCE = "io.github.enricof64.eri.chat.extra.NONCE"

        fun newChatIntent(context: Context, profileId: String? = null, agentId: String? = null, voice: Boolean = false, seedText: String? = null, fromDoor: Boolean = false): Intent =
            Intent(context, MainActivity::class.java)
                .setAction(ACTION_NEW_CHAT)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_SINGLE_TOP)
                .apply {
                    putExtra(EXTRA_NONCE, NewChatGuard.nonce(context))
                    profileId?.let { putExtra(EXTRA_PROFILE_ID, it) }
                    agentId?.let { putExtra(EXTRA_AGENT_ID, it) }
                    if (voice) putExtra(EXTRA_VOICE, true)
                    if (voice && fromDoor) putExtra(EXTRA_FROM_DOOR, true)
                    seedText?.takeIf { it.isNotBlank() }?.let { putExtra(EXTRA_SEED_TEXT, it) }
                }
    }
}

/** The localised texts of offline mode (SPEC §16.9). */
fun offlineTexts(context: Context, assistantName: String): OfflineChat.Texts {
    val fmt = java.text.DateFormat.getDateTimeInstance(java.text.DateFormat.MEDIUM, java.text.DateFormat.SHORT)
    return OfflineChat.Texts(
        system = context.getString(R.string.offline_system_prompt, assistantName),
        cacheHeader = context.getString(R.string.offline_cache_header),
        date = { ms -> synchronized(fmt) { fmt.format(java.util.Date(ms)) } },
        citation = { date, kinds -> context.getString(R.string.offline_citation, date, kinds) },
        kind = { k ->
            when (k) {
                CacheKinds.TODAY -> context.getString(R.string.offline_kind_today)
                CacheKinds.MEMORIES -> context.getString(R.string.offline_kind_memories)
                CacheKinds.TASKS -> context.getString(R.string.offline_kind_tasks)
                CacheKinds.CONTACTS -> context.getString(R.string.offline_kind_contacts)
                CacheKinds.NOTIFICATIONS -> context.getString(R.string.offline_kind_notifications)
                else -> k
            }
        },
        notInstalled = context.getString(R.string.offline_unavailable, assistantName),
        noModel = context.getString(R.string.offline_no_model, assistantName),
        failed = context.getString(R.string.offline_failed),
        noAttachments = context.getString(R.string.offline_no_attachments),
    )
}

/** The personal space's name: the server's, else «Personale» in the user's language. */
fun personalName(context: Context, s: io.github.enricof64.eri.shared.spaces.SpaceSnapshot): String =
    s.spaces.firstOrNull { !it.isWork }?.name?.takeIf { it.isNotBlank() && it != "Personale" }
        ?: context.getString(R.string.space_personal)

/**
 * Server errors in the user's language, without HTTP jargon: what failed ([what], when the caller knows), the likely
 * cause, what to do, and the code to quote (the shared [ChatErrorTexts]).
 */
fun describeError(context: Context, e: Throwable, what: io.github.enricof64.eri.shared.net.ChatErrorWhat? = null): String = when {
    e is BrainApiException && e.code == "no_profile" -> context.getString(R.string.error_no_profile)
    // ERI Code / paid models (P3): e.g. 507 code.disk_low, 402 models.budget_exceeded — said plainly
    e is BrainApiException && io.github.enricof64.eri.chat.code.CodeErrors.kindOf(e.code) != null ->
        context.getString(io.github.enricof64.eri.chat.ui.codeErrorStringRes(io.github.enricof64.eri.chat.code.CodeErrors.kindOf(e.code)!!))
    // «Condensa ora» (SPEC §34.2): nothing to condense, a turn running, failed
    e is BrainApiException && e.code.startsWith("context.") && io.github.enricof64.eri.chat.conversation.ChatContextRing.errorOf(e.code) != null ->
        context.getString(io.github.enricof64.eri.chat.ui.condenseErrorRes(io.github.enricof64.eri.chat.conversation.ChatContextRing.errorOf(e.code)!!))
    e is BrainApiException && e.code == "history.forbidden" -> context.getString(R.string.error_forbidden)
    e is BrainApiException -> io.github.enricof64.eri.shared.net.ChatErrorKinds.of(e).let { info ->
        chatErrorTexts().let { it.text(info, what, detail = it.note(info, e.message)) }
    }
    else -> chatErrorTexts().text(io.github.enricof64.eri.shared.net.ChatErrorKinds.of(e), what)
}

private var errorTextsCache: Pair<java.util.Locale, io.github.enricof64.eri.chatui.ChatErrorTexts>? = null

/**
 * The shared error sentences for toasts and view-model callbacks (outside composition), rebuilt when the locale changes.
 * Resources are read on the IO dispatcher, so blocking here (errors are rare, ~30 short strings) cannot deadlock.
 */
@Synchronized
private fun chatErrorTexts(): io.github.enricof64.eri.chatui.ChatErrorTexts {
    val locale = java.util.Locale.getDefault()
    errorTextsCache?.takeIf { it.first == locale }?.let { return it.second }
    val texts = kotlinx.coroutines.runBlocking { io.github.enricof64.eri.chatui.loadChatErrorTexts() }
    errorTextsCache = locale to texts
    return texts
}

/** A deep link into a space: the space, then the conversation or the Code session it opens. */
data class SpaceJump(
    val spaceId: String,
    val conversationId: String? = null,
    val codeSessionId: String? = null,
    /** SPEC §78: start a chat in this work project (brain project id) of the space… */
    val projectId: String? = null,
    /** …private to its author instead of shared with the project. */
    val private: Boolean = false,
    /** Text for the composer of the chat it opens (never sent). */
    val draft: String? = null,
    /** Show the chat folder [folderId] in «Progetti» once there. */
    val folderId: String? = null,
    /** A new personal chat (SPEC §78: «new chat» outside a work project). */
    val newChat: Boolean = false,
    /** A deep link from outside: say «Passato a …»; a tap inside the app moves quietly. */
    val announce: Boolean = false,
    /** `brain://code?space=&project=`: a new ERI Code session on that work project. */
    val codeProjectId: String? = null,
)

/** Legacy per-profile prefs (the assistant's name used to be cached here; it lives in the profile now). Kept only so a logout wipes the old file. */
const val ME_PREFS = "chat-me-"

private val PROJECT_ID = Regex("^pr_[0-9A-HJKMNP-TV-Z]{26}$")

/** A draft handed over by another app is cut here (a chat message is not a document). */
private const val MAX_DRAFT_CHARS = 8_000

@Composable
private fun ChatApp(
    app: ChatContainer,
    openRequests: MutableStateFlow<String?>,
    draftRequests: MutableStateFlow<String?>,
    codeRequests: MutableStateFlow<String?>,
    chatRequests: MutableStateFlow<ChatRequest?>,
    spaceRequests: MutableStateFlow<SpaceJump?>,
    projectsRequests: MutableStateFlow<BrainRoute.Projects?>,
    crewsRequests: MutableStateFlow<BrainRoute.Crews?>,
    onOpenHandled: () -> Unit,
) {
    val profiles by app.profiles.state.collectAsStateWithLifecycle()
    val active = profiles.active
    val spacesState by app.spaces.state.collectAsStateWithLifecycle()
    // One account view model for the app: the account page and the 401 banner open the same dialogs.
    val account = viewModel(key = "account") { AccountViewModel(app.accounts, app.logoutHooks) }
    AccountDialogs(account, BuildConfig.SECOND_BRAIN_PACKAGE, stringResource(Res.string.logout_body))
    if (active == null) {
        ProfileOnboarding(app)
        return
    }
    // Application context: the view models outlive this activity.
    val context = LocalContext.current.applicationContext
    val describe: (Throwable) -> String = { e -> describeError(context, e) }
    val texts = ConversationViewModel.Texts(
        connectionLost = stringResource(Res.string.connection_lost),
        reconnectFailed = stringResource(Res.string.reconnect_failed),
        interrupted = stringResource(Res.string.restart_interrupted),
        unsupportedDeviceAction = stringResource(Res.string.unsupported_device_action),
        offlineCopy = stringResource(Res.string.offline_banner),
        sourceUnavailable = stringResource(Res.string.source_unavailable),
        notDelivered = stringResource(Res.string.message_not_delivered),
        replyNotFound = stringResource(Res.string.reply_not_found),
        errorText = { code ->
            io.github.enricof64.eri.chat.code.CodeErrors.kindOf(code)?.let { context.getString(io.github.enricof64.eri.chat.ui.codeErrorStringRes(it)) }
                ?: chatErrorTexts().frame(code)
        },
    )
    val offlineTexts = offlineTexts(context, BuildConfig.ASSISTANT_NAME.ifBlank { stringResource(R.string.assistant_fallback_name) })
    // SPEC §56: the active space. Personal = the keys of before; a work space gets its own
    // view models, offline copy and bus, so nothing of one world shows in the other.
    val snapshot = spacesState[active.id] ?: io.github.enricof64.eri.shared.spaces.SpaceSnapshot()
    val workSpace = SpaceRules.activeWork(snapshot)
    val vmKey = active.id + (workSpace?.let { "@" + it.id } ?: "")
    val switchedText = stringResource(Res.string.space_switched)
    val spaceGoneText = stringResource(Res.string.space_unavailable)
    LaunchedEffect(active.id) { runCatching { app.repository.refreshSpaces() } }
    // SPEC §78: the space follows the open chat; only a link from outside says so
    val selectSpace: suspend (String?, Boolean) -> Boolean = { id, announce ->
        runCatching { app.spaces.select(active.id, id) }
            .onSuccess { sp -> if (announce) Toast.makeText(context, switchedText.format(sp?.name ?: personalName(context, snapshot)), Toast.LENGTH_SHORT).show() }
            .onFailure { Toast.makeText(context, spaceGoneText, Toast.LENGTH_SHORT).show() }
            .isSuccess
    }
    var pendingFolder by remember(active.id) { mutableStateOf<String?>(null) }
    var pendingDraft by remember(active.id) { mutableStateOf<Pair<String, String>?>(null) }
    val spaceJump by spaceRequests.collectAsStateWithLifecycle()
    val jumpScope = androidx.compose.runtime.rememberCoroutineScope()
    val lastProjectPrefs = remember(active.id) { context.getSharedPreferences("chat-space-project-" + active.id.replace(Regex("[^A-Za-z0-9_-]"), "_"), Context.MODE_PRIVATE) }
    LaunchedEffect(spaceJump, active.id) {
        val j = spaceJump ?: return@LaunchedEffect
        spaceRequests.value = null
        val target = j.spaceId.takeIf(SpaceRules::isWorkId)
        if (target != workSpace?.id) {
            // a space this device has not heard of yet: ask the server before giving up
            if (target != null && app.spaces.snapshot(active.id).spaces.none { it.id == target }) runCatching { app.repository.refreshSpaces() }
            if (!selectSpace(target, j.announce)) return@LaunchedEffect
        }
        j.conversationId?.let { openRequests.value = it }
        j.codeSessionId?.let { codeRequests.value = it }
        // SPEC §78: «Apri sessione sul repo principale» (Second Brain): Code's new session on that project
        if (j.codeProjectId != null && j.codeSessionId == null) codeRequests.value = NEW_SESSION_PREFIX + j.codeProjectId
        j.folderId?.let { pendingFolder = it }
        if (j.newChat) chatRequests.value = ChatRequest()
        // SPEC §78: a chat in a work project — its folder (created on first use), then the chat
        if (target != null && j.projectId != null) {
            // the folder comes from the history list (the same one a plain folder uses); the spaces bridge is only asked to NAME a folder it must create.
            // Done in its own scope: clearing `spaceRequests` above restarts this effect, and a request cancelled by that is no failure (no toast)
            jumpScope.launch {
                try {
                    val h = app.repository.history()
                    val folder = h.projects(archived = null).firstOrNull { it.brainProjectId == j.projectId } ?: run {
                        val name = try { app.repository.spacesApi().projects(target).firstOrNull { it.id == j.projectId }?.name } catch (e: kotlinx.coroutines.CancellationException) { throw e } catch (e: Exception) { null }
                        h.createProject(io.github.enricof64.eri.shared.history.ProjectCreate(name = name?.ifBlank { null } ?: j.projectId, brainProjectId = j.projectId))
                    }
                    val conv = h.createConversation(io.github.enricof64.eri.shared.history.ConversationCreate(
                        projectId = folder.id, visibility = if (j.private) "private" else "project"))
                    lastProjectPrefs.edit().putString(target, j.projectId).apply()
                    j.draft?.let { pendingDraft = conv.id to it }
                    openRequests.value = conv.id
                } catch (e: kotlinx.coroutines.CancellationException) { throw e } catch (e: Exception) {
                    android.util.Log.w("ChatSpaceJump", "new chat in project " + j.projectId + " failed: " + e::class.simpleName + ": " + e.message)
                    Toast.makeText(context, describeError(context, e) + if (e is io.github.enricof64.eri.shared.net.BrainApiException) "" else " [" + e::class.simpleName + "]", Toast.LENGTH_LONG).show()
                }
            }
        } else if (j.draft != null && j.conversationId == null) draftRequests.value = j.draft
    }
    val bus = app.busFor(vmKey)
    val cache = remember(vmKey) { app.cacheFor(active.id, workSpace?.id) }

    // One pair of view models per profile (and space): switching starts fresh.
    // SPEC §78: with a work space «Recenti» and «Progetti» show every space at once
    val everywhere = snapshot.enabled && snapshot.spaces.any { it.isWork }
    val history = viewModel(key = "history-$vmKey" + if (everywhere) "-all" else "") {
        HistoryViewModel(app.history, cache, bus, describe, seenStore = PrefsSeenStore(context, active.id), everywhere = everywhere,
            // read in the app = out of the drawer (the launcher badge counts the drawer, not the dots)
            onListed = { known, unread -> io.github.enricof64.eri.chat.push.ChatNotifier.clearRead(context, known, unread) },
            onSeen = { id -> io.github.enricof64.eri.chat.push.ChatNotifier.clearConversation(context, id) },
            agentFilterStore = io.github.enricof64.eri.shared.history.KeyValueAgentFilterStore(
                io.github.enricof64.eri.security.PrefsKeyValueStorage(context), "eri.chat.agent_filter." + active.id))
    }
    // SPEC §263: one email-card controller per card id for this profile+space, surviving rotation and scrolling
    val mailCards = viewModel(key = "mailcards-$vmKey") {
        io.github.enricof64.eri.chat.conversation.MailCardsViewModel(
            api = { app.repository.mailCards() },
            strings = io.github.enricof64.eri.chatui.mailcard.MailCardStrings.forLanguage(Locale.getDefault().language),
        )
    }
    // brain-assist SPEC §838.11: what the person types is NOT kept by a view-model that survives a rotation: `remember`, dropped with the screen
    val secretCards = remember(vmKey) { io.github.enricof64.eri.chatui.secretcard.SecretCardRegistry(api = { app.repository.secretCards() }) }
    androidx.compose.runtime.DisposableEffect(secretCards) { onDispose { secretCards.clear() } }
    val agents = viewModel(key = "agents-$vmKey") { AgentsViewModel(app.agents, app.autonomyCacheFor(active.id), describe) }
    // SPEC §425: the roster page (offered only when the server's catalogue says so)
    val roster = viewModel(key = "roster-$vmKey") { io.github.enricof64.eri.chat.agents.RosterViewModel(app.agents, describe) }
    // brain-assist SPEC §854: crews (offered only when the server's catalogue says so)
    val crews = viewModel(key = "crews-$vmKey") { io.github.enricof64.eri.chat.agents.CrewsViewModel(io.github.enricof64.eri.chat.data.ApiCrewSource(app.repository), describe) }
    // brain-assist SPEC §857: what Classic does without asking
    val safety = viewModel(key = "safety-$vmKey") { io.github.enricof64.eri.chat.agents.SafetyViewModel(io.github.enricof64.eri.chat.data.ApiSafetySource(app.repository), describe) }
    // SPEC §421: the «Serve a te» card, in the phone's language (only en/it/fr are sent; the server knows no other)
    val needsYou = viewModel(key = "needsyou-$vmKey") {
        io.github.enricof64.eri.chat.agents.NeedsYouViewModel({ lang -> app.repository.needsYou().get(lang) }, Locale.getDefault().language)
    }
    // «Who is doing what» (the Agents hub's Now tab); null from the server = not offered
    val activity = viewModel(key = "activity-$vmKey") {
        io.github.enricof64.eri.chat.agents.ActivityViewModel({ app.repository.agentsActivity().get() }, describe)
    }
    val proposalsSource = remember(vmKey) { io.github.enricof64.eri.chatui.proposals.RepositoryProposalsSource(app.repository) }
    // The recent agents become launcher / Direct Share shortcuts and the buttons of the «ERI rapido» widget.
    val agentList = agents.state.collectAsStateWithLifecycle().value.agents
    LaunchedEffect(active.id, agentList) {
        if (agentList.isNotEmpty()) io.github.enricof64.eri.chat.share.AgentShortcuts.publish(context, active.id, agentList)
    }
    // SPEC §767: the messages written without a connection wait on the phone and go when the server answers, as in ERI Chat on iOS.
    // Personal chats only (a work chat is never kept in the queue, SPEC §404.5): the work space's view model is built without it.
    val chatQueue = if (workSpace == null) remember(active.id) { app.queueFor(active.id) } else null
    val conversation = viewModel(key = "conversation-$vmKey") {
        ConversationViewModel(
            source = app.history,
            cache = cache,
            bus = bus,
            connect = { hello -> app.repository.assistSocket(inSpace = true).connect(hello) },
            hello = { sessionId ->
                ClientMessage.Hello(
                    deviceId = app.deviceId,
                    appVersion = BuildConfig.VERSION_NAME,
                    lang = Locale.getDefault().language.ifBlank { "en" },
                    mode = AssistMode.APP,
                    tts = false,
                    sessionId = sessionId,
                    client = ConversationViewModel.CHAT_CLIENT,
                    // SPEC §263: this screen draws the email composer card (ConversationPane / MessageItem)
                    cards = listOf("mail", "secret"),
                )
            },
            readAttachment = { a -> readAttachment(context.contentResolver, a) },
            reasoningModel = BuildConfig.REASONING_MODEL.ifBlank { null },
            texts = texts,
            describe = describe,
            // offline answers come from Second Brain's PERSONAL cache: never in a work space (design §3.5)
            offline = if (workSpace != null) null else OfflineChat(
                app.localBrain, app.pendingFor(active.id), app.reachability, offlineTexts,
                ownerServer = active.serverUrl, ownerUserId = active.userId,
            ),
            offlineQueue = chatQueue?.model,
            reasoningStore = PrefsReasoningStore(context, active.id),
            // SPEC §37.3: «Mostra il ragionamento», cached per profile
            chatPrefsStore = io.github.enricof64.eri.chat.data.PrefsChatPrefsStore(context, active.id),
            models = io.github.enricof64.eri.chat.conversation.ApiChatModelSource(app.repository),
            // inline approval cards decide with the ACTIVE profile (the one whose socket showed them)
            // SPEC §33: an in-chat timer also sets the phone's Clock timer (one alarm only)
            phoneTimer = { seconds, label -> ClockTimer.start(context.applicationContext, seconds, label) },
            // SPEC §33.4: in the background the Clock waits for the user (Android blocks the intent)
            clockHost = AndroidClockTimerHost(context.applicationContext, active.id),
            // SPEC §40: the phone's position when the server asks (permission on first use)
            phoneLocation = io.github.enricof64.eri.chat.ui.chatLocationTool(context, active.id),
            // SPEC §16.8.1: a sent message stays on the phone until the server has stored it
            outboxStore = io.github.enricof64.eri.chat.data.PrefsOutboxStore(context, active.id),
            decideApproval = { id, decision, nonce, remember ->
                (app.sections(null) ?: throw BrainApiException(0, "no_profile", "")).decideApproval(id, decision, nonce, remember)
            },
            approvalImageSource = { id ->
                (app.sections(null) ?: throw BrainApiException(0, "no_profile", "")).approvalImage(id)
            },
            decideBatch = { req ->
                (app.sections(null) ?: throw BrainApiException(0, "no_profile", "")).decideBatch(req)
            },
            describeWhat = { e, what -> describeError(context, e, what) },
        )
    }

    // Back in the foreground: a turn that kept running on the server while the
    // app was away is re-attached, or its finished answer shown (SPEC §16.8).
    LifecycleStartEffect(conversation, chatQueue) {
        conversation.onForeground()
        chatQueue?.onForeground()
        onStopOrDispose { conversation.onBackground() }
    }
    androidx.compose.runtime.DisposableEffect(conversation, chatQueue) {
        chatQueue?.attach(conversation)
        onDispose { chatQueue?.detach(conversation) }
    }

    val artifacts = viewModel(key = "artifacts-$vmKey") {
        ArtifactViewHolder(ApiArtifactSource(app.repository), describe, lang = Locale.getDefault().language)
    }.model
    val library = viewModel(key = "artifact-library-$vmKey") { ArtifactLibraryViewModel(ApiArtifactSource(app.repository), describe) }

    // The assistant's name: the server decides (`/v1/me` → assistant_name, per person); the profile caches the last value
    // it gave (no generic name flashing at start), then the build's default.
    val fallbackName = BuildConfig.ASSISTANT_NAME.ifBlank { stringResource(R.string.assistant_fallback_name) }
    val assistantName = io.github.enricof64.eri.shared.model.AssistantNames.resolve(null, active.assistantName, fallbackName)
    var userName by remember(active.id) { mutableStateOf(active.displayName ?: active.userId ?: active.name) }
    // the empty chat's greeting: the real name only (an id or a profile label would read oddly)
    var userDisplayName by remember(active.id) { mutableStateOf(active.displayName?.trim()?.takeIf { it.isNotEmpty() }) }
    LaunchedEffect(active.id) {
        val me = runCatching { app.repository.api().me() }.getOrNull()
        // refresh at session bootstrap: the answer is cached in the profile and recomposes every surface
        me?.let { app.repository.applyMe(active.id, it) }
        me?.personName()?.let { personName -> userName = personName; userDisplayName = personName }
    }
    // Shared accounts this profile can write to (family projects): the scope minus the user.
    val sharedAccounts = io.github.enricof64.eri.chat.studio.SharedAccounts.of(active.scope, active.userId, workSpace != null)

    val automation = remember { ApiAutomationSource(app.repository) }
    val mcp = viewModel(key = "mcp-$vmKey") { McpViewModel(automation, describe) }
    val schedules = viewModel(key = "schedules-$vmKey") { SchedulesViewModel(automation, describe) }
    val studio = viewModel(key = "studio-$vmKey") {
        io.github.enricof64.eri.chat.studio.StudioViewModel(io.github.enricof64.eri.chat.studio.ApiStudioSource(app.repository) { app.sections(null) }, describe)
    }
    val projectFolders = viewModel(key = "project-folders-$vmKey") {
        ProjectFoldersViewModel(ApiProjectFolderSource(app.repository), describe)
    }
    val chatSettings = viewModel(key = "chat-settings-$vmKey") {
        io.github.enricof64.eri.chat.settings.ChatSettingsViewModel(
            io.github.enricof64.eri.chat.settings.ApiChatSettingsSource(
                app.history, { app.sections(null) }, io.github.enricof64.eri.chat.conversation.ApiChatModelSource(app.repository),
                // the name is cached in the profile by the repository, so every screen follows at once
                object : io.github.enricof64.eri.chat.settings.AssistantNameBackend {
                    override suspend fun current() = app.repository.api().me().let { me ->
                        app.repository.applyMe(active.id, me)
                        me.assistantName?.trim()?.takeIf { it.isNotEmpty() }?.let { io.github.enricof64.eri.shared.model.AssistantNameInfo(it, me.assistantNameSource) }
                    }
                    override suspend fun set(name: String?): io.github.enricof64.eri.shared.model.AssistantNameInfo? {
                        val now = app.repository.setAssistantName(name, active.id)
                        return now?.let { io.github.enricof64.eri.shared.model.AssistantNameInfo(it, app.repository.profiles.state.value.profiles.firstOrNull { p -> p.id == active.id }?.assistantNameSource) }
                    }
                },
            ), describe
        )
    }

    val code = viewModel(key = "code-$vmKey") {
        io.github.enricof64.eri.chat.code.CodeViewModel(
            io.github.enricof64.eri.chat.code.ApiCodeSource(app.repository) { app.sections(null) }, describe)
    }

    // SPEC §26.3: the Code stream says «on screen»; in the background it closes, so approvals arrive as a push
    LifecycleStartEffect(code) {
        code.onForeground()
        onStopOrDispose { code.onBackground() }
    }

    val online by app.reachability.onlineFlow.collectAsStateWithLifecycle()
    // the phone's network going away is known at once (a message written now waits, no attempt); coming back sends what waits
    LaunchedEffect(online, chatQueue) { chatQueue?.networkChanged(online) }
    // The server rejected the token (401 anywhere): a banner with "Change token", instead of a stuck app.
    // SPEC §40: the chat on screen = a position may be read; the permission dialog lives here
    io.github.enricof64.eri.chat.ui.LocationPermissionHost()
    WithTokenBanner(account) {
    // a card the person finished makes one turn that carries only its id (the server writes the note from the card row)
    val finishScope = androidx.compose.runtime.rememberCoroutineScope()
    LaunchedEffect(secretCards, conversation) {
        secretCards.onFinished = { w ->
            finishScope.launch {
                val shown = org.jetbrains.compose.resources.getString(Res.string.secret_card_sent)
                (conversation.temporaryVm.value ?: conversation).sendSecretCardFollowUp(w.id, shown)
            }
        }
    }
    val secureScreen = LocalContext.current.let { c -> remember(c) { (c as? android.app.Activity)?.let { io.github.enricof64.eri.chat.ui.WindowSecureScreen(it) } } }
    val homePlatform = LocalContext.current.let { activity -> remember(activity) { io.github.enricof64.eri.chat.ui.AndroidChatHomePlatform(activity) } }
    androidx.compose.runtime.CompositionLocalProvider(
        io.github.enricof64.eri.chatui.mailcard.LocalMailCards provides mailCards.registry,
        io.github.enricof64.eri.chatui.secretcard.LocalSecretCards provides secretCards,
        io.github.enricof64.eri.chatui.secretcard.LocalSecureScreen provides secureScreen,
        io.github.enricof64.eri.chatui.sources.LocalPdfPlatform provides homePlatform.pdfPlatform,
        io.github.enricof64.eri.ui.theme.LocalAssistantName provides assistantName,
    ) {
    ChatHome(
        platform = homePlatform,
        history = history,
        conversation = conversation,
        artifacts = artifacts,
        agents = agents,
        appName = stringResource(R.string.app_name),
        assistantName = assistantName,
        sharedAccounts = sharedAccounts,
        openRequests = openRequests,
        onOpenRequestHandled = onOpenHandled,
        mcp = mcp,
        schedules = schedules,
        roster = roster,
        crews = crews,
        safety = safety,
        needsYou = needsYou,
        activity = activity,
        proposals = proposalsSource,
        queue = chatQueue,
        studio = studio,
        projectFolders = projectFolders,
        projectMemory = remember(app) { io.github.enricof64.eri.chat.ui.AutoProjectMemory(io.github.enricof64.eri.chat.ui.SectionsProjectMemory { app.repository.sections() }, io.github.enricof64.eri.chat.ui.WorkProjectMemory { app.repository.sharedFolders() }) },
        projectHub = androidx.compose.ui.platform.LocalContext.current.let { hostCtx ->
            remember(app) {
                io.github.enricof64.eri.chat.ui.WikiProjectHub(openBrain = { id ->
                    runCatching { hostCtx.startActivity(android.content.Intent(android.content.Intent.ACTION_VIEW, android.net.Uri.parse("brain://project/$id?section=brain")).addFlags(android.content.Intent.FLAG_ACTIVITY_NEW_TASK)) }
                }) { app.repository.let { r -> r.clientFor(r.profiles.state.value.active?.id.orEmpty(), { u, t, h -> io.github.enricof64.eri.wiki.WikiApi(u, t, h) }) } }
            }
        },
        projectTasks = remember(app) {
            io.github.enricof64.eri.tasks.ui.ApiProjectTasksRemote { app.repository.let { r -> r.clientFor(r.profiles.state.value.active?.id.orEmpty(), { u, t, h -> io.github.enricof64.eri.tasks.data.TasksApi(u, t, h) }) } }
        },
        projectSharing = androidx.compose.runtime.rememberCoroutineScope().let { sc ->
            remember(app, sc) { io.github.enricof64.eri.chat.ui.ProjectSharing(sc, { app.repository.sharedFolders() }, { app.repository.history().info().sharedFolders }) }
        },
        library = library,
        userName = userName,
        userDisplayName = userDisplayName,
        personId = active.userId,
        reachability = app.reachability,
        draftRequests = draftRequests,
        onDraftRequestHandled = { draftRequests.value = null },
        code = code,
        codeRequests = codeRequests,
        onCodeRequestHandled = { codeRequests.value = null },
        projectsRequests = projectsRequests,
        onProjectsRequestHandled = { projectsRequests.value = null },
        crewsRequests = crewsRequests,
        onCrewsRequestHandled = { crewsRequests.value = null },
        chatRequests = chatRequests,
        onChatRequestHandled = { chatRequests.value = null },
        spaces = io.github.enricof64.eri.chat.ui.ChatSpaces(
            snapshot = snapshot,
            active = workSpace,
            personalName = personalName(context, snapshot),
            onSelect = { id -> selectSpace(id, false) },
            projects = { id -> app.repository.spacesApi().projects(id) },
            startWorkChat = { project, private ->
                val h = app.repository.history()
                // the project's chat folder (SPEC §54.3): one per project, created on first use
                val folder = h.projects(archived = null).firstOrNull { it.brainProjectId == project.id }
                    ?: h.createProject(io.github.enricof64.eri.shared.history.ProjectCreate(name = project.name.ifBlank { project.id }, brainProjectId = project.id))
                val conv = h.createConversation(io.github.enricof64.eri.shared.history.ConversationCreate(
                    projectId = folder.id, visibility = if (private) "private" else "project"))
                lastProjectPrefs.edit().putString(workSpace?.id ?: "", project.id).apply()
                conv.id
            },
            lastProject = { lastProjectPrefs.getString(workSpace?.id ?: "", null) },
            openIn = { sid, cid ->
                val personal = "personal:" + (active.userId ?: "")
                spaceRequests.value = SpaceJump(sid ?: personal, conversationId = cid, newChat = cid == null)
            },
            startIn = { sid, pid, private -> spaceRequests.value = SpaceJump(sid, projectId = pid, private = private) },
            startCodeIn = { sid, pid -> spaceRequests.value = SpaceJump(sid, codeProjectId = pid) },
            openProjectIn = { sid, fid -> spaceRequests.value = SpaceJump(sid ?: ("personal:" + (active.userId ?: "")), folderId = fid) },
            createWorkProject = { sid, name -> app.repository.spacesApi().createProject(sid, name) },
            pendingFolder = pendingFolder,
            onPendingFolderHandled = { pendingFolder = null },
            pendingDraft = pendingDraft,
            onPendingDraftHandled = { pendingDraft = null },
            otherMembers = { sid -> runCatching { app.repository.spacesApi().members(sid).members.size > 1 }.getOrNull() },
        ),
        settingsPage = { onClose, onOpenSafety, modifier ->
            io.github.enricof64.eri.chat.ui.ChatSettingsPage(
                chatSettings,
                io.github.enricof64.eri.chat.ui.SettingsSlots(
                    account = { AccountSection(account, online) },
                    notifications = { io.github.enricof64.eri.chat.ui.NotificationsSection(Modifier.padding(bottom = io.github.enricof64.eri.ui.theme.Space.md)) },
                    location = { io.github.enricof64.eri.chat.ui.LocationSection(active.id, Modifier.padding(bottom = io.github.enricof64.eri.ui.theme.Space.md)) },
                    appearance = { io.github.enricof64.eri.ui.components.BrainThemePicker() }
                ),
                onOpenSafety = onOpenSafety,
                onClose = { onClose(); conversation.loadChatPrefs() },
                modifier = modifier
            )
        },
    )
    }
    }
}

/** Onboarding from core:onboarding, plus "use the Second Brain profile" when that app can share it. */
@Composable
private fun ProfileOnboarding(app: ChatContainer) {
    val ctx = LocalContext.current
    val localRes = LocalResources.current
    val vm = viewModel(key = "onboarding") { OnboardingViewModel(app.repository) }
    var invite by remember { mutableStateOf<ProfileInvite?>(null) }
    val notShared = stringResource(Res.string.second_brain_profile_not_shared)
    val cameraDenied = stringResource(Res.string.qr_camera_denied)

    val importProfile = rememberLauncherForActivityResult(ImportSharedProfile(BuildConfig.SECOND_BRAIN_PACKAGE)) { shared ->
        if (shared != null) invite = shared else Toast.makeText(ctx, notShared, Toast.LENGTH_SHORT).show()
    }
    val canImport = remember { ProfileSharePlatform.canShare(ctx, BuildConfig.SECOND_BRAIN_PACKAGE) }
    val scanQr = rememberQrScanner { r ->
        when (r) {
            is QrScanResult.Read -> when (val p = r.parse) {
                is InviteParse.Ok -> invite = p.invite
                is InviteParse.Invalid -> Toast.makeText(ctx, localRes.getString(R.string.qr_invalid, p.reason), Toast.LENGTH_LONG).show()
            }
            QrScanResult.CameraDenied -> Toast.makeText(ctx, cameraDenied, Toast.LENGTH_LONG).show()
            QrScanResult.Cancelled -> Unit
        }
    }

    OnboardingScreen(
        vm = vm,
        isFirstProfile = true,
        onDone = { invite = null },
        onBack = null,
        onScanQr = scanQr,
        invite = invite,
        firstProfileTitle = stringResource(R.string.app_name),
        firstProfileSubtitle = stringResource(Res.string.onboarding_subtitle),
        defaultServerUrl = BuildConfig.DEFAULT_SERVER_URL,
        oidcApp = "chat",
        extraAction = if (canImport) {
            {
                OutlinedButton(
                    onClick = { importProfile.launch(Unit) },
                    shape = MaterialTheme.shapes.medium,
                    modifier = Modifier.fillMaxWidth().height(50.dp),
                ) { Text(stringResource(Res.string.use_second_brain_profile)) }
            }
        } else null,
    )
}
