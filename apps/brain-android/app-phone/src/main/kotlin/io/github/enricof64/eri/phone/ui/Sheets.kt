// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.phone.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.material.icons.rounded.ExpandMore
import androidx.compose.material.icons.rounded.ExpandLess
import androidx.compose.material.icons.rounded.RadioButtonUnchecked
import androidx.compose.ui.draw.clip
import androidx.compose.foundation.border
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.clickable
import androidx.compose.foundation.background
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Checklist
import androidx.compose.material.icons.rounded.PsychologyAlt
import androidx.compose.material.icons.automirrored.rounded.StickyNote2
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.compositeOver
import androidx.compose.ui.res.pluralStringResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.phone.R
import io.github.enricof64.eri.phone.domain.BriefText
import io.github.enricof64.eri.phone.domain.CallChannel
import io.github.enricof64.eri.shared.model.CallerInfo
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.components.EriOrb
import io.github.enricof64.eri.ui.components.OrbStyle
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import org.jetbrains.compose.resources.pluralStringResource
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.phone.resources.*

/** The options of «Chiama con» this phone can actually use (SPEC §189.4). */
fun channelOptions(installed: Set<String>, clone: Boolean = false): List<CallChannel> = buildList {
    add(CallChannel.CELLULAR)
    if ("com.whatsapp" in installed) add(CallChannel.WHATSAPP)
    if (clone) add(CallChannel.WHATSAPP_CLONE)
    if ("com.whatsapp.w4b" in installed) add(CallChannel.WHATSAPP_BUSINESS)
    if (installed.isNotEmpty()) add(CallChannel.WHATSAPP_ASK)
}

/**
 * «Dopo la chiamata» (SPEC §189.6): a note, and three ERI actions on it. The
 * summary of the call itself comes later, from the recording ERI Brain
 * imports (P7b): the dialer does not record.
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun AfterCallSheet(
    who: String,
    connected: Boolean,
    canNoteContact: Boolean,
    onAction: (PhoneViewModel.AfterAction, String, (Boolean) -> Unit) -> Unit,
    onDismiss: () -> Unit,
) {
    // §189.32: pick what to do with the note, then ONE «Salva» (also the keyboard's Done); on
    // success a confirmation and the sheet closes — closing marks the call handled (no re-show)
    val c = BrainTheme.colors
    val ctx = androidx.compose.ui.platform.LocalContext.current
    var note by remember { mutableStateOf("") }
    var action by remember { mutableStateOf(PhoneViewModel.AfterAction.REMEMBER) }
    var busy by remember { mutableStateOf(false) }
    var status by remember { mutableStateOf<String?>(null) }
    val saved = stringResource(Res.string.after_saved)
    val failed = stringResource(Res.string.after_failed)
    val actions = listOfNotNull(PhoneViewModel.AfterAction.REMEMBER, PhoneViewModel.AfterAction.TASK,
        PhoneViewModel.AfterAction.CONTACT_NOTE.takeIf { canNoteContact })
    val canSave = connected && !busy && (note.isNotBlank() || action == PhoneViewModel.AfterAction.TASK)
    fun save() {
        if (!canSave) return
        busy = true
        onAction(action, note) { ok ->
            busy = false
            if (ok) { android.widget.Toast.makeText(ctx, saved, android.widget.Toast.LENGTH_SHORT).show(); onDismiss() }
            else status = failed
        }
    }
    ModalBottomSheet(onDismiss, sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true), containerColor = c.bg, contentColor = c.t1) {
        Column(Modifier.fillMaxWidth().padding(horizontal = 20.dp).navigationBarsPadding().imePadding(), verticalArrangement = Arrangement.spacedBy(12.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                EriOrb(size = 36.dp, style = OrbStyle.Status)
                Column {
                    Text(stringResource(Res.string.after_title), style = BrainType.cardTitle, color = c.t1)
                    Text(who, style = BrainType.meta, color = c.t3)
                }
            }
            io.github.enricof64.eri.ui.components.BrainSegmented(
                actions.map { stringResource(when (it) {
                    PhoneViewModel.AfterAction.REMEMBER -> R.string.after_remember
                    PhoneViewModel.AfterAction.TASK -> R.string.after_task
                    PhoneViewModel.AfterAction.CONTACT_NOTE -> R.string.after_contact_note
                }) }, actions.indexOf(action).coerceAtLeast(0), { action = actions[it] })
            OutlinedTextField(note, { note = it }, Modifier.fillMaxWidth().heightIn(min = 110.dp),
                placeholder = { Text(stringResource(Res.string.after_hint)) },
                keyboardOptions = androidx.compose.foundation.text.KeyboardOptions(imeAction = androidx.compose.ui.text.input.ImeAction.Done),
                keyboardActions = androidx.compose.foundation.text.KeyboardActions(onDone = { save() }))
            if (!connected) Text(stringResource(Res.string.brain_not_connected), style = BrainType.meta, color = c.t3)
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                BrainButton(stringResource(Res.string.after_save), ::save, icon = when (action) {
                    PhoneViewModel.AfterAction.REMEMBER -> Icons.Rounded.PsychologyAlt
                    PhoneViewModel.AfterAction.TASK -> Icons.Rounded.Checklist
                    PhoneViewModel.AfterAction.CONTACT_NOTE -> Icons.AutoMirrored.Rounded.StickyNote2
                }, enabled = canSave, height = 44.dp)
                BrainButton(stringResource(Res.string.after_skip), onDismiss, filled = false, height = 44.dp)
            }
            Text(stringResource(Res.string.after_summary_hint), style = BrainType.meta, color = c.t3)
            status?.let { s ->
                LaunchedEffect(s) { kotlinx.coroutines.delay(2500); status = null }
                Text(s, style = BrainType.label, color = c.rose)
            }
            Spacer(Modifier.size(12.dp))
        }
    }
}

/**
 * The Brain's caller card in the call screens (SPEC §189.19, §189.32; restyled DESIGN.md §3
 * "Cosa sa ERI" — reusing the SAME `BriefText.summary()`/`todoLines()` data source as the
 * contact page's own card, just a one-line-by-default, tap-to-expand presentation here): one
 * clean line, on tap the open tasks and «Scheda contatto», which opens the full contact page
 * over the call. Nothing when the Brain does not know the number.
 */
