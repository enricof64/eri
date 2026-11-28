package io.github.enricof64.eri.chat.temporary

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.automirrored.rounded.Send
import androidx.compose.material.icons.rounded.Stop
import androidx.compose.material.icons.rounded.VisibilityOff
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.platform.LocalClipboardManager
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.input.KeyboardCapitalization
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chat.conversation.UiMessage
import kotlinx.coroutines.delay
import io.github.enricof64.eri.chat.ui.ChatIconButton
import io.github.enricof64.eri.chat.ui.ConfirmDialog
import io.github.enricof64.eri.chat.ui.MessageActions
import io.github.enricof64.eri.chat.ui.MessageItem
import io.github.enricof64.eri.chat.ui.PlatformBackHandler
import io.github.enricof64.eri.chatui.code.rememberAppInFront
import io.github.enricof64.eri.chatui.rememberShareText
import io.github.enricof64.eri.chatui.resources.Res
import io.github.enricof64.eri.chatui.resources.code
import io.github.enricof64.eri.chatui.resources.copied
import io.github.enricof64.eri.chatui.resources.copy_code
import io.github.enricof64.eri.chatui.resources.temp_chat_back
import io.github.enricof64.eri.chatui.resources.temp_chat_banner
import io.github.enricof64.eri.chatui.resources.temp_chat_close
import io.github.enricof64.eri.chatui.resources.temp_chat_confirm_body
import io.github.enricof64.eri.chatui.resources.temp_chat_confirm_end
import io.github.enricof64.eri.chatui.resources.temp_chat_confirm_title
import io.github.enricof64.eri.chatui.resources.temp_chat_connecting
import io.github.enricof64.eri.chatui.resources.temp_chat_empty_body
import io.github.enricof64.eri.chatui.resources.temp_chat_end
import io.github.enricof64.eri.chatui.resources.temp_chat_ended_background
import io.github.enricof64.eri.chatui.resources.temp_chat_ended_lost
import io.github.enricof64.eri.chatui.resources.temp_chat_hint
import io.github.enricof64.eri.chatui.resources.temp_chat_new
import io.github.enricof64.eri.chatui.resources.temp_chat_err_cloud
import io.github.enricof64.eri.chatui.resources.temp_chat_err_unsupported
import io.github.enricof64.eri.chatui.resources.temp_chat_reconnecting
import io.github.enricof64.eri.chatui.resources.temp_chat_refused
import io.github.enricof64.eri.chatui.resources.temp_chat_retry
import io.github.enricof64.eri.chatui.resources.temp_chat_send
import io.github.enricof64.eri.chatui.resources.temp_chat_server_cannot
import io.github.enricof64.eri.chatui.resources.temp_chat_stop
import io.github.enricof64.eri.chatui.resources.temp_chat_title
import io.github.enricof64.eri.chatui.resources.temp_chat_unreachable
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.components.ChatMarkdownLabels
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringResource

/**
 * The temporary chat's screen (SPEC §713): it replaces the chat while it is open. Distinct on purpose: its own top bar with
 * a «Temporary chat» title and an «End» button, a banner that never goes away, and a plain composer (text only).
 *
 * Nothing here is `rememberSaveable`: the system would put it in the state it writes out when the process is killed. The text
 * of the field is a plain `remember`.
 *
 * [onClose] leaves the screen (the host drops the controller). [newChat] opens another temporary chat from an ended one.
 */
/** How long the app may be out of the foreground before the chat is over (see the effect in [TemporaryChatScreen]). */
internal const val BACKGROUND_GRACE_MS = RECONNECT_WINDOW_MS

