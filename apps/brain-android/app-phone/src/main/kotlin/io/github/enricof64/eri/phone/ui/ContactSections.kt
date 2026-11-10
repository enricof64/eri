package io.github.enricof64.eri.phone.ui

import android.content.Intent
import android.net.Uri
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.Chat
import androidx.compose.material.icons.rounded.Call
import androidx.compose.material.icons.rounded.Email
import androidx.compose.material.icons.rounded.Map
import androidx.compose.material.icons.rounded.OpenInBrowser
import androidx.compose.material.icons.rounded.Sms
import androidx.compose.material.icons.rounded.Videocam
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.phone.R
import io.github.enricof64.eri.phone.domain.ContactView
import io.github.enricof64.eri.phone.domain.LabelledValue
import io.github.enricof64.eri.phone.domain.LinkedApp
import io.github.enricof64.eri.ui.components.BrainCard
import io.github.enricof64.eri.ui.components.BrainCardHeader
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType

/**
 * p2.9 (SPEC §189.33): the contact's address-book data, section by section, as Samsung's
 * detail shows it: numbers (call / SMS / video), e-mail, addresses (maps), important dates,
 * work, websites, relations, groups, notes, linked apps (WhatsApp variants where the contact
 * is registered), accounts of origin. Empty sections are not shown.
 */
