package io.github.enricof64.eri.phone.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.material.icons.rounded.Share
import androidx.compose.material.icons.rounded.StarBorder
import androidx.compose.material.icons.rounded.Star
import androidx.compose.material.icons.rounded.ExpandMore
import androidx.compose.material.icons.rounded.ExpandLess
import androidx.compose.ui.draw.clip
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.clickable
import androidx.compose.foundation.background
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.Chat
import androidx.compose.material.icons.rounded.Call
import androidx.compose.material.icons.rounded.Checklist
import androidx.compose.material.icons.rounded.PersonAdd
import androidx.compose.material.icons.rounded.Edit
import androidx.compose.material.icons.rounded.Block
import androidx.compose.material.icons.rounded.DeleteOutline
import androidx.compose.material.icons.rounded.PlayCircleOutline
import androidx.compose.material.icons.rounded.PsychologyAlt
import androidx.compose.material.icons.automirrored.rounded.StickyNote2
import androidx.compose.material.icons.rounded.Videocam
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
import androidx.compose.ui.res.pluralStringResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.phone.R
import io.github.enricof64.eri.phone.domain.CallChannel
import io.github.enricof64.eri.phone.domain.PhoneContact
import io.github.enricof64.eri.shared.model.CallerInfo
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.components.BrainCard
import io.github.enricof64.eri.ui.components.BrainCardHeader
import io.github.enricof64.eri.ui.components.BrainSegmented
import io.github.enricof64.eri.ui.components.EriOrb
import io.github.enricof64.eri.ui.components.OrbStyle
import io.github.enricof64.eri.ui.components.Overline
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType

/** The options of «Chiama con» this phone can actually use (SPEC §189.4). */
fun channelOptions(installed: Set<String>, clone: Boolean = false): List<CallChannel> = buildList {
    add(CallChannel.CELLULAR)
    if ("com.whatsapp" in installed) add(CallChannel.WHATSAPP)
    if (clone) add(CallChannel.WHATSAPP_CLONE)
    if ("com.whatsapp.w4b" in installed) add(CallChannel.WHATSAPP_BUSINESS)
    if (installed.isNotEmpty()) add(CallChannel.WHATSAPP_ASK)
}