@Composable
fun TemporaryChatScreen(
    controller: TemporaryChatController,
    assistantName: String,
    onClose: () -> Unit,
    newChat: (() -> Unit)? = null,
    modifier: Modifier = Modifier,
) {
    val state by controller.state.collectAsState()
    var confirm by remember { mutableStateOf(false) }
    val front = rememberAppInFront()
    LaunchedEffect(controller) { controller.open() }
    // leaving the app ends the chat, and it is still over when the person comes back
    // Five minutes, like the server's session: a rotation, a call or a quick look at another app does not end the chat; being
    // out of the foreground that long does. Coming back sooner tries the connection at once.
    val frontNow by rememberUpdatedState(front)
    LaunchedEffect(front) { if (!front) { delay(BACKGROUND_GRACE_MS); if (!frontNow) controller.onBackground() } else controller.onForeground() }
    // NOT ended when this screen leaves the composition: a fold, a rotation or a layout change recomposes it in another place.
    // Whoever owns the controller ends it (ChatHome and ChatHost do).

    val leave = { if (state.hasMessages && (state.phase == TemporaryPhase.READY || state.phase == TemporaryPhase.RECONNECTING)) confirm = true else { controller.end(); onClose() } }
    PlatformBackHandler(onBack = leave)
    val c = BrainTheme.colors
    Column(modifier.fillMaxSize().background(c.bg)) {
        TopBar(onBack = leave, onEnd = leave, endShown = state.phase == TemporaryPhase.READY || state.phase == TemporaryPhase.CONNECTING || state.phase == TemporaryPhase.RECONNECTING)
        Banner()
        Box(Modifier.weight(1f).fillMaxWidth()) {
            when (state.phase) {
                TemporaryPhase.CONNECTING -> Centered { Text(stringResource(Res.string.temp_chat_connecting), style = BrainType.body, color = c.t2) }
                TemporaryPhase.ENDED -> Centered {
                    Note(stringResource(if (state.end == TemporaryEnd.BACKGROUND) Res.string.temp_chat_ended_background else Res.string.temp_chat_ended_lost))
                    if (newChat != null && state.end != TemporaryEnd.USER) BrainButton(stringResource(Res.string.temp_chat_new), onClick = newChat)
                    BrainButton(stringResource(Res.string.temp_chat_close), onClick = onClose, filled = false)
                }
                TemporaryPhase.FAILED -> Centered {
                    Note(when (state.end) {
                        TemporaryEnd.SERVER_CANNOT -> stringResource(Res.string.temp_chat_server_cannot)
                        TemporaryEnd.REFUSED -> stringResource(Res.string.temp_chat_refused) + (state.errorCode?.let { "\n$it" } ?: "")
                        else -> stringResource(Res.string.temp_chat_unreachable)
                    })
                    if (state.end == TemporaryEnd.UNREACHABLE) BrainButton(stringResource(Res.string.temp_chat_retry), onClick = controller::retry)
                    BrainButton(stringResource(Res.string.temp_chat_close), onClick = onClose, filled = false)
                }
                TemporaryPhase.READY, TemporaryPhase.RECONNECTING -> if (state.hasMessages) Messages(state, assistantName)
                else Centered { Note(stringResource(Res.string.temp_chat_empty_body, assistantName)) }
            }
        }
        if (state.phase == TemporaryPhase.RECONNECTING) Note(stringResource(Res.string.temp_chat_reconnecting))
        if (state.phase == TemporaryPhase.READY || state.phase == TemporaryPhase.RECONNECTING) InputBar(state, onSend = controller::send, onStop = controller::stop)
    }
    if (confirm) ConfirmDialog(
        stringResource(Res.string.temp_chat_confirm_title), stringResource(Res.string.temp_chat_confirm_body),
        stringResource(Res.string.temp_chat_confirm_end),
        onDismiss = { confirm = false }, onConfirm = { controller.end(); onClose() })
}

@Composable
private fun TopBar(onBack: () -> Unit, onEnd: () -> Unit, endShown: Boolean) {
    val c = BrainTheme.colors
    Row(Modifier.fillMaxWidth().height(56.dp).padding(horizontal = 8.dp), verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(6.dp)) {
        ChatIconButton(Icons.AutoMirrored.Rounded.ArrowBack, stringResource(Res.string.temp_chat_back), onBack, iconSize = 23.dp)
        Icon(Icons.Rounded.VisibilityOff, null, Modifier.padding(start = 2.dp), tint = c.t2)
        Text(stringResource(Res.string.temp_chat_title), style = BrainType.cardTitle, color = c.t1, modifier = Modifier.weight(1f))
        if (endShown) BrainButton(stringResource(Res.string.temp_chat_end), onClick = onEnd, filled = false, height = 34.dp)
    }
}

@Composable
private fun Banner() {
    val c = BrainTheme.colors
    Row(
        Modifier.fillMaxWidth().padding(horizontal = 14.dp, vertical = 4.dp).background(c.s2, RoundedCornerShape(14.dp))
            .border(1.dp, c.line2, RoundedCornerShape(14.dp)).padding(horizontal = 12.dp, vertical = 8.dp),
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        Icon(Icons.Rounded.VisibilityOff, null, Modifier.height(16.dp), tint = c.t2)
        Text(stringResource(Res.string.temp_chat_banner), style = BrainType.meta, color = c.t1)
    }
}

@Composable
private fun Centered(content: @Composable () -> Unit) {
    Column(Modifier.fillMaxSize().padding(horizontal = 28.dp), horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.spacedBy(14.dp, Alignment.CenterVertically)) { content() }
}

