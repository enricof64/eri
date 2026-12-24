// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.finance

/**
 * The demo source: the contract's example responses with INVENTED numbers (generated from
 * integrations/wealthfolio/contract/finance-read-v1/examples). For tests, the design gallery and a screen that has to show something
 * without a server. It answers the same routes as the real client and ignores the query (the examples are fixed), so a screen
 * exercised against it behaves like against a server that has one example of everything. Never offered to a person as their data.
 */
class FinanceDemoSource : FinanceSource {
    /** The demo household: the switch of the person flips it in memory, nothing leaves the process. */
    private var sharing = true

    override suspend fun setHouseholdSharing(include: Boolean): String {
        sharing = include
        return household()
    }

    /** The «Budget» tab's demo: a small state machine, so a demo edit shows up on the next read. */
    private val cashflow = FinanceDemoCashflow()

    override suspend fun planCall(write: Boolean, operation: String, args: kotlinx.serialization.json.JsonObject): String {
        if (operation !in FinanceApi.CASHFLOW_OPS) throw FinanceException(FinanceFailure.INVALID, "finance.invalid", "not a cash-flow operation")
        return cashflow.plan(write, operation, args)
    }

    private fun household(): String = if (sharing) FinanceDemoHousehold.SHARING else FinanceDemoHousehold.NOT_SHARING

    override suspend fun fetch(path: String, query: Map<String, String>): String {
        if (path == "household") return household()
        if (path.startsWith("cashflow/")) return cashflow.body(path.removePrefix("cashflow/"))
            ?: throw FinanceException(FinanceFailure.NOT_FOUND, "finance.not_found", "no demo for this route")
        FinanceDemoBudgetJson.bodies[path]?.let { return it }
        val stem = when {
            path.startsWith("accounts/") && path.endsWith("/investment") -> "investment"
            path.startsWith("accounts/") && path.endsWith("/bank") -> "bank"
            else -> path
        }
        return FinanceDemoJson.bodies[stem]
            ?: throw FinanceException(FinanceFailure.NOT_FOUND, "finance.not_found", "no demo for this route")
    }

    companion object {
        /** A repository over the demo data: memory cache, its own owner so it never mixes with a real profile's payloads. */
        fun repository(nowMs: () -> Long): FinanceRepository = FinanceRepository(FinanceDemoSource(), owner = "demo", nowMs = nowMs)
    }
}
