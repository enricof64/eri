// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.auto.car

import io.github.enricof64.eri.shared.profile.assistantSentenceName
import android.content.Intent
import android.util.Log
import androidx.car.app.CarAppService
import androidx.car.app.CarToast
import androidx.car.app.Screen
import androidx.car.app.ScreenManager
import androidx.car.app.Session
import androidx.car.app.validation.HostValidator
import androidx.lifecycle.DefaultLifecycleObserver
import androidx.lifecycle.LifecycleOwner
import androidx.lifecycle.lifecycleScope
import io.github.enricof64.eri.assist.car.CAR_TAG
import io.github.enricof64.eri.assist.car.CarVoiceConfirmer
import io.github.enricof64.eri.auto.BuildConfig
import io.github.enricof64.eri.auto.AutoSetup
import io.github.enricof64.eri.auto.R
import io.github.enricof64.eri.auto.autoContainer
import io.github.enricof64.eri.shared.assist.car.CarCall
import io.github.enricof64.eri.shared.assist.car.CarPhoneTools
import io.github.enricof64.eri.shared.assist.car.YesNo
import io.github.enricof64.eri.shared.model.ApprovalCard
import io.github.enricof64.eri.shared.model.DeviceAction
import kotlinx.coroutines.Job
import kotlinx.coroutines.awaitCancellation
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withTimeoutOrNull

/**
 * SPEC §170: ERI in Android Auto (ERI Auto) — tap «Parla con ERI» and talk.
 *
 * Category IOT: there is no «voice assistant» category,
 * and IOT only uses generic templates (pane, message),
 * so it never takes the navigation surface and Google Maps keeps guiding.
 * Android Auto lists Car App Library apps only when Google Play installed them:
 * that is why this app exists apart from ERI Chat, which is installed by hand.
 *
 * Hosts: all in debug (Desktop Head Unit), the library's allowlist in release.
 */
class AutoCarAppService : CarAppService() {
    override fun createHostValidator(): HostValidator =
        if (BuildConfig.DEBUG) {
            HostValidator.ALLOW_ALL_HOSTS_VALIDATOR
        } else {
            HostValidator.Builder(applicationContext)
                .addAllowedHosts(androidx.car.app.R.array.hosts_allowlist_sample)
                .build()
        }

    override fun onCreateSession(): Session = AutoCarSession()
}

/** One session = Android Auto connected. Holds the call, its approvals and its phone-action confirmations. */
class AutoCarSession : Session() {
    private var approvalJob: Job? = null
    private var approvalScreen: CarApprovalScreen? = null
    private var confirmScreen: CarConfirmScreen? = null
    private var confirmTimeout: Job? = null

    override fun onCreateScreen(intent: Intent): Screen {
        val app = carContext.autoContainer
        val confirmer = CarVoiceConfirmer(carContext)
        val call = AutoCarCall(carContext, app, confirmer)
        call.onApproval = { card -> showApproval(call, confirmer, card) }
        // SPEC §172: a timer set in the car ends → said in the car, and a short toast
        call.onTimerEnd = { label ->
            lifecycleScope.launch {
                val text = label?.trim()?.takeIf { it.isNotEmpty() }
                    ?.let { carContext.getString(R.string.car_timer_end_named, it) } ?: carContext.getString(R.string.car_timer_end)
                CarToast.makeText(carContext, text, CarToast.LENGTH_LONG).show()
                confirmer.say(text)
            }
        }
        // SPEC §172: «Mando a Anna: …. Confermi?» — the voice asks, the car screen offers the buttons
        lifecycleScope.launch { call.pending.collect { a -> showConfirm(call, a) } }
        // SPEC §172: a permission still to grant is said once, briefly; the call works without it
        lifecycleScope.launch {
            delay(1_500)
            CarPhoneTools.missingHint(AutoSetup.missing(carContext), AutoSetup.SETUP_PAGE)?.let {
                CarToast.makeText(carContext, it, CarToast.LENGTH_LONG).show()
            }
        }
        lifecycle.addObserver(object : DefaultLifecycleObserver {
            override fun onDestroy(owner: LifecycleOwner) {
                approvalJob?.cancel()
                confirmTimeout?.cancel()
                confirmer.close()
                call.close()
            }
        })
        return AutoCarScreen(carContext, call)
    }

