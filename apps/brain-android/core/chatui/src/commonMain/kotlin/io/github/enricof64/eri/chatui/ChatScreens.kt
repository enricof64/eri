package io.github.enricof64.eri.chatui

import androidx.compose.material.icons.rounded.GraphicEq
import androidx.compose.ui.platform.LocalClipboardManager
import androidx.compose.ui.text.AnnotatedString
import kotlinx.coroutines.delay
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.Groups
import androidx.compose.material.icons.rounded.SmartToy
import androidx.compose.material.icons.rounded.Search
import androidx.compose.material.icons.rounded.MoreVert
import androidx.compose.material.icons.rounded.PushPin
import androidx.compose.material3.IconButton
import androidx.compose.ui.text.input.ImeAction
import io.github.enricof64.eri.chatui.resources.chat_search_clear
import io.github.enricof64.eri.chatui.resources.chat_search_empty
import io.github.enricof64.eri.chatui.resources.chat_search_hint
import androidx.compose.animation.AnimatedContent
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawing
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.rounded.Add
import androidx.compose.material.icons.rounded.ArrowUpward
import androidx.compose.material.icons.rounded.Mic
import androidx.compose.material.icons.rounded.Stop
import androidx.compose.material3.Icon
import androidx.compose.material3.Surface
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
import androidx.compose.runtime.collectAsState
import kotlinx.coroutines.launch
import io.github.enricof64.eri.chat.ui.FeedbackDialog
import io.github.enricof64.eri.chat.ui.MessageActions
import io.github.enricof64.eri.chat.ui.MessageItem
import io.github.enricof64.eri.chat.ui.ReplySwipe
import io.github.enricof64.eri.chat.ui.ReplyChip
import io.github.enricof64.eri.chat.ui.chatOrbLink
import io.github.enricof64.eri.chat.ui.rememberReplyReduceMotion
import io.github.enricof64.eri.chat.conversation.AskCards
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.input.KeyboardCapitalization
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chat.conversation.ConversationReducer
import io.github.enricof64.eri.chat.conversation.ConversationState
import io.github.enricof64.eri.chat.conversation.ReplyQuote
import io.github.enricof64.eri.chat.conversation.Role
import io.github.enricof64.eri.chat.conversation.UiMessage
import io.github.enricof64.eri.chatui.resources.Res
import io.github.enricof64.eri.chatui.resources.*
import io.github.enricof64.eri.shared.history.HistoryConversation
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.ui.components.BrainOutlineIconButton
import io.github.enricof64.eri.ui.components.ChatMarkdownLabels
import io.github.enricof64.eri.ui.components.ErrorState
import io.github.enricof64.eri.ui.components.EriOrb
import io.github.enricof64.eri.ui.components.OrbMode
import io.github.enricof64.eri.ui.components.OrbStyle
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringResource

/**
 * Builds the [ChatHost] of a chat screen: strings come from the localised resources, the controller lives as
 * long as the composition and closes its socket when it leaves.
 */
@Composable
fun rememberChatHost(
    backend: ChatBackend,
    hello: () -> ClientMessage.Hello,
    voice: ChatVoiceHook? = null,
    /** Where the composer's per-chat model and reasoning choice is kept; null = no model picker, thinking selector, Deep Search or ring. */
    composerPrefs: io.github.enricof64.eri.chatui.composer.ComposerPrefs? = null,
    /** The language of the email card's texts: `it` for Italian, English otherwise. */
    mailLang: String = hello().lang,
    /** The platform's microphone (and pickers) for the composer; null = none. */
    tools: io.github.enricof64.eri.chatui.composer.ComposerTools? = null,
    /** The unlock in front of an approve in the chat (Face ID / passcode on iOS); null = «Deny» only. */
    approvalGate: io.github.enricof64.eri.chatui.code.ApprovalGate? = null,
    /** The offline queue and copy of the active profile (SPEC §392); null = none (ERI Brain's Chat tab). */
    offlineStores: io.github.enricof64.eri.chatui.offline.OfflineStores? = null,
    /** Last-seen times for the list's «unread» dots (the device's storage on iOS); null = kept in memory only. */
    seenStore: ChatSeenStore? = null,
    /** The phone's timer and location for the server's `device_action` (SPEC §400); null = none declared. */
    deviceTools: io.github.enricof64.eri.chatui.phone.ChatDeviceTools? = null,
    /** Where focus mode is remembered (the device's storage on iOS); null = memory only. */
    focusStore: io.github.enricof64.eri.chatui.focus.FocusStore? = null,
    /** Where the list's agent filter is remembered (SPEC §432; the device's storage on iOS); null = memory only. */
    agentFilterStore: io.github.enricof64.eri.shared.history.AgentFilterStore? = null,
): ChatHost {
    val scope = rememberCoroutineScope()
    val errs = rememberChatErrorTexts()
    val lost = stringResource(Res.string.chat_connection_lost)
    val failed = stringResource(Res.string.chat_reconnect_failed)
    val replyNotFound = stringResource(Res.string.chat_reply_not_found)
    val controller = remember(backend) {
        ChatHost(
            backend = backend,
            scope = scope,
            hello = hello,
            // Never the exception's own text (English, technical, sometimes the server's): a short localised sentence by kind.
            describe = { e -> errs.text(e) },
            describeWhat = { e, at -> errs.text(e, at) },
            describeFrame = { code -> errs.frame(code) },
            connectionLost = lost,
            reconnectFailed = failed,
            replyNotFound = replyNotFound,
            seenStore = seenStore ?: MemoryChatSeenStore(),
            focusStore = focusStore,
            agentFilterStore = agentFilterStore ?: io.github.enricof64.eri.shared.history.MemoryAgentFilterStore(),
            voice = voice,
            composerPrefs = composerPrefs,
            tools = tools,
            approvalGate = approvalGate,
            deviceTools = deviceTools,
            // SPEC §714: with the device's storage the outbox and the «show thinking» choice survive the app being killed; own keys,
            // shared with nothing else (the temporary chat never gets them)
            outboxStore = offlineStores?.let { o -> io.github.enricof64.eri.chat.data.KvOutboxStore(o.kv, o.profileId) }
                ?: io.github.enricof64.eri.chat.conversation.MemoryOutboxStore(),
            chatPrefsStore = offlineStores?.let { o -> io.github.enricof64.eri.chat.data.KvChatPrefsStore(o.kv, o.profileId) }
                ?: io.github.enricof64.eri.chat.conversation.MemoryChatPrefsStore(),
            offline = offlineStores?.let { o ->
                io.github.enricof64.eri.chatui.offline.OfflineModel(backend, io.github.enricof64.eri.chatui.offline.PendingStore(o.kv, o.profileId), o.cache, scope, hello)
            },
            mailCards = io.github.enricof64.eri.chatui.mailcard.MailCardRegistry(
                api = { backend.mailCards() },
                now = { kotlin.time.Clock.System.now().toEpochMilliseconds() },
                strings = io.github.enricof64.eri.chatui.mailcard.MailCardStrings.forLanguage(mailLang),
            ),
        )
    }
    DisposableEffect(controller) { onDispose { controller.close() } }
    return controller
}

