// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.messaggi.ui

import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.heading
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.automirrored.rounded.Logout
import androidx.compose.material.icons.rounded.Dns
import androidx.compose.material.icons.rounded.Hub
import androidx.compose.material.icons.rounded.Info
import androidx.compose.material.icons.rounded.Person
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.tooling.preview.Preview
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.github.enricof64.eri.messaggi.BuildConfig
import io.github.enricof64.eri.messaggi.R
import io.github.enricof64.eri.messaggi.data.MatrixSession
import io.github.enricof64.eri.shared.model.BridgeStatus
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.components.BrainSwitch
import io.github.enricof64.eri.ui.components.DataDot
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.ThemeMode
import io.github.enricof64.eri.messaggi.resources.*
import org.jetbrains.compose.resources.stringResource

/**
 * "Impostazioni" (bug fix, post-v1.0.50: the header's `tune` icon used to open a menu whose
 * "Impostazioni" entry was a deliberate no-op, per [ChatListScreen]'s own doc — "a later PR" that
 * never happened, since this app's own 5-stage restyle plan never scheduled one, unlike
 * `app-phone`'s). Deliberately minimal — this app has no sync cadence, theme picker or text-size
 * setting of its own to show (unlike `app-notes`/`app-tasks`, whose own Impostazioni this one's
 * card-with-rows shape otherwise follows for ecosystem consistency): just the three things SPEC
 * actually needs here — who is signed in, a way to sign out, and the app version.
 *
 * [account] is `null` only in the narrow window this screen is reachable at all but the session
 * already dropped from under it (e.g. a token revoked server-side) — shown as "not signed in"
 * rather than crashing on a null field; in practice `MessaggiApp` never shows this screen outside
 * [io.github.enricof64.eri.messaggi.data.SignInState.SignedIn], so this is a defensive-only case.
 *
 * Roadmap item 4 ("Collega ERI", prerequisite for items 5/7 — transcription/summary and
 * proactive reminders, since those call brain-assist and need ERI's own auth, not just this
 * screen's Matrix login above): a SECOND, independent card for the ERI/brain-assist account
 * link, below the Matrix one. [eriConnected] is `core:onboarding`'s own profile state
 * (`ProfileStore`/`PersistentProfileStore`), not a new status to track — [onConnectEri] opens
 * the SAME skippable onboarding flow `MainActivity.Root` shows on first run (token / QR paste;
 * see `EriOnboarding` there), [onDisconnectEri] removes the linked profile.
 */
