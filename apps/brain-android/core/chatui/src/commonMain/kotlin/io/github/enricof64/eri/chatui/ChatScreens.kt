package io.github.enricof64.eri.chatui

import androidx.compose.material.icons.rounded.Check
import androidx.compose.material.icons.rounded.ContentCopy
import androidx.compose.ui.platform.LocalClipboardManager
import androidx.compose.ui.text.AnnotatedString
import io.github.enricof64.eri.chatui.resources.chat_copy_answer
import kotlinx.coroutines.delay
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.Search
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
import io.github.enricof64.eri.chat.conversation.Role
import io.github.enricof64.eri.chat.conversation.StepTimeline
import io.github.enricof64.eri.chat.conversation.UiMessage
import io.github.enricof64.eri.chat.conversation.Waiting
import io.github.enricof64.eri.chatui.resources.Res
import io.github.enricof64.eri.chatui.resources.*
import io.github.enricof64.eri.shared.history.HistoryConversation
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.ui.components.BrainOutlineIconButton
import io.github.enricof64.eri.ui.components.ChatMarkdown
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
 * Builds the [ChatController] of a chat screen: strings come from the localised resources, the controller lives as
 * long as the composition and closes its socket when it leaves.
 */
@Composable
fun rememberChatController(
    backend: ChatBackend,
    hello: () -> ClientMessage.Hello,
    voice: ChatVoiceHook? = null,
): ChatController {
    val scope = rememberCoroutineScope()
    val auth = stringResource(Res.string.chat_error_auth)
    val generic = stringResource(Res.string.chat_error_generic)
    val lost = stringResource(Res.string.chat_connection_lost)
    val failed = stringResource(Res.string.chat_reconnect_failed)
    val controller = remember(backend) {
        ChatController(
            backend = backend,
            scope = scope,
            hello = hello,
            describe = { e -> if (e is BrainApiException && e.isAuth) auth else e.message?.takeIf { it.isNotBlank() } ?: generic },
            connectionLost = lost,
            reconnectFailed = failed,
            voice = voice,
        )
    }
    DisposableEffect(controller) { onDispose { controller.close() } }
    return controller
}

/** ERI Chat: the list of chats, and a conversation over it. The one screen Android and iOS share. */
@Composable
fun ChatRoot(controller: ChatController, modifier: Modifier = Modifier) {
    val state by controller.state.collectAsState()
    LaunchedEffect(controller) { controller.refreshList() }
    Surface(modifier.fillMaxSize(), color = BrainTheme.colors.bg) {
        Box(Modifier.fillMaxSize().windowInsetsPadding(WindowInsets.safeDrawing)) {
            AnimatedContent(targetState = state.open, label = "chat-screen") { open ->
                if (open) ConversationScreen(controller, state) else ChatListScreen(controller, state.list)
            }
        }
    }
}

// ── list ─────────────────────────────────────────────────────────────────────

@Composable
fun ChatListScreen(controller: ChatController, list: ChatListState) {
    val c = BrainTheme.colors
    Column(Modifier.fillMaxSize()) {
        Row(
            Modifier.fillMaxWidth().padding(horizontal = Space.gutter, vertical = Space.md),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            EriOrb(size = 32.dp, style = OrbStyle.TopBar, animate = false)
            Spacer(Modifier.size(Space.md))
            Text(stringResource(Res.string.chat_title), style = BrainType.screenTitle, color = c.t1, modifier = Modifier.weight(1f))
            BrainOutlineIconButton(Icons.Rounded.Add, stringResource(Res.string.chat_new), onClick = controller::newChat)
        }
        if (list.loaded || list.query.isNotEmpty()) SearchField(list.query, controller::search)
        when {
            list.loaded && list.items.isEmpty() && list.query.isNotBlank() && !list.searching -> Box(Modifier.fillMaxWidth().padding(Space.xl), contentAlignment = Alignment.Center) {
                Text(stringResource(Res.string.chat_search_empty), style = BrainType.bodySmall, color = c.t3)
            }
            list.error != null && list.items.isEmpty() -> ErrorState(
                title = stringResource(if (list.offline) Res.string.chat_offline_title else Res.string.chat_error_title),
                message = if (list.offline) stringResource(Res.string.chat_offline_body) else list.error,
                actionLabel = stringResource(Res.string.chat_retry),
                onAction = controller::refreshList,
                modifier = Modifier.padding(top = Space.xxl),
            )
            !list.loaded -> Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                EriOrb(size = 96.dp, mode = OrbMode.THINKING)
            }
            list.items.isEmpty() -> EmptyList(controller)
            else -> LazyColumn(Modifier.fillMaxSize()) {
                items(list.items, key = { it.id }) { cv -> ConversationRow(cv) { controller.open(cv.id) } }
            }
        }
    }
}

