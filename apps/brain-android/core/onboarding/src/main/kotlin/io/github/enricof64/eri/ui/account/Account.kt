package io.github.enricof64.eri.ui.account

import android.text.format.DateUtils
import android.widget.Toast
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.consumeWindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.statusBars
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.Logout
import androidx.compose.material.icons.rounded.ContentPaste
import androidx.compose.material.icons.rounded.Key
import androidx.compose.material.icons.rounded.Person
import androidx.compose.material.icons.rounded.QrCodeScanner
import androidx.compose.material.icons.rounded.WarningAmber
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalClipboard
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalResources
import androidx.compose.ui.res.pluralStringResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.lifecycle.ViewModel
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewModelScope
import io.github.enricof64.eri.core.onboarding.R
import io.github.enricof64.eri.profileshare.ImportSharedProfile
import io.github.enricof64.eri.profileshare.ProfileSharePlatform
import io.github.enricof64.eri.shared.profile.AccountController
import io.github.enricof64.eri.shared.profile.AccountManager
import io.github.enricof64.eri.shared.profile.AccountUi
import io.github.enricof64.eri.shared.profile.InviteParse
import io.github.enricof64.eri.shared.profile.LogoutHooks
import io.github.enricof64.eri.shared.profile.LogoutUi
import io.github.enricof64.eri.shared.profile.ProfileInvites
import io.github.enricof64.eri.shared.profile.ReplaceError
import io.github.enricof64.eri.ui.components.Avatar
import io.github.enricof64.eri.ui.components.SectionCard
import io.github.enricof64.eri.ui.onboarding.QrScanResult
import io.github.enricof64.eri.ui.onboarding.rememberQrScanner
import io.github.enricof64.eri.ui.theme.BrainColors
import io.github.enricof64.eri.ui.theme.Space
import kotlinx.coroutines.launch

// The "Account / Profile" section shared by ERI Chat and ERI Note: who is
// connected, change the token, log out, switch or remove profiles, and the
// banner shown when the server rejects the token. The logic is
// AccountController (core:network, unit-tested); here is only the UI.

/** One per app (activity scope): the settings section and the 401 banner share it. */
class AccountViewModel(manager: AccountManager, hooks: LogoutHooks) : ViewModel() {
    val controller = AccountController(manager, hooks, viewModelScope)
}

/** "Token not valid or revoked — Change token": shown wherever the app is when the server answers 401. */
@Composable
fun TokenRejectedBanner(vm: AccountViewModel, modifier: Modifier = Modifier) {
    val ui by vm.controller.state.collectAsStateWithLifecycle()
    if (!ui.tokenRejected) return
    Surface(color = MaterialTheme.colorScheme.errorContainer, modifier = modifier.fillMaxWidth()) {
        Row(Modifier.padding(horizontal = Space.lg, vertical = Space.sm), verticalAlignment = Alignment.CenterVertically) {
            Icon(Icons.Rounded.WarningAmber, null, tint = MaterialTheme.colorScheme.error, modifier = Modifier.size(20.dp))
            Spacer(Modifier.width(Space.md))
            Text(
                stringResource(R.string.account_token_rejected_banner),
                style = MaterialTheme.typography.bodyMedium,
                color = MaterialTheme.colorScheme.onErrorContainer,
                modifier = Modifier.weight(1f),
            )
            TextButton(onClick = vm.controller::openChangeToken) { Text(stringResource(R.string.account_change_token)) }
        }
    }
}

/**
 * [content] with [TokenRejectedBanner] above it. The banner takes the status
 * bar's inset only while it is shown; the tree stays the same either way, so
 * the content keeps its state when the banner comes and goes.
 */
@Composable
fun WithTokenBanner(vm: AccountViewModel, content: @Composable () -> Unit) {
    val ui by vm.controller.state.collectAsStateWithLifecycle()
    Column(Modifier.fillMaxSize()) {
        TokenRejectedBanner(vm, Modifier.statusBarsPadding())
        Box(Modifier.fillMaxSize().then(if (ui.tokenRejected) Modifier.consumeWindowInsets(WindowInsets.statusBars) else Modifier)) {
            content()
        }
    }
}

/**
 * The settings section: profile name, server, token prefix (never the token),
 * connection status; "Change token", "Log out"; other profiles (switch/remove).
 * [lastSyncAt] (epoch ms) is the app's own last sync, when it has one.
 */
