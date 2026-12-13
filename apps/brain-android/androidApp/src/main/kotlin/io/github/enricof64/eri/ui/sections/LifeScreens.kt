// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.ui.sections

import android.content.Context
import android.content.Intent
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.ui.platform.LocalContext
import androidx.core.net.toUri
import androidx.lifecycle.viewModelScope
import androidx.lifecycle.viewmodel.compose.viewModel
import io.github.enricof64.eri.AppContainer
import io.github.enricof64.eri.BuildConfig
import io.github.enricof64.eri.brainshell.sections.ApiLifeBackend
import io.github.enricof64.eri.brainshell.finance.FinanceEntry
import io.github.enricof64.eri.brainshell.sections.FinanceController
import io.github.enricof64.eri.brainshell.sections.HealthController
import io.github.enricof64.eri.brainshell.sections.SystemController
import io.github.enricof64.eri.container
import io.github.enricof64.eri.shared.model.Finance
import io.github.enricof64.eri.shared.model.Health
import io.github.enricof64.eri.shared.model.Integrations
import io.github.enricof64.eri.shared.model.SystemStatus
import io.github.enricof64.eri.brainshell.sections.FinanceScreen as SharedFinanceScreen
import io.github.enricof64.eri.brainshell.sections.HealthScreen as SharedHealthScreen
import io.github.enricof64.eri.brainshell.sections.SystemScreen as SharedSystemScreen

// Finanza, Salute and Sistema are `:core:brainshell`'s screens (SPEC 601); what stays here is Android's: the view models that
// hold their controllers (reset when the profile changes), the app's version and the browser.

class FinanceViewModel(app: AppContainer) : SectionViewModel(app) {
    val controller = FinanceController(ApiLifeBackend { repo.api() }, viewModelScope)

    init { controller.start() }

    override fun onProfileChanged() = controller.reset()

    /** Debug design gallery and the parity shots: fixed sample data, no server. */
    internal fun preview(f: Finance) = controller.preview(f)
}

class HealthViewModel(app: AppContainer) : SectionViewModel(app) {
    val controller = HealthController(ApiLifeBackend { repo.api() }, viewModelScope)

    init { controller.start() }

    override fun onProfileChanged() = controller.reset()

    /** Debug design gallery and the parity shots: fixed sample data, no server. */
    internal fun preview(h: Health) = controller.preview(h)
}

class SystemViewModel(app: AppContainer) : SectionViewModel(app) {
    val controller = SystemController(ApiLifeBackend { repo.api() }, viewModelScope)

    init { controller.start() }

    override fun onProfileChanged() = controller.reset()

    /** Debug design gallery and the parity shots: fixed sample data, no server. */
    internal fun preview(s: SystemStatus, i: Integrations? = null) = controller.preview(s, i)
}

@Composable
fun FinanceScreen() {
    val context = LocalContext.current
    val app = context.container
    val vm = viewModel { FinanceViewModel(app) }
    val profiles by app.profiles.state.collectAsState()
    // SPEC §906: with the server's Finance view on, the new screens; off, the classic overview this page always had.
    FinanceEntry(
        repository = app.repository,
        profileKey = profiles.active?.id,
        // the advisor lives in ERI Chat: its question starts there (the app opens; picking the agent from the link is a next step)
        onAsk = { _ -> context.packageManager.getLaunchIntentForPackage(io.github.enricof64.eri.chat.ChatHandoff.chatPackage)?.let { runCatching { context.startActivity(it) } } },
        classic = { SharedFinanceScreen(vm.controller) },
    )
}

@Composable
fun HealthScreen() {
    val app = LocalContext.current.container
    val vm = viewModel { HealthViewModel(app) }
    SharedHealthScreen(vm.controller)
}

@Composable
fun SystemScreen() {
    val ctx = LocalContext.current
    val vm = viewModel { SystemViewModel(ctx.container) }
    SharedSystemScreen(vm.controller, appVersion = BuildConfig.VERSION_NAME, openUrl = { ctx.openInBrowser(it) })
}

/** A link in the browser (only https). */
private fun Context.openInBrowser(url: String) {
    if (!url.startsWith("https://")) return
    runCatching {
        startActivity(Intent(Intent.ACTION_VIEW, url.toUri()).addCategory(Intent.CATEGORY_BROWSABLE)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
    }
}