/**
 * A contact: the numbers, «Chiama con» (cellular / WhatsApp / Business / «chiedi»
 * for Samsung's Dual Messenger), and what the Brain knows — the same data as
 * ERI Brain's caller card (`/v1/app/caller`), asked for this number only.
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun ContactSheet(
    contact: PhoneContact,
    channel: CallChannel,
    installed: Set<String>,
    brain: CallerInfo?,
    connected: Boolean,
    onChannel: (CallChannel) -> Unit,
    onCall: (number: String, channel: CallChannel) -> Unit,
    onPreview: () -> Unit,
    onDismiss: () -> Unit,
    sims: List<io.github.enricof64.eri.phone.domain.SimUi> = emptyList(),
    sim: String? = null,
    onSim: (String?) -> Unit = {},
    /** Set for a number that is not a contact yet (a recent): «Aggiungi ai contatti». */
    onAddContact: (() -> Unit)? = null,
    onPill: () -> Unit = {},
    hasClone: Boolean = false,
    onEdit: (() -> Unit)? = null,
    onDelete: (() -> Unit)? = null,
    /** Blocking (default dialer only): null = not available. */
    blocked: Boolean? = null,
    onBlock: (Boolean) -> Unit = {},
    /** «Registra sempre» for this contact (auto-recording rule «chosen»): null = recorder off. */
    alwaysRecord: Boolean? = null,
    onAlwaysRecord: (Boolean) -> Unit = {},
    /** §189.33: every address-book field of the aggregated contact (null = still loading / not a contact). */
    view: io.github.enricof64.eri.phone.domain.ContactView? = null,
    onVideo: (String) -> Unit = {},
    onLinked: (io.github.enricof64.eri.phone.domain.LinkedApp, Long) -> Unit = { _, _ -> },
    onCloneChat: () -> Unit = {},
    onStar: ((Boolean) -> Unit)? = null,
    onShare: (() -> Unit)? = null,
    /** Obj 4: the "ERI Messaggi" row — `null` hides it (e.g. ERI Messaggi is not installed). */
    onEriMessaggi: ((String) -> Unit)? = null,
) {
    val c = BrainTheme.colors
    val state = rememberModalBottomSheetState(skipPartiallyExpanded = true)
    ModalBottomSheet(onDismiss, sheetState = state, containerColor = c.bg, contentColor = c.t1) {
        Column(Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).padding(horizontal = 20.dp).navigationBarsPadding(),
            horizontalAlignment = Alignment.CenterHorizontally) {
            ContactAvatar(contact.name, 84.dp, photoUri = contact.photoUri, halo = true, originKey = contact.name)
            Spacer(Modifier.height(10.dp))
            Text(contact.name, style = BrainType.screenTitle, color = c.t1, maxLines = 2, overflow = TextOverflow.Ellipsis)
            view?.let { v -> listOfNotNull(v.nickname, listOfNotNull(v.jobTitle, v.company).joinToString(" · ").takeIf { it.isNotEmpty() })
                .joinToString(" · ").takeIf { it.isNotEmpty() }?.let { Text(it, style = BrainType.meta, color = c.t3) } }
            brain?.contact?.relation?.takeIf { it.isNotBlank() }?.let { Text(it, style = BrainType.meta, color = c.t3) }
            Spacer(Modifier.height(18.dp))
            val main = contact.numbers.first()
            Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                BrainButton(stringResource(R.string.call), { onCall(main, CallChannel.CELLULAR) }, icon = Icons.Rounded.Call, height = 44.dp)
                if (installed.isNotEmpty()) {
                    val wa = if (channel.isWhatsApp) channel else CallChannel.WHATSAPP_ASK
                    BrainButton(stringResource(channelShort(wa)), { onCall(main, wa) }, filled = false,
                        icon = Icons.AutoMirrored.Rounded.Chat, height = 44.dp)
                }
                // v2 (§189.7): Meet / Nextcloud Talk; shown disabled so the layout is the final one
                BrainButton(stringResource(R.string.video), {}, filled = false, icon = Icons.Rounded.Videocam, height = 44.dp, enabled = false)
            }
            Spacer(Modifier.height(18.dp))
            val opts = channelOptions(installed, hasClone)
            if (opts.size > 1) {
                Overline(stringResource(R.string.call_with), Modifier.fillMaxWidth().padding(bottom = 6.dp))
                BrainSegmented(opts.map { stringResource(channelShort(it)) }, opts.indexOf(channel).coerceAtLeast(0), { onChannel(opts[it]) })
                Text(stringResource(if (connected) R.string.call_with_synced else R.string.call_with_local), style = BrainType.meta,
                    color = c.t3, modifier = Modifier.fillMaxWidth().padding(top = 6.dp))
                if (channel == CallChannel.WHATSAPP_ASK) Text(stringResource(R.string.call_with_ask_hint), style = BrainType.meta,
                    color = c.t3, modifier = Modifier.fillMaxWidth().padding(top = 2.dp))
                if (channel == CallChannel.WHATSAPP_CLONE) Text(stringResource(R.string.call_with_clone_hint), style = BrainType.meta,
                    color = c.t3, modifier = Modifier.fillMaxWidth().padding(top = 2.dp))
                Spacer(Modifier.height(16.dp))
            }
            if (sims.size >= 2) {
                Overline(stringResource(R.string.sim_for_contact), Modifier.fillMaxWidth().padding(bottom = 6.dp))
                val opts = listOf<String?>(null) + sims.filter { it.usable }.map { it.id }
                BrainSegmented(opts.map { id -> sims.firstOrNull { it.id == id }?.let { io.github.enricof64.eri.phone.domain.SimPicker.short(it) }
                    ?: stringResource(R.string.sim_default) }, opts.indexOf(sim).coerceAtLeast(0), { onSim(opts[it]) })
                Spacer(Modifier.height(16.dp))
            }
            onAddContact?.let { add ->
                BrainButton(stringResource(R.string.add_contact), add, filled = false, icon = Icons.Rounded.PersonAdd, modifier = Modifier.fillMaxWidth())
                Spacer(Modifier.height(12.dp))
            }
            alwaysRecord?.let { on ->
                Row(Modifier.fillMaxWidth().padding(vertical = 4.dp), verticalAlignment = Alignment.CenterVertically) {
                    Text(stringResource(R.string.always_record), style = BrainType.bodySmall, color = c.t1, modifier = Modifier.weight(1f))
                    io.github.enricof64.eri.ui.components.BrainSwitch(on, onAlwaysRecord)
                }
                Spacer(Modifier.height(8.dp))
            }
            blocked?.let { b ->
                BrainButton(stringResource(if (b) R.string.unblock else R.string.block), { onBlock(!b) }, filled = false,
                    icon = Icons.Rounded.Block, modifier = Modifier.fillMaxWidth())
                Spacer(Modifier.height(12.dp))
            }
            if (onEdit != null || onDelete != null) {
                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    onEdit?.let { BrainButton(stringResource(R.string.edit_contact), it, filled = false, icon = Icons.Rounded.Edit, modifier = Modifier.weight(1f)) }
                    onDelete?.let { BrainButton(stringResource(R.string.delete_contact), it, filled = false, icon = Icons.Rounded.DeleteOutline, modifier = Modifier.weight(1f)) }
                }
                Spacer(Modifier.height(12.dp))
            }
            // §189.33: the whole contact, section by section; the plain numbers while it loads
            if (view != null) ContactSections(view, onCall = { n -> onCall(n, CallChannel.CELLULAR) }, onVideo = onVideo,
                onLinked = onLinked, onCloneChat = onCloneChat, onEriMessaggi = onEriMessaggi)
            else contact.numbers.forEach { n ->
                Row(Modifier.fillMaxWidth().padding(vertical = 6.dp), verticalAlignment = Alignment.CenterVertically) {
                    Text(n, style = BrainType.mono.copy(fontSize = BrainType.body.fontSize), color = c.t1, modifier = Modifier.weight(1f))
                    BrainButton(stringResource(R.string.call), { onCall(n, channel) }, filled = false, height = 34.dp)
                }
            }
            if (onStar != null || onShare != null) {
                Spacer(Modifier.height(10.dp))
                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    onStar?.let { star ->
                        val on = view?.starred ?: contact.starred
                        BrainButton(stringResource(if (on) R.string.unstar else R.string.star), { star(!on) }, filled = false,
                            icon = if (on) Icons.Rounded.Star else Icons.Rounded.StarBorder, modifier = Modifier.weight(1f))
                    }
                    onShare?.let { BrainButton(stringResource(R.string.share_contact), it, filled = false, icon = Icons.Rounded.Share, modifier = Modifier.weight(1f)) }
                }
            }
            Spacer(Modifier.height(14.dp))
            BrainBrief(brain, connected)
            Spacer(Modifier.height(10.dp))
            BrainButton(stringResource(R.string.ask_eri_about), onPill, filled = false, icon = Icons.Rounded.PsychologyAlt,
                modifier = Modifier.fillMaxWidth())
            Spacer(Modifier.height(8.dp))
            BrainButton(stringResource(R.string.preview_incall), onPreview, filled = false, icon = Icons.Rounded.PlayCircleOutline,
                modifier = Modifier.fillMaxWidth())
            Spacer(Modifier.height(24.dp))
        }
    }
}