@OptIn(ExperimentalLayoutApi::class)
@Composable
fun AccountSection(vm: AccountViewModel, online: Boolean, modifier: Modifier = Modifier, lastSyncAt: Long? = null) {
    val ui by vm.controller.state.collectAsStateWithLifecycle()
    val p = ui.profile ?: return
    SectionCard(title = stringResource(R.string.account_title), icon = Icons.Rounded.Person, accent = BrainColors.Amber, modifier = modifier) {
        Column(verticalArrangement = Arrangement.spacedBy(Space.xs)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Avatar(p.initials, size = 40.dp, highlighted = true)
                Spacer(Modifier.width(Space.md))
                Column(Modifier.weight(1f)) {
                    Text(p.displayName ?: p.name, style = MaterialTheme.typography.titleMedium, maxLines = 1, overflow = TextOverflow.Ellipsis)
                    val sub = listOfNotNull(p.name.takeIf { it != p.displayName }, p.userId).distinct().joinToString(" · ")
                    if (sub.isNotEmpty()) {
                        Text(sub, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    }
                }
            }
            Field(stringResource(R.string.account_server), p.serverUrl)
            Field(stringResource(R.string.account_token), ui.tokenPrefix ?: stringResource(R.string.account_token_missing))
            Field(stringResource(R.string.account_status), statusText(ui, online, lastSyncAt), error = ui.tokenRejected)
            FlowRow(horizontalArrangement = Arrangement.spacedBy(Space.md), modifier = Modifier.padding(top = Space.sm)) {
                Button(onClick = vm.controller::openChangeToken) {
                    Icon(Icons.Rounded.Key, null, Modifier.size(18.dp)); Spacer(Modifier.width(Space.sm))
                    Text(stringResource(R.string.account_change_token))
                }
                OutlinedButton(onClick = { vm.controller.startLogout() }) {
                    Icon(Icons.AutoMirrored.Rounded.Logout, null, Modifier.size(18.dp)); Spacer(Modifier.width(Space.sm))
                    Text(stringResource(R.string.account_logout))
                }
            }
            if (ui.others.isNotEmpty()) {
                HorizontalDivider(Modifier.padding(vertical = Space.sm), color = MaterialTheme.colorScheme.outlineVariant)
                Text(stringResource(R.string.account_other_profiles), style = MaterialTheme.typography.labelMedium,
                    color = MaterialTheme.colorScheme.onSurfaceVariant)
                ui.others.forEach { o ->
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Avatar(o.initials, size = 32.dp, highlighted = false)
                        Spacer(Modifier.width(Space.md))
                        Column(Modifier.weight(1f)) {
                            Text(o.name, style = MaterialTheme.typography.bodyLarge, maxLines = 1, overflow = TextOverflow.Ellipsis)
                            Text(o.serverUrl.removePrefix("https://").removePrefix("http://"), style = MaterialTheme.typography.bodySmall,
                                color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 1, overflow = TextOverflow.Ellipsis)
                        }
                        TextButton(onClick = { vm.controller.switchTo(o.id) }) { Text(stringResource(R.string.account_switch)) }
                        TextButton(onClick = { vm.controller.startLogout(o.id) }) { Text(stringResource(R.string.account_remove_profile)) }
                    }
                }
            }
        }
    }
}

@Composable
private fun Field(label: String, value: String, error: Boolean = false) {
    Text(label, style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant,
        modifier = Modifier.padding(top = Space.sm))
    Text(value, style = MaterialTheme.typography.bodyLarge,
        color = if (error) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurface)
}

@Composable
private fun statusText(ui: AccountUi, online: Boolean, lastSyncAt: Long?): String {
    if (ui.tokenRejected) return stringResource(R.string.account_status_rejected)
    val last = listOfNotNull(ui.lastOkAt, lastSyncAt).maxOrNull()
    val now = System.currentTimeMillis()
    val ago = last?.let {
        if (now - it < DateUtils.MINUTE_IN_MILLIS) stringResource(R.string.account_just_now)
        else DateUtils.getRelativeTimeSpanString(it, now, DateUtils.MINUTE_IN_MILLIS).toString()
    }
    return when {
        !online && ago != null -> stringResource(R.string.account_status_offline_since, ago)
        !online -> stringResource(R.string.account_status_offline)
        ago != null -> stringResource(R.string.account_status_ok, ago)
        else -> stringResource(R.string.account_status_unknown)
    }
}

/**
 * The account dialogs (change token, log out). Put it ONCE at the app's root,
 * so the banner and the settings section open the same flow.
 * [secondBrainPackage]: where "Use the Second Brain profile" asks (null = not offered).
 * [logoutBody]: what logging out removes in THIS app (cached chats, notes…).
 */
