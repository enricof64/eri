// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone.ui

import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.content.Intent
import android.os.Build
import android.widget.Toast
import android.net.Uri
import androidx.compose.foundation.background
import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.clickable
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.Chat
import androidx.compose.material.icons.rounded.Apps
import androidx.compose.material.icons.rounded.Cake
import androidx.compose.material.icons.rounded.Call
import androidx.compose.material.icons.rounded.Email
import androidx.compose.material.icons.rounded.LocationOn
import androidx.compose.material.icons.rounded.Map
import androidx.compose.material.icons.rounded.OpenInBrowser
import androidx.compose.material.icons.rounded.Star
import androidx.compose.material.icons.rounded.StarBorder
import androidx.compose.material.icons.rounded.Videocam
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.hapticfeedback.HapticFeedbackType
import androidx.compose.ui.platform.LocalHapticFeedback
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.github.enricof64.eri.phone.R
import io.github.enricof64.eri.phone.domain.ContactView
import io.github.enricof64.eri.phone.domain.LabelledValue
import io.github.enricof64.eri.phone.domain.LinkedApp
import io.github.enricof64.eri.phone.domain.PhoneKinds
import io.github.enricof64.eri.shared.calls.PhoneNumbers
import io.github.enricof64.eri.ui.components.BrainCard
import io.github.enricof64.eri.ui.components.BrainCardHeader
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.phone.resources.*

/**
 * p2.10 (DESIGN.md §3 «Info»): ONE list, not the pre-redesign's separate cards per type
 * (phone / linked apps / e-mail / addresses / dates): a type icon (call / apps / mail /
 * location_on / cake) shows only on the first row of each type, every other row of that
 * type gets none. Groups and accounts are gone from here — §3 moves them to the ICE badge
 * ([io.github.enricof64.eri.phone.domain.isIce]) and the «Salvato in» footer. Work,
 * websites, relations and notes still show (p2.9 kept them; dropping real address-book data
 * on a UI-only restyle would not be a restyle, it would be data loss) as plain rows with no
 * type icon — they are not one of the five types the spec names.
 */
