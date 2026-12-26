// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.ui

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.shared.auth.AuthProvider
import io.github.enricof64.eri.shared.auth.OidcFlow
import io.github.enricof64.eri.shared.auth.OidcPendingStore
import io.github.enricof64.eri.shared.model.Me
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.net.ServerUrlPolicy
import io.github.enricof64.eri.shared.net.normalizeServerUrl
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.Job
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import io.github.enricof64.eri.core.onboarding.generated.resources.*
import org.jetbrains.compose.resources.StringResource
import org.jetbrains.compose.resources.getString

// State and logic for adding a profile, shared by every app. Depends only on
// BrainRepository: each app passes its own.

/**
 * The resource (and its arguments) that tells a gateway error without HTTP jargon, or null when
 * the server's own message is the best text. Pure: no resource is read here (tests assert on it).
 */
internal fun BrainApiException.humanMessageRes(): Pair<StringResource, List<Any>>? = when {
    code == "no_profile" -> Res.string.onboarding_err_no_profile to emptyList()
    // «Accedi con <provider>» (SPEC §94): before isAuth/isNetwork, their status says little.
    code == "auth.identity_unknown" -> Res.string.onboarding_err_identity_unknown to emptyList()
    code == "auth.bad_request" -> Res.string.onboarding_err_auth_bad_request to emptyList()
    code == "auth.group_denied" -> Res.string.onboarding_err_group_denied to emptyList()
    code == "auth.idp_token_invalid" -> Res.string.onboarding_err_idp_invalid to emptyList()
    code == "auth.provider_unknown" -> Res.string.onboarding_err_provider_unknown to emptyList()
    code == "auth.rate_limited" -> Res.string.onboarding_err_rate_limited to emptyList()
    code == "auth.unavailable" -> Res.string.onboarding_err_auth_unavailable to emptyList()
    code == "oidc.cancelled" -> Res.string.onboarding_err_oidc_cancelled to emptyList()
    code == "oidc.expired" -> Res.string.onboarding_err_oidc_expired to emptyList()
    code == "oidc.state" -> Res.string.onboarding_err_oidc_state to emptyList()
    code == "oidc.insecure" -> Res.string.onboarding_err_oidc_insecure to emptyList()
    code == "oidc.no_browser" -> Res.string.onboarding_err_oidc_no_browser to emptyList()
    code.startsWith("oidc.") -> Res.string.onboarding_err_oidc_other to listOf(message)
    isAuth -> Res.string.onboarding_err_token_rejected to emptyList()
    // Android refuses plain http before the request leaves the phone: "CLEARTEXT communication to ... not permitted". "Are you on the LAN?" would mislead: it needs https.
    isNetwork && message.contains("CLEARTEXT", ignoreCase = true) -> Res.string.onboarding_err_cleartext to emptyList()
    isNetwork -> Res.string.onboarding_err_network to listOf(message)
    code == "pairing.invalid" -> Res.string.onboarding_err_pairing_invalid to emptyList()
    code == "pairing.rate_limited" -> Res.string.onboarding_err_rate_limited to emptyList()
    status == 404 -> Res.string.onboarding_err_not_found to emptyList()
    status >= 500 -> Res.string.onboarding_err_server to listOf(status, message)
    code == "decode" -> Res.string.onboarding_err_decode to emptyList()
    else -> null
}

/** Reads a string resource outside a composable (error messages, native dialogs), in the device language. */
fun resolveString(res: StringResource, vararg args: Any): String = runBlocking { getString(res, *args) }

/** Messaggio leggibile per un errore del gateway, senza gergo HTTP quando possibile. */
fun BrainApiException.humanMessage(): String =
    humanMessageRes()?.let { (r, a) -> resolveString(r, *a.toTypedArray()) } ?: message

/**
 * Why [server] was refused, in the device language. The policy's own message is Italian text in
 * :core:network (not ours to change), so the reason is re-derived here: plain http outside a LAN or
 * Tailscale, or just not an address.
 */
