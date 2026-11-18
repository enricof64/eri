package io.github.enricof64.eri.chatui.extras

import androidx.compose.foundation.layout.size
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.IosShare
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chat.conversation.ConversationState
import io.github.enricof64.eri.chatui.ChatController
import io.github.enricof64.eri.chatui.rememberShareText
import io.github.enricof64.eri.chatui.resources.*
import io.github.enricof64.eri.ui.theme.BrainTheme
import kotlinx.coroutines.launch
import org.jetbrains.compose.resources.stringResource

/**
 * «Share chat as Markdown» in the conversation header (SPEC §391): fetches the active branch as Markdown and hands it to the
 * system share sheet (the same one as an answer's Share). Drawn only for a stored chat with messages, on a host with message actions.
 */
@Composable
fun ExportChatButton(controller: ChatController, s: ConversationState, modifier: Modifier = Modifier) {
    if (!controller.canExport) return
    val share = rememberShareText()
    val scope = rememberCoroutineScope()
    IconButton(
        onClick = { scope.launch { controller.exportMarkdown()?.takeIf { it.isNotBlank() }?.let(share) } },
        modifier.size(36.dp), enabled = !s.busy,
    ) {
        Icon(Icons.Rounded.IosShare, stringResource(Res.string.export_markdown), Modifier.size(20.dp), tint = BrainTheme.colors.t2)
    }
}
