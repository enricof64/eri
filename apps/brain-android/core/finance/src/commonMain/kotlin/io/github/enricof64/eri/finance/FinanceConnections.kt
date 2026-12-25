// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.finance

import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import io.github.enricof64.eri.shared.model.BrainJson

// The «Bank connections» page of ERI Finance: the sync state of each bank connection and account, and the three things a person can do
// about it (sync now, renew a consent, remove a connection). The server sends CODES for errors, pauses and the reason a sync cannot run;
// the words are the app's string resources. The only account text is the masked tail the server already holds. Every write is a card
// that waits for the phone's approval (SPEC §919): nothing here changes anything by itself.

/** `GET native/connections`. */
@Serializable
data class ConnectionsView(
    @SerialName("stale_days") val staleDays: Int = 3,
    @SerialName("warn_days") val warnDays: Int = 14,
    /** Accounts that have no bank feed and are filled from statement files. */
    @SerialName("without_feed") val withoutFeed: Int = 0,
    val connections: List<BankConnection> = emptyList(),
)

@Serializable
data class BankConnection(
    /** Opaque handle of the connection: never the provider's session id. */
    val ref: String,
    val provider: String = "",
    val bank: String = "",
    @SerialName("institution_id") val institutionId: String = "",
    /** The two letters a renewal needs; empty when the bank id carries none (the page then says to link it again). */
    val country: String = "",
    val state: String = "ok",
    @SerialName("last_ok_at") val lastOkAt: String? = null,
    @SerialName("next_run_at") val nextRunAt: String? = null,
    @SerialName("failure_streak") val failureStreak: Int = 0,
    @SerialName("last_error") val lastError: ConnectionError? = null,
    val paused: ConnectionPause? = null,
    val consent: ConnectionConsent = ConnectionConsent(),
    val stale: Boolean = false,
    val budget: ConnectionBudget? = null,
    val sync: SyncVerdict = SyncVerdict(),
    val accounts: List<ConnectionAccount> = emptyList(),
) {
    /** A consent that ends within the warning window, or is over: the page offers «Renew» (when a country is known). */
    val renewable: Boolean get() = consent.state == "expiring" || consent.state == "expired"
    val canRenew: Boolean get() = renewable && country.length == 2
}

@Serializable
data class ConnectionError(val code: String = "", val message: String = "")

@Serializable
data class ConnectionPause(val code: String = "", val message: String = "", val until: String? = null)

@Serializable
data class ConnectionConsent(
    @SerialName("expires_at") val expiresAt: String? = null,
    @SerialName("days_left") val daysLeft: Int? = null,
    /** `ok`, `expiring`, `expired` or `unknown`. */
    val state: String = "unknown",
)

@Serializable
data class ConnectionBudget(
    @SerialName("used_today") val usedToday: Int = 0,
    @SerialName("allowed_today") val allowedToday: Int = 0,
    val remaining: Int = 0,
)

/** Whether a sync would be allowed right now, and why not (a code, the server's English sentence as fallback, and when it may run again). */
@Serializable
data class SyncVerdict(
    val can: Boolean = false,
    val code: String = "",
    val message: String = "",
    @SerialName("next_allowed") val nextAllowed: String? = null,
)

@Serializable
data class ConnectionAccount(
    val id: String,
    val name: String = "",
    /** `•••• 1234`, already masked by the server; empty when it has no tail. */
    val mask: String = "",
    @SerialName("last_data_at") val lastDataAt: String? = null,
    @SerialName("days_behind") val daysBehind: Int? = null,
    val stale: Boolean = false,
    val budget: AccountBudget? = null,
)

@Serializable
data class AccountBudget(
    @SerialName("used_today") val usedToday: Int = 0,
    @SerialName("allowed_today") val allowedToday: Int = 0,
    val state: String = "ok",
)

/** What the server answers to a write that needs the phone's approval (`202`). */
@Serializable
internal data class CardAnswer(@SerialName("approval_id") val approvalId: String = "")