internal fun badUrlRes(server: String): StringResource {
    val u = runCatching { normalizeServerUrl(server).trim().lowercase() }.getOrDefault("")
    return if (u.startsWith("http://") && ServerUrlPolicy.problem(u) != null) Res.string.onboarding_err_http_lan
    else Res.string.onboarding_err_bad_url
}

private fun badUrl(server: String): String = resolveString(badUrlRes(server))

/** The sign-in provider lookup: no address yet, asking the server, found, the server offers none, or it did not answer (tap to retry). */
enum class ProvidersStatus { WAITING, LOADING, READY, NONE, UNREACHABLE }

// ── Onboarding ──────────────────────────────────────────────────────────────

data class OnboardingUi(
    val verifying: Boolean = false,
    val verified: Me? = null,
    val error: String? = null,
    /** Dopo un errore di rete si può salvare comunque (server non ancora su). */
    val canSaveAnyway: Boolean = false,
    val done: Boolean = false,
    /** A non-blocking warning (e.g. an old-format QR that still works). */
    val notice: String? = null,
)

class OnboardingViewModel(private val repository: BrainRepository) : ViewModel() {
    private val _state = MutableStateFlow(OnboardingUi())
    val state: StateFlow<OnboardingUi> = _state.asStateFlow()

    fun connect(name: String, server: String, token: String, shared: Boolean = false) {
        if (token.isBlank()) { _state.update { it.copy(error = resolveString(Res.string.onboarding_err_paste_token)) }; return }
        _state.value = OnboardingUi(verifying = true)
        viewModelScope.launch {
            try {
                val me = repository.verify(server, token)
                repository.addProfile(name, server, token, me, shared)
                _state.value = OnboardingUi(verified = me, done = true)
            } catch (e: BrainApiException) {
                _state.value = OnboardingUi(error = e.humanMessage(), canSaveAnyway = !e.isAuth)
            } catch (e: IllegalArgumentException) {
                _state.value = OnboardingUi(error = badUrl(server))
            }
        }
    }

    /**
     * New-format QR: the one-time code is exchanged for the token
     * (`POST /v1/app/pair`), then the token is verified and saved like a typed
     * one. The code dies on first use: no "save anyway" here.
     */
    fun pair(name: String, server: String, code: String, onToken: (String) -> Unit = {}) {
        _state.value = OnboardingUi(verifying = true)
        viewModelScope.launch {
            var token: String? = null
            try {
                val r = repository.redeemPairing(server, code)
                token = r.token
                // The screen keeps it in the token field: if /v1/me fails now, "save anyway" still works.
                onToken(r.token)
                val me = repository.verify(server, r.token)
                repository.addProfile(name.ifBlank { r.label.orEmpty() }, server, r.token, me)
                _state.value = OnboardingUi(verified = me, done = true)
            } catch (e: BrainApiException) {
                _state.value = OnboardingUi(error = e.humanMessage(), canSaveAnyway = token != null && !e.isAuth)
            } catch (e: IllegalArgumentException) {
                _state.value = OnboardingUi(error = badUrl(server))
            }
        }
    }

    // ── «Accedi con <provider>» (SPEC §94.6) ───────────────────────────────

    private val _providers = MutableStateFlow<List<AuthProvider>>(emptyList())
    /** The providers the server lists for the apps; empty = only QR/paste. */
    val providers: StateFlow<List<AuthProvider>> = _providers.asStateFlow()
    private val _browser = MutableStateFlow<String?>(null)
    /** The provider's sign-in page to open now (one shot: [browserOpened]). */
    val browser: StateFlow<String?> = _browser.asStateFlow()
    private var providersJob: Job? = null
    private var providersFor: String? = null

    private val _providersStatus = MutableStateFlow(ProvidersStatus.WAITING)
    /** Where the provider lookup is: the screen explains why the sign-in button is (not yet) usable. */
    val providersStatus: StateFlow<ProvidersStatus> = _providersStatus.asStateFlow()

