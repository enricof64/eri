// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.temporary

import io.github.enricof64.eri.ui.theme.Radii
import io.github.enricof64.eri.ui.theme.assistantLabel
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.VisibilityOff
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Icon
import androidx.compose.material3.TextButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chat.conversation.PhoneRequest
import io.github.enricof64.eri.chat.conversation.TemporaryStatus
import io.github.enricof64.eri.chatui.resources.temp_chat_phone_allow
import io.github.enricof64.eri.chatui.resources.temp_chat_phone_deny
import io.github.enricof64.eri.chatui.resources.temp_chat_phone_title
import io.github.enricof64.eri.chatui.resources.Res
import io.github.enricof64.eri.chatui.resources.temp_chat_banner
import io.github.enricof64.eri.chatui.resources.temp_chat_close
import io.github.enricof64.eri.chatui.resources.temp_chat_end
import io.github.enricof64.eri.chatui.resources.temp_chat_ended_background
import io.github.enricof64.eri.chatui.resources.temp_chat_ended_lost
import io.github.enricof64.eri.chatui.resources.temp_chat_new
import io.github.enricof64.eri.chatui.resources.temp_chat_refused
import io.github.enricof64.eri.chatui.resources.temp_chat_server_cannot
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import org.jetbrains.compose.resources.stringResource

/** The banner of a temporary chat on the shared pane (SPEC §713, plan B3): never goes away, with «End». */
@Composable
fun TemporaryBanner(onEnd: () -> Unit) {
    val c = BrainTheme.colors
    Row(
        Modifier.fillMaxWidth().padding(horizontal = 14.dp, vertical = 4.dp).background(c.s2, RoundedCornerShape(Radii.row))
            .border(1.dp, c.line2, RoundedCornerShape(Radii.row)).padding(start = 12.dp, end = 6.dp, top = 6.dp, bottom = 6.dp),
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        Icon(Icons.Rounded.VisibilityOff, null, Modifier.height(16.dp), tint = c.t2)
        Text(stringResource(Res.string.temp_chat_banner), style = BrainType.meta, color = c.t1, modifier = Modifier.weight(1f))
        BrainButton(stringResource(Res.string.temp_chat_end), onClick = onEnd, filled = false, height = 32.dp)
    }
}

/** What a temporary chat that is over (or could not open) says, with a way out and a way to start another. */
@Composable
fun TemporaryEndedPane(status: TemporaryStatus, onClose: () -> Unit, onNew: () -> Unit, modifier: Modifier = Modifier) {
    val text = when (status.end) {
        TemporaryEnd.BACKGROUND -> stringResource(Res.string.temp_chat_ended_background)
        TemporaryEnd.SERVER_CANNOT -> stringResource(Res.string.temp_chat_server_cannot)
        TemporaryEnd.REFUSED -> stringResource(Res.string.temp_chat_refused) + (status.errorCode?.let { "\n$it" } ?: "")
        else -> stringResource(Res.string.temp_chat_ended_lost)
    }
    Column(modifier.fillMaxSize().padding(horizontal = 28.dp), horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.spacedBy(14.dp, Alignment.CenterVertically)) {
        Text(text, style = BrainType.bodySmall, color = BrainTheme.colors.t2, textAlign = TextAlign.Center, modifier = Modifier.widthIn(max = 420.dp))
        if (status.end != TemporaryEnd.SERVER_CANNOT && status.end != TemporaryEnd.REFUSED) BrainButton(stringResource(Res.string.temp_chat_new), onClick = onNew)
        BrainButton(stringResource(Res.string.temp_chat_close), onClick = onClose, filled = false)
    }
}

/** «ERI wants to do this on your phone»: a phone action of a temporary chat runs only after the person's yes (plan B8). */
@Composable
fun TemporaryPhoneDialog(request: PhoneRequest, onAnswer: (Boolean) -> Unit) {
    AlertDialog(
        onDismissRequest = { onAnswer(false) },
        title = { Text(stringResource(Res.string.temp_chat_phone_title, assistantLabel())) },
        text = { Text(request.summary) },
        confirmButton = { TextButton(onClick = { onAnswer(true) }) { Text(stringResource(Res.string.temp_chat_phone_allow)) } },
        dismissButton = { TextButton(onClick = { onAnswer(false) }) { Text(stringResource(Res.string.temp_chat_phone_deny)) } },
    )
}
