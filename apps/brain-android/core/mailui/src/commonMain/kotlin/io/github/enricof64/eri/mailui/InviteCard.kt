// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mailui

import io.github.enricof64.eri.ui.theme.Radii
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Event
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.mail.InviteAnswerState
import io.github.enricof64.eri.mail.InviteController
import io.github.enricof64.eri.mail.InviteFormat
import io.github.enricof64.eri.mail.InviteInfo
import io.github.enricof64.eri.mail.InviteResponse
import io.github.enricof64.eri.mail.InviteStamp
import io.github.enricof64.eri.mail.InviteWhen
import io.github.enricof64.eri.mail.MailText
import io.github.enricof64.eri.mailui.resources.*
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.StringResource
import org.jetbrains.compose.resources.stringArrayResource
import org.jetbrains.compose.resources.stringResource

/**
 * The calendar invitation of an open message: what, when, where, who. [canAnswer] (the server allows answers, the mailbox can send, it is not an
 * agent's) adds Accept / Maybe / Decline; each one only makes a draft that the person reads and sends. Nothing is answered by itself.
 */
@Composable
internal fun InviteCard(ctl: InviteController, mailbox: String, messageId: String, canAnswer: Boolean, offsetMin: Int) {
    LaunchedEffect(messageId) { ctl.load(mailbox, messageId) }
    val ui = ctl.state.collectAsState().value[messageId] ?: return
    val inv = ui.invite ?: return
    val colors = BrainTheme.colors
    val whenText = whenLine(InviteFormat.whenOf(inv, offsetMin))
    Column(Modifier.fillMaxWidth().padding(top = Space.sm).clip(RoundedCornerShape(Radii.field)).background(colors.s2).padding(Space.md), verticalArrangement = Arrangement.spacedBy(Space.xs)) {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(Space.sm)) {
            Icon(Icons.Rounded.Event, null, tint = colors.t2, modifier = Modifier.size(22.dp))
            Column {
                Text(stringResource(Res.string.invite_title), style = BrainType.meta, color = colors.t3)
                Text(MailText.clean(inv.title).ifBlank { stringResource(Res.string.invite_untitled) }, style = BrainType.cardTitle, color = colors.t1)
            }
        }
        FactRow(Res.string.invite_when, whenText)
        if (inv.place.isNotBlank()) FactRow(Res.string.invite_where, MailText.clean(inv.place))
        inv.organizer?.let { FactRow(Res.string.invite_organizer, it.display) }
        if (inv.attendees.isNotEmpty()) FactRow(Res.string.invite_invited, inv.attendees.size.toString())
        inv.me?.let { me -> meText(me)?.let { FactRow(Res.string.invite_you, stringResource(it)) } }
        if (inv.cancelled) Text(stringResource(Res.string.invite_cancelled), style = BrainType.bodySmall, color = colors.rose)
        if (inv.tzUnknown) Text(stringResource(Res.string.invite_tz_unknown, inv.tz), style = BrainType.meta, color = colors.t3)
        else if (!InviteFormat.isExact(inv, offsetMin)) Text(stringResource(Res.string.invite_floating), style = BrainType.meta, color = colors.t3)
        if (inv.recurring) Text(stringResource(Res.string.invite_recurring), style = BrainType.meta, color = colors.t3)
        if (canAnswer && inv.answerable) AnswerBlock(ctl, messageId, ui.answer)
    }
}

@Composable
private fun FactRow(label: StringResource, value: String) {
    val colors = BrainTheme.colors
    Row(horizontalArrangement = Arrangement.spacedBy(Space.sm)) {
        Text(stringResource(label), style = BrainType.label, color = colors.t3, modifier = Modifier.heightIn(min = 20.dp))
        Text(value, style = BrainType.bodySmall, color = colors.t1)
    }
}