@Composable
fun SettingsScreen(
    account: MatrixSession.Account?,
    onSignOut: () -> Unit,
    onBack: () -> Unit,
    eriConnected: Boolean,
    onConnectEri: () -> Unit,
    onDisconnectEri: () -> Unit,
    bridgeStatus: BridgeStatus? = null,
    onRelinkBridge: () -> Unit = {},
    /** Extra cards (e.g. «Read SMS from this phone»), shown below the ERI card. */
    extraContent: @Composable () -> Unit = {},
    relinkEnabled: Boolean = false,
    onRelinkEnabledChange: (Boolean) -> Unit = {},
    /** Bridges linkable from the app (Instagram), SPEC §721. */
    bridges: BridgesUi = BridgesUi(),
) {
    val c = BrainTheme.colors
    Column(
        Modifier.fillMaxSize().background(c.bg).statusBarsPadding().verticalScroll(rememberScrollState()).navigationBarsPadding(),
    ) {
        Row(Modifier.heightIn(min = 56.dp).padding(horizontal = 8.dp), verticalAlignment = Alignment.CenterVertically) {
            IconButton(onClick = onBack) {
                Icon(Icons.AutoMirrored.Rounded.ArrowBack, stringResource(Res.string.back), tint = c.t1, modifier = Modifier.size(22.dp))
            }
        }
        Text(
            stringResource(Res.string.settings_title), style = BrainType.screenTitle, color = c.t1,
            modifier = Modifier.padding(start = 20.dp, end = 20.dp, top = 2.dp, bottom = 16.dp).semantics { heading() },
        )
        val shape = RoundedCornerShape(22.dp)
        Column(
            Modifier.padding(horizontal = 16.dp).fillMaxWidth().clip(shape).background(c.s1).border(1.dp, c.line, shape)
                .padding(horizontal = 16.dp, vertical = 4.dp),
        ) {
            SettingsInfoRow(
                Icons.Rounded.Person, stringResource(Res.string.settings_account),
                account?.userId ?: stringResource(Res.string.settings_not_signed_in), divider = account != null,
            )
            if (account != null) {
                SettingsInfoRow(Icons.Rounded.Dns, stringResource(Res.string.login_homeserver), account.homeserverUrl, divider = false)
            }
        }
        Column(Modifier.padding(horizontal = 16.dp, vertical = 16.dp)) {
            BrainButton(stringResource(Res.string.sign_out), onSignOut, icon = Icons.AutoMirrored.Rounded.Logout, filled = false)
        }

        // Roadmap item 4: ERI/brain-assist link, a card of its own — separate from the Matrix
        // account above, same minimal "status + one action" shape as the account card.
        Column(
            Modifier.padding(horizontal = 16.dp).fillMaxWidth().clip(shape).background(c.s1).border(1.dp, c.line, shape)
                .padding(horizontal = 16.dp, vertical = 14.dp),
        ) {
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                Icon(Icons.Rounded.Hub, null, tint = c.t2, modifier = Modifier.size(20.dp))
                Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(3.dp)) {
                    Text(stringResource(Res.string.eri_profile_title), style = BrainType.body.copy(fontSize = 14.5.sp, fontWeight = FontWeight.Medium, lineHeight = 17.sp), color = c.t1)
                    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                        DataDot(if (eriConnected) c.aqua else c.t3)
                        Text(
                            stringResource(if (eriConnected) Res.string.eri_connected else Res.string.eri_not_connected),
                            style = BrainType.meta, color = c.t3, maxLines = 1, overflow = TextOverflow.Ellipsis,
                        )
                    }
                }
            }
            Spacer(Modifier.height(10.dp))
            if (eriConnected) {
                BrainButton(stringResource(Res.string.eri_disconnect), onDisconnectEri, filled = false)
            } else {
                BrainButton(stringResource(Res.string.eri_connect), onConnectEri)
            }
        }
        Spacer(Modifier.height(16.dp))
        extraContent()

        // "Collegamenti": status of the Google Messages (SMS/RCS) bridge. Shown only with an ERI
        // profile linked (the status comes from brain-assist).
        if (eriConnected && bridgeStatus != null) {
            Column(
                Modifier.padding(horizontal = 16.dp).fillMaxWidth().clip(shape).background(c.s1).border(1.dp, c.line, shape)
                    .padding(horizontal = 16.dp, vertical = 14.dp),
            ) {
                val disconnected = isBridgeDisconnected(bridgeStatus)
                Text(stringResource(Res.string.settings_links_title), style = BrainType.meta, color = c.t3)
                Spacer(Modifier.height(8.dp))
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                    Icon(Icons.Rounded.Hub, null, tint = c.t2, modifier = Modifier.size(20.dp))
                    Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(3.dp)) {
                        Text(stringResource(Res.string.bridge_gmessages_title), style = BrainType.body.copy(fontSize = 14.5.sp, fontWeight = FontWeight.Medium, lineHeight = 17.sp), color = c.t1)
                        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                            DataDot(if (disconnected) c.rose else if (bridgeStatus?.status == "connected") c.aqua else c.t3)
                            Text(
                                stringResource(
                                    when {
                                        disconnected -> Res.string.bridge_status_disconnected
                                        bridgeStatus?.status == "connected" -> Res.string.bridge_status_connected
                                        else -> Res.string.bridge_status_unknown
                                    },
                                ),
                                style = BrainType.meta, color = c.t3, maxLines = 2, overflow = TextOverflow.Ellipsis,
                            )
                        }
                    }
                }
                if (disconnected) {
                    Spacer(Modifier.height(10.dp))
                    BrainButton(stringResource(Res.string.bridge_relink), onRelinkBridge)
                }
                Spacer(Modifier.height(12.dp))
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                    Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(3.dp)) {
                        Text(stringResource(Res.string.relink_toggle_title), style = BrainType.body.copy(fontSize = 14.5.sp, fontWeight = FontWeight.Medium, lineHeight = 17.sp), color = c.t1)
                        Text(stringResource(Res.string.relink_toggle_desc), style = BrainType.meta, color = c.t3)
                    }
                    BrainSwitch(relinkEnabled, onRelinkEnabledChange)
                }
            }
            Spacer(Modifier.height(16.dp))
        }
        if (eriConnected && bridges.manageable.isNotEmpty()) {
            LinkedAccountsCard(bridges, Modifier.padding(horizontal = 16.dp))
            Spacer(Modifier.height(16.dp))
        }

        Row(
            Modifier.fillMaxWidth().padding(horizontal = 20.dp, vertical = 4.dp),
            verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            Icon(Icons.Rounded.Info, contentDescription = null, tint = c.t3, modifier = Modifier.size(16.dp))
            Text(
                stringResource(Res.string.settings_app_version, BuildConfig.VERSION_NAME), style = BrainType.meta, color = c.t3,
                maxLines = 1, overflow = TextOverflow.Ellipsis,
            )
        }
    }
}

