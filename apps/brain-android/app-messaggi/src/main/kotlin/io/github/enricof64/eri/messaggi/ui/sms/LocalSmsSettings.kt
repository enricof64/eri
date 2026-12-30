// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.messaggi.ui.sms

import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.heading
import android.Manifest
import android.content.Intent
import android.net.Uri
import android.provider.Settings
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Sms
import androidx.compose.material3.Icon
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.tooling.preview.Preview
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import kotlinx.coroutines.launch
import io.github.enricof64.eri.messaggi.MessaggiContainer
import io.github.enricof64.eri.messaggi.R
import io.github.enricof64.eri.messaggi.data.sms.PhoneSmsSyncStatus
import io.github.enricof64.eri.messaggi.data.sms.PhoneSmsSyncWork
import io.github.enricof64.eri.messaggi.data.sms.SmsLocalNotifications
import io.github.enricof64.eri.messaggi.data.sms.SyncError
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.ThemeMode
import io.github.enricof64.eri.messaggi.resources.*
import org.jetbrains.compose.resources.stringResource

/** What the settings row tells the person about «Read SMS from this phone». */
enum class LocalSmsStatus { OFF, ON, PERMISSION_REVOKED, PERMISSION_DENIED }

/**
 * The «Read SMS from this phone» card of Settings: a switch that is OFF until the person turns it
 * on. Turning it on without the permission first shows [SmsRationaleScreen] (what is read, what is
 * never done), and only the "Continue" button there raises the system `READ_SMS` prompt. A denial
 * leaves the switch off and offers "Open app settings" (also the way out of a permanent denial);
 * a permission revoked later from system settings is noticed on the next app start/foreground
 * ([io.github.enricof64.eri.messaggi.data.sms.LocalSmsRepository.reevaluate]) and shown here.
 */
@Composable
fun LocalSmsSettingsCard(app: MessaggiContainer) {
    val state by app.localSms.state.collectAsStateWithLifecycle()
    val context = LocalContext.current
    var showRationale by rememberSaveable { mutableStateOf(false) }
    var denied by rememberSaveable { mutableStateOf(false) }
    val launcher = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
        denied = !granted
        app.localSms.reevaluate()
        if (granted) app.localSms.setEnabled(true)
    }
    val status = when {
        state.active -> LocalSmsStatus.ON
        denied -> LocalSmsStatus.PERMISSION_DENIED
        state.enabled && !state.permissionGranted -> LocalSmsStatus.PERMISSION_REVOKED
        else -> LocalSmsStatus.OFF
    }
    var notifyOn by remember { mutableStateOf(app.localSmsSettings.notifyEnabled) }
    val copyOn by app.phoneSmsSyncStore.enabled.collectAsStateWithLifecycle()
    val copyStatus by app.phoneSmsSyncStore.status.collectAsStateWithLifecycle()
    val scope = androidx.compose.runtime.rememberCoroutineScope()
    var confirmErase by remember { mutableStateOf(false) }
    var eraseFailed by remember { mutableStateOf(false) }
    LocalSmsSettingsCardContent(
        checked = state.active,
        status = status,
        onToggle = { on ->
            when {
                !on -> { app.localSms.setEnabled(false); SmsLocalNotifications.sync(context) }
                state.permissionGranted -> app.localSms.setEnabled(true)
                else -> showRationale = true
            }
        },
        copyChecked = copyOn && state.active,
        copyStatusText = copyStatusLine(copyStatus, copyOn && state.active),
        onCopyToggle = { on ->
            app.phoneSmsSyncStore.setEnabled(on)
            PhoneSmsSyncWork.sync(context)
        },
        onEraseServerCopy = { confirmErase = true },
        notifyChecked = notifyOn && state.active,
        onNotifyToggle = { on ->
            app.localSmsSettings.notifyEnabled = on
            notifyOn = on
            SmsLocalNotifications.sync(context)
        },
        onOpenSystemSettings = {
            context.startActivity(
                Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.fromParts("package", context.packageName, null))
                    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK),
            )
        },
    )
    if (confirmErase) {
        androidx.compose.material3.AlertDialog(
            onDismissRequest = { confirmErase = false },
            title = { Text(stringResource(Res.string.sms_copy_erase_title)) },
            text = { Text(stringResource(if (eraseFailed) Res.string.sms_copy_erase_failed else Res.string.sms_copy_erase_body)) },
            confirmButton = {
                androidx.compose.material3.TextButton(onClick = {
                    scope.launch {
                        runCatching { app.repository.api().phoneSmsErase() }
                            .onSuccess {
                                // Off as well: left on, the next pass would copy everything back.
                                app.phoneSmsSyncStore.setEnabled(false)
                                app.phoneSmsSyncStore.resetProgress()
                                PhoneSmsSyncWork.sync(context)
                                eraseFailed = false
                                confirmErase = false
                            }
                            .onFailure { eraseFailed = true }
                    }
                }) { Text(stringResource(Res.string.sms_copy_erase_confirm)) }
            },
            dismissButton = {
                androidx.compose.material3.TextButton(onClick = { confirmErase = false; eraseFailed = false }) { Text(stringResource(Res.string.sms_rationale_not_now)) }
            },
        )
    }
    if (showRationale) {
        Dialog(onDismissRequest = { showRationale = false }, properties = DialogProperties(usePlatformDefaultWidth = false)) {
            SmsRationaleScreen(
                onContinue = { showRationale = false; launcher.launch(Manifest.permission.READ_SMS) },
                onNotNow = { showRationale = false },
            )
        }
    }
}