    private fun showApproval(call: AutoCarCall, confirmer: CarVoiceConfirmer, card: ApprovalCard) {
        if (card.status != "pending" || approvalScreen?.card?.id == card.id) return
        val nonce = card.nonce
        if (nonce == null || !CarCall.spokenApprovalAllowed(card.kind, card.canApprove, nonce)) {
            // SPEC §170.3: not a kind a voice may approve (or no nonce): the phone decides, the car never listens for a yes
            val text = carContext.getString(R.string.car_approval_on_phone)
            CarToast.makeText(carContext, text, CarToast.LENGTH_LONG).show()
            lifecycleScope.launch { confirmer.say(text) }
            return
        }
        endApproval()
        val sm = carContext.getCarService(ScreenManager::class.java)
        fun resolve(ok: Boolean) {
            Log.i(CAR_TAG, "approvazione ${card.id} in auto: ${if (ok) "sì" else "no"}")
            approvalJob?.cancel()
            approvalJob = null
            approvalScreen?.let { s -> approvalScreen = null; if (sm.top === s) sm.pop() else sm.remove(s) }
            carContext.autoContainer.appScope.launch {
                try {
                    val api = carContext.autoContainer.sections(null) ?: return@launch
                    api.decideApproval(card.id, if (ok) "approve" else "deny", nonce)
                } catch (e: Exception) {
                    Log.w(CAR_TAG, "approvazione ${card.id}: ${e.message}")
                }
            }
        }
        val screen = CarApprovalScreen(carContext, card) { ok -> resolve(ok) }
        approvalScreen = screen
        sm.push(screen)
        approvalJob = lifecycleScope.launch {
            val answer = withTimeoutOrNull(APPROVAL_TIMEOUT_MS) {
                when (confirmer.ask(CarApprovalScreen.approvalText(card, carContext.getString(R.string.car_approval_fallback, carContext.autoContainer.profiles.assistantSentenceName())).trimEnd('.', '?') + ". " + carContext.getString(R.string.car_approve_ask))) {
                    YesNo.YES -> true
                    YesNo.NO -> false
                    // not understood: the buttons stay, until the timeout
                    YesNo.UNKNOWN -> awaitCancellation()
                }
            }
            if (answer != true) confirmer.say(carContext.getString(R.string.car_cancelled))
            screen.answer(answer ?: false)
        }
    }

    /** The «Conferma» screen follows the session's pending action: shown with it, gone when it is answered. */
    private fun showConfirm(call: AutoCarCall, action: DeviceAction?) {
        val sm = carContext.getCarService(ScreenManager::class.java)
        val current = confirmScreen
        if (current != null && current.action.id == action?.id) {
            if (action != current.action) current.update(action)   // «cambia il testo in …»
            return
        }
        confirmTimeout?.cancel()
        confirmTimeout = null
        current?.let { s -> confirmScreen = null; if (sm.top === s) sm.pop() else sm.remove(s) }
        if (action == null) return
        val screen = CarConfirmScreen(carContext, action) { ok -> call.resolveConfirmation(ok) }
        confirmScreen = screen
        sm.push(screen)
        // no answer at all (neither voice nor buttons): nothing runs
        confirmTimeout = lifecycleScope.launch {
            delay(CONFIRM_TIMEOUT_MS)
            Log.i(CAR_TAG, "conferma ${action.name} in auto: nessuna risposta, annullo")
            call.resolveConfirmation(false)
        }
    }

    private fun endApproval() {
        approvalJob?.cancel()
        approvalJob = null
        val s = approvalScreen ?: return
        approvalScreen = null
        val sm = carContext.getCarService(ScreenManager::class.java)
        if (sm.top === s) sm.pop() else sm.remove(s)
    }

    private companion object {
        /** No answer (neither voice nor buttons): denied, nothing runs. */
        const val APPROVAL_TIMEOUT_MS = 45_000L
        /** The same for a phone action (SMS, call): longer, the voice may ask twice. */
        const val CONFIRM_TIMEOUT_MS = 60_000L
    }
}