/** What the Brain knows about the person on the phone: the caller card's data, compact. */
@Composable
fun BrainBrief(info: CallerInfo?, connected: Boolean) {
    val c = BrainTheme.colors
    BrainCard {
        BrainCardHeader(stringResource(R.string.brain_card_title), trailing = { EriOrb(size = 22.dp, style = OrbStyle.Avatar, animate = false) })
        Spacer(Modifier.height(8.dp))
        val ct = info?.contact
        when {
            !connected -> Text(stringResource(R.string.brain_not_connected), style = BrainType.bodySmall, color = c.t3)
            info == null -> Text(stringResource(R.string.brain_loading), style = BrainType.bodySmall, color = c.t3)
            ct == null -> Text(stringResource(R.string.brain_unknown), style = BrainType.bodySmall, color = c.t3)
            else -> Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                // §189.32: the clean brief, never raw Brain text
                val lines = io.github.enricof64.eri.phone.domain.BriefText.lines(ct)
                if (lines.isEmpty()) Text(stringResource(R.string.brain_unknown), style = BrainType.bodySmall, color = c.t3)
                lines.forEach { Text(it, style = BrainType.bodySmall, color = c.t2) }
                ct.birthdayInDays?.takeIf { it in 0..14 }?.let {
                    Text(pluralStringResource(R.plurals.brain_birthday, it, it), style = BrainType.bodySmall, color = c.amber)
                }
            }
        }
    }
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
    val saved = stringResource(R.string.after_saved)
    val failed = stringResource(R.string.after_failed)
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
                    Text(stringResource(R.string.after_title), style = BrainType.cardTitle, color = c.t1)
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
                placeholder = { Text(stringResource(R.string.after_hint)) },
                keyboardOptions = androidx.compose.foundation.text.KeyboardOptions(imeAction = androidx.compose.ui.text.input.ImeAction.Done),
                keyboardActions = androidx.compose.foundation.text.KeyboardActions(onDone = { save() }))
            if (!connected) Text(stringResource(R.string.brain_not_connected), style = BrainType.meta, color = c.t3)
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                BrainButton(stringResource(R.string.after_save), ::save, icon = when (action) {
                    PhoneViewModel.AfterAction.REMEMBER -> Icons.Rounded.PsychologyAlt
                    PhoneViewModel.AfterAction.TASK -> Icons.Rounded.Checklist
                    PhoneViewModel.AfterAction.CONTACT_NOTE -> Icons.AutoMirrored.Rounded.StickyNote2
                }, enabled = canSave, height = 44.dp)
                BrainButton(stringResource(R.string.after_skip), onDismiss, filled = false, height = 44.dp)
            }
            Text(stringResource(R.string.after_summary_hint), style = BrainType.meta, color = c.t3)
            status?.let { s ->
                LaunchedEffect(s) { kotlinx.coroutines.delay(2500); status = null }
                Text(s, style = BrainType.label, color = c.rose)
            }
            Spacer(Modifier.size(12.dp))
        }
    }
}