@Composable
fun LocalSmsSettingsCardContent(
    checked: Boolean,
    status: LocalSmsStatus,
    onToggle: (Boolean) -> Unit,
    onOpenSystemSettings: () -> Unit,
    notifyChecked: Boolean = false,
    onNotifyToggle: (Boolean) -> Unit = {},
    copyChecked: Boolean = false,
    copyStatusText: String = "",
    onCopyToggle: (Boolean) -> Unit = {},
    onEraseServerCopy: () -> Unit = {},
) {
    val c = BrainTheme.colors
    val shape = RoundedCornerShape(22.dp)
    Column(
        Modifier.padding(horizontal = 16.dp).padding(bottom = 16.dp).fillMaxWidth().clip(shape).background(c.s1).border(1.dp, c.line, shape)
            .padding(horizontal = 16.dp, vertical = 14.dp),
    ) {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
            Icon(Icons.Rounded.Sms, null, tint = c.t2, modifier = Modifier.size(20.dp))
            Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(3.dp)) {
                Text(
                    stringResource(Res.string.sms_local_title),
                    style = BrainType.body.copy(fontSize = 14.5.sp, fontWeight = FontWeight.Medium, lineHeight = 17.sp), color = c.t1,
                )
                Text(
                    stringResource(
                        when (status) {
                            LocalSmsStatus.OFF -> Res.string.sms_local_status_off
                            LocalSmsStatus.ON -> Res.string.sms_local_status_on
                            LocalSmsStatus.PERMISSION_REVOKED -> Res.string.sms_local_status_revoked
                            LocalSmsStatus.PERMISSION_DENIED -> Res.string.sms_local_status_denied
                        },
                    ),
                    style = BrainType.meta, color = c.t3,
                )
            }
            Switch(checked = checked, onCheckedChange = onToggle)
        }
        if (checked) {
            // Opt-in notifications for SMS only this phone has: OFF by default (see SmsNotifyPolicy).
            Spacer(Modifier.height(12.dp))
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(3.dp)) {
                    Text(
                        stringResource(Res.string.sms_notify_title),
                        style = BrainType.body.copy(fontSize = 14.5.sp, fontWeight = FontWeight.Medium, lineHeight = 17.sp), color = c.t1,
                    )
                    Text(stringResource(Res.string.sms_notify_status), style = BrainType.meta, color = c.t3)
                }
                Switch(checked = notifyChecked, onCheckedChange = onNotifyToggle)
            }
        }
        if (checked) {
            // Copy to the person's own private server, so the web dashboard shows the SMS too: OFF by default.
            Spacer(Modifier.height(12.dp))
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(3.dp)) {
                    Text(
                        stringResource(Res.string.sms_copy_title),
                        style = BrainType.body.copy(fontSize = 14.5.sp, fontWeight = FontWeight.Medium, lineHeight = 17.sp), color = c.t1,
                    )
                    Text(stringResource(Res.string.sms_copy_explain), style = BrainType.meta, color = c.t3)
                    if (copyChecked && copyStatusText.isNotBlank()) Text(copyStatusText, style = BrainType.meta, color = c.t2)
                }
                Switch(checked = copyChecked, onCheckedChange = onCopyToggle)
            }
            Spacer(Modifier.height(8.dp))
            BrainButton(stringResource(Res.string.sms_copy_erase), onEraseServerCopy, filled = false)
        }
        if (status == LocalSmsStatus.PERMISSION_DENIED || status == LocalSmsStatus.PERMISSION_REVOKED) {
            Spacer(Modifier.height(10.dp))
            BrainButton(stringResource(Res.string.sms_local_open_settings), onOpenSystemSettings, filled = false)
        }
    }
}

