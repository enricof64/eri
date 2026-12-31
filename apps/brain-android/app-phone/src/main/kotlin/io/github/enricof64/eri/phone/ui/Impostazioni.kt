// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone.ui

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.HelpOutline
import androidx.compose.material.icons.automirrored.rounded.Message
import androidx.compose.material.icons.rounded.AdminPanelSettings
import androidx.compose.material.icons.rounded.Apps
import androidx.compose.material.icons.rounded.Block
import androidx.compose.material.icons.rounded.ChevronRight
import androidx.compose.material.icons.rounded.GraphicEq
import androidx.compose.material.icons.rounded.Mic
import androidx.compose.material.icons.rounded.PhoneAndroid
import androidx.compose.material.icons.rounded.PhoneInTalk
import androidx.compose.material.icons.rounded.Search
import androidx.compose.material.icons.rounded.SignalCellularAlt
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Icon
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.RadioButton
import androidx.compose.foundation.selection.selectable
import androidx.compose.ui.semantics.Role
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.phone.R
import io.github.enricof64.eri.phone.domain.AutoRecordMode
import io.github.enricof64.eri.phone.domain.RecorderAvailability
import io.github.enricof64.eri.phone.domain.VoipApps
import io.github.enricof64.eri.phone.domain.VoipPref
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.components.BrainCard
import io.github.enricof64.eri.ui.components.BrainListRow
import io.github.enricof64.eri.ui.components.BrainSegmented
import io.github.enricof64.eri.ui.components.BrainSwitch
import io.github.enricof64.eri.ui.components.DataDot
import io.github.enricof64.eri.ui.components.EriOrb
import io.github.enricof64.eri.ui.components.OrbStyle
import io.github.enricof64.eri.ui.components.Overline
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.phone.resources.*

/**
 * p2.12 (DESIGN.md §3 "Impostazioni" — stage 8/9 of the restyle): groups with mono titles,
 * each a card of icon+label(+subtitle)+toggle/chevron rows, replacing the pre-restyle
 * screen's long inline paragraphs. Stateless on purpose (DESIGN.md §4/previews): [EriScreen]
 * in `PhoneApp.kt` collects every live flow/permission and is the ONLY place that reads or
 * writes a preference — every row below just renders a value and calls back. No preference
 * is new: every toggle/chevron here is wired to the exact same store the pre-restyle screen
 * read (see the PR body for the full inventory, incl. the 2 items that are not stateful
 * toggles despite DESIGN.md's phrasing — «Anteprima schermata in chiamata» is a demo button,
 * not a preference; the long "privacy" explanation becomes the mono footer line).
 *
 * The 3 permission nags (notifications / phone state / full-screen-intent) and the 2
 * debug-only cards (SIM diagnostics, call simulator) are not enumerated in DESIGN.md §3 — kept
 * as their own rows/cards (rose dot for the nags) rather than invented away.
 */
