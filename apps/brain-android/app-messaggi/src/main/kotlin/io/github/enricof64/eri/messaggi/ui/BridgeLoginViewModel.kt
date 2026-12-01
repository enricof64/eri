// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.ui

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import io.github.enricof64.eri.messaggi.MessaggiContainer
import io.github.enricof64.eri.shared.model.BridgeInfo
import io.github.enricof64.eri.shared.model.BridgeLoginField
import io.github.enricof64.eri.shared.model.BridgeLoginStep
import io.github.enricof64.eri.shared.net.BrainApiException
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch

/** Why a login step failed, mapped from the server's stable `login.*` / `bridge.*` codes (never from any text). */
enum class BridgeLoginProblem { Network, Rejected, Expired, BridgeUnavailable, FieldsMissing, CookiesUnreadable, Other }

fun bridgeLoginProblemFor(code: String?, network: Boolean = false): BridgeLoginProblem = when {
    network -> BridgeLoginProblem.Network
    code == "login.rejected" -> BridgeLoginProblem.Rejected
    code == "login.expired" || code == "login.timeout" || code == "login.cancelled" || code == "login.unknown_flow" -> BridgeLoginProblem.Expired
    code == "login.fields_missing" -> BridgeLoginProblem.FieldsMissing
    code == "login.cookies_unreadable" -> BridgeLoginProblem.CookiesUnreadable
    code == "bridge.not_configured" || code == "bridge.unreachable" || code == "bridge.auth_failed" || code == "bridge.error" -> BridgeLoginProblem.BridgeUnavailable
    else -> BridgeLoginProblem.Other
}

sealed interface BridgeLoginUi {
    /** The first screen: the plain two-line risk notice and the choice of method. */
    data object Intro : BridgeLoginUi
    data object Starting : BridgeLoginUi

    /** Ask [fields] (username/password, 2FA code...). [problem] is the last recoverable refusal (the flow is alive). */
    data class Input(val fields: List<BridgeLoginField>, val instructions: String = "", val problem: BridgeLoginProblem? = null) : BridgeLoginUi

    /** Sign in on the web at [loginUrl]; the cookies named in [required] are what the bridge needs. */
    data class Cookies(val loginUrl: String, val userAgent: String, val required: List<String>, val problem: BridgeLoginProblem? = null) : BridgeLoginUi
    data object Sending : BridgeLoginUi

    /** Approve elsewhere (the Instagram app, a checkpoint): [display] is `emoji|code|nothing`. */
    data class Waiting(val display: String, val data: String, val instructions: String) : BridgeLoginUi
    data object Done : BridgeLoginUi
    data class Failed(val problem: BridgeLoginProblem) : BridgeLoginUi
}

/** The screen a server step maps to, or null for a step that needs a further call (`pending`). Pure, so a test can pin it. */
fun bridgeLoginUiFor(step: BridgeLoginStep): BridgeLoginUi? = when (step.step) {
    "input" -> BridgeLoginUi.Input(step.fields, step.instructions)
    "cookies" -> BridgeLoginUi.Cookies(step.loginUrl, step.userAgent, step.fields.filter { it.required }.map { it.id })
    "wait" -> BridgeLoginUi.Waiting(step.display, step.data, step.instructions)
    "done" -> BridgeLoginUi.Done
    else -> null
}

/** Cookie names Instagram's own web session needs when the server does not name them. */
val INSTAGRAM_DEFAULT_COOKIES = listOf("sessionid", "ds_user_id", "csrftoken")

/** True once [header] (a `Cookie:` string) holds every name in [required] (falls back to Instagram's own three).
 * Whole-name match, so `sessionid` never matches `xsessionid`. */
fun hasRequiredCookies(header: String, required: List<String>): Boolean {
    val names = header.split(';').map { it.substringBefore('=').trim() }.toSet()
    return (required.ifEmpty { INSTAGRAM_DEFAULT_COOKIES }).all { it in names }
}

/** Only a CONFIRMED `expired` raises the Instagram banner; `unknown`/`not_linked`/missing never do. */
fun isBridgeExpired(info: BridgeInfo?): Boolean = info?.status == "expired"

