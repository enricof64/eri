// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui.secretcard

import androidx.compose.runtime.compositionLocalOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateMapOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import io.github.enricof64.eri.shared.secretcard.SecretCardApi
import io.github.enricof64.eri.shared.secretcard.SecretCardDto
import io.github.enricof64.eri.shared.secretcard.SecretCardWire
import io.github.enricof64.eri.shared.secretcard.SecretSaveRequest
import kotlinx.coroutines.CancellationException

/*
 * The secure setup card on a phone (brain-assist SPEC §838). The model asks for a card; the person types the key HERE and the app posts it to
 * `/v1/secret-cards/{id}/save`, a route outside the agent loop. What a value touches on the way: the field's own text (the
 * controller's [SecretCardForm], never a saved-instance-state bundle), the one request body, nothing else — not a log, not a
 * notification, not the conversation. The next turn carries only the card's id; the server writes the note from the card row.
 */

/** Keeps the screen out of screenshots and the recents thumbnail while a card is open (Android: FLAG_SECURE; a host that cannot says nothing). */
interface SecureScreen {
    fun acquire()
    fun release()
}

val LocalSecureScreen = compositionLocalOf<SecureScreen?> { null }

/** The chat screen provides its registry here; a screen that does not draw the card provides none. */
val LocalSecretCards = compositionLocalOf<SecretCardRegistry?> { null }

/** What a message's card slot shows. */
sealed interface SecretCardSlot {
    data object Loading : SecretCardSlot
    data class Ready(val controller: SecretCardController) : SecretCardSlot
    data object Failed : SecretCardSlot
}

/** One card: the server's view, the person's typing and the two buttons. Plain state holders, tested without Compose. */
class SecretCardController(
    val wire: SecretCardWire,
    initial: SecretCardDto,
    private val api: SecretCardApi,
    private val finished: (SecretCardWire) -> Unit,
) {
    private val ref: SecretCardRef = SecretCardRef.of(wire.id, wire.nonce) ?: throw IllegalArgumentException("malformed card reference")

    var view by mutableStateOf(initial.toView(ref)); private set

    /** The finished share link (SPEC §863), handed out once: kept here so a recomposition does not lose it. */
    var reveal by mutableStateOf(initial.reveal); private set
    var busy by mutableStateOf(false); private set

    /** The request did not reach the server or was refused: nothing was saved, the person may type again. */
    var failed by mutableStateOf(false); private set
    private var tick by mutableIntStateOf(0)
    private var form = SecretCardForm(view)
    private var told = false

    /** What a field shows. Reading it in a composable subscribes to typing. */
    fun value(key: String): String { touch(); return form.get(key) }

    fun type(key: String, text: String) { form.set(key, text); tick++ }

    val canSave: Boolean get() { touch(); return !busy && form.canSave }

    /** Reading the counter in a composable subscribes it to typing. */
    private fun touch(): Int = tick

    suspend fun save() {
        if (!canSave) return
        busy = true; failed = false
        val plain = form.plainValues()
        val body = form.toBody()                    // wipes every value held here
        try {
            apply(api.save(view.ref.id, SecretSaveRequest(body.nonce, body.values)), plain)
            tellIfFinal()
        } catch (e: CancellationException) {
            throw e
        } catch (e: Throwable) {
            failed = true
            restore(plain)
        } finally {
            busy = false
        }
    }

    suspend fun cancel() {
        if (busy || view.phase.isFinal) return
        busy = true; failed = false
        try {
            apply(api.cancel(view.ref.id, view.ref.nonce), emptyMap())
            tellIfFinal()
        } catch (e: CancellationException) {
            throw e
        } catch (e: Throwable) {
            failed = true
        } finally {
            busy = false
        }
    }

    /** Called when the card leaves the screen: no typed value outlives it. */
    fun wipe() { form.wipe(); tick++ }

    private fun apply(d: SecretCardDto, plain: Map<String, String>) {
        view = d.toView(ref)
        reveal = d.reveal ?: reveal
        form = SecretCardForm(view)
        restore(plain)
        tick++
    }

    private fun restore(plain: Map<String, String>) {
        if (view.phase != SecretCardPhase.OPEN) return
        for ((k, v) in plain) form.set(k, v)
        tick++
    }

    /** One follow-up turn per card, and only for what the person did here (a card found already final asks for none). */
    private fun tellIfFinal() {
        if (told || !view.phase.isFinal || wire.kind == SecretCardWire.KIND_SHARE_RESULT) return
        told = true
        finished(wire)
    }
}

/** One controller per card id for a whole chat, so typing survives a recomposition; never kept across a sign-out. */
class SecretCardRegistry(private val api: suspend () -> SecretCardApi) {
    private val slots = mutableStateMapOf<String, SecretCardSlot>()

    /** Set by the host once the conversation exists: the turn that follows a finished card. */
    var onFinished: (SecretCardWire) -> Unit = {}

    fun slot(id: String): SecretCardSlot? = slots[id]

    /** Loads the card once; a Failed slot is retried by calling this again. */
    suspend fun ensure(wire: SecretCardWire) {
        if (!wire.valid || !wire.drawable) return
        val cur = slots[wire.id]
        if (cur is SecretCardSlot.Ready || cur is SecretCardSlot.Loading) return
        slots[wire.id] = SecretCardSlot.Loading
        slots[wire.id] = try {
            val a = api()
            SecretCardSlot.Ready(SecretCardController(wire, a.get(wire.id), a) { w -> onFinished(w) })
        } catch (e: CancellationException) {
            slots.remove(wire.id); throw e
        } catch (e: Throwable) {
            SecretCardSlot.Failed
        }
    }

    /** Forget everything (sign-out, profile switch): nothing typed is carried to another person. */
    fun clear() {
        slots.values.forEach { (it as? SecretCardSlot.Ready)?.controller?.wipe() }
        slots.clear()
    }
}
