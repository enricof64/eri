// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.finance

/**
 * The demo source: the contract's example responses with INVENTED numbers (generated from
 * integrations/portfolio-tracker/contract/finance-read-v1/examples). For tests, the design gallery and a screen that has to show something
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

    override suspend fun assetsCall(write: Boolean, operation: String, args: kotlinx.serialization.json.JsonObject): String {
        if (operation !in FinanceApi.ASSET_OPS) throw FinanceException(FinanceFailure.INVALID, "finance.invalid", "not an asset operation")
        return if (write) """{"ok":true,"message":"Value recorded (demo: nothing was saved)."}"""
        else """{"operation":"$operation","args":{},"rev":"demo","preview":"Record a value for a real estate (demo)."}"""
    }

    private val books = FinanceDemoBooks()

    override suspend fun booksCall(write: Boolean, operation: String, args: kotlinx.serialization.json.JsonObject): String = books.call(write, operation, args)

    private fun household(): String = if (sharing) FinanceDemoHousehold.SHARING else FinanceDemoHousehold.NOT_SHARING

    override suspend fun card(path: String, body: kotlinx.serialization.json.JsonObject): String {
        if (path !in FinanceApi.CARD_PATHS) throw FinanceException(FinanceFailure.INVALID, "finance.invalid", "not a finance write")
        return """{"status":"approval_pending","approval_id":"00000000000000000000000000000001"}"""
    }

    override suspend fun approval(id: String): String =
        """{"status":"executed","summary":"Done (demo): nothing was sent anywhere."}"""

    override suspend fun linkAddress(approvalId: String): String = """{"url":"https://bank.example/consent?demo=1"}"""

    override suspend fun fetch(path: String, query: Map<String, String>): String {
        if (path == "native/connections") return DEMO_CONNECTIONS
        if (path == "household") return household()
        if (path == "cashflow/tax") return FinanceDemoTax.body(query["year"]?.toIntOrNull() ?: 0)
        if (path == "books/classification") return books.body()
        if (path.startsWith("cashflow/")) FinanceDemoActivities.body(path.removePrefix("cashflow/"))?.let { return it }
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
        /** Invented connections: one healthy, one whose consent ends soon with its allowance used up (so the warning, «Renew» and a refused sync show). */
        const val DEMO_CONNECTIONS = """{"stale_days":3,"warn_days":14,"without_feed":1,"connections":[
{"ref":"a1b2c3d4e5f6","provider":"enable_banking","bank":"Example Bank","institution_id":"FR:Example Bank","country":"FR","state":"ok",
 "last_ok_at":"2026-10-12T10:00:00+00:00","next_run_at":"2026-10-12T16:00:00+00:00","failure_streak":0,"last_error":null,"paused":null,
 "consent":{"expires_at":"2026-12-11T10:00:00+00:00","days_left":60,"state":"ok"},"stale":false,"budget":{"used_today":1,"allowed_today":4,"remaining":3},
 "sync":{"can":true,"code":"","message":""},
 "accounts":[{"id":"demo-1","name":"Current account","mask":"•••• 1234","last_data_at":"2026-10-11","days_behind":1,"stale":false,"budget":{"used_today":1,"allowed_today":4,"state":"ok"}}]},
{"ref":"f6e5d4c3b2a1","provider":"powens","bank":"Sample Credit","institution_id":"FR:sample-credit","country":"FR","state":"ok",
 "last_ok_at":"2026-10-07T10:00:00+00:00","next_run_at":"2026-10-13T00:30:00+00:00","failure_streak":2,"last_error":{"code":"provider_error","message":""},"paused":null,
 "consent":{"expires_at":"2026-10-21T10:00:00+00:00","days_left":9,"state":"expiring"},"stale":true,"budget":{"used_today":4,"allowed_today":4,"remaining":0},
 "sync":{"can":false,"code":"daily_budget","message":"","next_allowed":"2026-10-13 00:00 UTC"},
 "accounts":[{"id":"demo-2","name":"Card","mask":"•••• 9876","last_data_at":"2026-10-07","days_behind":5,"stale":true,"budget":{"used_today":4,"allowed_today":4,"state":"ok"}}]}]}"""

        /** A repository over the demo data: memory cache, its own owner so it never mixes with a real profile's payloads. */
        fun repository(nowMs: () -> Long): FinanceRepository = FinanceRepository(FinanceDemoSource(), owner = "demo", nowMs = nowMs)
    }
}