/**
 * The Brain's caller card in the call screens (SPEC §189.19, §189.32): one clean line (the
 * server's brief: «Sentiti un mese fa: la caldaia»), on tap the brief's lines (≤3: last talk,
 * open tasks, one fact — never raw Brain text with tags or provenance) and «Scheda contatto»,
 * which opens the full contact page over the call. Nothing when the Brain does not know the number.
 */
@Composable
fun CallerCardCompact(info: CallerInfo?, modifier: Modifier = Modifier, onOpenContact: (() -> Unit)? = null) {
    val ct = info?.contact ?: return
    val c = BrainTheme.colors
    var open by remember { mutableStateOf(false) }
    val lines = remember(ct) { io.github.enricof64.eri.phone.domain.BriefText.lines(ct) }
    val head = lines.firstOrNull() ?: listOfNotNull(
        ct.relation?.takeIf { it.isNotBlank() },
        ct.birthdayInDays?.takeIf { it in 0..14 }?.let { pluralStringResource(R.plurals.brain_birthday, it, it) },
    ).joinToString(" · ").ifBlank { stringResource(R.string.brain_card_title) }
    Column(modifier.fillMaxWidth().clip(RoundedCornerShape(18.dp)).background(c.s2.copy(alpha = 0.7f)).clickable { open = !open }
        .padding(horizontal = 14.dp, vertical = 8.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            EriOrb(size = 18.dp, style = OrbStyle.Avatar, animate = false)
            Text(head, style = BrainType.bodySmall, color = c.t1,
                maxLines = if (open) 2 else 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f))
            Icon(if (open) Icons.Rounded.ExpandLess else Icons.Rounded.ExpandMore, null, tint = c.t3, modifier = Modifier.size(18.dp))
        }
        AnimatedVisibility(open) {
            Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
                lines.drop(1).forEach { l -> Text(l, style = BrainType.meta, color = c.t2, maxLines = 2, overflow = TextOverflow.Ellipsis) }
                ct.birthdayInDays?.takeIf { it in 0..14 }?.let {
                    Text(pluralStringResource(R.plurals.brain_birthday, it, it), style = BrainType.meta, color = c.amber)
                }
                if (onOpenContact != null) {
                    Spacer(Modifier.size(4.dp))
                    BrainButton(stringResource(R.string.contact_card_open), onOpenContact, filled = false, height = 32.dp)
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
        title = { Text(stringResource(R.string.wifi_rec_title)) },
        text = { Text(stringResource(if (canSwitch) R.string.wifi_rec_ask else R.string.wifi_rec_cannot)) },
        confirmButton = {
            if (canSwitch) androidx.compose.material3.TextButton(onSwitch) { Text(stringResource(R.string.wifi_rec_switch)) }
            else androidx.compose.material3.TextButton(onDismiss) { Text(stringResource(R.string.ok)) }
        },
        dismissButton = if (canSwitch) ({ androidx.compose.material3.TextButton(onDismiss) { Text(stringResource(R.string.cancel)) } }) else null,
    )
}