/** Which short, localised sentence a failure gets. Pure, so it is tested without the resources. */
object ChatErrors {
    fun describe(e: Throwable, auth: String, offline: String, server: String, generic: String): String {
        val api = e as? BrainApiException ?: return generic
        return when {
            api.isAuth -> auth
            api.isNetwork -> offline
            api.status >= 500 -> server
            else -> generic
        }
    }
}

/** ERI Chat: the list of chats, and a conversation over it. The one screen Android and iOS share. */
@Composable
fun ChatRoot(
    controller: ChatHost,
    modifier: Modifier = Modifier,
    panel: ChatPanelHost? = null,
    /** What the platform adds to the Settings page (the account card); only used when the backend has the list menu. */
    settings: io.github.enricof64.eri.chatui.more.ChatSettingsHost? = null,
    /** DEBUG SEAM: open this page of the list menu at start. */
    startPage: io.github.enricof64.eri.chatui.more.ChatPage? = null,
) {
    val state by controller.state.collectAsState()
    val temporary by controller.temporary.collectAsState()
    var page by remember { mutableStateOf(startPage.takeIf { controller.more != null }) }
    LaunchedEffect(controller) { controller.refreshList() }
    // SPEC §392: back in front = send what waits, look again at an offline copy (only where the host has the offline queue)
    val front = io.github.enricof64.eri.chatui.code.rememberAppInFront()
    var wasFront by remember { mutableStateOf(front) }
    LaunchedEffect(front) { if (front && !wasFront) controller.onForeground(); wasFront = front }
    androidx.compose.runtime.CompositionLocalProvider(io.github.enricof64.eri.chatui.mailcard.LocalMailCards provides controller.mailCards) {
        Surface(modifier.fillMaxSize(), color = BrainTheme.colors.bg) {
            Box(Modifier.fillMaxSize().windowInsetsPadding(WindowInsets.safeDrawing)) {
                // SPEC §713: a temporary chat takes the whole screen; nothing under it is touched
                val temp = temporary
                if (temp != null) io.github.enricof64.eri.chat.temporary.TemporaryChatScreen(
                    temp, assistantName = stringResource(Res.string.chat_reply_assistant),
                    onClose = controller::closeTemporaryChat, newChat = controller::startTemporaryChat)
                else AnimatedContent(targetState = state.open, label = "chat-screen") { open ->
                    when {
                        open -> ChatPane(controller)
                        panel != null && panel.pageOpen -> panel.Page()
                        page != null -> io.github.enricof64.eri.chatui.more.ChatMorePage(page!!, controller, settings, onClose = { page = null })
                        else -> ChatListScreen(controller, state.list, panel, onPage = { page = it })
                    }
                }
            }
        }
    }
}

/** Shown instead of the chat when there is no profile yet (the onboarding screen replaces this). */
@Composable
fun NoProfileScreen(modifier: Modifier = Modifier) {
    val c = BrainTheme.colors
    Surface(modifier.fillMaxSize(), color = c.bg) {
        Column(Modifier.fillMaxSize().windowInsetsPadding(WindowInsets.safeDrawing).padding(Space.xl), horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.Center) {
            EriOrb(size = 160.dp, style = OrbStyle.Hero)
            Spacer(Modifier.height(Space.lg))
            Text(stringResource(Res.string.chat_no_profile_title), style = BrainType.cardTitle, color = c.t1)
            Spacer(Modifier.height(Space.xs))
            Text(stringResource(Res.string.chat_no_profile_body), style = BrainType.bodySmall, color = c.t3)
        }
    }
}