@Composable
private fun SearchField(query: String, onQuery: (String) -> Unit) {
    val c = BrainTheme.colors
    Row(
        Modifier.fillMaxWidth().padding(horizontal = Space.gutter, vertical = Space.xs)
            .clip(RoundedCornerShape(14.dp)).background(c.s2).padding(horizontal = Space.md, vertical = Space.sm),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Icon(Icons.Rounded.Search, null, Modifier.size(18.dp), tint = c.t3)
        Spacer(Modifier.size(Space.sm))
        Box(Modifier.weight(1f)) {
            if (query.isEmpty()) Text(stringResource(Res.string.chat_search_hint), style = BrainType.body, color = c.t3)
            BasicTextField(
                value = query, onValueChange = onQuery, singleLine = true,
                textStyle = BrainType.body.copy(color = c.t1),
                cursorBrush = SolidColor(c.t1),
                keyboardOptions = KeyboardOptions(imeAction = ImeAction.Search),
                modifier = Modifier.fillMaxWidth(),
            )
        }
        if (query.isNotEmpty()) {
            IconButton(onClick = { onQuery("") }, Modifier.size(24.dp)) {
                Icon(Icons.Rounded.Close, stringResource(Res.string.chat_search_clear), Modifier.size(16.dp), tint = c.t3)
            }
        }
    }
}

@Composable
private fun EmptyList(controller: ChatController) {
    val c = BrainTheme.colors
    Column(Modifier.fillMaxSize().padding(Space.xl), horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.Center) {
        EriOrb(size = 180.dp, style = OrbStyle.Hero)
        Spacer(Modifier.height(Space.lg))
        Text(stringResource(Res.string.chat_empty_title), style = BrainType.cardTitle, color = c.t1)
        Spacer(Modifier.height(Space.xs))
        Text(stringResource(Res.string.chat_empty_body), style = BrainType.bodySmall, color = c.t3)
        Spacer(Modifier.height(Space.lg))
        TextButton(onClick = controller::newChat) { Text(stringResource(Res.string.chat_new), color = c.t1) }
    }
}

@Composable
private fun ConversationRow(cv: HistoryConversation, onClick: () -> Unit) {
    val c = BrainTheme.colors
    Column(Modifier.fillMaxWidth().clickable(onClick = onClick).padding(horizontal = Space.gutter, vertical = Space.md)) {
        Text(cv.title.ifBlank { stringResource(Res.string.chat_untitled) }, style = BrainType.cardTitle, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis)
        val age = relativeAge(cv.updatedAt)
        if (age != null) Text(age, style = BrainType.meta, color = c.t3, modifier = Modifier.padding(top = 2.dp))
        val sub = cv.preview.ifBlank { cv.summary }
        if (sub.isNotBlank()) Text(sub, style = BrainType.meta, color = c.t3, maxLines = 2, overflow = TextOverflow.Ellipsis, modifier = Modifier.padding(top = 2.dp))
    }
    Box(Modifier.fillMaxWidth().padding(horizontal = Space.gutter).height(1.dp).background(c.line))
}

// ── conversation ─────────────────────────────────────────────────────────────

@Composable
fun ConversationScreen(controller: ChatController, screen: ChatScreenState) {
    val s = screen.conversation
    val c = BrainTheme.colors
    Column(Modifier.fillMaxSize()) {
        ConversationHeader(s, onBack = controller::back)
        Box(Modifier.weight(1f).fillMaxWidth()) {
            when {
                s.error != null && s.messages.isEmpty() -> ErrorState(
                    title = stringResource(if (screen.openOffline) Res.string.chat_offline_title else Res.string.chat_error_title),
                    message = if (screen.openOffline) stringResource(Res.string.chat_offline_body) else s.error.orEmpty(),
                    actionLabel = stringResource(Res.string.chat_retry),
                    onAction = controller::reload,
                    modifier = Modifier.padding(top = Space.xxl),
                )
                s.loading -> Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) { EriOrb(size = 96.dp, mode = OrbMode.THINKING) }
                s.messages.isEmpty() -> Column(Modifier.fillMaxSize(), horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.Center) {
                    EriOrb(size = 200.dp, style = OrbStyle.Hero)
                    Spacer(Modifier.height(Space.lg))
                    Text(stringResource(Res.string.chat_greeting), style = BrainType.display, color = c.t1)
                }
                else -> MessageList(controller, s)
            }
        }
        Composer(controller, s, screen.handBack)
    }
}

