// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.financeui

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.safeDrawing
import androidx.compose.foundation.clickable
import androidx.compose.material3.minimumInteractiveComponentSize
import androidx.compose.ui.semantics.Role
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.HorizontalDivider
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
import androidx.compose.ui.draw.clip
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.financeui.resources.*
import io.github.enricof64.eri.ui.components.BrainCard
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringResource

/** What the avatar menu offers, in this order. Same shape as ERI Files: Settings and About, then the way out (the demo has no account to sign out of). */
internal enum class FinanceMenuItem { SETTINGS, ABOUT, LEAVE_DEMO, SIGN_OUT }

internal object FinanceMenu {
    fun items(demo: Boolean): List<FinanceMenuItem> =
        listOf(FinanceMenuItem.SETTINGS, FinanceMenuItem.ABOUT, if (demo) FinanceMenuItem.LEAVE_DEMO else FinanceMenuItem.SIGN_OUT)

    /** One or two capital letters for the avatar; "?" when the name has none. */
    fun initials(name: String): String =
        name.trim().split(Regex("\\s+")).filter { it.isNotEmpty() }.take(2).mapNotNull { w -> w.firstOrNull { it.isLetterOrDigit() } }
            .joinToString("").uppercase().ifEmpty { "?" }
}

/** Who is signed in, for the menu header; [detail] is the server for a real profile. */
internal class FinanceAccount(val name: String, val detail: String)

/** The avatar at the top right: opens the menu. [openSettings] and [openAbout] open the screens of [Shell]; [leave] ends the demo or signs out. */
@Composable
internal fun FinanceProfileButton(account: FinanceAccount, demo: Boolean, openSettings: () -> Unit, openAbout: () -> Unit, leave: () -> Unit) {
    var open by remember { mutableStateOf(false) }
    var confirmSignOut by remember { mutableStateOf(false) }
    val menuLabel = stringResource(Res.string.profile_menu)
    Box {
        // drawn 40 dp, tapped at 48 dp or more, announced as a button
        Box(
            Modifier.minimumInteractiveComponentSize().clip(CircleShape)
                .clickable(onClickLabel = menuLabel, role = Role.Button) { open = true }.semantics { contentDescription = menuLabel },
            contentAlignment = Alignment.Center,
        ) {
            Box(Modifier.size(40.dp).clip(CircleShape).background(BrainTheme.colors.t3.copy(alpha = 0.25f)), contentAlignment = Alignment.Center) {
                Text(FinanceMenu.initials(account.name), style = BrainType.label, color = BrainTheme.colors.t1)
            }
        }
        DropdownMenu(open, { open = false }) {
            Column(Modifier.padding(horizontal = 16.dp, vertical = 8.dp)) {
                Text(account.name, style = BrainType.body, color = BrainTheme.colors.t1, maxLines = 1, overflow = TextOverflow.Ellipsis)
                if (account.detail.isNotBlank()) Text(account.detail, style = BrainType.meta, color = BrainTheme.colors.t3, maxLines = 1, overflow = TextOverflow.Ellipsis)
            }
            HorizontalDivider()
            for (item in FinanceMenu.items(demo)) DropdownMenuItem(
                { Text(stringResource(when (item) {
                    FinanceMenuItem.SETTINGS -> Res.string.settings_title
                    FinanceMenuItem.ABOUT -> Res.string.about_title
                    FinanceMenuItem.LEAVE_DEMO -> Res.string.demo_exit
                    FinanceMenuItem.SIGN_OUT -> Res.string.sign_out
                })) },
                {
                    open = false
                    when (item) {
                        FinanceMenuItem.SETTINGS -> openSettings()
                        FinanceMenuItem.ABOUT -> openAbout()
                        FinanceMenuItem.LEAVE_DEMO -> leave()
                        FinanceMenuItem.SIGN_OUT -> confirmSignOut = true
                    }
                },
            )
        }
    }
    if (confirmSignOut) AlertDialog(
        onDismissRequest = { confirmSignOut = false },
        text = { Text(stringResource(Res.string.sign_out_hint)) },
        confirmButton = { TextButton({ confirmSignOut = false; leave() }) { Text(stringResource(Res.string.sign_out)) } },
        dismissButton = { TextButton({ confirmSignOut = false }) { Text(stringResource(Res.string.dialog_cancel)) } },
    )
}

/** Settings, full screen over the shell: the app lock (privacy). */
@Composable
internal fun FinanceSettingsScreen(lock: AppLockController, session: FinanceSession, writes: Boolean, screenshots: io.github.enricof64.eri.ui.privacy.ScreenshotPolicy?, close: () -> Unit) {
    var connections by remember { mutableStateOf(false) }
    var categories by remember { mutableStateOf(false) }
    var taxes by remember { mutableStateOf(false) }
    Surface(Modifier.fillMaxSize(), color = BrainTheme.colors.bg) {
        Column(Modifier.fillMaxSize().windowInsetsPadding(WindowInsets.safeDrawing).verticalScroll(rememberScrollState()).padding(horizontal = Space.margin, vertical = Space.sm)) {
            TextButton(close) { Text(stringResource(Res.string.back), style = BrainType.label, color = BrainTheme.colors.t2) }
            Text(stringResource(Res.string.settings_title), style = BrainType.screenTitle, color = BrainTheme.colors.t1, modifier = Modifier.semantics { heading() })
            BrainCard(onClick = { connections = true }, modifier = Modifier.padding(top = Space.sm)) {
                Text(stringResource(Res.string.conn_entry), style = BrainType.cardTitle, color = BrainTheme.colors.t1)
                Text(stringResource(Res.string.conn_entry_hint), style = BrainType.meta, color = BrainTheme.colors.t3)
            }
            BrainCard(onClick = { categories = true }, modifier = Modifier.padding(top = Space.sm)) {
                Text(stringResource(Res.string.cls_entry), style = BrainType.cardTitle, color = BrainTheme.colors.t1)
                Text(stringResource(Res.string.cls_entry_hint), style = BrainType.meta, color = BrainTheme.colors.t3)
            }
            BrainCard(onClick = { taxes = true }, modifier = Modifier.padding(top = Space.sm)) {
                Text(stringResource(Res.string.tx_entry), style = BrainType.cardTitle, color = BrainTheme.colors.t1)
                Text(stringResource(Res.string.tx_entry_hint), style = BrainType.meta, color = BrainTheme.colors.t3)
            }
            PrivacySettings(lock, screenshots)
            io.github.enricof64.eri.ui.account.LegalLinksRow()
        }
    }
    if (connections) ConnectionsScreen(session.connections, writes) { connections = false }
    if (categories) CategoriesScreen(session.classify, writes, rememberBudgetCurrency(session)) { categories = false }
    if (taxes) TaxScreen(session.tax) { taxes = false }
}

@Composable
internal fun FinanceAboutDialog(version: String, close: () -> Unit) {
    AlertDialog(
        onDismissRequest = close,
        title = { Text(stringResource(Res.string.about_title)) },
        text = { Text(stringResource(Res.string.about_version, version.ifBlank { "-" })) },
        confirmButton = { TextButton(close) { Text(stringResource(Res.string.close)) } },
    )
}