@Composable
fun AccountDialogs(vm: AccountViewModel, secondBrainPackage: String?, logoutBody: String) {
    val ui by vm.controller.state.collectAsStateWithLifecycle()
    val ctx = LocalContext.current
    val replacedMsg = stringResource(R.string.account_token_replaced)
    LaunchedEffect(ui.replaced) {
        if (ui.replaced) { Toast.makeText(ctx, replacedMsg, Toast.LENGTH_SHORT).show(); vm.controller.consumeReplaced() }
    }
    if (ui.change != null) ChangeTokenDialog(vm, ui, secondBrainPackage)
    ui.logout?.let { LogoutDialog(vm, it, logoutBody) }
}

@Composable
private fun ChangeTokenDialog(vm: AccountViewModel, ui: AccountUi, secondBrainPackage: String?) {
    val c = vm.controller
    val change = ui.change ?: return
    val ctx = LocalContext.current
    val localRes = LocalResources.current
    val clipboard = LocalClipboard.current
    val scope = rememberCoroutineScope()
    var token by rememberSaveable { mutableStateOf("") }
    val notShared = stringResource(R.string.account_sb_not_shared)
    val cameraDenied = stringResource(R.string.account_qr_camera_denied)

    // A pasted QR (JSON or brain:// link) carries the server too.
    fun submitText(raw: String) {
        val t = raw.trim()
        val p = if (t.startsWith("{") || t.startsWith("brain://", ignoreCase = true)) ProfileInvites.parse(t) else null
        if (p is InviteParse.Ok) c.submitInvite(p.invite) else c.submitToken(t)
    }

    val scanQr = rememberQrScanner { r ->
        when (r) {
            is QrScanResult.Read -> when (val p = r.parse) {
                is InviteParse.Ok -> c.submitInvite(p.invite)
                is InviteParse.Invalid -> Toast.makeText(ctx, localRes.getString(R.string.account_qr_invalid, p.reason), Toast.LENGTH_LONG).show()
            }
            QrScanResult.CameraDenied -> Toast.makeText(ctx, cameraDenied, Toast.LENGTH_LONG).show()
            QrScanResult.Cancelled -> Unit
        }
    }
    val canImport = remember(secondBrainPackage) { secondBrainPackage != null && ProfileSharePlatform.canShare(ctx, secondBrainPackage) }
    val importProfile = rememberLauncherForActivityResult(ImportSharedProfile(secondBrainPackage.orEmpty())) { shared ->
        if (shared != null) c.submitToken(shared.token, shared.server)
        else Toast.makeText(ctx, notShared, Toast.LENGTH_SHORT).show()
    }

    AlertDialog(
        onDismissRequest = c::closeChangeToken,
        icon = { Icon(Icons.Rounded.Key, null) },
        title = { Text(stringResource(R.string.account_change_token)) },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(Space.md)) {
                Text(stringResource(R.string.account_change_token_hint, ui.profile?.name.orEmpty()), style = MaterialTheme.typography.bodyMedium)
                OutlinedTextField(
                    value = token, onValueChange = { token = it },
                    label = { Text(stringResource(R.string.account_new_token)) }, placeholder = { Text("sbmcp_…") },
                    singleLine = true, enabled = !change.verifying,
                    visualTransformation = PasswordVisualTransformation(),
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password),
                    trailingIcon = {
                        IconButton(onClick = {
                            scope.launch {
                                clipboard.getClipEntry()?.clipData?.takeIf { it.itemCount > 0 }?.getItemAt(0)?.text?.let { token = it.toString().trim() }
                            }
                        }) { Icon(Icons.Rounded.ContentPaste, stringResource(R.string.account_paste)) }
                    },
                    modifier = Modifier.fillMaxWidth(),
                )
                OutlinedButton(onClick = scanQr, enabled = !change.verifying, modifier = Modifier.fillMaxWidth()) {
                    Icon(Icons.Rounded.QrCodeScanner, null, Modifier.size(18.dp)); Spacer(Modifier.width(Space.sm))
                    Text(stringResource(R.string.account_scan_qr))
                }
                if (canImport) {
                    OutlinedButton(onClick = { importProfile.launch(Unit) }, enabled = !change.verifying, modifier = Modifier.fillMaxWidth()) {
                        Text(stringResource(R.string.account_use_second_brain))
                    }
                }
                change.error?.let { e ->
                    Text(replaceErrorText(e), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.error)
                }
                if (change.verifying) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        CircularProgressIndicator(Modifier.size(18.dp), strokeWidth = 2.dp)
                        Spacer(Modifier.width(Space.md))
                        Text(stringResource(R.string.account_verifying), style = MaterialTheme.typography.bodySmall)
                    }
                }
            }
        },
        confirmButton = {
            TextButton(onClick = { submitText(token) }, enabled = token.isNotBlank() && !change.verifying) {
                Text(stringResource(R.string.account_verify_replace))
            }
        },
        dismissButton = {
            TextButton(onClick = c::closeChangeToken, enabled = !change.verifying) { Text(stringResource(R.string.account_cancel)) }
        },
    )
}