/** One approval row: `status` is `pending` until the phone decides, then `executed`, `failed`, `denied`, `expired` or `cancelled`. */
@Serializable
internal data class CardApproval(val status: String = "pending", val summary: String? = null, val result: String? = null)

@Serializable
internal data class LinkAddress(val url: String = "")

/** How an action of the page ended. The words are the app's; [detail] is the server's own English sentence (a refusal or the card's outcome). */
sealed interface ConnectionOutcome {
    /** The card was approved and ran. [openUrl] is the bank's consent address of a renewal, to open once. */
    data class Done(val detail: String, val openUrl: String? = null) : ConnectionOutcome

    /** The server refused before any card was made (no call left today, a block, an expired consent): [detail] says why, no bank call was made. */
    data class Refused(val detail: String) : ConnectionOutcome

    /** The phone declined, the card expired, or it failed when it ran. */
    data class NotDone(val status: String, val detail: String) : ConnectionOutcome

    /** The server or the network could not take the request. */
    data class Failed(val reason: FinanceReason) : ConnectionOutcome
}

/** What the page is doing for the person right now. */
sealed interface ConnectionAction {
    data object Idle : ConnectionAction

    /** [kind] is `sync`, `renew` or `remove`; the phone has to approve before anything happens. */
    data class Waiting(val kind: String, val bank: String) : ConnectionAction
    data class Finished(val kind: String, val bank: String, val outcome: ConnectionOutcome) : ConnectionAction
}

data class ConnectionsUi(
    val view: FinanceLoad<ConnectionsView> = FinanceLoad.Loading,
    val action: ConnectionAction = ConnectionAction.Idle,
) {
    val busy: Boolean get() = action is ConnectionAction.Waiting
}

/**
 * The state holder of the page. Reads `native/connections`; each write posts to brain-assist, which answers `approval_pending`; the
 * controller then polls the approval until the phone decides (or [WAIT_MS] passes) and reloads the state. [pause] is injected so
 * tests never wait.
 */
class ConnectionsController(
    private val repo: FinanceRepository,
    private val scope: CoroutineScope,
    private val pause: suspend (Long) -> Unit = { delay(it) },
) {
    private val _state = MutableStateFlow(ConnectionsUi())
    val state: StateFlow<ConnectionsUi> = _state.asStateFlow()
    private var readJob: Job? = null
    private var actionJob: Job? = null

    fun start() { if (_state.value.view is FinanceLoad.Loading) load() }
    fun reload() { _state.update { it.copy(view = FinanceLoad.Loading) }; load() }
    fun dismiss() { if (!_state.value.busy) _state.update { it.copy(action = ConnectionAction.Idle) } }

    /** Stop waiting for the phone (the card stays on the phone; nothing is cancelled there). */
    fun stopWaiting() { actionJob?.cancel(); _state.update { it.copy(action = ConnectionAction.Idle) } }

    fun stop() { readJob?.cancel(); actionJob?.cancel() }

    private fun load() {
        readJob?.cancel()
        readJob = scope.launch {
            val r = repo.connections()
            _state.update { it.copy(view = r) }
        }
    }

    /** Sync now: one account (its whole bank connection is synced) or, with an empty [account], every connection. */
    fun syncNow(account: String = "", bank: String = "") =
        run("sync", bank, "sync", buildJsonObject { put("account", JsonPrimitive(account)) })

    /** Remove a connection (its accounts and their movements stay). */
    fun remove(c: BankConnection) = run("remove", c.bank, "connections/remove", buildJsonObject { put("ref", JsonPrimitive(c.ref)) })

    /** Renew a consent: the same provider and bank through `link/start`; the bank's address comes back once, then the return page finishes the link. */
    fun renew(c: BankConnection) {
        if (!c.canRenew) return
        run("renew", c.bank, "link/start", buildJsonObject {
            put("institution_id", JsonPrimitive(c.institutionId))
            put("country", JsonPrimitive(c.country))
            if (c.provider.isNotBlank()) put("provider", JsonPrimitive(c.provider))
        })
    }

    private fun run(kind: String, bank: String, path: String, body: JsonObject) {
        if (_state.value.busy) return
        _state.update { it.copy(action = ConnectionAction.Waiting(kind, bank)) }
        actionJob?.cancel()
        actionJob = scope.launch {
            val outcome = repo.askCard(path, body, kind == "renew", pause)
            _state.update { it.copy(action = ConnectionAction.Finished(kind, bank, outcome)) }
            if (outcome is ConnectionOutcome.Done) load()
        }
    }

    companion object {
        const val POLL_MS = 2_000L
        const val WAIT_MS = 16 * 60 * 1000L
    }
}

