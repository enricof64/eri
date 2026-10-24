package io.github.enricof64.eri.car

import android.Manifest
import androidx.activity.OnBackPressedCallback
import androidx.car.app.CarContext
import androidx.car.app.CarToast
import androidx.car.app.Screen
import androidx.car.app.model.Action
import androidx.car.app.model.ActionStrip
import androidx.car.app.model.ItemList
import androidx.car.app.model.ListTemplate
import androidx.car.app.model.MessageTemplate
import androidx.car.app.model.Row
import androidx.car.app.model.Template
import androidx.lifecycle.lifecycleScope
import io.github.enricof64.eri.shared.assist.car.CarDisplay
import io.github.enricof64.eri.shared.assist.car.CarPhase
import io.github.enricof64.eri.shared.assist.car.CarView
import io.github.enricof64.eri.shared.device.PhoneTools
import io.github.enricof64.eri.shared.model.DeviceAction
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.conflate
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.launch
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put

/**
 * P6: la schermata principale di ERI sull'auto. Un ListTemplate a righe FISSE
 * (titoli che non cambiano mai): lo stato e l'ultima risposta stanno nei
 * testi, così ogni aggiornamento è un «refresh» e non consuma i passi che
 * l'host concede (al volante una sequenza di template è limitata).
 *
 * Righe: «Parla con ERI» (stato: pronta / ti ascolto / penso / parlo),
 * «Risposta di ERI» (accorciata), e tre azioni rapide. Nessuna tastiera, nessun
 * testo da leggere a lungo.
 */
class EriCarScreen(carContext: CarContext, private val voice: CarVoiceController) : Screen(carContext) {
    private var view: CarView = CarDisplay.view(voice.session.state.value)

    init {
        lifecycleScope.launch {
            // Al massimo ~3 aggiornamenti al secondo: i text_delta arrivano a decine
            // e l'host limita comunque la frequenza dei refresh.
            voice.session.state.map { CarDisplay.view(it) }.distinctUntilChanged().conflate().collect {
                view = it
                invalidate()
                delay(350)
            }
        }
    }

    override fun onGetTemplate(): Template {
        val talkText = when (view.phase) {
            CarPhase.LISTENING -> "${view.status} · tocca per chiudere la frase"
            CarPhase.THINKING, CarPhase.SPEAKING -> "${view.status} · tocca per interrompere"
            else -> view.status
        }
        val answer = view.answer.ifBlank { if (view.heard.isNotBlank()) "«${view.heard}»" else "—" }
        val items = ItemList.Builder()
            .addItem(Row.Builder().setTitle("Parla con ERI").addText(talkText).setOnClickListener { onTalk() }.build())
            .addItem(Row.Builder().setTitle("Risposta di ERI").addText(answer).build())
            .addItem(Row.Builder().setTitle("Portami a casa").setOnClickListener { goHome() }.build())
            .addItem(Row.Builder().setTitle("Musica").addText("Play / pausa").setOnClickListener { music() }.build())
            .addItem(Row.Builder().setTitle("Leggi i messaggi").setOnClickListener { voice.sendText("Leggimi i messaggi nuovi, in breve") }.build())
            .build()
        return ListTemplate.Builder()
            .setTitle("ERI")
            .setHeaderAction(Action.APP_ICON)
            .setSingleList(items)
            .setActionStrip(
                ActionStrip.Builder()
                    .addAction(Action.Builder().setTitle("Stop").setOnClickListener { voice.session.interrupt() }.build())
                    .build(),
            )
            .build()
    }

    private fun onTalk() {
        if (view.micAvailable) {
            voice.talk()
            return
        }
        // Il permesso si concede sul telefono (l'auto mostra «continua sul telefono»).
        carContext.requestPermissions(listOf(Manifest.permission.RECORD_AUDIO)) { granted, _ ->
            voice.refreshPermission()
            if (Manifest.permission.RECORD_AUDIO in granted) voice.talk()
            else CarToast.makeText(carContext, "Serve il microfono: concedilo sul telefono", CarToast.LENGTH_LONG).show()
        }
    }

    private fun goHome() {
        voice.runLocal(PhoneTools.NAVIGATE.name, buildJsonObject { put("destination", "casa") }) { ok, err ->
            if (!ok) CarToast.makeText(carContext, CarDisplay.shorten(err ?: "Navigazione non avviata", 80), CarToast.LENGTH_LONG).show()
        }
    }

    private fun music() {
        voice.runLocal(PhoneTools.MEDIA_CONTROL.name, buildJsonObject { put("action", "toggle") }) { ok, err ->
            if (!ok) CarToast.makeText(carContext, CarDisplay.shorten(err ?: "Musica non disponibile", 80), CarToast.LENGTH_SHORT).show()
        }
    }
}

/**
 * P6: la conferma di un'azione rischiosa (SMS, chiamata) sull'auto. La domanda
 * è anche DETTA ad alta voce ([CarVoiceConfirmer]): i pulsanti Sì/No sono
 * l'alternativa, non il percorso principale. Il testo dell'SMS non si
 * corregge qui (niente tastiera alla guida): si dice «no» e lo si ridetta.
 * «Indietro» vale «No».
 */
class CarConfirmScreen(
    carContext: CarContext,
    val action: DeviceAction,
    private val onAnswer: (Boolean) -> Unit,
) : Screen(carContext) {
    private var answered = false

    init {
        carContext.onBackPressedDispatcher.addCallback(this, object : OnBackPressedCallback(true) {
            override fun handleOnBackPressed() = answer(false)
        })
    }

    fun answer(ok: Boolean) {
        if (answered) return
        answered = true
        onAnswer(ok)
    }

    override fun onGetTemplate(): Template =
        MessageTemplate.Builder(CarDisplay.confirmQuestion(action, maxText = 100))
            .setTitle("Conferma")
            .setHeaderAction(Action.APP_ICON)
            .addAction(Action.Builder().setTitle("Sì").setOnClickListener { answer(true) }.build())
            .addAction(Action.Builder().setTitle("No").setOnClickListener { answer(false) }.build())
            .build()
}