@Composable
private fun ConversationHeader(s: ConversationState, onBack: () -> Unit) {
    val c = BrainTheme.colors
    Row(Modifier.fillMaxWidth().padding(horizontal = Space.md, vertical = Space.sm), verticalAlignment = Alignment.CenterVertically) {
        BrainOutlineIconButton(Icons.AutoMirrored.Rounded.ArrowBack, stringResource(Res.string.chat_back), onClick = onBack)
        Spacer(Modifier.size(Space.md))
        Text(
            s.conversation?.title?.ifBlank { null } ?: stringResource(Res.string.chat_untitled),
            style = BrainType.cardTitle, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f),
        )
        // ERI's orb: thinking while a turn runs, idle otherwise
        EriOrb(size = 36.dp, mode = if (ConversationReducer.running(s)) OrbMode.THINKING else OrbMode.IDLE, style = OrbStyle.TopBar)
    }
}

@Composable
private fun MessageList(controller: ChatController, s: ConversationState) {
    val labels = ChatMarkdownLabels(
        copyCode = stringResource(Res.string.chat_copy_code),
        copied = stringResource(Res.string.chat_copied),
        code = stringResource(Res.string.chat_code),
    )
    // newest at the bottom: a reversed list stays anchored there while the last answer grows
    val rows = remember(s.messages) { s.messages.asReversed() }
    LazyColumn(Modifier.fillMaxSize(), reverseLayout = true, contentPadding = androidx.compose.foundation.layout.PaddingValues(vertical = Space.md)) {
        items(rows, key = { it.listKey }) { m ->
            when (m.role) {
                Role.USER -> UserBubble(m)
                Role.ASSISTANT -> AssistantMessage(m, s, labels, onRetry = controller::retry)
            }
        }
    }
}

@Composable
private fun UserBubble(m: UiMessage) {
    val c = BrainTheme.colors
    Box(Modifier.fillMaxWidth().padding(horizontal = Space.gutter, vertical = Space.xs), contentAlignment = Alignment.CenterEnd) {
        Text(
            m.text, style = BrainType.body, color = c.t1,
            modifier = Modifier.widthIn(max = 320.dp).clip(RoundedCornerShape(20.dp)).background(c.s2).padding(horizontal = 14.dp, vertical = 10.dp),
        )
    }
}

@Composable
private fun AssistantMessage(m: UiMessage, s: ConversationState, labels: ChatMarkdownLabels, onRetry: () -> Unit) {
    val c = BrainTheme.colors
    Row(Modifier.fillMaxWidth().padding(horizontal = Space.gutter, vertical = Space.sm)) {
        EriOrb(size = 28.dp, style = OrbStyle.Avatar, animate = m.streaming, mode = if (m.streaming) OrbMode.THINKING else OrbMode.IDLE)
        Spacer(Modifier.size(Space.md))
        Column(Modifier.weight(1f)) {
            when {
                m.isError -> Text(m.text, style = BrainType.body, color = c.rose)
                m.text.isBlank() && m.streaming -> Text(waitingLabel(m, s), style = BrainType.bodySmall, color = c.t3)
                else -> ChatMarkdown(m.text, labels)
            }
            if (m.streaming && s.reattaching) Text(stringResource(Res.string.chat_reattaching), style = BrainType.meta, color = c.t3, modifier = Modifier.padding(top = Space.xs))
            if (!m.streaming && !m.isError && m.text.isNotBlank()) CopyAnswer(m.text)
            if (m.connectionLost) TextButton(onClick = onRetry) { Text(stringResource(Res.string.chat_retry), color = c.t1) }
        }
    }
}

