// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mailui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import io.github.enricof64.eri.mail.AssistTone
import io.github.enricof64.eri.mail.FilterPolicy
import io.github.enricof64.eri.mail.InboxState
import io.github.enricof64.eri.mail.MailController
import io.github.enricof64.eri.mail.MailError
import io.github.enricof64.eri.mail.MailboxFlag
import io.github.enricof64.eri.mail.MailboxInfo
import io.github.enricof64.eri.mail.SwipeAction
import io.github.enricof64.eri.mailui.resources.*
import io.github.enricof64.eri.ui.components.BrainChip
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import kotlinx.coroutines.launch
import org.jetbrains.compose.resources.StringResource
import org.jetbrains.compose.resources.stringResource

/** The settings of the mail client proper: signatures, the writing assistant's tone, swipe actions, the notification filter. */
@Composable
internal fun MailClientSettings(inbox: InboxState, c: MailController) {
    val colors = BrainTheme.colors
    Column(Modifier.fillMaxWidth()) {
        Heading(stringResource(Res.string.settings_switches))
        inbox.persons.forEach { SwitchRows(it, c) }
        Row(Modifier.fillMaxWidth().padding(top = Space.md), verticalAlignment = Alignment.CenterVertically) {
            Column(Modifier.weight(1f)) {
                Text(stringResource(Res.string.settings_mark_read), style = BrainType.bodySmall, color = colors.t1)
                Text(stringResource(Res.string.settings_mark_read_hint), style = BrainType.meta, color = colors.t3)
            }
            Switch(checked = inbox.markReadOnOpen, onCheckedChange = c::setMarkReadOnOpen)
        }
        SwitchDialog(inbox, c)

        inbox.persons.filter { it.canSend }.forEach { SignatureEditor(it, c) }

        if (inbox.features.assistDraft) {
            Heading(stringResource(Res.string.settings_tone))
            FlowRow(horizontalArrangement = Arrangement.spacedBy(Space.xs)) {
                AssistTone.entries.forEach { t -> BrainChip(stringResource(toneText(t)), selected = inbox.tone == t, onClick = { c.setTone(t) }) }
            }
        }

        Heading(stringResource(Res.string.swipe_title))
        for ((right, current) in listOf(true to inbox.swipeRight, false to inbox.swipeLeft)) {
            Text(stringResource(if (right) Res.string.swipe_right else Res.string.swipe_left), style = BrainType.meta, color = colors.t3, modifier = Modifier.padding(top = Space.xs))
            FlowRow(horizontalArrangement = Arrangement.spacedBy(Space.xs)) {
                SwipeAction.entries.forEach { a -> BrainChip(stringResource(swipeText(a)), selected = current == a, onClick = { c.setSwipe(right, a) }) }
            }
        }

        if (inbox.features.mailFilter) {
            Heading(stringResource(Res.string.policy_title))
            Text(stringResource(Res.string.policy_hint), style = BrainType.meta, color = colors.t3)
            inbox.persons.forEach { PolicyEditor(it, c) }
        }
        Text(stringResource(Res.string.settings_images), style = BrainType.meta, color = colors.t3, modifier = Modifier.padding(top = Space.lg))
    }
}

/** One mailbox's two switches. Off -> on opens the explanation and waits for the confirmation; on -> off goes straight through. */
@Composable
private fun SwitchRows(box: MailboxInfo, c: MailController) {
    val colors = BrainTheme.colors
    val scope = rememberCoroutineScope()
    Text(box.label.ifBlank { box.address }, style = BrainType.body, color = colors.t1, modifier = Modifier.padding(top = Space.sm))
    for ((flag, title) in listOf(MailboxFlag.WRITE to Res.string.switch_write_title, MailboxFlag.SEND to Res.string.switch_send_title)) {
        val on = box.isOn(flag)
        val usable = on || box.canTurnOn(flag)
        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
            Text(stringResource(title), style = BrainType.bodySmall, color = if (usable) colors.t1 else colors.t3, modifier = Modifier.weight(1f))
            Switch(checked = on, enabled = usable, onCheckedChange = { want -> if (want) c.flags.request(box, flag) else scope.launch { c.flags.turnOff(box.id, flag) } })
        }
        if (!usable) Text(stringResource(Res.string.switch_operator_off), style = BrainType.meta, color = colors.t3)
    }
}