@Composable
fun ContactInfoCard(
    v: ContactView,
    /** A plain cellular call of [number] on the SIM chosen in «Come chiamare» (never the contact's WhatsApp preference). */
    onCall: (String) -> Unit,
    onVideo: (String) -> Unit,
    onLinked: (LinkedApp, Long) -> Unit,
    onCloneChat: (String?) -> Unit,
    /** Obj 4: the "ERI Message" row — [number] is the contact's first phone number. */
    onEriMessaggi: ((String) -> Unit)?,
    /** The number favourites call, and the way to change it (shown on starred contacts with 2+ numbers). */
    preferred: String? = null,
    onPreferred: ((String) -> Unit)? = null,
) {
    val ctx = LocalContext.current
    fun open(i: Intent) { runCatching { ctx.startActivity(i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)) } }
    val sms = stringResource(Res.string.sms)
    val video = stringResource(Res.string.video)
    val call = stringResource(Res.string.call)
    val email = stringResource(Res.string.email)
    val map = stringResource(Res.string.map)
    val message = stringResource(R.string.message)
    val openLabel = stringResource(Res.string.open)
    val secWork = stringResource(Res.string.sec_work)
    val secWeb = stringResource(Res.string.sec_web)
    val secNotes = stringResource(Res.string.sec_notes)
    val cloneHint = stringResource(Res.string.whatsapp_clone_hint)
    val cloneRow = stringResource(Res.string.whatsapp_clone_row)
    val favIs = stringResource(R.string.favourite_number_is)
    val favSet = stringResource(R.string.favourite_number_set)
    val copyLabel = stringResource(R.string.copy_value)
    val copiedMsg = stringResource(R.string.copied_value)

    val rows = buildList {
        v.phones.forEach { p ->
            val isPreferred = preferred != null && (p.value == preferred || PhoneNumbers.same(p.value, preferred))
            add(InfoRow(InfoType.PHONE, p.value, label(p), true, copy = p.value, acts = buildList {
                if (PhoneKinds.canCall(p.typeCode)) add(Act(Icons.Rounded.Call, call) { onCall(p.value) })
                if (PhoneKinds.canSms(p.typeCode)) add(Act(Icons.AutoMirrored.Rounded.Chat, sms) { open(Intent(Intent.ACTION_SENDTO, Uri.fromParts("smsto", p.value, null))) })
                if (PhoneKinds.canVideo(p.typeCode)) add(Act(Icons.Rounded.Videocam, video) { onVideo(p.value) })
                if (v.starred && onPreferred != null && v.phones.size > 1)
                    add(Act(if (isPreferred) Icons.Rounded.Star else Icons.Rounded.StarBorder, if (isPreferred) favIs else favSet) { onPreferred(p.value) })
            }))
        }
        v.linked.forEach { a ->
            val title = when (a.packageName) {
                "com.whatsapp.w4b" -> "WhatsApp Business"
                LinkedApp.CLONE -> cloneRow
                else -> "WhatsApp"
            }
            val acts = if (a.packageName == LinkedApp.CLONE) listOf(Act(Icons.AutoMirrored.Rounded.Chat, message) { onCloneChat(a.number) })
            else listOfNotNull(
                a.messageRow?.let { r -> Act(Icons.AutoMirrored.Rounded.Chat, message) { onLinked(a, r) } },
                a.voiceRow?.let { r -> Act(Icons.Rounded.Call, call) { onLinked(a, r) } },
                a.videoRow?.let { r -> Act(Icons.Rounded.Videocam, video) { onLinked(a, r) } },
            )
            // the row says WHICH number it opens: a person with two mobiles has one WhatsApp row per number
            val sub = listOfNotNull(a.number, cloneHint.takeIf { a.packageName == LinkedApp.CLONE }).joinToString(" · ").ifEmpty { null }
            add(InfoRow(InfoType.APPS, title, sub, false, copy = a.number, acts = acts))
        }
        if (onEriMessaggi != null && v.phones.isNotEmpty()) {
            val number = v.phones.first().value
            add(InfoRow(InfoType.APPS, "ERI Message", null, false, acts = listOf(Act(Icons.AutoMirrored.Rounded.Chat, message) { onEriMessaggi(number) })))
        }
        v.emails.forEach { e -> add(InfoRow(InfoType.EMAIL, e.value, label(e), false, copy = e.value, acts = listOf(Act(Icons.Rounded.Email, email) { open(Intent(Intent.ACTION_SENDTO, Uri.parse("mailto:" + e.value))) }))) }
        v.addresses.forEach { a -> add(InfoRow(InfoType.ADDRESS, a.value, label(a), false,
            acts = listOf(Act(Icons.Rounded.Map, map) { open(Intent(Intent.ACTION_VIEW, Uri.parse("geo:0,0?q=" + Uri.encode(a.value)))) }))) }
        v.events.forEach { e -> add(InfoRow(InfoType.DATE, e.value.removePrefix("--"), label(e), false, acts = emptyList())) }
        val work = listOfNotNull(v.jobTitle, v.department, v.company)
        if (work.isNotEmpty()) add(InfoRow(InfoType.OTHER, work.joinToString(" · "), secWork, false, acts = emptyList()))
        v.websites.forEach { w -> add(InfoRow(InfoType.OTHER, w, secWeb, false,
            acts = listOf(Act(Icons.Rounded.OpenInBrowser, openLabel) { open(Intent(Intent.ACTION_VIEW, Uri.parse(if (w.contains("://")) w else "https://$w"))) }))) }
        v.relations.forEach { r -> add(InfoRow(InfoType.OTHER, r.value, label(r), false, acts = emptyList())) }
        v.notes.forEach { n -> add(InfoRow(InfoType.OTHER, n, secNotes, false, acts = emptyList())) }
    }
    if (rows.isEmpty()) return
    BrainCard {
        BrainCardHeader(stringResource(Res.string.sec_info))
        Spacer(Modifier.height(4.dp))
        var last: InfoType? = null
        rows.forEachIndexed { i, r ->
            val icon = if (r.type != InfoType.OTHER && r.type != last) typeIcon(r.type) else null
            last = r.type
            InfoValueRow(r.value, r.label, r.mono, icon, r.acts, r.copy, copyLabel, copiedMsg)
            if (i < rows.lastIndex) HorizontalDivider(Modifier.padding(horizontal = 4.dp), thickness = 1.dp, color = BrainTheme.colors.line)
        }
    }
}