    /**
     * Asks [server] which providers it offers (patiently, see [lookupProviders]). Quietly empty when it cannot say;
     * [force] asks again for an address already asked (the «try again» tap).
     */
    fun loadProviders(server: String, force: Boolean = false) {
        val s = server.trim()
        if (s == providersFor && !force) return
        providersFor = s
        providersJob?.cancel()
        _providers.value = emptyList()
        if (s.length < 10) { _providersStatus.value = ProvidersStatus.WAITING; return }
        _providersStatus.value = ProvidersStatus.LOADING
        providersJob = viewModelScope.launch {
            val found = io.github.enricof64.eri.shared.auth.lookupProviders(s, repository.authApi()::providers)
            when (found) {
                is io.github.enricof64.eri.shared.auth.ProviderLookup.Found -> {
                    _providers.value = found.providers
                    _providersStatus.value = if (found.providers.isEmpty()) ProvidersStatus.NONE else ProvidersStatus.READY
                }
                io.github.enricof64.eri.shared.auth.ProviderLookup.BadAddress -> _providersStatus.value = ProvidersStatus.WAITING
                io.github.enricof64.eri.shared.auth.ProviderLookup.Unreachable -> _providersStatus.value = ProvidersStatus.UNREACHABLE
            }
        }
    }

    /** Prepares the browser sign-in and asks the screen to open it. */
    fun startSignIn(provider: AuthProvider, server: String, app: String, profileName: String,
                    store: OidcPendingStore, now: () -> Long) {
        _state.value = OnboardingUi(verifying = true)
        viewModelScope.launch {
            try {
                _browser.value = OidcFlow(repository.authApi(), store, now).start(server, provider, app, profileName)
                _state.value = OnboardingUi()
            } catch (e: BrainApiException) {
                _state.value = OnboardingUi(error = e.humanMessage())
            } catch (e: IllegalArgumentException) {
                _state.value = OnboardingUi(error = badUrl(server))
            }
        }
    }

    fun browserOpened() { _browser.value = null }

    /** The person closed the sign-in page without finishing (the system sheet on iOS). */
    fun signInCancelled() {
        _browser.value = null
        _state.value = OnboardingUi(error = BrainApiException(0, "oidc.cancelled", "").humanMessage())
    }

    fun browserFailed() {
        _browser.value = null
        _state.value = OnboardingUi(error = BrainApiException(0, "oidc.no_browser", "").humanMessage())
    }

    /**
     * Back from the browser: code → id_token → device token, then verified and
     * saved exactly like a pairing code. [onToken] puts it in the token field,
     * so «Salva comunque» works if `/v1/me` fails right now.
     */
    fun finishSignIn(redirect: String, store: OidcPendingStore, deviceName: String, now: () -> Long,
                     onServer: (String) -> Unit = {}, onToken: (String) -> Unit = {}) {
        _state.value = OnboardingUi(verifying = true)
        viewModelScope.launch {
            var token: String? = null
            try {
                val done = OidcFlow(repository.authApi(), store, now).finish(redirect, deviceName)
                token = done.result.token
                onServer(done.server)
                onToken(done.result.token)
                val me = repository.verify(done.server, done.result.token)
                val name = done.profileName.ifBlank { done.result.label.orEmpty() }
                repository.addProfile(name, done.server, done.result.token, me)
                _state.value = OnboardingUi(verified = me, done = true)
            } catch (e: BrainApiException) {
                _state.value = OnboardingUi(error = e.humanMessage(), canSaveAnyway = token != null && !e.isAuth)
            } catch (e: IllegalArgumentException) {
                _state.value = OnboardingUi(error = badUrl(""))
            }
        }
    }

    fun saveAnyway(name: String, server: String, token: String, shared: Boolean = false) {
        viewModelScope.launch {
            try {
                repository.addProfile(name, server, token, null, shared)
                _state.value = OnboardingUi(done = true)
            } catch (e: IllegalArgumentException) {
                _state.value = OnboardingUi(error = badUrl(server))
            }
        }
    }

    fun consumeDone() = _state.update { it.copy(done = false) }
}