@Composable
fun ImpostazioniScreen(
    connected: Boolean,
    isDefault: Boolean,
    roleAvailable: Boolean,
    notificationsOff: Boolean,
    phoneStateMissing: Boolean,
    fsiMissing: Boolean,
    spamOn: Boolean,
    replies: List<String>,
    defaultReplies: List<String>,
    recorder: RecorderAvailability,
    recordingOn: Boolean,
    wifiAutoSwitch: Boolean,
    meterOn: Boolean,
    meterNeedsShizuku: Boolean,
    voipOn: Boolean,
    voipMap: Map<String, String?>,
    autoRecordMode: AutoRecordMode,
    debug: Boolean,
    simDiag: List<String>?,
    onConnect: () -> Unit,
    onPreviewInCall: () -> Unit,
    onPermissions: () -> Unit,
    onGrantNotifications: () -> Unit,
    onGrantPhoneState: () -> Unit,
    onGrantFsi: () -> Unit,
    onMakeDefault: () -> Unit,
    onBackToSamsung: () -> Unit,
    onManageBlocked: () -> Unit,
    onSaveReplies: (List<String>) -> Unit,
    onSpamChange: (Boolean) -> Unit,
    onRecordingChange: (Boolean) -> Unit,
    onAllowShizukuRecording: () -> Unit,
    onOpenShizuku: () -> Unit,
    onWifiAutoChange: (Boolean) -> Unit,
    onMeterChange: (Boolean) -> Unit,
    onVoipChange: (Boolean) -> Unit,
    onVoipAppPref: (pkg: String, pref: VoipPref) -> Unit,
    onAutoRecordMode: (AutoRecordMode) -> Unit,
    onRunSimDiag: () -> Unit,
    onOpenSimulator: () -> Unit,
    /** §895: WhatsApp's missed calls in Recenti: the switch, whether Android's notification access is granted, and the way to grant it. */
    waOn: Boolean = false,
    waAccess: Boolean = false,
    onWaChange: (Boolean) -> Unit = {},
    onWaGrant: () -> Unit = {},
    /** «Accounts to show when saving a contact»: every writable account, the keys shown now, and the way to change them (null = default). */
    accountChoices: List<io.github.enricof64.eri.phone.domain.ContactAccount> = emptyList(),
    accountsShown: Set<String> = emptySet(),
    onAccountsShown: (Set<String>?) -> Unit = {},
    /** «Show the assistant as a contact (for the car)»: the switch, the assistant's name, whether the phone offers the role, and the change. */
    carOn: Boolean = false,
    carName: String = "ERI",
    carAvailable: Boolean = true,
    onCarChange: (Boolean) -> Unit = {},
    /** «Let <name> call me» / «Contact card» (the server's per-person settings) and «Save data on calls» (this phone: auto, on, off). */
    assistantCallsOn: Boolean = false,
    assistantCardOn: Boolean = false,
    dataSaver: String = "auto",
    onAssistantCalls: (Boolean) -> Unit = {},
    onAssistantCard: (Boolean) -> Unit = {},
    /** «Confirm before calling from Recents»: a 2 s undo chip before the call starts. Off by default. */
    confirmCallOn: Boolean = false,
    onConfirmCall: (Boolean) -> Unit = {},
    onDataSaver: (String) -> Unit = {},
    /** Video-call defaults (link lifetime, E2EE, recording): the card is drawn only when the server offers video calls. */
    videoCapability: io.github.enricof64.eri.shared.video.VideoCapability = io.github.enricof64.eri.shared.video.VideoCapability.OFF,
    modifier: Modifier = Modifier,
) {
    var pickingAccounts by rememberSaveable { mutableStateOf(false) }
    val c = BrainTheme.colors
    var confirmRole by rememberSaveable { mutableStateOf(false) }
    var editingReplies by rememberSaveable { mutableStateOf(false) }
    var showWeakLink by rememberSaveable { mutableStateOf(false) }
    var showLimits by rememberSaveable { mutableStateOf(false) }
    var showPrivacy by rememberSaveable { mutableStateOf(false) }

    Box(modifier.fillMaxSize()) {
        Column(
            Modifier.align(Alignment.TopCenter).fillMaxHeight().widthIn(max = 600.dp)
                .verticalScroll(rememberScrollState())
                .padding(horizontal = 14.dp).padding(bottom = 40.dp),
            verticalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            // ERI status card (DESIGN.md §3: orb 40dp, "ERI collegato" + aqua dot). A real
            // signal, not a placeholder: the same `connected` the pre-restyle screen used
            // (profile sync — see PhoneApp.kt's "Collega ERI" flow).
            BrainCard {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    EriOrb(size = 40.dp, style = OrbStyle.Status)
                    Spacer(Modifier.width(12.dp))
                    Column(Modifier.weight(1f)) {
                        Text(stringResource(Res.string.eri_profile_title), style = BrainType.cardTitle, color = c.t1)
                        Spacer(Modifier.height(3.dp))
                        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                            DataDot(if (connected) c.aqua else c.t3)
                            Text(
                                stringResource(if (connected) R.string.eri_connected else R.string.eri_not_connected),
                                style = BrainType.bodySmall, color = c.t2, maxLines = 1, overflow = TextOverflow.Ellipsis,
                            )
                        }
                    }
                }
                if (!connected) { Spacer(Modifier.height(10.dp)); BrainButton(stringResource(Res.string.eri_connect), onConnect) }
                Spacer(Modifier.height(6.dp))
                Text(stringResource(Res.string.pill_hint, assistantLabel()), style = BrainType.meta, color = c.t3)
            }

            // GENERALE
            SettingsGroup(stringResource(Res.string.settings_group_general)) {
                if (notificationsOff) NagRow(stringResource(Res.string.notif_off_title), stringResource(Res.string.grant), onGrantNotifications, divider = true)
                if (phoneStateMissing) NagRow(stringResource(Res.string.phone_state_title), stringResource(Res.string.grant), onGrantPhoneState, divider = true)
                if (fsiMissing) NagRow(stringResource(Res.string.fsi_title), stringResource(Res.string.grant), onGrantFsi, divider = true)
                ChevronRow(
                    icon = Icons.Rounded.PhoneAndroid, title = stringResource(Res.string.role_title),
                    subtitle = stringResource(if (isDefault) R.string.role_on else R.string.role_off),
                    divider = true, onClick = { if (isDefault) onBackToSamsung() else if (roleAvailable) confirmRole = true },
                )
                if (isDefault) ChevronRow(
                    icon = Icons.Rounded.Block, title = stringResource(Res.string.blocked_title),
                    divider = true, onClick = onManageBlocked,
                )
                ChevronRow(
                    icon = Icons.AutoMirrored.Rounded.Message, title = stringResource(Res.string.replies_title),
                    divider = accountChoices.isNotEmpty(), onClick = { editingReplies = true },
                )
                if (accountChoices.isNotEmpty()) ChevronRow(
                    icon = Icons.Rounded.PhoneAndroid, title = stringResource(R.string.accounts_shown_title),
                    subtitle = stringResource(R.string.accounts_shown_body),
                    divider = false, onClick = { pickingAccounts = true },
                )
            }

            // ERI
            SettingsGroup(stringResource(Res.string.tab_eri)) {
                // the assistant's own name in every label (it follows a rename), never the platform's
                val carLabel = io.github.enricof64.eri.shared.model.AssistantNames.isolate(carName)
                ToggleRow(
                    icon = Icons.Rounded.PhoneAndroid, title = stringResource(R.string.car_contact_title, carLabel),
                    subtitle = stringResource(if (carAvailable) R.string.car_contact_body else R.string.car_contact_unavailable, carLabel),
                    checked = carOn, onCheckedChange = onCarChange, enabled = connected && carAvailable, divider = true,
                )
                ToggleRow(
                    icon = Icons.Rounded.GraphicEq, title = stringResource(R.string.assistant_calls_title, carLabel),
                    subtitle = stringResource(R.string.assistant_calls_body, carLabel),
                    checked = assistantCallsOn, onCheckedChange = onAssistantCalls, enabled = connected, divider = true,
                )
                ToggleRow(
                    icon = Icons.Rounded.PhoneAndroid, title = stringResource(R.string.confirm_call_title),
                    subtitle = stringResource(R.string.confirm_call_body),
                    checked = confirmCallOn, onCheckedChange = onConfirmCall, divider = true,
                )
                ToggleRow(
                    icon = Icons.Rounded.PhoneAndroid, title = stringResource(R.string.assistant_card_title),
                    subtitle = stringResource(R.string.assistant_card_body, carLabel),
                    checked = assistantCardOn, onCheckedChange = onAssistantCard, enabled = connected, divider = true,
                )
                ChevronRow(
                    icon = Icons.Rounded.GraphicEq, title = stringResource(R.string.data_saver_title),
                    subtitle = stringResource(when (dataSaver) { "on" -> R.string.data_saver_sub_on; "off" -> R.string.data_saver_sub_off; else -> R.string.data_saver_sub_auto }),
                    divider = true, onClick = { showWeakLink = true }, subtitleLines = 3,
                )
                ToggleRow(
                    icon = Icons.Rounded.Search, title = stringResource(Res.string.spam_title), subtitle = stringResource(Res.string.spam_body),
                    checked = spamOn, onCheckedChange = onSpamChange, enabled = connected, divider = true,
                )
                ToggleRow(
                    icon = Icons.Rounded.GraphicEq, title = stringResource(Res.string.meter_title), subtitle = stringResource(Res.string.meter_body),
                    checked = meterOn, onCheckedChange = onMeterChange, divider = false,
                )
                if (meterOn && meterNeedsShizuku) {
                    Spacer(Modifier.height(2.dp))
                    Text(stringResource(Res.string.meter_needs_shizuku), style = BrainType.meta, color = c.t3, modifier = Modifier.padding(horizontal = 20.dp, vertical = 8.dp))
                }
            }

            // WHATSAPP PERSE (§895): off until switched on, and only once Android's access is granted
            SettingsGroup(stringResource(Res.string.wa_missed_title)) {
                ToggleRow(
                    icon = Icons.Rounded.Apps, title = stringResource(Res.string.wa_missed_title), subtitle = stringResource(Res.string.wa_missed_body),
                    checked = waOn && waAccess, onCheckedChange = { on -> if (on && !waAccess) onWaGrant() else onWaChange(on) }, divider = waOn && !waAccess,
                )
                Text(
                    stringResource(when { waOn && waAccess -> Res.string.wa_state_on; waOn -> Res.string.wa_state_needs_access; else -> Res.string.wa_state_off }),
                    style = BrainType.meta, color = c.t3, modifier = Modifier.padding(horizontal = 20.dp, vertical = 6.dp),
                )
                if (waOn && !waAccess) ChevronRow(Icons.Rounded.Apps, stringResource(Res.string.wa_missed_grant), null, divider = false, onClick = onWaGrant)
            }

            // REGISTRAZIONE
            SettingsGroup(stringResource(Res.string.settings_group_recording)) {
                ToggleRow(
                    icon = Icons.Rounded.Mic, title = stringResource(Res.string.rec_title), subtitle = stringResource(Res.string.rec_body),
                    checked = recordingOn, onCheckedChange = onRecordingChange, divider = false,
                )
                RecordingHelpers(recorder, recordingOn, connected, onAllowShizukuRecording, onOpenShizuku)
                GroupDivider()
                if (recordingOn) ToggleRow(
                    icon = Icons.Rounded.SignalCellularAlt, title = stringResource(Res.string.wifi_auto_title), subtitle = stringResource(Res.string.wifi_auto_body),
                    checked = wifiAutoSwitch, onCheckedChange = onWifiAutoChange, divider = true,
                )
                ToggleRow(
                    icon = Icons.Rounded.Apps, title = stringResource(Res.string.voip_title), subtitle = stringResource(Res.string.voip_body),
                    checked = voipOn, onCheckedChange = onVoipChange, divider = voipOn || recordingOn,
                )
                if (voipOn) {
                    Column(Modifier.padding(horizontal = 20.dp, vertical = 10.dp)) {
                        Overline(stringResource(Res.string.voip_apps))
                        Spacer(Modifier.height(6.dp))
                        VoipApps.KNOWN.forEach { (pkg, label) ->
                            val pref = VoipPref.of(voipMap[pkg])
                            Row(Modifier.fillMaxWidth().padding(vertical = 4.dp), verticalAlignment = Alignment.CenterVertically) {
                                Text(label, style = BrainType.body, color = c.t1, modifier = Modifier.weight(1f))
                                val prefs = VoipPref.entries
                                BrainSegmented(
                                    listOf(stringResource(Res.string.voip_ask), stringResource(Res.string.voip_never)),
                                    prefs.indexOf(pref), { onVoipAppPref(pkg, prefs[it]) }, modifier = Modifier.width(200.dp),
                                )
                            }
                        }
                    }
                    if (recordingOn) GroupDivider()
                }
                if (recordingOn) {
                    Column(Modifier.padding(horizontal = 20.dp, vertical = 12.dp)) {
                        Overline(stringResource(Res.string.autorec_title))
                        Spacer(Modifier.height(6.dp))
                        val modes = AutoRecordMode.entries
                        BrainSegmented(
                            listOf(
                                stringResource(Res.string.autorec_off), stringResource(Res.string.autorec_all),
                                stringResource(Res.string.autorec_unknown), stringResource(Res.string.autorec_chosen),
                            ),
                            modes.indexOf(autoRecordMode), { onAutoRecordMode(modes[it]) },
                        )
                        Spacer(Modifier.height(6.dp))
                        Text(stringResource(Res.string.autorec_hint), style = BrainType.meta, color = c.t3)
                    }
                }
            }

            // AVANZATE
            SettingsGroup(stringResource(Res.string.settings_group_advanced)) {
                ChevronRow(
                    icon = Icons.Rounded.PhoneInTalk, title = stringResource(Res.string.preview_incall), subtitle = stringResource(Res.string.eri_preview_body),
                    divider = true, onClick = onPreviewInCall,
                )
                ChevronRow(
                    icon = Icons.Rounded.AdminPanelSettings, title = stringResource(Res.string.eri_permissions_title),
                    divider = true, onClick = onPermissions,
                )
                ChevronRow(
                    icon = Icons.AutoMirrored.Rounded.HelpOutline, title = stringResource(Res.string.eri_limits_title),
                    divider = false, onClick = { showLimits = true },
                )
            }

            if (debug) {
                BrainCard {
                    io.github.enricof64.eri.ui.components.BrainCardHeader(stringResource(Res.string.sim_diag_title))
                    Spacer(Modifier.height(8.dp))
                    BrainButton(stringResource(Res.string.sim_diag_run), onRunSimDiag, filled = false)
                    simDiag?.let { lines ->
                        Spacer(Modifier.height(8.dp))
                        Text(lines.joinToString("\n"), style = BrainType.mono, color = c.t2)
                    }
                }
                BrainCard {
                    io.github.enricof64.eri.ui.components.BrainCardHeader("Simulatore chiamate (debug)")
                    Spacer(Modifier.height(10.dp))
                    BrainButton("Apri il simulatore", onOpenSimulator, filled = false)
                }
            }

            io.github.enricof64.eri.ui.video.VideoCallsSettingsCard(videoCapability)

            // The long "what data goes where" paragraph (DESIGN.md §3): one mono line,
            // auto-truncated by Text's own maxLines, tap for the full text.
            Spacer(Modifier.height(4.dp))
            Text(
                stringResource(Res.string.eri_permissions_body), style = BrainType.mono, color = c.t3,
                maxLines = 1, overflow = TextOverflow.Ellipsis,
                modifier = Modifier.fillMaxWidth().padding(horizontal = 6.dp)
                    .clickable { showPrivacy = true },
            )
        }
    }

    if (confirmRole) AlertDialog(
        onDismissRequest = { confirmRole = false },
        confirmButton = { TextButton({ confirmRole = false; onMakeDefault() }) { Text(stringResource(Res.string.role_make_short)) } },
        dismissButton = { TextButton({ confirmRole = false }) { Text(stringResource(Res.string.cancel)) } },
        title = { Text(stringResource(Res.string.role_warn_title)) },
        text = { Text(stringResource(Res.string.role_warn_body)) },
    )
    if (editingReplies) {
        var draft by remember(replies) { mutableStateOf(replies.ifEmpty { defaultReplies } + List((3 - replies.ifEmpty { defaultReplies }.size).coerceAtLeast(0)) { "" }) }
        AlertDialog(
            onDismissRequest = { editingReplies = false },
            confirmButton = { TextButton({ onSaveReplies(draft); editingReplies = false }) { Text(stringResource(Res.string.save)) } },
            dismissButton = { TextButton({ editingReplies = false }) { Text(stringResource(Res.string.close)) } },
            title = { Text(stringResource(Res.string.replies_title)) },
            text = {
                Column {
                    draft.forEachIndexed { i, t ->
                        OutlinedTextField(t, { v -> draft = draft.toMutableList().also { it[i] = v.take(160) } },
                            Modifier.fillMaxWidth().padding(vertical = 3.dp), singleLine = true)
                    }
                    if (draft.size < 5) {
                        Spacer(Modifier.height(8.dp))
                        BrainButton(stringResource(Res.string.add_reply), { draft = draft + "" }, filled = false)
                    }
                }
            },
        )
    }
    if (pickingAccounts) {
        var draft by remember { mutableStateOf(accountsShown) }
        AlertDialog(
            onDismissRequest = { pickingAccounts = false },
            confirmButton = { TextButton({ onAccountsShown(draft.takeIf { it.isNotEmpty() }); pickingAccounts = false }) { Text(stringResource(Res.string.save)) } },
            dismissButton = { TextButton({ onAccountsShown(null); pickingAccounts = false }) { Text(stringResource(R.string.accounts_shown_default)) } },
            title = { Text(stringResource(R.string.accounts_shown_title)) },
            text = {
                Column(Modifier.verticalScroll(rememberScrollState())) {
                    accountChoices.forEach { a ->
                        val k = io.github.enricof64.eri.phone.domain.ContactAccountPolicy.key(a)
                        Row(Modifier.fillMaxWidth().clickable { draft = if (k in draft) draft - k else draft + k }, verticalAlignment = Alignment.CenterVertically) {
                            androidx.compose.material3.Checkbox(k in draft, { draft = if (k in draft) draft - k else draft + k })
                            Text(io.github.enricof64.eri.phone.domain.ContactAccounts.label(a))
                        }
                    }
                }
            },
        )
    }
    if (showWeakLink) AlertDialog(
        onDismissRequest = { showWeakLink = false },
        confirmButton = { TextButton({ showWeakLink = false }) { Text(stringResource(Res.string.close)) } },
        title = { Text(stringResource(R.string.data_saver_title)) },
        text = {
            Column(Modifier.verticalScroll(rememberScrollState())) {
                Text(stringResource(R.string.data_saver_body), style = BrainType.meta, color = BrainTheme.colors.t2)
                Spacer(Modifier.height(8.dp))
                listOf(
                    Triple("auto", R.string.data_saver_opt_auto, R.string.data_saver_opt_auto_desc),
                    Triple("on", R.string.data_saver_opt_on, R.string.data_saver_opt_on_desc),
                    Triple("off", R.string.data_saver_opt_off, R.string.data_saver_opt_off_desc),
                ).forEach { (key, label, desc) ->
                    Row(
                        Modifier.fillMaxWidth().selectable(selected = dataSaver == key, role = Role.RadioButton) { onDataSaver(key); showWeakLink = false }
                            .padding(vertical = 8.dp),
                        verticalAlignment = Alignment.Top,
                    ) {
                        RadioButton(selected = dataSaver == key, onClick = null)
                        Spacer(Modifier.width(12.dp))
                        Column {
                            Text(stringResource(label), style = BrainType.label, color = BrainTheme.colors.t1)
                            Text(stringResource(desc), style = BrainType.meta, color = BrainTheme.colors.t3)
                        }
                    }
                }
            }
        },
    )
    if (showLimits) AlertDialog(
        onDismissRequest = { showLimits = false },
        confirmButton = { TextButton({ showLimits = false }) { Text(stringResource(Res.string.ok)) } },
        title = { Text(stringResource(Res.string.eri_limits_title)) },
        text = { Text(stringResource(Res.string.eri_limits_body)) },
    )
    if (showPrivacy) AlertDialog(
        onDismissRequest = { showPrivacy = false },
        confirmButton = { TextButton({ showPrivacy = false }) { Text(stringResource(Res.string.ok)) } },
        title = { Text(stringResource(Res.string.eri_permissions_title)) },
        text = { Text(stringResource(Res.string.eri_permissions_body)) },
    )
}