@Composable
fun CallerCardCompact(info: CallerInfo?, modifier: Modifier = Modifier, onOpenContact: (() -> Unit)? = null) {
    val ct = info?.contact ?: return
    val c = BrainTheme.colors
    var open by remember { mutableStateOf(false) }
    val summary = remember(ct) { BriefText.summary(ct) }
    val todos = remember(ct) { BriefText.todoLines(ct) }
    val head = summary ?: stringResource(Res.string.cosa_sa_eri_empty)
    val shape = RoundedCornerShape(18.dp)
    Column(
        modifier.fillMaxWidth().clip(shape).background(c.lilac.copy(alpha = 0.08f).compositeOver(c.s1))
            .border(1.dp, c.lilac.copy(alpha = 0.22f), shape).clickable { open = !open }
            .padding(horizontal = 14.dp, vertical = 10.dp),
        verticalArrangement = Arrangement.spacedBy(4.dp),
    ) {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            EriOrb(size = 18.dp, style = OrbStyle.Avatar, animate = false)
            Text(head, style = BrainType.bodySmall, color = c.t1,
                maxLines = if (open) 3 else 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f))
            Icon(if (open) Icons.Rounded.ExpandLess else Icons.Rounded.ExpandMore, null, tint = c.t3, modifier = Modifier.size(18.dp))
        }
        AnimatedVisibility(open) {
            Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
                if (todos.isNotEmpty()) {
                    Spacer(Modifier.size(2.dp))
                    todos.forEach { t ->
                        Row(Modifier.padding(vertical = 2.dp), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            Icon(Icons.Rounded.RadioButtonUnchecked, null, tint = c.amber, modifier = Modifier.size(16.dp))
                            Text(t, style = BrainType.meta, color = c.t2)
                        }
                    }
                }
                ct.birthdayInDays?.takeIf { it in 0..14 }?.let {
                    Text(pluralStringResource(Res.plurals.brain_birthday, it, it), style = BrainType.meta, color = c.amber)
                }
                if (onOpenContact != null) {
                    Spacer(Modifier.size(4.dp))
                    BrainButton(stringResource(Res.string.contact_card_open), onOpenContact, filled = false, height = 32.dp)
                }
            }
        }
    }
}

/**
 * «Registra» on a Wi-Fi call (SPEC §189.26): the audio of Wi-Fi calling cannot be captured.
 * [canSwitch] = ERI can switch Wi-Fi calling off through Shizuku — with the warning that the
 * call may drop if the network cannot hand it over to LTE; otherwise only the explanation.
 */
@Composable
fun WifiRecordDialog(canSwitch: Boolean, onSwitch: () -> Unit, onDismiss: () -> Unit) {
    androidx.compose.material3.AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(stringResource(Res.string.wifi_rec_title)) },
        text = { Text(stringResource(if (canSwitch) R.string.wifi_rec_ask else R.string.wifi_rec_cannot)) },
        confirmButton = {
            if (canSwitch) androidx.compose.material3.TextButton(onSwitch) { Text(stringResource(Res.string.wifi_rec_switch)) }
            else androidx.compose.material3.TextButton(onDismiss) { Text(stringResource(Res.string.ok)) }
        },
        dismissButton = if (canSwitch) ({ androidx.compose.material3.TextButton(onDismiss) { Text(stringResource(Res.string.cancel)) } }) else null,
    )
}
