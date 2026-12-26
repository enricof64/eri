// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared.profile

import io.github.enricof64.eri.shared.model.Me
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.net.normalizeServerUrl
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

// Account management shared by every app of the family: change a profile's
// token, log out, notice when the server rejects the token. The logic lives
// here (pure, JVM-tested); each app only says what "local data" means for it.

/** "sbmcp_ab12…": enough to recognise a token, never enough to use it. */
fun tokenPrefix(token: String): String {
    val t = token.trim()
    if (t.isEmpty()) return ""
    // At most 10 characters and never more than a third of the token.
    val n = minOf(10, t.length / 3).coerceAtLeast(1)
    return t.take(n) + "…"
}

/**
 * What the server said about each profile's token, learned from every HTTP
 * response (see `brainHttpClient(observer = …)`): a 401 to the active
 * profile's token marks it rejected (the apps show "Token not valid or
 * revoked — Change token"), a success clears that and records the time.
 * Responses for other tokens (a token being verified, a profile not active)
 * are ignored, so verifying a wrong token never flags the current one.
 */
class SessionWatch(
    private val profiles: ProfileStore,
    private val now: () -> Long,
) {
    data class State(
        /** Profiles whose token the server rejected (401) and that have not been fixed since. */
        val rejected: Set<String> = emptySet(),
        /** Last successful authenticated response per profile, epoch milliseconds. */
        val lastOk: Map<String, Long> = emptyMap(),
    )

    private val _state = MutableStateFlow(State())
    val state: StateFlow<State> = _state.asStateFlow()

    /** Called for every response that carried a bearer token. */
    suspend fun observe(token: String, status: Int) {
        val unauthorized = status == 401
        val ok = status in 200..299
        if (!unauthorized && !ok) return
        val active = profiles.state.value.active ?: return
        if (profiles.token(active.id) != token) return
        _state.update {
            if (unauthorized) it.copy(rejected = it.rejected + active.id)
            else it.copy(rejected = it.rejected - active.id, lastOk = it.lastOk + (active.id to now()))
        }
    }

    /** The token of [profileId] was replaced (and verified): nothing is rejected any more. */
    fun tokenReplaced(profileId: String) {
        _state.update { it.copy(rejected = it.rejected - profileId, lastOk = it.lastOk + (profileId to now())) }
    }

    /** The profile is gone: forget it. */
    fun forget(profileId: String) {
        _state.update { it.copy(rejected = it.rejected - profileId, lastOk = it.lastOk - profileId) }
    }
}

/** Why a new token was not accepted. The old token is kept in every case. */
enum class ReplaceError {
    /** Nothing was pasted. */
    BLANK,
    /** The server rejected the new token (401/403). */
    REJECTED,
    /** The server could not be reached: a token is never replaced without checking it. */
    UNREACHABLE,
    /** The token belongs to another user: add it as a new profile instead. */
    OTHER_USER,
    /** The server address is not valid. */
    BAD_SERVER,
    /** Anything else the server answered (5xx, 404…). */
    SERVER,
}

sealed interface ReplaceResult {
    data class Replaced(val profile: Profile) : ReplaceResult
    data class Failed(val error: ReplaceError, val detail: String? = null) : ReplaceResult
}

/**
 * Changing and removing a profile's credentials. Only [ProfileStore] is
 * touched: the token lives in its secret storage (Android Keystore), so
 * [logout] wiping it from there is what "log out" means on the phone.
 */
