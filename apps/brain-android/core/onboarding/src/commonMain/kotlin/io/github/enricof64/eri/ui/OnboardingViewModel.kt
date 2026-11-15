package io.github.enricof64.eri.ui

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.shared.auth.AuthProvider
import io.github.enricof64.eri.shared.auth.OidcFlow
import io.github.enricof64.eri.shared.auth.OidcPendingStore
import io.github.enricof64.eri.shared.model.Me
import io.github.enricof64.eri.shared.net.BrainApiException
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.Job
import kotlinx.coroutines.launch

// State and logic for adding a profile, shared by every app. Depends only on
// BrainRepository: each app passes its own.

/** Messaggio leggibile per un errore del gateway, senza gergo HTTP quando possibile. */
fun BrainApiException.humanMessage(): String = when {
    code == "no_profile" -> "Nessun profilo configurato."
    // «Accedi con <provider>» (SPEC §94): before isAuth/isNetwork, their status says little.
    code == "auth.identity_unknown" -> "Questo account non è collegato a nessun utente ERI. Chiedi all'amministratore del server di collegarlo."
    code == "auth.group_denied" -> "Questo account non è autorizzato a usare ERI su questo server."
    code == "auth.idp_token_invalid" -> "Accesso non valido o scaduto: riprova."
    code == "auth.provider_unknown" -> "Il server non offre più questo accesso: aggiorna e riprova."
    code == "auth.rate_limited" -> "Troppi tentativi: aspetta un minuto e riprova."
    code == "auth.unavailable" -> "Il server non riesce a verificare l'accesso adesso: riprova fra poco."
    code == "oidc.cancelled" -> "Accesso annullato."
    code == "oidc.expired" -> "Accesso scaduto: riprova."
    code == "oidc.state" -> "Risposta di accesso non riconosciuta: riprova dall'app."
    code == "oidc.insecure" -> "Il provider di accesso non usa https: accesso rifiutato."
    code == "oidc.no_browser" -> "Nessun browser per aprire la pagina di accesso."
    code.startsWith("oidc.") -> "Accesso non riuscito: $message"
    isAuth -> "Il server ha rifiutato il token. Controlla che sia valido e non revocato."
    isNetwork -> "Server non raggiungibile. Sei in LAN o su Tailscale? ($message)"
    code == "pairing.invalid" -> "Codice di collegamento scaduto o già usato: genera un QR nuovo dalla dashboard (vale 5 minuti, una volta sola)."
    code == "pairing.rate_limited" -> "Troppi tentativi: aspetta un minuto e riprova."
    status == 404 -> "Il server non conosce questo indirizzo (404): forse non è ancora aggiornato."
    status >= 500 -> "Il server ha avuto un problema ($status). $message"
    code == "decode" -> "Risposta del server in un formato inatteso."
    else -> message
}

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

    fun connect(name: String, server: String, token: String) {
        if (token.isBlank()) { _state.update { it.copy(error = "Incolla il token del profilo (sbmcp_…).") }; return }
        _state.value = OnboardingUi(verifying = true)
        viewModelScope.launch {
            try {
                val me = repository.verify(server, token)
                repository.addProfile(name, server, token, me)
                _state.value = OnboardingUi(verified = me, done = true)
            } catch (e: BrainApiException) {
                _state.value = OnboardingUi(error = e.humanMessage(), canSaveAnyway = !e.isAuth)
            } catch (e: IllegalArgumentException) {
                _state.value = OnboardingUi(error = e.message ?: "URL non valido")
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
                _state.value = OnboardingUi(error = e.message ?: "URL non valido")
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

    /** Asks [server] which providers it offers. Quietly empty when it cannot say (old server, offline, bad URL). */
    fun loadProviders(server: String) {
        val s = server.trim()
        if (s == providersFor) return
        providersFor = s
        providersJob?.cancel()
        _providers.value = emptyList()
        if (s.length < 10) return
        providersJob = viewModelScope.launch {
            _providers.value = try {
                io.github.enricof64.eri.shared.net.ServerUrlPolicy.require(io.github.enricof64.eri.shared.net.normalizeServerUrl(s))
                repository.authApi().providers(s).forApps()
            } catch (e: BrainApiException) {
                emptyList()
            } catch (e: IllegalArgumentException) {
                emptyList()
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
                _state.value = OnboardingUi(error = e.message ?: "URL non valido")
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
                _state.value = OnboardingUi(error = e.message ?: "URL non valido")
            }
        }
    }

    fun saveAnyway(name: String, server: String, token: String) {
        viewModelScope.launch {
            try {
                repository.addProfile(name, server, token, null)
                _state.value = OnboardingUi(done = true)
            } catch (e: IllegalArgumentException) {
                _state.value = OnboardingUi(error = e.message ?: "URL non valido")
            }
        }
    }

    fun consumeDone() = _state.update { it.copy(done = false) }
}
