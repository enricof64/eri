// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mailui

import io.github.enricof64.eri.ui.theme.Radii
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.mail.MessageSignal
import io.github.enricof64.eri.mail.SignalCards
import io.github.enricof64.eri.mailui.resources.*
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.StringResource
import org.jetbrains.compose.resources.stringResource

/**
 * «Worth a look» under the header of an open message: plain facts the server found (a link that opens another address, a sender name that shows
 * a different address...). Nothing is blocked or moved, and no signal is not a guarantee. Drawn only when there is something to say.
 */
@Composable
internal fun SignalsPanel(cards: SignalCards, mailbox: String, messageId: String) {
    LaunchedEffect(messageId) { cards.ensure(mailbox, messageId) }
    val list = cards.found.collectAsState().value[messageId].orEmpty()
    if (list.isEmpty()) return
    val colors = BrainTheme.colors
    val warn = list.any { it.warn }
    Column(
        Modifier.fillMaxWidth().padding(top = Space.sm).clip(RoundedCornerShape(Radii.field)).background(colors.s2).padding(Space.md),
        verticalArrangement = Arrangement.spacedBy(Space.xs),
    ) {
        Text(stringResource(if (warn) Res.string.sig_title_warn else Res.string.sig_title), style = BrainType.cardTitle, color = if (warn) colors.amber else colors.t1)
        list.forEach { s -> Text("• " + (if (s.code == "auth_absent") stringResource(textOf(s)) else stringResource(textOf(s), s.detail)), style = BrainType.bodySmall, color = if (s.warn) colors.t1 else colors.t2) }
        Text(stringResource(Res.string.sig_note), style = BrainType.meta, color = colors.t3)
    }
}

private fun textOf(s: MessageSignal): StringResource = when (s.code) {
    "name_has_other_address" -> Res.string.sig_name_has_other_address
    "reply_to_differs" -> Res.string.sig_reply_to_differs
    "auth_failed" -> Res.string.sig_auth_failed
    "auth_absent" -> Res.string.sig_auth_absent
    "link_punycode" -> Res.string.sig_link_punycode
    "link_mixed_script" -> Res.string.sig_link_mixed_script
    "link_lookalike" -> Res.string.sig_link_lookalike
    "link_text_differs" -> Res.string.sig_link_text_differs
    "link_ip_host" -> Res.string.sig_link_ip_host
    "attachment_runs" -> Res.string.sig_attachment_runs
    else -> Res.string.sig_attachment_double_extension
}