private val TERMINAL = setOf("executed", "failed", "denied", "expired", "cancelled")

/** `GET native/connections`. */
suspend fun FinanceRepository.connections(): FinanceLoad<ConnectionsView> = load("native/connections", emptyMap(), ConnectionsView.serializer())

/**
 * One write that waits for the phone: post, poll the approval, and (for a renewal) read the bank's address once. A refusal before the card
 * (409, for example «no call left today») comes back as [ConnectionOutcome.Refused] with the server's words.
 */
internal suspend fun FinanceRepository.askCard(path: String, body: JsonObject, wantsAddress: Boolean, pause: suspend (Long) -> Unit): ConnectionOutcome {
    val id = try {
        BrainJson.decodeFromString(CardAnswer.serializer(), cardSource().card(path, body)).approvalId
    } catch (e: CancellationException) {
        throw e
    } catch (e: FinanceException) {
        return if (e.status == 409 && e.detail.isNotBlank()) ConnectionOutcome.Refused(e.detail) else ConnectionOutcome.Failed(e.reason())
    } catch (e: Exception) {
        return ConnectionOutcome.Failed(FinanceReason.DECODE)
    }
    if (!Regex("^[0-9a-f]{32}$").matches(id)) return ConnectionOutcome.Failed(FinanceReason.DECODE)
    var waited = 0L
    while (true) {
        val a = try {
            BrainJson.decodeFromString(CardApproval.serializer(), cardSource().approval(id))
        } catch (e: CancellationException) {
            throw e
        } catch (e: FinanceException) {
            return ConnectionOutcome.Failed(e.reason())
        } catch (e: Exception) {
            return ConnectionOutcome.Failed(FinanceReason.DECODE)
        }
        if (a.status in TERMINAL) {
            val text = (a.summary ?: a.result).orEmpty().take(300)
            if (a.status != "executed") return ConnectionOutcome.NotDone(a.status, text)
            val url = if (wantsAddress) readAddress(id) else null
            return ConnectionOutcome.Done(text, url)
        }
        if (waited >= ConnectionsController.WAIT_MS) return ConnectionOutcome.NotDone("expired", "")
        pause(ConnectionsController.POLL_MS)
        waited += ConnectionsController.POLL_MS
    }
}

private suspend fun FinanceRepository.readAddress(id: String): String? = try {
    BrainJson.decodeFromString(LinkAddress.serializer(), cardSource().linkAddress(id)).url.takeIf { it.startsWith("https://") }
} catch (e: CancellationException) {
    throw e
} catch (e: Exception) {
    null
}

private fun FinanceException.reason(): FinanceReason = when (failure) {
    FinanceFailure.DISABLED -> FinanceReason.DISABLED
    FinanceFailure.NOT_LINKED -> FinanceReason.NOT_LINKED
    FinanceFailure.NO_BANK_ACCOUNTS -> FinanceReason.NO_BANK_ACCOUNTS
    FinanceFailure.NOT_FOUND -> FinanceReason.NOT_FOUND
    FinanceFailure.INVALID -> FinanceReason.INVALID
    FinanceFailure.AUTH -> FinanceReason.AUTH
    FinanceFailure.UNREACHABLE -> FinanceReason.UNREACHABLE
    FinanceFailure.TIMEOUT -> FinanceReason.TIMEOUT
    FinanceFailure.SERVER -> FinanceReason.SERVER
}