class AccountManager(
    val profiles: ProfileStore,
    /** `GET /v1/me` with a server and a token that are not saved yet. */
    private val verify: suspend (server: String, token: String) -> Me,
    val watch: SessionWatch? = null,
    /** Runs BEFORE the profile and its token are removed on [logout] (unregister the push token while the server still accepts it). */
    private val beforeLogout: suspend (Profile) -> Unit = {},
    /**
     * Asks the server to revoke THIS device's token (`POST /v1/auth/logout`), after [beforeLogout] and before the token leaves the phone.
     * Best effort and time-bounded: false or an exception (server unreachable) never holds the logout back; null = the app does not revoke.
     */
    private val revokeToken: (suspend (server: String, token: String) -> Boolean)? = null,
    /** One-time QR code → token (`POST /v1/app/pair`); null = this app cannot redeem codes. Last on purpose: the apps pass it as a trailing lambda. */
    private val redeemPairing: (suspend (server: String, code: String) -> String)? = null,
) {
    /**
     * Like [replaceToken], from a «Collega l'app» QR: a new-format QR carries a
     * one-time code, exchanged here for the token; an old one carries the token.
     */
    suspend fun replaceFromInvite(profileId: String, invite: ProfileInvite): ReplaceResult {
        val code = invite.pairingCode ?: return replaceToken(profileId, invite.token, invite.server, invite.shared)
        val redeem = redeemPairing ?: return ReplaceResult.Failed(ReplaceError.SERVER, "pairing_unsupported")
        val token = try {
            redeem(invite.server, code)
        } catch (e: CancellationException) {
            throw e
        } catch (e: BrainApiException) {
            return ReplaceResult.Failed(if (e.isNetwork) ReplaceError.UNREACHABLE else ReplaceError.SERVER, e.message)
        } catch (e: IllegalArgumentException) {
            return ReplaceResult.Failed(ReplaceError.BAD_SERVER, e.message)
        }
        return replaceToken(profileId, token, invite.server, shared = false)
    }

    /** The token's prefix of [profileId] for display; null when it has none. */
    suspend fun tokenPrefixOf(profileId: String): String? = profiles.token(profileId)?.let(::tokenPrefix)

    /**
     * Verifies [newToken] with `/v1/me` and, only if the server accepts it AND
     * it is the same user, replaces the stored token (and the server address
     * when [newServer] is given, e.g. from a QR code). On any failure the old
     * token stays exactly as it was.
     */
    suspend fun replaceToken(profileId: String, newToken: String, newServer: String? = null, shared: Boolean = false): ReplaceResult {
        val token = newToken.trim()
        if (token.isEmpty()) return ReplaceResult.Failed(ReplaceError.BLANK)
        val profile = profiles.state.value.profiles.firstOrNull { it.id == profileId }
            ?: return ReplaceResult.Failed(ReplaceError.SERVER, "no_profile")
        val server = try {
            normalizeServerUrl(newServer?.takeIf { it.isNotBlank() } ?: profile.serverUrl)
        } catch (_: IllegalArgumentException) {
            return ReplaceResult.Failed(ReplaceError.BAD_SERVER)
        }
        val me = try {
            verify(server, token)
        } catch (e: CancellationException) {
            throw e
        } catch (e: BrainApiException) {
            return ReplaceResult.Failed(
                when {
                    e.isAuth -> ReplaceError.REJECTED
                    e.isNetwork -> ReplaceError.UNREACHABLE
                    else -> ReplaceError.SERVER
                },
                e.message,
            )
        } catch (e: IllegalArgumentException) {
            return ReplaceResult.Failed(ReplaceError.BAD_SERVER, e.message)
        }
        // A profile verified once belongs to one user: its local data (notes,
        // cached chats) must never be pushed to somebody else's account.
        val known = profile.userId
        if (known != null && !known.equals(me.userId, ignoreCase = true)) {
            return ReplaceResult.Failed(ReplaceError.OTHER_USER, me.userId)
        }
        val updated = profile.copy(
            serverUrl = server,
            userId = me.userId,
            displayName = me.displayName ?: profile.displayName,
            scope = me.scopeUsers.ifEmpty { profile.scope },
            assistantName = io.github.enricof64.eri.shared.model.AssistantNames.acceptFromServer(me.assistantName) ?: profile.assistantName,
            assistantNameSource = me.assistantNameSource ?: profile.assistantNameSource,
            shared = shared,
        )
        profiles.save(updated, token)
        watch?.tokenReplaced(profileId)
        return ReplaceResult.Replaced(updated)
    }

    /**
     * Logs [profileId] out: the token is wiped from the secret storage and the
     * profile removed (so the UI leaves it at once: onboarding when none is
     * left, else the next profile), then [cleanup] stops the app's background
     * work and deletes or keeps its local data.
     */
    suspend fun logout(profileId: String, cleanup: suspend (Profile) -> Unit = {}) {
        val profile = profiles.state.value.profiles.firstOrNull { it.id == profileId } ?: return
        try {
            kotlinx.coroutines.withTimeoutOrNull(5_000) { beforeLogout(profile) }   // never holds the logout back
        } catch (e: CancellationException) {
            throw e
        } catch (_: Exception) {
            // best effort: a logout is never held back by a server that does not answer
        }
        // A token taken from ERI Brain is ERI Brain's own: revoking it would sign ERI Brain and the other apps out. Forget it here only.
        val revoke = revokeToken.takeUnless { profile.shared }
        if (revoke != null) {
            try {
                val token = profiles.token(profileId)
                if (!token.isNullOrBlank()) kotlinx.coroutines.withTimeoutOrNull(5_000) { revoke(profile.serverUrl, token) }
            } catch (e: CancellationException) {
                throw e
            } catch (_: Exception) {
                // same rule: an unreachable server leaves the token valid there; the person can revoke it from the web list
            }
        }
        profiles.remove(profileId)
        watch?.forget(profileId)
        cleanup(profile)
    }

    suspend fun switchTo(profileId: String) = profiles.setActive(profileId)
}

