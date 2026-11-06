package io.github.enricof64.eri.car

import android.content.Intent
import android.util.Log
import androidx.car.app.CarAppService
import androidx.car.app.Screen
import androidx.car.app.Session
import androidx.car.app.validation.HostValidator
import androidx.lifecycle.DefaultLifecycleObserver
import androidx.lifecycle.LifecycleOwner
import androidx.lifecycle.lifecycleScope
import io.github.enricof64.eri.BuildConfig
import io.github.enricof64.eri.assist.car.CarVoiceConfirmer
import io.github.enricof64.eri.shared.assist.car.CarDisplay
import io.github.enricof64.eri.shared.assist.car.YesNo
import io.github.enricof64.eri.shared.assist.voice.VoicePhase
import kotlinx.coroutines.Job
import kotlinx.coroutines.launch
import kotlinx.coroutines.withTimeoutOrNull

/**
 * P6 «ERI in auto»: l'app della Car App Library (categoria IOT, vedi manifest).
 *
 * NON sostituisce l'Assistente Google sul tasto del volante né «Ok Google»:
 * Android Auto non lo consente alle app di terze parti. ERI si apre dal
 * launcher di Android Auto e si parla toccando «Parla con ERI». Nel launcher
 * compare solo se installata «da Google Play»: vedi [CarInstallSource].
 *
 * Host ammessi: in debug tutti (per provarla anche col Desktop Head Unit); in
 * release solo gli host noti (Android Auto e Android Automotive di Google),
 * con l'elenco ufficiale della libreria.
 */
class EriCarAppService : CarAppService() {
    override fun createHostValidator(): HostValidator =
        if (BuildConfig.DEBUG) {
            HostValidator.ALLOW_ALL_HOSTS_VALIDATOR
        } else {
            HostValidator.Builder(applicationContext)
                .addAllowedHosts(androidx.car.app.R.array.hosts_allowlist_sample)
                .build()
        }

    override fun onCreateSession(): Session = EriCarSession()
}

/**
 * Una sessione = Android Auto collegato. Tiene la conversazione (WebSocket
 * aperto subito, per il prewarm del server) e gestisce le conferme: domanda a
 * voce + schermata Sì/No, la prima risposta che arriva vince.
 */
class EriCarSession : Session() {
    private var voice: CarVoiceController? = null
    private var confirmer: CarVoiceConfirmer? = null
    private var confirmJob: Job? = null
    private var confirmScreen: CarConfirmScreen? = null

    override fun onCreateScreen(intent: Intent): Screen {
        val v = CarVoiceController(carContext).also { voice = it }
        val c = CarVoiceConfirmer(carContext).also { confirmer = it }
        lifecycle.addObserver(object : DefaultLifecycleObserver {
            override fun onDestroy(owner: LifecycleOwner) {
                confirmJob?.cancel()
                c.close()
                v.close()
                voice = null
                confirmer = null
            }
        })
        v.warmUp()
        lifecycleScope.launch {
            v.session.state.collect { s ->
                val pending = s.pendingAction
                if (s.phase == VoicePhase.CONFIRMING && pending != null) {
                    if (confirmScreen?.action?.id != pending.id) startConfirmation(v, c, pending)
                } else if (confirmScreen != null) {
                    endConfirmation()
                }
            }
        }
        return EriCarScreen(carContext, v)
    }

    private fun startConfirmation(v: CarVoiceController, c: CarVoiceConfirmer, action: io.github.enricof64.eri.shared.model.DeviceAction) {
        endConfirmation()
        fun resolve(ok: Boolean) {
            Log.i(CAR_TAG, "conferma ${action.name}: ${if (ok) "sì" else "no"}")
            confirmJob?.cancel()
            v.session.resolveConfirmation(ok)
        }
        val screen = CarConfirmScreen(carContext, action) { ok -> resolve(ok) }
        confirmScreen = screen
        carContext.getCarService(androidx.car.app.ScreenManager::class.java).push(screen)
        confirmJob = lifecycleScope.launch {
            val answer = withTimeoutOrNull(CONFIRM_TIMEOUT_MS) {
                when (c.ask(CarDisplay.confirmQuestion(action))) {
                    YesNo.YES -> true
                    YesNo.NO -> false
                    // A voce non si è capito: restano i pulsanti, fino al timeout.
                    YesNo.UNKNOWN -> kotlinx.coroutines.awaitCancellation()
                }
            }
            if (answer == false || answer == null) c.say("Annullato.")
            screen.answer(answer ?: false)
        }
    }

    private fun endConfirmation() {
        confirmJob?.cancel()
        confirmJob = null
        val s = confirmScreen ?: return
        confirmScreen = null
        val sm = carContext.getCarService(androidx.car.app.ScreenManager::class.java)
        if (sm.top === s) sm.pop() else sm.remove(s)
    }

    private companion object {
        /** Senza risposta (né voce né pulsanti) l'azione NON si esegue. */
        const val CONFIRM_TIMEOUT_MS = 30_000L
    }
}