/** One read-only row of the card above: a 20dp icon (t2), 14.5sp title, a mono-free `t3` value
 * truncated to one line (a homeserver URL can run long) — same visual language as this screen's
 * `app-notes`/`app-tasks` counterparts' own settings rows, just without their expand/collapse
 * interaction, which nothing here needs. */
@Composable
private fun SettingsInfoRow(icon: ImageVector, title: String, value: String, divider: Boolean) {
    val c = BrainTheme.colors
    Column(Modifier.fillMaxWidth()) {
        Row(
            Modifier.fillMaxWidth().padding(vertical = 13.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            Icon(icon, null, tint = c.t2, modifier = Modifier.size(20.dp))
            Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(3.dp)) {
                Text(title, style = BrainType.body.copy(fontSize = 14.5.sp, fontWeight = FontWeight.Medium, lineHeight = 17.sp), color = c.t1)
                Text(value, style = BrainType.meta, color = c.t3, maxLines = 1, overflow = TextOverflow.Ellipsis)
            }
        }
        if (divider) Box(Modifier.fillMaxWidth().height(1.dp).background(c.line))
    }
}

// ── Previews ─────────────────────────────────────────────────────────────────────────────────
// Fictional placeholder account, same "...@example.org"/"matrix.example.org" convention this
// module's other previews already use (see ChatListScreen/ConversationScreen's own doc) — never
// real data.

private val previewAccount = MatrixSession.Account(
    homeserverUrl = "https://matrix.example.org", userId = "@alice:example.org", deviceId = "PREVIEWDEVICE",
)

@Preview(name = "Impostazioni — dark, ERI non collegato", showBackground = true, backgroundColor = 0xFF0C0D0F)
@Composable
private fun SettingsScreenDarkPreview() {
    BrainTheme(ThemeMode.DARK) {
        SettingsScreen(account = previewAccount, onSignOut = {}, onBack = {}, eriConnected = false, onConnectEri = {}, onDisconnectEri = {})
    }
}

@Preview(name = "Impostazioni — light, ERI non collegato", showBackground = true, backgroundColor = 0xFFF7F7F5)
@Composable
private fun SettingsScreenLightPreview() {
    BrainTheme(ThemeMode.LIGHT) {
        SettingsScreen(account = previewAccount, onSignOut = {}, onBack = {}, eriConnected = false, onConnectEri = {}, onDisconnectEri = {})
    }
}

// Roadmap item 4 — the "Collega ERI" card's other state, both themes (placeholder only: no real
// profile data, same as [previewAccount] above).

@Preview(name = "Impostazioni — dark, ERI collegato", showBackground = true, backgroundColor = 0xFF0C0D0F)
@Composable
private fun SettingsScreenEriConnectedDarkPreview() {
    BrainTheme(ThemeMode.DARK) {
        SettingsScreen(account = previewAccount, onSignOut = {}, onBack = {}, eriConnected = true, onConnectEri = {}, onDisconnectEri = {})
    }
}

@Preview(name = "Impostazioni — light, ERI collegato", showBackground = true, backgroundColor = 0xFFF7F7F5)
@Composable
private fun SettingsScreenEriConnectedLightPreview() {
    BrainTheme(ThemeMode.LIGHT) {
        SettingsScreen(account = previewAccount, onSignOut = {}, onBack = {}, eriConnected = true, onConnectEri = {}, onDisconnectEri = {})
    }
}