/**
 * The in-app explanation shown BEFORE the system permission prompt: why `READ_SMS`, what is read,
 * what is never done. Stateless: [onContinue] raises the prompt, [onNotNow] closes.
 */
@Composable
fun SmsRationaleScreen(onContinue: () -> Unit, onNotNow: () -> Unit) {
    val c = BrainTheme.colors
    Column(
        Modifier.fillMaxSize().background(c.bg).statusBarsPadding().verticalScroll(rememberScrollState()).navigationBarsPadding()
            .padding(horizontal = 24.dp, vertical = 24.dp),
        verticalArrangement = Arrangement.spacedBy(14.dp),
    ) {
        Icon(Icons.Rounded.Sms, null, tint = c.t1, modifier = Modifier.size(32.dp))
        Text(stringResource(Res.string.sms_rationale_title), style = BrainType.screenTitle, color = c.t1, modifier = Modifier.semantics { heading() })
        Text(stringResource(Res.string.sms_rationale_why), style = BrainType.body, color = c.t2)
        Text(stringResource(Res.string.sms_rationale_does), style = BrainType.body, color = c.t2)
        Text(stringResource(Res.string.sms_rationale_never), style = BrainType.body, color = c.t2)
        Text(stringResource(Res.string.sms_rationale_permission), style = BrainType.meta, color = c.t3)
        Spacer(Modifier.height(6.dp))
        BrainButton(stringResource(Res.string.sms_rationale_continue), onContinue, modifier = Modifier.fillMaxWidth())
        BrainButton(stringResource(Res.string.sms_rationale_not_now), onNotNow, modifier = Modifier.fillMaxWidth(), filled = false)
    }
}

@Preview(name = "SMS rationale — dark", showBackground = true, backgroundColor = 0xFF0C0D0F)
@Composable
private fun SmsRationaleDarkPreview() {
    BrainTheme(ThemeMode.DARK) { SmsRationaleScreen(onContinue = {}, onNotNow = {}) }
}

@Preview(name = "SMS rationale — light", showBackground = true, backgroundColor = 0xFFF7F7F5)
@Composable
private fun SmsRationaleLightPreview() {
    BrainTheme(ThemeMode.LIGHT) { SmsRationaleScreen(onContinue = {}, onNotNow = {}) }
}

@Preview(name = "SMS settings card — denied", showBackground = true, backgroundColor = 0xFF0C0D0F)
@Composable
private fun LocalSmsSettingsDeniedPreview() {
    BrainTheme(ThemeMode.DARK) {
        LocalSmsSettingsCardContent(checked = false, status = LocalSmsStatus.PERMISSION_DENIED, onToggle = {}, onOpenSystemSettings = {})
    }
}

@Preview(name = "SMS settings card — on", showBackground = true, backgroundColor = 0xFFF7F7F5)
@Composable
private fun LocalSmsSettingsOnPreview() {
    BrainTheme(ThemeMode.LIGHT) {
        LocalSmsSettingsCardContent(checked = true, status = LocalSmsStatus.ON, onToggle = {}, onOpenSystemSettings = {}, notifyChecked = true)
    }
}

/** One calm line: the last successful copy, or why it is waiting. Never a message text. */
@Composable
private fun copyStatusLine(s: PhoneSmsSyncStatus, on: Boolean): String {
    if (!on) return ""
    s.lastError?.let { err ->
        return stringResource(
            when (err) {
                SyncError.OFFLINE -> Res.string.sms_copy_err_offline
                SyncError.NOT_LINKED -> Res.string.sms_copy_err_not_linked
                SyncError.REFUSED -> Res.string.sms_copy_err_refused
                SyncError.SERVER_NOT_READY -> Res.string.sms_copy_err_not_ready
                SyncError.SERVER -> Res.string.sms_copy_err_server
            },
        )
    }
    if (s.lastSyncMillis <= 0) return stringResource(Res.string.sms_copy_waiting)
    val ago = android.text.format.DateUtils.getRelativeTimeSpanString(s.lastSyncMillis, System.currentTimeMillis(), android.text.format.DateUtils.MINUTE_IN_MILLIS)
    return stringResource(Res.string.sms_copy_last, ago.toString())
}
