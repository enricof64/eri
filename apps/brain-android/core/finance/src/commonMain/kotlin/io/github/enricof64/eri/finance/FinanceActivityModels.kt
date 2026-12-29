// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.finance

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

// Side activities (a let flat, a freelance job): the READ routes `cashflow/activities`, `cashflow/activities/<id>/(ledger|plan)` and `cashflow/role-report`.
// Amounts are whole cents, like the rest of the cash-flow layer; a figure the server did not give stays null and is shown as a dash, never as 0.
// The writes (create, categories, rules, tax) are not in this client: they stay on the web, where the person approves them.

@Serializable
data class ActivityCategory(val key: String, val kind: String = "cost")

@Serializable
data class ActivityTax(
    /** `none`, `percent_of_net`, `fixed_per_period` or `computed`. */
    val method: String = "none",
    @SerialName("rate_bp") val rateBp: Long = 0,
    @SerialName("amount_cents") val amountCents: Long = 0,
)

@Serializable
data class ActivitySummary(
    val id: Int,
    val label: String = "",
    /** `rental`, `self_employed` or `other`. */
    val kind: String = "other",
    val state: String = "active",
    val categories: List<ActivityCategory> = emptyList(),
    val tax: ActivityTax = ActivityTax(),
)

@Serializable
data class Activities(val activities: List<ActivitySummary> = emptyList())

@Serializable
data class LedgerMonth(
    val month: String,
    @SerialName("income_cents") val income: Long? = null,
    @SerialName("cost_cents") val cost: Long? = null,
    @SerialName("net_cents") val net: Long? = null,
    @SerialName("tax_reserve_cents") val tax: Long? = null,
    val movements: Int = 0,
)

@Serializable
data class LedgerYear(
    val year: String,
    @SerialName("income_cents") val income: Long? = null,
    @SerialName("cost_cents") val cost: Long? = null,
    @SerialName("net_cents") val net: Long? = null,
    @SerialName("tax_reserve_cents") val tax: Long? = null,
)

/** The books of one activity, month by month. [accounts] is how many accounts carry its movements (0 = none linked yet). */
@Serializable
data class ActivityLedger(
    val months: List<LedgerMonth> = emptyList(),
    val years: List<LedgerYear> = emptyList(),
    val notes: List<String> = emptyList(),
    val accounts: Int = 0,
    val estimate: Boolean = true,
)

@Serializable
data class PlanCategory(
    val key: String,
    val lumpy: Boolean = false,
    @SerialName("per_month_cents") val perMonth: Long? = null,
)

@Serializable
data class PlanTax(val method: String = "none", @SerialName("ytd_cents") val ytd: Long? = null)

@Serializable
data class PlanReserves(
    val categories: List<PlanCategory> = emptyList(),
    @SerialName("set_aside_per_month_cents") val setAsidePerMonth: Long? = null,
    val tax: PlanTax? = null,
)

@Serializable
data class PlanMonth(
    val month: String,
    @SerialName("net_cents") val net: Long? = null,
    @SerialName("free_cents") val free: Long? = null,
)

@Serializable
data class PlanForecast(
    @SerialName("basis_months") val basisMonths: Int = 0,
    @SerialName("avg_net_cents") val avgNet: Long? = null,
    @SerialName("tax_per_month_cents") val taxPerMonth: Long? = null,
    @SerialName("sweepable_per_month_cents") val sweepablePerMonth: Long? = null,
    val months: List<PlanMonth> = emptyList(),
    val notes: List<String> = emptyList(),
)

/** What an activity sets aside and what it is forecast to leave free. It never enters the spendable amount and moves no money. */
@Serializable
data class ActivityPlan(val reserves: PlanReserves = PlanReserves(), val forecast: PlanForecast = PlanForecast())

@Serializable
data class RoleReportRow(
    val role: String,
    val accounts: Int = 0,
    @SerialName("in_cents") val inCents: Long = 0,
    @SerialName("out_cents") val outCents: Long = 0,
    @SerialName("net_cents") val netCents: Long = 0,
)

@Serializable
data class RoleReportActivity(
    val id: Int = 0,
    val label: String = "",
    @SerialName("income_cents") val income: Long = 0,
    @SerialName("cost_cents") val cost: Long = 0,
    @SerialName("net_cents") val net: Long = 0,
)

/** The month's report per account role, with each activity's own income, cost and net. */
@Serializable
data class RoleReport(
    val month: String = "",
    val roles: List<RoleReportRow> = emptyList(),
    val activities: List<RoleReportActivity> = emptyList(),
    val notes: List<String> = emptyList(),
)