/** Methods the person is offered, in order: the web sign-in first, then username and password. `android` only stands in for
 * `password` when that one is not offered (both would be the same question to the person). */
fun offeredLoginMethods(methods: List<String>): List<String> {
    val out = mutableListOf<String>()
    if ("cookies" in methods) out += "cookies"
    if ("password" in methods) out += "password" else if ("android" in methods) out += "android"
    return out
}

/** Drives the guided login of one bridge: start -> input/cookies/wait -> done. Credentials only ever pass through
 * [submit]/[submitCookies] arguments: no state, log or exception here holds them. */
class BridgeLoginViewModel(private val app: MessaggiContainer, private val bridgeId: String) : ViewModel() {
    private val _ui = MutableStateFlow<BridgeLoginUi>(BridgeLoginUi.Intro)
    val ui: StateFlow<BridgeLoginUi> = _ui.asStateFlow()
    private var flow: String? = null
    private var job: Job? = null
    private var lastInput: BridgeLoginUi.Input? = null
    private var lastCookies: BridgeLoginUi.Cookies? = null

    fun begin(method: String) {
        job?.cancel()
        _ui.value = BridgeLoginUi.Starting
        job = viewModelScope.launch { drive { app.repository.api().bridgeLoginStart(bridgeId, method) } }
    }

    /** [values]: field id -> what the person typed. */
    fun submit(values: Map<String, String>) {
        val f = flow ?: return reset()
        job?.cancel()
        _ui.value = BridgeLoginUi.Sending
        job = viewModelScope.launch { drive(recoverable = true) { app.repository.api().bridgeLoginStep(bridgeId, f, values = values) } }
    }

    /** [raw]: the WebView's `Cookie` header. */
    fun submitCookies(raw: String) {
        val f = flow ?: return reset()
        job?.cancel()
        _ui.value = BridgeLoginUi.Sending
        job = viewModelScope.launch { drive(recoverable = true) { app.repository.api().bridgeLoginStep(bridgeId, f, raw = raw) } }
    }

    private suspend fun drive(recoverable: Boolean = false, call: suspend () -> BridgeLoginStep) {
        try {
            handle(call())
        } catch (e: CancellationException) {
            throw e
        } catch (e: BrainApiException) {
            val p = bridgeLoginProblemFor(e.code, e.isNetwork)
            val retryable = recoverable && (p == BridgeLoginProblem.Rejected || p == BridgeLoginProblem.FieldsMissing || p == BridgeLoginProblem.CookiesUnreadable)
            _ui.value = when {
                retryable && lastInput != null -> lastInput!!.copy(problem = p)
                retryable && lastCookies != null -> lastCookies!!.copy(problem = p)
                else -> BridgeLoginUi.Failed(p)
            }
        } catch (e: Exception) {
            _ui.value = BridgeLoginUi.Failed(BridgeLoginProblem.Other)
        }
    }

    private suspend fun handle(step: BridgeLoginStep) {
        if (step.flow.isNotEmpty()) flow = step.flow
        val ui = bridgeLoginUiFor(step)
        when {
            ui is BridgeLoginUi.Input -> { lastInput = ui; lastCookies = null; _ui.value = ui }
            ui is BridgeLoginUi.Cookies -> { lastCookies = ui; lastInput = null; _ui.value = ui }
            ui is BridgeLoginUi.Waiting || step.step == "pending" -> {
                if (ui != null) _ui.value = ui
                val f = flow ?: return
                // Re-poll until the person approves (each call is a long poll of <= 80 s on the server).
                handle(app.repository.api().bridgeLoginWait(bridgeId, f))
            }
            ui is BridgeLoginUi.Done -> { flow = null; _ui.value = ui }
            else -> _ui.value = BridgeLoginUi.Failed(BridgeLoginProblem.Other)
        }
    }

    private fun reset() {
        job?.cancel()
        flow = null
        lastInput = null
        lastCookies = null
        _ui.value = BridgeLoginUi.Intro
    }

    /** Leaving the screen (back, Fine, system back) abandons the bridge's pending login and resets. */
    fun leave() {
        val f = flow
        reset()
        if (f != null) app.scope.launch { runCatching { app.repository.api().bridgeLoginCancel(bridgeId, f) } }
    }
}
