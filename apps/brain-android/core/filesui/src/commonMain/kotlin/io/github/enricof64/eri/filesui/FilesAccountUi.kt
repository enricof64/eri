// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

import io.github.enricof64.eri.ui.components.BrainThemeSettingCard
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.rounded.Settings
import androidx.compose.material.icons.rounded.Info
import androidx.compose.material.icons.rounded.Link
import androidx.compose.material.icons.rounded.People
import androidx.compose.material.icons.rounded.Phone
import androidx.compose.material.icons.rounded.Print
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.ListItem
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.contentDescription
import kotlinx.coroutines.launch
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.files.Capability
import io.github.enricof64.eri.filesui.resources.*
import io.github.enricof64.eri.ui.components.BrainTopBar
import io.github.enricof64.eri.ui.components.Avatar
import io.github.enricof64.eri.ui.components.FileBrowserBackHandler
import org.jetbrains.compose.resources.stringArrayResource
import org.jetbrains.compose.resources.stringResource

/**
 * Keeps a full-screen page clear of the status bar, the navigation bar and the keyboard. The pages drawn over the [androidx.compose.material3.Scaffold]
 * (preview, server, settings, dialogs) have no Scaffold of their own to do it: on Android 15 the window is edge to edge and a title would sit under the clock.
 * Where the window already fits the system bars the insets are consumed and this adds nothing.
 */
internal fun Modifier.screenInsets(): Modifier = safeDrawingPadding()

/** The account the menu shows: the host's, or for the demo a fixed "Demo data" one. */
@Composable
private fun accountOf(env: FilesEnv): FilesAccount =
    env.account ?: FilesAccount(
        name = if (env.demo) stringResource(Res.string.profile_demo_name) else "ERI Files",
        detail = if (env.demo) stringResource(Res.string.profile_demo_detail) else "",
        initials = if (env.demo) "D" else "E",
    )

/**
 * The profile control at the top right of the Spaces screen: the person's initial, and a menu with who is signed in, the other
 * profiles, Settings, About and Sign out (or Exit demo mode in the demo).
 */