@Composable
private fun Heading(text: String) {
    Text(text, style = BrainType.label, color = BrainTheme.colors.t2, modifier = Modifier.padding(top = Space.lg, bottom = Space.xs))
}

private fun swipeText(a: SwipeAction): StringResource = when (a) {
    SwipeAction.NONE -> Res.string.swipe_none; SwipeAction.ARCHIVE -> Res.string.swipe_archive; SwipeAction.TRASH -> Res.string.swipe_trash
    SwipeAction.READ -> Res.string.swipe_read; SwipeAction.STAR -> Res.string.swipe_star; SwipeAction.SNOOZE -> Res.string.swipe_snooze
}

/** One account's signature: edited here, saved on the server (it adds it above the quote of each new message). */
@Composable
private fun SignatureEditor(box: MailboxInfo, c: MailController) {
    val colors = BrainTheme.colors
    var text by remember(box.id, box.send.signature) { mutableStateOf(box.send.signature) }
    var status by remember(box.id) { mutableStateOf<String?>(null) }       // "" saved, else the error code
    val scope = rememberCoroutineScope()
    Column(Modifier.fillMaxWidth()) {
        Heading(stringResource(Res.string.settings_signature) + " · " + box.label.ifBlank { box.address })
        OutlinedTextField(text, { text = it.take(1500); status = null }, minLines = 2, modifier = Modifier.fillMaxWidth())
        Text(stringResource(Res.string.settings_signature_hint), style = BrainType.meta, color = colors.t3)
        Row(Modifier.padding(top = Space.xs), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(Space.sm)) {
            OutlinedButton(onClick = { scope.launch { status = try { c.backend.setSignature(box.id, text); c.refresh(); "" } catch (e: MailError) { e.code } } }, enabled = text != box.send.signature) {
                Text(stringResource(Res.string.settings_signature_save))
            }
            status?.let { Text(if (it.isEmpty()) stringResource(Res.string.settings_signature_saved) else stringResource(Res.string.settings_signature_failed, it), style = BrainType.meta, color = if (it.isEmpty()) colors.aqua else colors.rose) }
        }
    }
}

/** The per-account notification policy of the server's filter: who may notify, and the two automatic things it does. */
@Composable
private fun PolicyEditor(box: MailboxInfo, c: MailController) {
    val colors = BrainTheme.colors
    var policy by remember(box.id) { mutableStateOf<FilterPolicy?>(null) }
    var error by remember(box.id) { mutableStateOf<String?>(null) }
    val scope = rememberCoroutineScope()
    LaunchedEffect(box.id) { try { policy = c.backend.filterPolicy(box.id) } catch (e: MailError) { error = e.code } }
    fun save(p: FilterPolicy) {
        val before = policy
        policy = p
        scope.launch { try { policy = c.backend.setFilterPolicy(p); error = null } catch (e: MailError) { policy = before; error = e.code } }
    }
    Column(Modifier.fillMaxWidth().padding(top = Space.md)) {
        Text(box.label.ifBlank { box.address }, style = BrainType.body, color = colors.t1)
        error?.let { Text(stringResource(Res.string.policy_failed, it), style = BrainType.meta, color = colors.rose) }
        policy?.let { p ->
            Text(stringResource(Res.string.policy_notify), style = BrainType.meta, color = colors.t3, modifier = Modifier.padding(top = Space.xs))
            FlowRow(horizontalArrangement = Arrangement.spacedBy(Space.xs)) {
                for ((v, label) in listOf("all" to Res.string.policy_all, "important_only" to Res.string.policy_important, "none" to Res.string.policy_none))
                    BrainChip(stringResource(label), selected = p.notify == v, onClick = { save(p.copy(notify = v)) })
            }
            Row(Modifier.fillMaxWidth().padding(top = Space.xs), verticalAlignment = Alignment.CenterVertically) {
                Text(stringResource(Res.string.policy_sort), style = BrainType.bodySmall, color = colors.t1, modifier = Modifier.weight(1f))
                Switch(checked = p.mode == "sort", onCheckedChange = { save(p.copy(mode = if (it) "sort" else "tag_only")) })
            }
            Text(stringResource(Res.string.policy_sort_hint), style = BrainType.meta, color = colors.t3)
            Text(stringResource(Res.string.policy_trial_hint), style = BrainType.meta, color = colors.t3, modifier = Modifier.padding(top = Space.xs))
        }
    }
}