@Composable
private fun Note(text: String) {
    Text(text, style = BrainType.bodySmall, color = BrainTheme.colors.t2, textAlign = TextAlign.Center, modifier = Modifier.widthIn(max = 420.dp))
}

@Composable
private fun Messages(state: TemporaryChatState, assistantName: String) {
    val list = rememberLazyListState()
    val msgs = state.chat.messages
    val clipboard = LocalClipboardManager.current
    val share = rememberShareText()
    val labels = ChatMarkdownLabels(
        copyCode = stringResource(Res.string.copy_code), copied = stringResource(Res.string.copied), code = stringResource(Res.string.code))
    val actions = remember(clipboard, share) {
        MessageActions(
            onCopy = { m: UiMessage -> clipboard.setText(AnnotatedString(m.text)) },
            onShare = { m: UiMessage -> share(m.text) },
            onEdit = null, onRegenerate = null, onReadAloud = null, onSwitchBranch = null, onPromote = null,
        )
    }
    // a server error that is about the temporary chat itself, said in the person's language (the server's sentence is English)
    val inWords = when (state.errorCode) {
        null -> null
        "ephemeral.cloud_model" -> stringResource(Res.string.temp_chat_err_cloud)
        else -> stringResource(Res.string.temp_chat_err_unsupported)
    }
    val lastText = msgs.lastOrNull()?.text?.length ?: 0
    LaunchedEffect(msgs.size, lastText) { if (msgs.isNotEmpty()) list.scrollToItem(msgs.lastIndex) }
    val lastAssistant = msgs.indexOfLast { it.role == io.github.enricof64.eri.chat.conversation.Role.ASSISTANT }
    LazyColumn(Modifier.fillMaxSize(), state = list, contentPadding = androidx.compose.foundation.layout.PaddingValues(horizontal = 18.dp, vertical = 12.dp),
        verticalArrangement = Arrangement.spacedBy(22.dp)) {
        itemsIndexed(msgs, key = { _, m -> m.listKey }) { i, m ->
            Column(Modifier.fillMaxWidth(), horizontalAlignment = Alignment.CenterHorizontally) {
                Box(Modifier.widthIn(max = 820.dp)) {
                    MessageItem(
                        m = if (m.isError && inWords != null) m.copy(text = inWords) else m, assistantName = assistantName, isLastAssistant = i == lastAssistant, actions = actions,
                        status = if (m.streaming) state.chat.status else null, markdownLabels = labels, reasoningModel = null,
                        statusFresh = state.chat.statusFresh, turnStartedAt = state.chat.turnStartedAt,
                    )
                }
            }
        }
    }
}

@Composable
private fun InputBar(state: TemporaryChatState, onSend: (String) -> Boolean, onStop: () -> Unit) {
    val c = BrainTheme.colors
    // a plain `remember`: never `rememberSaveable` (the system would write it out when the process is killed)
    var text by remember { mutableStateOf("") }
    val hint = stringResource(Res.string.temp_chat_hint)
    val send = { if (onSend(text)) text = "" }
    Row(
        Modifier.fillMaxWidth().padding(horizontal = 14.dp, vertical = 8.dp).background(c.s1, RoundedCornerShape(24.dp))
            .border(1.dp, c.line2, RoundedCornerShape(24.dp)).padding(start = 16.dp, end = 6.dp, top = 6.dp, bottom = 6.dp),
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp),
    ) {
        Box(Modifier.weight(1f).heightIn(min = 36.dp), contentAlignment = Alignment.CenterStart) {
            if (text.isEmpty()) Text(hint, style = BrainType.body, color = c.t3)
            BasicTextField(
                value = text, onValueChange = { text = it }, textStyle = BrainType.body.copy(color = c.t1), cursorBrush = SolidColor(c.t1),
                maxLines = 8,
                // no autocorrect: it is the one thing a keyboard learns from that a field can refuse (SPEC §713.4)
                keyboardOptions = KeyboardOptions(capitalization = KeyboardCapitalization.Sentences, autoCorrectEnabled = false),
                modifier = Modifier.fillMaxWidth().semantics { contentDescription = hint },
            )
        }
        if (state.running) ChatIconButton(Icons.Rounded.Stop, stringResource(Res.string.temp_chat_stop), onStop, size = 38.dp, iconSize = 20.dp, outline = true)
        else ChatIconButton(Icons.AutoMirrored.Rounded.Send, stringResource(Res.string.temp_chat_send), send, size = 38.dp, iconSize = 20.dp,
            enabled = text.isNotBlank() && state.canSend)
        Spacer(Modifier.height(0.dp))
    }
}
