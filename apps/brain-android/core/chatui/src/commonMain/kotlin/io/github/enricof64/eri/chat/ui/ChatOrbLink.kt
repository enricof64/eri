// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.ui

import io.github.enricof64.eri.ui.theme.Radii
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chat.conversation.ConversationState
import io.github.enricof64.eri.chat.conversation.UiMessage
import io.github.enricof64.eri.chatui.resources.*
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringResource

/**
 * Where the chat's answers come from, for the orb: the server, the phone's
 * model picked while online, or offline (server unreachable / offline copy).
 * Both non-server links use EriOrb v2's existing «on the phone» cue.
 */
enum class ChatOrbLink {
    SERVER, PHONE, OFFLINE;

    val onDevice: Boolean get() = this != SERVER
}

fun chatOrbLink(s: ConversationState, online: Boolean): ChatOrbLink = when {
    !online || s.offlineCopy || s.offlineRoute != null -> ChatOrbLink.OFFLINE
    s.phonePick -> ChatOrbLink.PHONE
    else -> ChatOrbLink.SERVER
}

/** An ERI message's orb: the chat's link while it streams, else «on the phone» when it was answered there. */
fun messageOrbLink(m: UiMessage, chat: ChatOrbLink): ChatOrbLink = when {
    m.streaming -> chat
    m.offline -> ChatOrbLink.PHONE
    else -> ChatOrbLink.SERVER
}

/** The orb's spoken state: «sul telefono» / «offline»; null on the server. */
@Composable
fun orbLinkDescription(link: ChatOrbLink): String? = when (link) {
    ChatOrbLink.SERVER -> null
    ChatOrbLink.PHONE -> stringResource(Res.string.orb_on_phone)
    ChatOrbLink.OFFLINE -> stringResource(Res.string.orb_offline)
}

/** [orbLinkDescription] as semantics on the orb (nothing on the server). */
@Composable
fun Modifier.orbLinkSemantics(link: ChatOrbLink): Modifier =
    orbLinkDescription(link)?.let { d -> this.semantics { contentDescription = d } } ?: this

@Composable
fun ErrorBox(error: String, onRetry: () -> Unit, modifier: Modifier = Modifier) {
    val c = BrainTheme.colors
    Column(modifier.padding(Space.xl).clip(RoundedCornerShape(Radii.card)).background(c.s1).border(1.dp, c.line, RoundedCornerShape(Radii.card)).padding(Space.lg),
        horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(Space.md)) {
        Text(error, style = BrainType.bodySmall, color = c.t1, textAlign = TextAlign.Center)
        BrainButton(stringResource(Res.string.retry), onClick = onRetry)
    }
}