@Composable
private fun AnswerBlock(ctl: InviteController, mid: String, a: InviteAnswerState) {
    val colors = BrainTheme.colors
    var late by remember(mid) { mutableStateOf(false) }
    when (a) {
        InviteAnswerState.Idle, is InviteAnswerState.Failed -> {
            if (a is InviteAnswerState.Failed) Text(stringResource(failText(a.code), a.code), style = BrainType.bodySmall, color = colors.rose)
            FlowRow(horizontalArrangement = Arrangement.spacedBy(Space.xs)) {
                OutlinedButton(onClick = { ctl.respond(mid, InviteResponse.ACCEPT) }, modifier = Modifier.heightIn(min = 48.dp)) { Text(stringResource(Res.string.invite_accept)) }
                OutlinedButton(onClick = { ctl.respond(mid, InviteResponse.TENTATIVE) }, modifier = Modifier.heightIn(min = 48.dp)) { Text(stringResource(Res.string.invite_maybe)) }
                OutlinedButton(onClick = { ctl.respond(mid, InviteResponse.DECLINE) }, modifier = Modifier.heightIn(min = 48.dp)) { Text(stringResource(Res.string.invite_decline)) }
            }
        }
        is InviteAnswerState.Making -> Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(Space.sm)) {
            CircularProgressIndicator(color = colors.t2, strokeWidth = 2.dp, modifier = Modifier.size(18.dp)); Text(stringResource(Res.string.invite_making), style = BrainType.meta, color = colors.t2)
        }
        is InviteAnswerState.NeedsConfirm -> AlertDialog(
            onDismissRequest = { ctl.cancel(mid) },
            title = { Text(stringResource(Res.string.invite_confirm_title)) },
            text = { Text(stringResource(Res.string.invite_confirm_body)) },
            confirmButton = { TextButton(onClick = { ctl.confirmOrganizer(mid) }) { Text(stringResource(Res.string.invite_confirm_yes)) } },
            dismissButton = { TextButton(onClick = { ctl.cancel(mid) }) { Text(stringResource(Res.string.invite_cancel)) } },
        )
        is InviteAnswerState.Review, is InviteAnswerState.Sending -> {
            val (response, answer) = (a as? InviteAnswerState.Review)?.let { it.response to it.answer } ?: (a as InviteAnswerState.Sending).let { it.response to it.answer }
            Text(stringResource(responseText(response)), style = BrainType.cardTitle, color = colors.t1)
            Text(stringResource(Res.string.invite_review_to, answer.card.to.joinToString(", ")), style = BrainType.bodySmall, color = colors.t2)
            Row(horizontalArrangement = Arrangement.spacedBy(Space.xs)) {
                Button(onClick = { ctl.send(mid) }, enabled = a is InviteAnswerState.Review, modifier = Modifier.heightIn(min = 48.dp)) { Text(stringResource(Res.string.invite_send)) }
                TextButton(onClick = { ctl.cancel(mid) }, enabled = a is InviteAnswerState.Review, modifier = Modifier.heightIn(min = 48.dp)) { Text(stringResource(Res.string.invite_cancel), color = colors.t2) }
            }
        }
        is InviteAnswerState.Sent -> {
            Text(stringResource(Res.string.invite_sent, a.answer.card.to.joinToString(", ")), style = BrainType.bodySmall, color = colors.t1)
            if (late) Text(stringResource(Res.string.invite_undo_late), style = BrainType.meta, color = colors.amber)
            Row {
                TextButton(onClick = { ctl.undo(mid) { late = true } }, modifier = Modifier.heightIn(min = 48.dp)) { Text(stringResource(Res.string.invite_undo)) }
                TextButton(onClick = { ctl.cancel(mid) }, modifier = Modifier.heightIn(min = 48.dp)) { Text(stringResource(Res.string.invite_done), color = colors.t2) }
            }
        }
    }
}

@Composable
private fun whenLine(w: InviteWhen?): String {
    if (w == null) return ""
    val months = stringArrayResource(Res.array.months_short)
    @Composable fun day(s: InviteStamp) = stringResource(Res.string.date_day_month_year, s.day, months.getOrElse(s.month - 1) { "" }, s.year)
    val start = w.start
    if (w.allDay) return day(start)
    val first = day(start) + (start.hm?.let { ", $it" } ?: "")
    val end = w.end ?: return first
    return if (w.endsSameDay) "$first – ${end.hm.orEmpty()}" else "$first – ${day(end)}${end.hm?.let { ", $it" } ?: ""}"
}

private fun responseText(r: InviteResponse): StringResource = when (r) { InviteResponse.ACCEPT -> Res.string.invite_accept; InviteResponse.TENTATIVE -> Res.string.invite_maybe; InviteResponse.DECLINE -> Res.string.invite_decline }

private fun meText(me: String): StringResource? = when (me) {
    "ACCEPTED" -> Res.string.invite_you_accepted; "DECLINED" -> Res.string.invite_you_declined; "TENTATIVE" -> Res.string.invite_you_tentative
    "NEEDS-ACTION", "DELEGATED" -> Res.string.invite_you_needs_action; else -> null
}

private fun failText(code: String): StringResource = when (code.removePrefix("mail.")) {
    "invite_cancelled" -> Res.string.invite_cancelled
    "invite_not_invited" -> Res.string.invite_err_not_invited
    "invite_occurrence" -> Res.string.invite_err_occurrence
    "invite_not_request", "invite_no_organizer", "invite_none" -> Res.string.invite_err_not_answerable
    "reply_not_enabled", "send_off" -> Res.string.invite_err_send_off
    "rate" -> Res.string.invite_err_rate
    else -> Res.string.invite_err_generic
}