@Composable
private fun replaceErrorText(e: ReplaceError): String = stringResource(
    when (e) {
        ReplaceError.BLANK -> R.string.account_err_blank
        ReplaceError.REJECTED -> R.string.account_err_rejected
        ReplaceError.UNREACHABLE -> R.string.account_err_unreachable
        ReplaceError.OTHER_USER -> R.string.account_err_other_user
        ReplaceError.BAD_SERVER -> R.string.account_err_bad_server
        ReplaceError.SERVER -> R.string.account_err_server
    },
)

@Composable
private fun LogoutDialog(vm: AccountViewModel, l: LogoutUi, body: String) {
    val c = vm.controller
    val busy = l.step == LogoutUi.Step.CHECKING || l.step == LogoutUi.Step.SYNCING || l.step == LogoutUi.Step.WORKING
    AlertDialog(
        onDismissRequest = c::cancelLogout,
        icon = { Icon(Icons.AutoMirrored.Rounded.Logout, null) },
        title = { Text(stringResource(R.string.account_logout_title, l.profileName)) },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(Space.md)) {
                Text(body + "\n\n" + stringResource(R.string.account_logout_server_note), style = MaterialTheme.typography.bodyMedium)
                when (l.step) {
                    LogoutUi.Step.UNSYNCED -> {
                        Surface(color = MaterialTheme.colorScheme.errorContainer.copy(alpha = 0.6f), shape = MaterialTheme.shapes.medium) {
                            Text(
                                pluralStringResource(R.plurals.account_unsynced, l.unsynced, l.unsynced) +
                                    (if (l.syncFailed) "\n" + stringResource(R.string.account_sync_failed) else ""),
                                style = MaterialTheme.typography.bodyMedium,
                                color = MaterialTheme.colorScheme.onErrorContainer,
                                modifier = Modifier.padding(Space.md),
                            )
                        }
                        Button(onClick = c::syncBeforeLogout, modifier = Modifier.fillMaxWidth()) {
                            Text(stringResource(R.string.account_sync_first))
                        }
                        if (l.canKeepLocal) {
                            OutlinedButton(onClick = { c.confirmLogout(keepLocal = true) }, modifier = Modifier.fillMaxWidth()) {
                                Text(stringResource(R.string.account_keep_on_device))
                            }
                        }
                        TextButton(
                            onClick = { c.confirmLogout(discardUnsynced = true) },
                            colors = ButtonDefaults.textButtonColors(contentColor = MaterialTheme.colorScheme.error),
                            modifier = Modifier.fillMaxWidth(),
                        ) { Text(stringResource(R.string.account_discard_and_logout)) }
                    }
                    LogoutUi.Step.CHECKING, LogoutUi.Step.SYNCING, LogoutUi.Step.WORKING -> Row(verticalAlignment = Alignment.CenterVertically) {
                        CircularProgressIndicator(Modifier.size(18.dp), strokeWidth = 2.dp)
                        Spacer(Modifier.width(Space.md))
                        Text(stringResource(if (l.step == LogoutUi.Step.SYNCING) R.string.account_syncing else R.string.account_working),
                            style = MaterialTheme.typography.bodySmall)
                    }
                    LogoutUi.Step.CONFIRM -> Unit
                }
            }
        },
        confirmButton = {
            if (l.step == LogoutUi.Step.CONFIRM) {
                TextButton(onClick = { c.confirmLogout() }, colors = ButtonDefaults.textButtonColors(contentColor = MaterialTheme.colorScheme.error)) {
                    Text(stringResource(R.string.account_logout))
                }
            }
        },
        dismissButton = {
            TextButton(onClick = c::cancelLogout, enabled = !busy) { Text(stringResource(R.string.account_cancel)) }
        },
    )
}