@Composable
fun ContactSections(
    v: ContactView,
    onCall: (String) -> Unit,
    onVideo: (String) -> Unit,
    onLinked: (LinkedApp, Long) -> Unit,
    onCloneChat: () -> Unit,
    /** Obj 4: "ERI Messaggi" row right under "App collegate" — [number] is the contact's first
     * phone number ([ContactView.phones] has already guaranteed there is at least one when this
     * row shows at all). `null` = the row is not offered at all (kept optional so other
     * `ContactSections` call sites, if any are ever added, do not have to wire it). */
    onEriMessaggi: ((String) -> Unit)? = null,
) {
    val ctx = LocalContext.current
    fun open(i: Intent) { runCatching { ctx.startActivity(i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)) } }
    Column(Modifier.fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(10.dp)) {
        if (v.phones.isNotEmpty()) Section(stringResource(R.string.sec_phone)) {
            v.phones.forEach { p ->
                ValueRow(p.value, label(p), mono = true,
                    Act(Icons.Rounded.Call, stringResource(R.string.call)) { onCall(p.value) },
                    Act(Icons.Rounded.Sms, stringResource(R.string.sms)) { open(Intent(Intent.ACTION_SENDTO, Uri.fromParts("smsto", p.value, null))) },
                    Act(Icons.Rounded.Videocam, stringResource(R.string.video)) { onVideo(p.value) })
            }
        }
        if (v.linked.isNotEmpty()) Section(stringResource(R.string.sec_linked)) {
            v.linked.forEach { a ->
                val title = when (a.packageName) {
                    "com.whatsapp.w4b" -> "WhatsApp Business"
                    LinkedApp.CLONE -> stringResource(R.string.whatsapp_clone_row)
                    else -> "WhatsApp"
                }
                val acts = if (a.packageName == LinkedApp.CLONE) listOf(Act(Icons.AutoMirrored.Rounded.Chat, stringResource(R.string.message), onCloneChat))
                else listOfNotNull(
                    a.messageRow?.let { r -> Act(Icons.AutoMirrored.Rounded.Chat, stringResource(R.string.message)) { onLinked(a, r) } },
                    a.voiceRow?.let { r -> Act(Icons.Rounded.Call, stringResource(R.string.call)) { onLinked(a, r) } },
                    a.videoRow?.let { r -> Act(Icons.Rounded.Videocam, stringResource(R.string.video)) { onLinked(a, r) } },
                )
                ValueRow(title, if (a.packageName == LinkedApp.CLONE) stringResource(R.string.whatsapp_clone_hint) else null, false, *acts.toTypedArray())
            }
        }
        // Obj 4: right under "App collegate" — any contact with a phone number can be opened
        // (or started) in ERI Messaggi, same `v.phones.isNotEmpty()` gate as the "Telefono"
        // section above.
        if (onEriMessaggi != null && v.phones.isNotEmpty()) Section(stringResource(R.string.sec_eri_messaggi)) {
            val number = v.phones.first().value
            ValueRow("ERI Messaggi", null, false, Act(Icons.AutoMirrored.Rounded.Chat, stringResource(R.string.message)) { onEriMessaggi(number) })
        }
        if (v.emails.isNotEmpty()) Section(stringResource(R.string.sec_email)) {
            v.emails.forEach { e -> ValueRow(e.value, label(e), false,
                Act(Icons.Rounded.Email, stringResource(R.string.email)) { open(Intent(Intent.ACTION_SENDTO, Uri.parse("mailto:" + e.value))) }) }
        }
        if (v.addresses.isNotEmpty()) Section(stringResource(R.string.sec_address)) {
            v.addresses.forEach { a -> ValueRow(a.value, label(a), false,
                Act(Icons.Rounded.Map, stringResource(R.string.map)) { open(Intent(Intent.ACTION_VIEW, Uri.parse("geo:0,0?q=" + Uri.encode(a.value)))) }) }
        }
        if (v.events.isNotEmpty()) Section(stringResource(R.string.sec_dates)) {
            v.events.forEach { e -> ValueRow(e.value.removePrefix("--"), label(e), false) }
        }
        val work = listOfNotNull(v.jobTitle, v.department, v.company)
        if (work.isNotEmpty()) Section(stringResource(R.string.sec_work)) { ValueRow(work.joinToString(" · "), null, false) }
        if (v.websites.isNotEmpty()) Section(stringResource(R.string.sec_web)) {
            v.websites.forEach { w -> ValueRow(w, null, false, Act(Icons.Rounded.OpenInBrowser, stringResource(R.string.open)) {
                open(Intent(Intent.ACTION_VIEW, Uri.parse(if (w.contains("://")) w else "https://$w")))
            }) }
        }
        if (v.relations.isNotEmpty()) Section(stringResource(R.string.sec_relations)) {
            v.relations.forEach { r -> ValueRow(r.value, label(r), false) }
        }
        if (v.groups.isNotEmpty()) Section(stringResource(R.string.sec_groups)) { ValueRow(v.groups.joinToString(" · "), null, false) }
        if (v.notes.isNotEmpty()) Section(stringResource(R.string.sec_notes)) { v.notes.forEach { ValueRow(it, null, false) } }
        if (v.accounts.isNotEmpty()) Section(stringResource(R.string.sec_accounts)) { ValueRow(v.accounts.joinToString("\n"), null, false) }
    }
}

private class Act(val icon: ImageVector, val label: String, val run: () -> Unit)

@Composable
private fun label(v: LabelledValue): String = v.customLabel ?: typeLabel(v.typeKey)

@Composable
private fun Section(title: String, content: @Composable () -> Unit) {
    BrainCard {
        BrainCardHeader(title)
        Spacer(Modifier.height(4.dp))
        content()
    }
}

@Composable
private fun ValueRow(value: String, label: String?, mono: Boolean, vararg acts: Act) {
    val c = BrainTheme.colors
    Row(Modifier.fillMaxWidth().padding(vertical = 5.dp), verticalAlignment = Alignment.CenterVertically) {
        Column(Modifier.weight(1f)) {
            Text(value, style = if (mono) BrainType.mono.copy(fontSize = BrainType.body.fontSize) else BrainType.bodySmall, color = c.t1,
                maxLines = 6, overflow = TextOverflow.Ellipsis)
            label?.let { Text(it, style = BrainType.meta, color = c.t3) }
        }
        acts.forEach { a ->
            Box(Modifier.size(40.dp).clip(CircleShape).clickable(onClick = a.run), contentAlignment = Alignment.Center) {
                Icon(a.icon, a.label, tint = c.t2, modifier = Modifier.size(21.dp))
            }
        }
    }
}
