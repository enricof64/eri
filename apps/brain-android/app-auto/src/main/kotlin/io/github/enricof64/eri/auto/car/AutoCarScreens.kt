// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.auto.car

import io.github.enricof64.eri.shared.profile.assistantSentenceName
import io.github.enricof64.eri.shared.profile.assistantName
import io.github.enricof64.eri.auto.autoContainer
import android.Manifest
import androidx.activity.OnBackPressedCallback
import androidx.car.app.CarContext
import androidx.car.app.CarToast
import androidx.car.app.Screen
import androidx.car.app.model.Action
import androidx.car.app.model.ActionStrip
import androidx.car.app.model.CarIcon
import androidx.car.app.model.MessageTemplate
import androidx.car.app.model.Pane
import androidx.car.app.model.PaneTemplate
import androidx.car.app.model.Row
import androidx.car.app.model.Template
import androidx.car.app.versioning.CarAppApiLevels
import androidx.core.graphics.drawable.IconCompat
import androidx.lifecycle.lifecycleScope
import io.github.enricof64.eri.auto.R
import io.github.enricof64.eri.shared.assist.car.CarCallView
import io.github.enricof64.eri.shared.assist.car.CarDisplay
import io.github.enricof64.eri.shared.assist.car.CarOrb
import io.github.enricof64.eri.shared.model.ApprovalCard
import io.github.enricof64.eri.shared.model.DeviceAction
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch

/**
 * SPEC §170: ERI Auto's car screen. A [PaneTemplate] (standard template, any
 * category, no navigation surface: Google Maps keeps running beside it):
 * - the ERI orb v2 big on the side ([Pane.Builder.setImage], car API ≥ 4), one
 *   pre-rendered image per state (`res/drawable-nodpi/car_orb_*.png`, drawn by
 *   `tools/render_car_orbs.py` with the recipe of the phone's EriOrb);
 * - two rows with FIXED titles («ERI», «Ultimo scambio») and changing texts:
 *   for a PaneTemplate a new template is a free refresh as long as the title,
 *   the number of rows and their titles stay the same, so state changes never
 *   use up the host's five-step budget;
 * - the primary action «Parla con ERI» (start / interrupt / listen again) and «Fine»;
 * - SPEC §183: «Scorciatoie» in the action strip ([CarQuickScreen]: «Portami a
 *   casa», «Musica», «Leggi i messaggi»): pane rows cannot be tapped and the
 *   pane's two actions are the call's, so the quick rows are one step away.
 * The image itself is not tappable: Car App templates have no clickable images.
 */
class AutoCarScreen(carContext: CarContext, private val call: AutoCarCall) : Screen(carContext) {
    private var view: CarCallView = call.view.value

    init {
        lifecycleScope.launch {
            // the host rate-limits refreshes anyway: at most ~3 a second
            call.view.collect {
                if (it != view) {
                    view = it
                    invalidate()
                }
                delay(300)
            }
        }
    }

    override fun onGetTemplate(): Template {
        val pane = Pane.Builder()
            .addRow(Row.Builder().setTitle(carContext.autoContainer.profiles.assistantName()).addText(view.status).build())
            .addRow(Row.Builder().setTitle(carContext.getString(R.string.car_last_exchange)).addText(view.lastExchange.ifBlank { "—" }).build())
            .addAction(
                Action.Builder().setTitle(carContext.getString(R.string.car_talk, carContext.autoContainer.profiles.assistantSentenceName())).setFlags(Action.FLAG_PRIMARY)
                    .setOnClickListener { onTalk() }.build(),
            )
            .addAction(Action.Builder().setTitle(carContext.getString(R.string.car_end)).setOnClickListener { call.end() }.build())
            .apply { if (carContext.carAppApiLevel >= CarAppApiLevels.LEVEL_4) setImage(orbIcon(view.orb)) }
            .build()
        return PaneTemplate.Builder(pane)
            .setTitle(carContext.getString(R.string.app_name))
            .setHeaderAction(Action.APP_ICON)
            // ACTIONS_CONSTRAINTS_SIMPLE: at most 2 actions, one with a title (car API 1)
            .setActionStrip(
                ActionStrip.Builder()
                    .addAction(
                        Action.Builder().setTitle(carContext.getString(R.string.car_quick_title))
                            .setOnClickListener { screenManager.push(CarQuickScreen(carContext, call)) }.build(),
                    )
                    .build(),
            )
            .build()
    }