/** «Copy» under a finished answer (Android's message action row, first action). */
@Composable
private fun CopyAnswer(text: String) {
    val c = BrainTheme.colors
    val clipboard = LocalClipboardManager.current
    var copied by remember(text) { mutableStateOf(false) }
    LaunchedEffect(copied) { if (copied) { delay(1500); copied = false } }
    Row(Modifier.padding(top = Space.xs), verticalAlignment = Alignment.CenterVertically) {
        IconButton(onClick = { clipboard.setText(AnnotatedString(text)); copied = true }, Modifier.size(32.dp)) {
            Icon(if (copied) Icons.Rounded.Check else Icons.Rounded.ContentCopy, stringResource(Res.string.chat_copy_answer), Modifier.size(18.dp), tint = c.t3)
        }
        if (copied) Text(stringResource(Res.string.chat_copied), style = BrainType.meta, color = c.t3)
    }
}

@Composable
private fun waitingLabel(m: UiMessage, s: ConversationState): String {
    s.status?.takeIf { it.isNotBlank() }?.let { return it }
    return stringResource(
        when (StepTimeline.waiting(m.steps, m.reasoning)) {
            Waiting.THINKING -> Res.string.chat_thinking
            Waiting.WORKING -> Res.string.chat_working
            Waiting.WRITING -> Res.string.chat_writing
        },
    )
}

// ── composer ─────────────────────────────────────────────────────────────────

@Composable
private fun Composer(controller: ChatController, s: ConversationState, handBack: String?) {
    val c = BrainTheme.colors
    var text by remember { mutableStateOf("") }
    LaunchedEffect(handBack) {
        if (handBack != null) { text = handBack; controller.handBackConsumed() }
    }
    val running = ConversationReducer.running(s)
    val canSend = s.canSend && !s.loading
    val sendNow = { if (controller.send(text)) text = "" }
    Row(Modifier.fillMaxWidth().padding(horizontal = Space.md, vertical = Space.sm), verticalAlignment = Alignment.Bottom) {
        Box(
            Modifier.weight(1f).clip(RoundedCornerShape(24.dp)).background(c.s2).border(BorderStroke(1.dp, c.line), RoundedCornerShape(24.dp))
                .padding(horizontal = 16.dp, vertical = 11.dp),
        ) {
            if (!canSend) {
                Text(stringResource(Res.string.chat_read_only), style = BrainType.body, color = c.t3)
            } else {
                if (text.isEmpty()) Text(stringResource(Res.string.chat_composer_hint), style = BrainType.body, color = c.t3)
                BasicTextField(
                    value = text, onValueChange = { text = it },
                    textStyle = BrainType.body.copy(color = c.t1), cursorBrush = SolidColor(c.t1), maxLines = 6,
                    keyboardOptions = KeyboardOptions(capitalization = KeyboardCapitalization.Sentences),
                    modifier = Modifier.fillMaxWidth(),
                )
            }
        }
        val voice = controller.voice
        if (voice != null && !running && text.isBlank() && canSend) {
            Spacer(Modifier.size(Space.sm))
            RoundButton(Icons.Rounded.Mic, stringResource(Res.string.chat_voice), filled = false) { voice.start(s.conversation?.id) }
        } else if (running) {
            Spacer(Modifier.size(Space.sm))
            RoundButton(Icons.Rounded.Stop, stringResource(Res.string.chat_stop), filled = true, onClick = controller::stop)
        } else if (canSend) {
            Spacer(Modifier.size(Space.sm))
            RoundButton(Icons.Rounded.ArrowUpward, stringResource(Res.string.chat_send), filled = true, enabled = text.isNotBlank(), onClick = sendNow)
        }
    }
}

@Composable
private fun RoundButton(icon: androidx.compose.ui.graphics.vector.ImageVector, description: String, filled: Boolean, enabled: Boolean = true, onClick: () -> Unit) {
    val c = BrainTheme.colors
    val bg = if (filled) c.t1 else c.s2
    Box(
        Modifier.size(44.dp).clip(CircleShape).background(if (enabled) bg else c.s3)
            .then(if (filled) Modifier else Modifier.border(BorderStroke(1.dp, c.line), CircleShape))
            .clickable(enabled = enabled, onClick = onClick).semantics { contentDescription = description },
        contentAlignment = Alignment.Center,
    ) { Icon(icon, null, tint = if (filled && enabled) c.bg else c.t2, modifier = Modifier.size(22.dp)) }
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
