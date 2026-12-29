// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.financeui

import io.github.enricof64.eri.finance.FinanceCache
import io.github.enricof64.eri.finance.FinanceDemoSource
import io.github.enricof64.eri.finance.FinanceRepository
import io.github.enricof64.eri.finance.HouseholdController
import io.github.enricof64.eri.finance.MemoryFinanceCache
import io.github.enricof64.eri.finance.PortfolioController
import io.github.enricof64.eri.finance.TodayController
import io.github.enricof64.eri.finance.FinanceApi
import io.github.enricof64.eri.shared.BrainRepository
import kotlinx.coroutines.CoroutineScope

/**
 * The state holders of the app for ONE profile (or the demo), built once and shared by the tabs. [demo] is a real source of its own
 * ([FinanceDemoSource], invented data, memory cache): nothing is sent anywhere and nothing is written to the phone.
 */
class FinanceSession(val repo: FinanceRepository, scope: CoroutineScope, val demo: Boolean) {
    val today = TodayController(repo, scope)
    val portfolio = PortfolioController(repo, scope)
    val household = HouseholdController(repo, scope)
    val budget = io.github.enricof64.eri.finance.BudgetController(repo, scope)
    val split = io.github.enricof64.eri.finance.SplitController(repo, scope)
    val beni = io.github.enricof64.eri.finance.BeniController(repo, scope)
    val envelopes = io.github.enricof64.eri.finance.EnvelopesController(repo, scope)
    val cashflow = io.github.enricof64.eri.finance.CashflowController(repo, scope)
    val connections = io.github.enricof64.eri.finance.ConnectionsController(repo, scope)
    val subscriptions = io.github.enricof64.eri.finance.SubscriptionsController(repo, scope)
    val rules = io.github.enricof64.eri.finance.RulesController(repo, scope)
    val afford = io.github.enricof64.eri.finance.AffordController(repo, scope)
    val activities = io.github.enricof64.eri.finance.ActivityController(repo, scope)
    val tax = io.github.enricof64.eri.finance.TaxController(repo, scope)
    val classify = io.github.enricof64.eri.finance.ClassifyController(repo, scope)

    fun stop() { today.stop(); portfolio.stop(); household.stop(); budget.stop(); split.stop(); beni.stop(); envelopes.stop(); cashflow.stop(); connections.stop(); classify.stop(); activities.stop(); subscriptions.stop(); rules.stop(); afford.stop(); tax.stop() }

    companion object {
        fun demo(scope: CoroutineScope, nowMs: () -> Long): FinanceSession =
            FinanceSession(FinanceRepository(FinanceDemoSource(), owner = "demo", cache = MemoryFinanceCache(), nowMs = nowMs), scope, demo = true)

        /** The session of the active profile; throws when there is none (the gate only calls it with one). */
        suspend fun live(repository: BrainRepository, cache: (String) -> FinanceCache, scope: CoroutineScope, nowMs: () -> Long): FinanceSession {
            val call = repository.activeCall()
            return FinanceSession(
                FinanceRepository(FinanceApi(call.serverUrl, call.token, call.http), owner = call.profileId, cache = cache(call.profileId), nowMs = nowMs),
                scope, demo = false,
            )
        }
    }
}