    private fun orbIcon(orb: CarOrb): CarIcon {
        val res = when (orb) {
            CarOrb.IDLE -> R.drawable.car_orb_idle
            CarOrb.LISTENING -> R.drawable.car_orb_listening
            CarOrb.THINKING -> R.drawable.car_orb_thinking
            CarOrb.SPEAKING -> R.drawable.car_orb_speaking
            CarOrb.ERROR -> R.drawable.car_orb_error
        }
        return CarIcon.Builder(IconCompat.createWithResource(carContext, res)).build()
    }

    private fun onTalk() {
        if (!view.needsMic) {
            call.tap()
            return
        }
        // The permission is granted on the phone (the car says «continue on the phone»).
        carContext.requestPermissions(listOf(Manifest.permission.RECORD_AUDIO)) { granted, _ ->
            call.refreshPermission()
            if (Manifest.permission.RECORD_AUDIO in granted) call.tap()
            else CarToast.makeText(carContext, carContext.getString(R.string.car_mic_needed), CarToast.LENGTH_LONG).show()
        }
    }
}

/**
 * SPEC §170: an approval ERI asks for during the car call (SPEC §26). The
 * question is also SPOKEN and a spoken «sì»/«no» answers it
 * ([io.github.enricof64.eri.assist.car.CarVoiceConfirmer], the P6 rules: when
 * in doubt, nothing runs); «Approva»/«Nega» are the alternative. «Indietro» = «Nega».
 */
class CarApprovalScreen(
    carContext: CarContext,
    val card: ApprovalCard,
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
        MessageTemplate.Builder(CarDisplay.shorten(approvalText(card, carContext.getString(R.string.car_approval_fallback, carContext.autoContainer.profiles.assistantSentenceName())), 120))
            .setTitle(carContext.getString(R.string.car_confirm_title))
            .setHeaderAction(Action.APP_ICON)
            .addAction(Action.Builder().setTitle(carContext.getString(R.string.car_approve)).setFlags(Action.FLAG_PRIMARY).setOnClickListener { answer(true) }.build())
            .addAction(Action.Builder().setTitle(carContext.getString(R.string.car_deny)).setOnClickListener { answer(false) }.build())
            .build()

    companion object {
        /** What ERI wants to do, in one sentence: the card's title, else its text. */
        fun approvalText(card: ApprovalCard, fallback: String): String =
            card.title.ifBlank { card.text }.ifBlank { card.summary.orEmpty() }.ifBlank { fallback }
    }
}

/**
 * SPEC §172: a phone action of the car call that needs a yes first (an SMS, a
 * call, a calendar event). The question is SPOKEN by the session
 * («Mando a Anna: arrivo tra 10 minuti. Confermi?») and a spoken «sì»/«no»
 * answers it; these buttons are the alternative. Short text only: Android
 * Auto trims it further while driving. «Indietro» = «Annulla».
 */
class CarConfirmScreen(
    carContext: CarContext,
    action: DeviceAction,
    private val onAnswer: (Boolean) -> Unit,
) : Screen(carContext) {
    var action: DeviceAction = action
        private set
    private var answered = false

    init {
        carContext.onBackPressedDispatcher.addCallback(this, object : OnBackPressedCallback(true) {
            override fun handleOnBackPressed() = answer(false)
        })
    }

    /** The text was changed by voice («cambia il testo in …»): same screen, new question. */
    fun update(a: DeviceAction) {
        action = a
        invalidate()
    }

    private fun answer(ok: Boolean) {
        if (answered) return
        answered = true
        onAnswer(ok)
    }

    override fun onGetTemplate(): Template =
        MessageTemplate.Builder(CarDisplay.shorten(CarDisplay.confirmQuestion(action), 120))
            .setTitle(carContext.getString(R.string.car_confirm_title))
            .setHeaderAction(Action.APP_ICON)
            .addAction(Action.Builder().setTitle(carContext.getString(R.string.car_confirm)).setFlags(Action.FLAG_PRIMARY).setOnClickListener { answer(true) }.build())
            .addAction(Action.Builder().setTitle(carContext.getString(R.string.car_cancel)).setOnClickListener { answer(false) }.build())
            .build()
}
