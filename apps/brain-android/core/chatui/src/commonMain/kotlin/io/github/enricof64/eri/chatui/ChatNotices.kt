package io.github.enricof64.eri.chatui

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.Edit
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chatui.resources.*
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringResource


// The two lines above the composer of ERI Chat on iOS (SPEC §381). The message rows themselves are the shared `MessageItem` (SPEC 610).

/** «Editing: sending creates a new branch», with a close button; the edited question's text is in the field. */
@Composable
fun EditBanner(onCancel: () -> Unit, modifier: Modifier = Modifier) {
    val c = BrainTheme.colors
    Row(modifier.fillMaxWidth().padding(start = 10.dp), verticalAlignment = Alignment.CenterVertically) {
        Icon(Icons.Rounded.Edit, null, Modifier.size(14.dp), tint = c.t2)
        Spacer(Modifier.size(Space.sm))
        Text(stringResource(Res.string.chat_editing_banner), style = BrainType.label, color = c.t2, modifier = Modifier.weight(1f))
        IconButton(onClick = onCancel, Modifier.size(32.dp)) {
            Icon(Icons.Rounded.Close, stringResource(Res.string.chat_edit_cancel), Modifier.size(16.dp), tint = c.t2)
        }
    }
}

/** A line above the composer for something that failed or could not be done (dismissable): never a raw exception. */
@Composable
fun NoticeLine(text: String, onDismiss: () -> Unit, modifier: Modifier = Modifier) {
    val c = BrainTheme.colors
    Row(modifier.fillMaxWidth().padding(horizontal = Space.gutter, vertical = Space.xs), verticalAlignment = Alignment.Top) {
        Text(text, style = BrainType.meta, color = c.rose, modifier = Modifier.weight(1f).padding(top = 8.dp))
        IconButton(onClick = onDismiss, Modifier.size(32.dp)) {
            Icon(Icons.Rounded.Close, stringResource(Res.string.chat_notice_dismiss), Modifier.size(16.dp), tint = c.t2)
        }
    }
}

/** A message that just came into view by a tap on its quote flashes its background for [HIGHLIGHT_MS]. */
const val HIGHLIGHT_MS = 1500L