/**
 * The recording master row's status + conditional helpers. [recorderReason] is always
 * shown (the pre-restyle screen showed it unconditionally too); the rest only when relevant.
 */
@Composable
private fun RecordingHelpers(
    recorder: RecorderAvailability, on: Boolean, connected: Boolean,
    onAllow: () -> Unit, onOpenShizuku: () -> Unit,
) {
    val c = BrainTheme.colors
    Column(Modifier.padding(horizontal = 20.dp, vertical = 10.dp)) {
        Text(stringResource(recorderReason(recorder)), style = BrainType.meta, color = c.t3)
        if (recorder == RecorderAvailability.NO_PERMISSION) {
            Spacer(Modifier.height(8.dp)); BrainButton(stringResource(Res.string.rec_allow), onAllow, filled = false)
        }
        if (!connected && on) { Spacer(Modifier.height(6.dp)); Text(stringResource(Res.string.rec_needs_profile), style = BrainType.meta, color = c.t3) }
        if (on && recorder == RecorderAvailability.NO_SHIZUKU) {
            Spacer(Modifier.height(6.dp))
            Text(stringResource(Res.string.shizuku_guide), style = BrainType.meta, color = c.t2)
            Spacer(Modifier.height(8.dp))
            BrainButton(stringResource(Res.string.shizuku_open), onOpenShizuku, filled = false)
        }
    }
}

