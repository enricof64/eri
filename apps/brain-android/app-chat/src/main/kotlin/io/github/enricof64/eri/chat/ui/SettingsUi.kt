// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.ui

import androidx.compose.foundation.layout.padding
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.remember
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import io.github.enricof64.eri.chat.chatContainer
import io.github.enricof64.eri.chat.settings.ChatSettingsViewModel
import io.github.enricof64.eri.chatui.resources.Res
import io.github.enricof64.eri.chatui.resources.car_setup_summary_missing
import io.github.enricof64.eri.chatui.resources.car_setup_summary_ok
import io.github.enricof64.eri.chat.R
import io.github.enricof64.eri.chatui.resources.safety_entry
import io.github.enricof64.eri.chatui.resources.settings_appearance
import io.github.enricof64.eri.chatui.resources.settings_notifications
import io.github.enricof64.eri.core.onboarding.generated.resources.Res as CoreRes
import io.github.enricof64.eri.core.onboarding.generated.resources.pp_account_title
import io.github.enricof64.eri.core.onboarding.generated.resources.pp_proactive_title
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringResource

class SettingsSlots(
    val account: @Composable () -> Unit,
    val notifications: @Composable () -> Unit,
    val location: @Composable () -> Unit,
    val appearance: @Composable () -> Unit,
)

/**
 * The «Impostazioni» page: the pages and rows are the shared [ChatSettingsContent]; what needs Android (the notification channels and
 * the person's preferences read from the container, Android Auto's permissions) is plugged in here.
 */
@Composable
fun ChatSettingsPage(
    vm: ChatSettingsViewModel,
    slots: SettingsSlots,
    onClose: () -> Unit,
    modifier: Modifier = Modifier,
    /** Opens the Safety page (it is no longer a tile of the phone's drawer); null = the server has none, no row. */
    onOpenSafety: (() -> Unit)? = null,
) {
    val context = LocalContext.current
    val app = context.chatContainer
    val pages = listOf(
        SettingsExtraPage("notify", { stringResource(Res.string.settings_notifications) }) {
            slots.notifications()
            // SPEC brain-assist §188.1: the person's notification channels, the same as on the web
            io.github.enricof64.eri.ui.prefs.NotifyPrefsCard(app.profiles, app.http, Modifier.padding(vertical = Space.sm))
            slots.location()
        },
        SettingsExtraPage("proactive", { stringResource(CoreRes.string.pp_proactive_title) }) {
            io.github.enricof64.eri.ui.prefs.ProactivePrefsCard(app.profiles, app.http)
        },
        SettingsExtraPage("account_pages", { stringResource(CoreRes.string.pp_account_title) }) {
            io.github.enricof64.eri.ui.prefs.AccountPagesCard(app.profiles, app.http)
        },
        // the Safety page itself is unchanged: this row is just its entry point from the profile
        *listOfNotNull(onOpenSafety?.let { open ->
            SettingsExtraPage("safety", { stringResource(Res.string.safety_entry) }, onOpen = open) {}
        }).toTypedArray(),
        SettingsExtraPage("appearance", { stringResource(Res.string.settings_appearance) }) { slots.appearance() },
        // SPEC §172: the permissions of ERI in Android Auto, granted once here
        SettingsExtraPage("car", { androidx.compose.ui.res.stringResource(R.string.car_setup_title) }, summary = {
            val missing = remember { CarSetup.missing(context).size + if (CarSetup.micGranted(context)) 0 else 1 }
            if (missing == 0) stringResource(Res.string.car_setup_summary_ok) else stringResource(Res.string.car_setup_summary_missing, missing)
        }) { CarSetupSection() },
        // the assistant ringing the person for something urgent: off until the person turns it on (docs/operate/urgent-call.md)
        SettingsExtraPage("urgent_call", { androidx.compose.ui.res.stringResource(R.string.urgent_call_title, io.github.enricof64.eri.ui.theme.assistantLabel()) }, summary = {
            val rev = io.github.enricof64.eri.chat.settings.ChatUiPrefs.revision.collectAsState().value
            val on = remember(rev) { io.github.enricof64.eri.chat.settings.ChatUiPrefs.urgentCallEnabled(context) }
            androidx.compose.ui.res.stringResource(if (on) R.string.urgent_call_summary_on else R.string.urgent_call_summary_off)
        }) { io.github.enricof64.eri.chat.urgentcall.UrgentCallSettingsSection() },
    )
    // SPEC §1007: «Usage», read from brain-assist; a server without it answers 404 and the page says so
    val usage = remember(app) { io.github.enricof64.eri.chat.usage.UsageSource { d, g, sc -> app.repository.code().usage(d, g, sc) } }
    ChatSettingsContent(vm, ChatSettingsSlots(account = slots.account, pages = pages, usage = usage), onClose, modifier)
}