@Composable
internal fun ProfileButton(env: FilesEnv, openSettings: () -> Unit, openAbout: () -> Unit) {
    val account = accountOf(env)
    var open by remember { mutableStateOf(false) }
    var confirmSignOut by remember { mutableStateOf(false) }
    val menuLabel = stringResource(Res.string.profile_menu)
    Box {
        IconButton({ open = true }, Modifier.semantics { contentDescription = menuLabel }) { Avatar(account.initials.ifBlank { "?" }, size = 32.dp, highlighted = true) }
        DropdownMenu(open, { open = false }) {
            Column(Modifier.padding(horizontal = 16.dp, vertical = 8.dp)) {
                Text(account.name, style = MaterialTheme.typography.titleSmall, maxLines = 1, overflow = TextOverflow.Ellipsis)
                if (account.detail.isNotBlank()) Text(account.detail, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 1, overflow = TextOverflow.Ellipsis)
            }
            val others = account.profiles.filter { !it.active }
            if (others.isNotEmpty()) {
                HorizontalDivider()
                Text(stringResource(Res.string.profile_switch), Modifier.padding(horizontal = 16.dp, vertical = 4.dp), style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
                for (p in others) DropdownMenuItem(
                    { Column { Text(p.name, maxLines = 1, overflow = TextOverflow.Ellipsis); if (p.detail.isNotBlank()) Text(p.detail, style = MaterialTheme.typography.bodySmall, maxLines = 1, overflow = TextOverflow.Ellipsis) } },
                    { open = false; account.onSwitch(p.id) },
                    leadingIcon = { Avatar(p.initials, size = 28.dp) },
                )
            }
            account.onAddProfile?.let { add -> DropdownMenuItem({ Text(stringResource(Res.string.profile_add)) }, { open = false; add() }) }
            HorizontalDivider()
            DropdownMenuItem({ Text(stringResource(Res.string.settings_open)) }, { open = false; openSettings() })
            DropdownMenuItem({ Text(stringResource(Res.string.settings_about)) }, { open = false; openAbout() })
            env.onExitDemo?.let { exit -> if (env.demo) DropdownMenuItem({ Text(stringResource(Res.string.exit_demo)) }, { open = false; exit() }) }
            if (!env.demo) account.onSignOut?.let { DropdownMenuItem({ Text(stringResource(Res.string.sign_out)) }, { open = false; confirmSignOut = true }) }
        }
    }
    if (confirmSignOut) AlertDialog(
        onDismissRequest = { confirmSignOut = false },
        text = {
            // files still waiting to go up exist only on this phone: signing out drops them, so the person is told how many
            val waiting = env.uploads?.jobs?.value?.count { it.active } ?: 0
            Text(if (waiting > 0) stringResource(Res.string.sign_out_confirm_pending, waiting) else stringResource(Res.string.sign_out_confirm))
        },
        confirmButton = { TextButton({ confirmSignOut = false; account.onSignOut?.invoke() }) { Text(stringResource(Res.string.sign_out)) } },
        dismissButton = { TextButton({ confirmSignOut = false }) { Text(stringResource(Res.string.dialog_cancel)) } },
    )
}

@Composable
internal fun AboutDialog(env: FilesEnv, close: () -> Unit) {
    val v = env.account?.version.orEmpty()
    AlertDialog(
        onDismissRequest = close,
        title = { Text(stringResource(Res.string.settings_about)) },
        text = {
            val uri = androidx.compose.ui.platform.LocalUriHandler.current
            Column {
                Text(stringResource(Res.string.about_version, v.ifBlank { "-" }))
                TextButton({ runCatching { uri.openUri(io.github.enricof64.eri.ui.components.LegalLinks.PRIVACY_POLICY_URL) } }) { Text(stringResource(Res.string.about_privacy_policy)) }
                TextButton({ runCatching { uri.openUri(io.github.enricof64.eri.ui.components.LegalLinks.SUPPORT_URL) } }) { Text(stringResource(Res.string.about_support)) }
            }
        },
        confirmButton = { TextButton(close) { Text(stringResource(Res.string.close)) } },
    )
}

/** Settings: the server, the person's devices, public links and offers (as the server has them), and leaving the demo or signing out. */
@Composable
internal fun FilesSettingsScreen(env: FilesEnv, openServer: () -> Unit, openDevices: () -> Unit, openInvitations: () -> Unit, openLinks: () -> Unit, openAbout: () -> Unit, openNetDevices: () -> Unit, close: () -> Unit) {
    FileBrowserBackHandler(true, close)
    val account = accountOf(env)
    val hasInvitations = rememberHasInvitations(env)
    val hasLinks = Capability.EXTERNAL_LINKS in env.backend.capabilities
    var confirmSignOut by remember { mutableStateOf(false) }
    val scope = androidx.compose.runtime.rememberCoroutineScope()
    Surface(Modifier.fillMaxSize(), color = MaterialTheme.colorScheme.background) {
        Column(Modifier.fillMaxSize().screenInsets()) {
            BrainTopBar(stringResource(Res.string.settings_title), onBack = close, backLabel = stringResource(Res.string.back))
            Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState())) {
                ListItem(
                    headlineContent = { Text(account.name) },
                    supportingContent = if (account.detail.isNotBlank()) ({ Text(account.detail) }) else null,
                    leadingContent = { Avatar(account.initials.ifBlank { "?" }, size = 44.dp, highlighted = true) },
                )
                if (env.demo) {
                    Text(stringResource(Res.string.demo_exit_hint), Modifier.padding(horizontal = 16.dp), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    env.onExitDemo?.let { OutlinedButton(it, Modifier.padding(16.dp)) { Text(stringResource(Res.string.exit_demo)) } }
                }
                HorizontalDivider(Modifier.padding(vertical = 8.dp))
                BrainThemeSettingCard(stringResource(Res.string.theme_title), stringResource(Res.string.theme_blurb), stringArrayResource(Res.array.theme_options), Modifier.padding(horizontal = 16.dp, vertical = 4.dp))
                env.keep?.let { KeepSettingCard(it, { scope.launch { env.local.sweepExpired() } }, Modifier.padding(horizontal = 16.dp, vertical = 8.dp)) }
                Text(stringResource(Res.string.settings_files), Modifier.padding(horizontal = 16.dp, vertical = 4.dp), style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
                ListItem(headlineContent = { Text(stringResource(Res.string.server_title)) }, leadingContent = { Icon(Icons.Rounded.Settings, null) }, modifier = Modifier.clickable(onClick = openServer))
                if (hasInvitations) {
                    ListItem(headlineContent = { Text(stringResource(Res.string.invitations_open)) }, leadingContent = { Icon(Icons.Rounded.People, null) }, modifier = Modifier.clickable(onClick = openInvitations))
                    ListItem(headlineContent = { Text(stringResource(Res.string.devices_open)) }, leadingContent = { Icon(Icons.Rounded.Phone, null) }, modifier = Modifier.clickable(onClick = openDevices))
                }
                if (hasLinks) ListItem(headlineContent = { Text(stringResource(Res.string.action_my_links)) }, leadingContent = { Icon(Icons.Rounded.Link, null) }, modifier = Modifier.clickable(onClick = openLinks))
                if (env.devices != null) ListItem(headlineContent = { Text(stringResource(Res.string.netdev_open)) }, leadingContent = { Icon(Icons.Rounded.Print, null) }, modifier = Modifier.clickable(onClick = openNetDevices))
                ListItem(headlineContent = { Text(stringResource(Res.string.settings_about)) }, leadingContent = { Icon(Icons.Rounded.Info, null) }, modifier = Modifier.clickable(onClick = openAbout))
                if (!env.demo && account.onSignOut != null) {
                    HorizontalDivider(Modifier.padding(vertical = 8.dp))
                    TextButton({ confirmSignOut = true }, Modifier.padding(horizontal = 8.dp)) { Text(stringResource(Res.string.sign_out), color = MaterialTheme.colorScheme.error) }
                }
            }
        }
    }
    if (confirmSignOut) AlertDialog(
        onDismissRequest = { confirmSignOut = false },
        text = {
            // files still waiting to go up exist only on this phone: signing out drops them, so the person is told how many
            val waiting = env.uploads?.jobs?.value?.count { it.active } ?: 0
            Text(if (waiting > 0) stringResource(Res.string.sign_out_confirm_pending, waiting) else stringResource(Res.string.sign_out_confirm))
        },
        confirmButton = { TextButton({ confirmSignOut = false; account.onSignOut?.invoke() }) { Text(stringResource(Res.string.sign_out)) } },
        dismissButton = { TextButton({ confirmSignOut = false }) { Text(stringResource(Res.string.dialog_cancel)) } },
    )
}
