// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.financeui

import io.github.enricof64.eri.ui.components.BrainThemeSettingCard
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
import io.github.enricof64.eri.ui.components.AccountMenuItem
import io.github.enricof64.eri.ui.components.BrainAccountMenu
import io.github.enricof64.eri.ui.components.BrainCard
import io.github.enricof64.eri.ui.components.BrainTopBar
import io.github.enricof64.eri.ui.components.accountInitials
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringArrayResource
import org.jetbrains.compose.resources.stringResource

/** What the avatar menu offers, in this order. Same shape as ERI Files: Settings and About, then the way out (the demo has no account to sign out of). */
internal enum class FinanceMenuItem { SETTINGS, ABOUT, LEAVE_DEMO, SIGN_OUT }

internal object FinanceMenu {
    fun items(demo: Boolean): List<FinanceMenuItem> =
        listOf(FinanceMenuItem.SETTINGS, FinanceMenuItem.ABOUT, if (demo) FinanceMenuItem.LEAVE_DEMO else FinanceMenuItem.SIGN_OUT)

    /** One or two capital letters for the avatar; "?" when the name has none. */
    fun initials(name: String): String = accountInitials(name)
}

/** Who is signed in, for the menu header; [detail] is the server for a real profile. */
internal class FinanceAccount(val name: String, val detail: String)

/** The avatar at the top right: the shared account menu. [openSettings] and [openAbout] open the screens of [Shell]; [leave] ends the demo or signs out (after a confirmation). */
@Composable
internal fun FinanceProfileButton(account: FinanceAccount, demo: Boolean, openSettings: () -> Unit, openAbout: () -> Unit, leave: () -> Unit) {
    var confirmSignOut by remember { mutableStateOf(false) }
    val items = FinanceMenu.items(demo).map { item ->
        AccountMenuItem(
            stringResource(when (item) {
                FinanceMenuItem.SETTINGS -> Res.string.settings_title
                FinanceMenuItem.ABOUT -> Res.string.about_title
                FinanceMenuItem.LEAVE_DEMO -> Res.string.demo_exit
                FinanceMenuItem.SIGN_OUT -> Res.string.sign_out
            }),
        ) {
            when (item) {
                FinanceMenuItem.SETTINGS -> openSettings()
                FinanceMenuItem.ABOUT -> openAbout()
                FinanceMenuItem.LEAVE_DEMO -> leave()
                FinanceMenuItem.SIGN_OUT -> confirmSignOut = true
            }
        }
    }
    BrainAccountMenu(account.name, account.detail, stringResource(Res.string.profile_menu), items)
    if (confirmSignOut) AlertDialog(
        onDismissRequest = { confirmSignOut = false },
        text = { Text(stringResource(Res.string.sign_out_hint)) },
        confirmButton = { TextButton({ confirmSignOut = false; leave() }) { Text(stringResource(Res.string.sign_out)) } },
        dismissButton = { TextButton({ confirmSignOut = false }) { Text(stringResource(Res.string.dialog_cancel)) } },
    )
}

/** Settings, full screen over the shell: the app lock (privacy). */
@Composable
internal fun FinanceSettingsScreen(lock: AppLockController, session: FinanceSession, writes: Boolean, screenshots: io.github.enricof64.eri.ui.privacy.ScreenshotPolicy?, switcher: SwitcherPrivacy?, backHandler: @Composable (enabled: Boolean, onBack: () -> Unit) -> Unit, close: () -> Unit) {
    var connections by remember { mutableStateOf(false) }
    var categories by remember { mutableStateOf(false) }
    var taxes by remember { mutableStateOf(false) }
    // one level at a time: the sub-screens register after the shell's own handler, so System Back closes the one on top, not Settings too
    backHandler(connections) { connections = false }
    backHandler(categories) { categories = false }
    backHandler(taxes) { taxes = false }
    Surface(Modifier.fillMaxSize(), color = BrainTheme.colors.bg) {
        Column(Modifier.fillMaxSize().windowInsetsPadding(WindowInsets.safeDrawing)) {
          BrainTopBar(stringResource(Res.string.settings_title), onBack = close, backLabel = stringResource(Res.string.back))
          Column(Modifier.weight(1f).verticalScroll(rememberScrollState()).padding(horizontal = Space.margin, vertical = Space.sm)) {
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
            BrainThemeSettingCard(stringResource(Res.string.theme_title), stringResource(Res.string.theme_blurb), stringArrayResource(Res.array.theme_options), Modifier.padding(top = Space.sm))
            PrivacySettings(lock, screenshots, switcher)
            io.github.enricof64.eri.ui.account.LegalLinksRow()
          }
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