/**
 * What logging out would lose and how each app deals with it. ERI Note:
 * unsynced notes (sync first, or keep them on the phone); ERI Chat: turns
 * answered offline (sync first, or drop them with the cached chats).
 */
interface LogoutHooks {
    /** Local changes not on the server yet (0 = nothing would be lost). */
    suspend fun unsynced(profile: Profile): Int
    /** Tries to send them now; returns how many are still waiting. */
    suspend fun syncNow(profile: Profile): Int
    /** Whether local data can stay on the phone after logout (and come back with the same account). */
    val canKeepLocal: Boolean
    /**
     * Stops background work and deletes (or, with [keepLocal], keeps) the
     * profile's local data. Called after the profile was removed from the store.
     */
    suspend fun cleanup(profile: Profile, keepLocal: Boolean)
}

/** The account page's state: what it shows and which dialog is open. */
data class AccountUi(
    val profile: Profile? = null,
    val tokenPrefix: String? = null,
    val others: List<Profile> = emptyList(),
    val tokenRejected: Boolean = false,
    val lastOkAt: Long? = null,
    val change: ChangeTokenUi? = null,
    val logout: LogoutUi? = null,
    /** One-shot notice: the token was replaced. */
    val replaced: Boolean = false,
)

data class ChangeTokenUi(
    val verifying: Boolean = false,
    val error: ReplaceError? = null,
    val detail: String? = null,
)

/** The logout dialog, step by step. */
data class LogoutUi(
    val profileId: String,
    val profileName: String,
    val step: Step,
    /** Local changes not on the server yet (when [step] is [Step.UNSYNCED]). */
    val unsynced: Int = 0,
    /** "Sync first" was tried and something is still waiting. */
    val syncFailed: Boolean = false,
    val canKeepLocal: Boolean = false,
) {
    enum class Step {
        /** Counting what would be lost. */
        CHECKING,
        /** Nothing would be lost: plain "are you sure?". */
        CONFIRM,
        /** Some changes are not on the server: sync first, keep them, or (explicitly) discard. */
        UNSYNCED,
        SYNCING,
        WORKING,
    }
}

/**
 * The account page's logic, the same for both apps (and unit-tested): change
 * the token with re-validation, log out with the unsynced-data warning,
 * switch or remove profiles.
 */