private enum class InfoType { PHONE, APPS, EMAIL, ADDRESS, DATE, OTHER }
/** [copy] is the text a long-press puts on the clipboard: set only for phone numbers and e-mail addresses (and the number a WhatsApp row opens). */
private data class InfoRow(val type: InfoType, val value: String, val label: String?, val mono: Boolean, val copy: String? = null, val acts: List<Act>)
private class Act(val icon: ImageVector, val label: String, val run: () -> Unit)

private fun typeIcon(t: InfoType): ImageVector? = when (t) {
    InfoType.PHONE -> Icons.Rounded.Call
    InfoType.APPS -> Icons.Rounded.Apps
    InfoType.EMAIL -> Icons.Rounded.Email
    InfoType.ADDRESS -> Icons.Rounded.LocationOn
    InfoType.DATE -> Icons.Rounded.Cake
    InfoType.OTHER -> null
}

@Composable
private fun label(v: LabelledValue): String = v.customLabel ?: typeLabel(v.typeKey)

/** Value at 14.5sp + label at 12sp/t3 (DESIGN.md §3); a 24dp leading slot keeps every row aligned whether it carries a type icon or not. */
@OptIn(ExperimentalFoundationApi::class)
@Composable
private fun InfoValueRow(
    value: String, label: String?, mono: Boolean, icon: ImageVector?, acts: List<Act>,
    copy: String?, copyLabel: String, copiedMsg: String,
) {
    val c = BrainTheme.colors
    val ctx = LocalContext.current
    val haptic = LocalHapticFeedback.current
    Row(Modifier.fillMaxWidth().padding(vertical = 8.dp), verticalAlignment = Alignment.CenterVertically) {
        Box(Modifier.size(24.dp), contentAlignment = Alignment.Center) {
            if (icon != null) Icon(icon, null, tint = c.t2, modifier = Modifier.size(18.dp))
        }
        // the text itself does the row's first action (call for a number, chat for WhatsApp, mail, map…): nothing dead
        val tap = acts.firstOrNull()?.run
        // tap keeps doing the first action; a long-press copies the number / address (phones and e-mails only)
        val rowClick = if (tap == null && copy == null) Modifier else Modifier.clip(RoundedCornerShape(8.dp)).combinedClickable(
            onClick = tap ?: {},
            onLongClickLabel = copyLabel.takeIf { copy != null },
            onLongClick = copy?.let { text ->
                {
                    haptic.performHapticFeedback(HapticFeedbackType.LongPress)
                    copyToClipboard(ctx, text, copiedMsg)
                }
            },
        )
        Column(Modifier.weight(1f).padding(start = 8.dp).then(rowClick)) {
            Text(value, style = (if (mono) BrainType.mono else BrainType.body).copy(fontSize = 14.5.sp), color = c.t1,
                maxLines = 6, overflow = TextOverflow.Ellipsis)
            label?.let { Text(it, style = BrainType.meta.copy(fontSize = 12.sp), color = c.t3) }
        }
        acts.forEach { a ->
            Box(Modifier.size(40.dp).clip(CircleShape).background(c.s2).clickable(onClick = a.run), contentAlignment = Alignment.Center) {
                Icon(a.icon, a.label, tint = c.t2, modifier = Modifier.size(19.dp))
            }
        }
    }
}

/** Puts [text] on the clipboard. Android 13+ shows its own confirmation, so the toast is only for older versions. */
internal fun copyToClipboard(ctx: Context, text: String, confirmation: String) {
    val cm = ctx.getSystemService(Context.CLIPBOARD_SERVICE) as? ClipboardManager ?: return
    cm.setPrimaryClip(ClipData.newPlainText(null, text))
    if (Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU) Toast.makeText(ctx, confirmation, Toast.LENGTH_SHORT).show()
}