/** A group of rows (DESIGN.md §1: card, 1dp `line` border, rows separated by `line`). */
@Composable
private fun SettingsGroup(title: String, content: @Composable () -> Unit) {
    Column(Modifier.fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Overline(title, Modifier.padding(start = 4.dp))
        BrainCard(padding = androidx.compose.foundation.layout.PaddingValues(0.dp)) { content() }
    }
}

/** The exact 1dp `line` divider [BrainListRow] draws, for content that isn't itself a row. */
@Composable
private fun GroupDivider() {
    val c = BrainTheme.colors
    androidx.compose.material3.HorizontalDivider(Modifier.padding(horizontal = 20.dp), thickness = 1.dp, color = c.line)
}

@Composable
private fun RowIcon(icon: ImageVector) {
    val c = BrainTheme.colors
    Icon(icon, null, tint = c.t2, modifier = Modifier.size(22.dp))
}

@Composable
private fun ToggleRow(
    icon: ImageVector, title: String, subtitle: String?, checked: Boolean,
    onCheckedChange: (Boolean) -> Unit, divider: Boolean, enabled: Boolean = true,
) {
    BrainListRow(
        title = title, meta = subtitle, divider = divider,
        leading = { RowIcon(icon) },
        trailing = { BrainSwitch(checked, onCheckedChange, enabled = enabled) },
    )
}

@Composable
private fun ChevronRow(icon: ImageVector, title: String, subtitle: String? = null, divider: Boolean, onClick: () -> Unit, subtitleLines: Int = 1) {
    val c = BrainTheme.colors
    BrainListRow(
        title = title, meta = subtitle, divider = divider, onClick = onClick, metaMaxLines = subtitleLines,
        leading = { RowIcon(icon) },
        trailing = { Icon(Icons.Rounded.ChevronRight, null, tint = c.t3, modifier = Modifier.size(20.dp)) },
    )
}

/** A permission nag (DESIGN.md §1: colour only from orb/dots/rose — the rose dot IS the alert). */
@Composable
private fun NagRow(title: String, actionLabel: String, onAction: () -> Unit, divider: Boolean) {
    val c = BrainTheme.colors
    BrainListRow(
        title = title, divider = divider,
        leading = { DataDot(c.rose, size = 8.dp) },
        trailing = { TextButton(onClick = onAction) { Text(actionLabel, style = BrainType.label, color = c.t1) } },
    )
}