class AccountController(
    private val manager: AccountManager,
    private val hooks: LogoutHooks,
    private val scope: CoroutineScope,
) {
    private val _state = MutableStateFlow(AccountUi())
    val state: StateFlow<AccountUi> = _state.asStateFlow()

    init {
        scope.launch { manager.profiles.state.collect { refresh() } }
        manager.watch?.let { w -> scope.launch { w.state.collect { refresh() } } }
    }

    private suspend fun refresh() {
        val ps = manager.profiles.state.value
        val active = ps.active
        val w = manager.watch?.state?.value
        val prefix = active?.let { p -> manager.tokenPrefixOf(p.id) }
        _state.update {
            it.copy(
                profile = active,
                tokenPrefix = prefix,
                others = ps.profiles.filter { p -> p.id != active?.id },
                tokenRejected = active != null && w?.rejected?.contains(active.id) == true,
                lastOkAt = active?.let { p -> w?.lastOk?.get(p.id) },
            )
        }
    }

    // ── change token ──────────────────────────────────────────────────────

    fun openChangeToken() = _state.update { it.copy(change = ChangeTokenUi()) }
    fun closeChangeToken() = _state.update { if (it.change?.verifying == true) it else it.copy(change = null) }
    fun consumeReplaced() = _state.update { it.copy(replaced = false) }

    /** Pasted, scanned or shared by Second Brain: verified before it replaces anything. */
    fun submitToken(token: String, server: String? = null) =
        submit { id -> manager.replaceToken(id, token, server) }

    /** A scanned/pasted QR: one-time code (new format) or token (old format). */
    fun submitInvite(invite: ProfileInvite) = submit { id -> manager.replaceFromInvite(id, invite) }

    private fun submit(replace: suspend (String) -> ReplaceResult) {
        val profile = _state.value.profile ?: return
        if (_state.value.change?.verifying == true) return
        _state.update { it.copy(change = ChangeTokenUi(verifying = true)) }
        scope.launch {
            when (val r = replace(profile.id)) {
                is ReplaceResult.Replaced -> {
                    refresh()
                    _state.update { it.copy(change = null, replaced = true) }
                }
                is ReplaceResult.Failed -> _state.update { it.copy(change = ChangeTokenUi(error = r.error, detail = r.detail)) }
            }
        }
    }

    // ── logout / remove ───────────────────────────────────────────────────

    /** "Log out" for the active profile, "Remove" for another one: the same safe path. */
    fun startLogout(profileId: String? = null) {
        val ps = manager.profiles.state.value
        val p = ps.profiles.firstOrNull { it.id == (profileId ?: ps.active?.id) } ?: return
        _state.update {
            it.copy(logout = LogoutUi(p.id, p.name, LogoutUi.Step.CHECKING, canKeepLocal = hooks.canKeepLocal))
        }
        scope.launch {
            // A failing count must not leave the dialog spinning: the plain confirmation is shown instead.
            val n = try { hooks.unsynced(p) } catch (e: CancellationException) { throw e } catch (_: Exception) { 0 }
            _state.update { s ->
                val l = s.logout ?: return@update s
                s.copy(logout = l.copy(step = if (n > 0) LogoutUi.Step.UNSYNCED else LogoutUi.Step.CONFIRM, unsynced = n))
            }
        }
    }

    fun cancelLogout() = _state.update {
        val step = it.logout?.step
        if (step == LogoutUi.Step.WORKING || step == LogoutUi.Step.SYNCING) it else it.copy(logout = null)
    }

    /** "Sync first": back to the plain confirmation if everything went, else the warning again. */
    fun syncBeforeLogout() {
        val l = _state.value.logout ?: return
        val p = manager.profiles.state.value.profiles.firstOrNull { it.id == l.profileId } ?: return
        _state.update { it.copy(logout = l.copy(step = LogoutUi.Step.SYNCING)) }
        scope.launch {
            val left = runCatching { hooks.syncNow(p) }.getOrElse { e ->
                if (e is CancellationException) throw e
                hooks.unsynced(p)
            }
            _state.update { s ->
                val cur = s.logout ?: return@update s
                if (left > 0) s.copy(logout = cur.copy(step = LogoutUi.Step.UNSYNCED, unsynced = left, syncFailed = true))
                else s.copy(logout = cur.copy(step = LogoutUi.Step.CONFIRM, unsynced = 0, syncFailed = false))
            }
        }
    }

    /**
     * Logs out. With unsynced data, [keepLocal] or [discardUnsynced] must be
     * explicit: nothing unsynced is ever deleted by a plain "OK".
     */
    fun confirmLogout(keepLocal: Boolean = false, discardUnsynced: Boolean = false) {
        val l = _state.value.logout ?: return
        if (l.step == LogoutUi.Step.UNSYNCED && !keepLocal && !discardUnsynced) return
        if (l.step != LogoutUi.Step.UNSYNCED && l.step != LogoutUi.Step.CONFIRM) return
        if (keepLocal && !hooks.canKeepLocal) return
        _state.update { it.copy(logout = l.copy(step = LogoutUi.Step.WORKING)) }
        scope.launch {
            manager.logout(l.profileId) { p -> hooks.cleanup(p, keepLocal) }
            _state.update { it.copy(logout = null, change = null) }
        }
    }

    fun switchTo(profileId: String) {
        scope.launch { manager.switchTo(profileId) }
    }
}
