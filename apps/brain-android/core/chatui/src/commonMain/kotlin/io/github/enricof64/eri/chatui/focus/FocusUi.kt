package io.github.enricof64.eri.chatui.focus

import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.rounded.Fullscreen
import androidx.compose.material.icons.rounded.FullscreenExit
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chatui.ChatController
import io.github.enricof64.eri.chatui.resources.Res
import io.github.enricof64.eri.chatui.resources.chat_back
import io.github.enricof64.eri.chatui.resources.focus_off
import io.github.enricof64.eri.chatui.resources.focus_on
import io.github.enricof64.eri.ui.components.BrainOutlineIconButton
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringResource

/** «Focus mode» in the conversation header; nothing on a host without it (ERI Brain's Chat tab). */
@Composable
fun FocusToggleButton(controller: ChatController, modifier: Modifier = Modifier) {
    val focus = controller.focus ?: return
    IconButton(onClick = focus::toggle, modifier.size(36.dp)) {
        Icon(Icons.Rounded.Fullscreen, stringResource(Res.string.focus_on), Modifier.size(22.dp), tint = BrainTheme.colors.t2)
    }
}

/** What stays of the header in focus mode: the way back and the way out of focus, nothing else. */
@Composable
fun FocusBar(controller: ChatController, onBack: () -> Unit) {
    val focus = controller.focus
    Row(Modifier.fillMaxWidth().padding(horizontal = Space.md, vertical = Space.xs), verticalAlignment = Alignment.CenterVertically) {
        BrainOutlineIconButton(Icons.AutoMirrored.Rounded.ArrowBack, stringResource(Res.string.chat_back), onClick = onBack)
        Spacer(Modifier.weight(1f))
        if (focus != null) IconButton(onClick = { focus.set(false) }, Modifier.size(36.dp)) {
            Icon(Icons.Rounded.FullscreenExit, stringResource(Res.string.focus_off), Modifier.size(22.dp), tint = BrainTheme.colors.t2)
        }
    }
}
