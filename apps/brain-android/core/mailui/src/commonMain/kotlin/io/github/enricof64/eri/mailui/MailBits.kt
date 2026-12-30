// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mailui

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.mail.MailError
import io.github.enricof64.eri.mailui.resources.*
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringArrayResource
import org.jetbrains.compose.resources.stringResource

/** A message time as text: the hour today, «12 Dec» this year, «12 Dec 2025» before. */
@Composable
internal fun whenText(iso: String, nowMs: Long, offsetMin: Int): String {
    val months = stringArrayResource(Res.array.months_short)
    return when (val l = MailFormat.whenLabel(iso, nowMs, offsetMin)) {
        is WhenLabel.Time -> l.hhmm
        is WhenLabel.Day -> stringResource(Res.string.date_day_month, l.day, months.getOrElse(l.month - 1) { "" })
        is WhenLabel.DayYear -> stringResource(Res.string.date_day_month_year, l.day, months.getOrElse(l.month - 1) { "" }, l.year)
        WhenLabel.None -> ""
    }
}

/** Why the server refused a queued change, in words (the codes of `write/actions.py`). */
@Composable
internal fun reasonText(code: String): String = stringResource(
    when (code) {
        "mail.write_off" -> Res.string.reason_write_off
        "mail.write_disabled", "mail.write_unsupported" -> Res.string.reason_write_disabled
        "mail.scope_needed", "mail.needs_reauth" -> Res.string.reason_scope
        "mail.not_found" -> Res.string.reason_not_found
        else -> Res.string.reason_other
    },
)

/** A line of state above a list: offline, waiting changes, refused changes. [action] is an optional text button. */
@Composable
internal fun Banner(text: String, color: Color, modifier: Modifier = Modifier, actionLabel: String? = null, onAction: () -> Unit = {}) {
    val c = BrainTheme.colors
    Row(
        modifier.fillMaxWidth().padding(horizontal = Space.margin, vertical = Space.xs).clip(RoundedCornerShape(12.dp)).background(c.s2).padding(horizontal = Space.md, vertical = Space.sm),
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(Space.sm),
    ) {
        Box(Modifier.size(8.dp).clip(CircleShape).background(color))
        Text(text, style = BrainType.meta, color = c.t1, modifier = Modifier.weight(1f))
        if (actionLabel != null) TextButton(onClick = onAction) { Text(actionLabel, style = BrainType.label, color = c.t1) }
    }
}

/** The offline / error / waiting / refused banners of the inbox, shared by the other lists. */
@Composable
internal fun StateBanners(offline: Boolean, error: MailError?, pending: Int, failures: List<io.github.enricof64.eri.mail.OutboxEntry>, onDismissFailures: () -> Unit) {
    val c = BrainTheme.colors
    Column {
        if (offline) {
            // no technical code in the words: each kind says what happened and what to do
            val text = stringResource(
                when (error?.kind) {
                    null, io.github.enricof64.eri.mail.MailErrorKind.NETWORK -> Res.string.banner_offline
                    io.github.enricof64.eri.mail.MailErrorKind.AUTH -> Res.string.banner_error_auth
                    io.github.enricof64.eri.mail.MailErrorKind.RATE -> Res.string.banner_error_busy
                    io.github.enricof64.eri.mail.MailErrorKind.SERVER -> Res.string.banner_error_server
                    else -> Res.string.banner_error
                },
            )
            Banner(text, c.amber)
        }
        if (pending > 0) Banner(stringResource(Res.string.banner_pending, pending), c.aqua)
        if (failures.isNotEmpty()) Banner(
            stringResource(Res.string.banner_failed, failures.size, reasonText(failures.first().failedCode.orEmpty())), c.rose,
            actionLabel = stringResource(Res.string.action_dismiss), onAction = onDismissFailures,
        )
    }
}

/** The server filter's labels of a conversation as small chips (needs a reply, important, newsletter...). Unknown labels are never drawn. */
@Composable
internal fun FilterChips(labels: List<String>) {
    if (labels.isEmpty()) return
    val c = BrainTheme.colors
    androidx.compose.foundation.layout.FlowRow(Modifier.padding(top = Space.xs), horizontalArrangement = Arrangement.spacedBy(Space.xs), verticalArrangement = Arrangement.spacedBy(Space.xs)) {
        labels.forEach { l ->
            val bad = l == "phishing_suspected"
            Text(
                filterLabelText(l), style = BrainType.meta, color = if (bad) c.bg else c.t1,
                modifier = Modifier.clip(RoundedCornerShape(10.dp)).background(if (bad) c.rose else c.s3).padding(horizontal = Space.sm, vertical = 2.dp),
            )
        }
    }
}

@Composable
internal fun filterLabelText(label: String): String = stringResource(
    when (label) {
        "needs_reply" -> Res.string.chip_needs_reply; "important" -> Res.string.chip_important; "newsletter" -> Res.string.chip_newsletter
        "updates" -> Res.string.chip_updates; "promotions" -> Res.string.chip_promotions; "fyi" -> Res.string.chip_fyi; else -> Res.string.chip_phishing_suspected
    },
)
