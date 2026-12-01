// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui.mailcard

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.compositionLocalOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.runtime.mutableStateMapOf
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.shared.mail.MailCardApi
import io.github.enricof64.eri.shared.mail.MailCardRef

/** What a slot in a message shows for one card id. */
sealed interface MailCardSlot {
    data object Loading : MailCardSlot
    data class Ready(val controller: MailCardController) : MailCardSlot
    data class Failed(val message: String) : MailCardSlot
}

/**
 * One controller per card id for a whole chat (SPEC §263): the person's edits, the undo history and the
 * window's polling survive the list scrolling the message off screen and the reload that follows `done`
 * (the same reason the web keeps one controller per id). It lives in the chat's ViewModel / controller,
 * never in a `remember` inside a list item. The ref carries only the id and the nonce, so the first `GET`
 * decides the slot: Loading, then Ready or Failed (with a retry).
 */
class MailCardRegistry(
    private val api: suspend () -> MailCardApi,
    private val now: () -> Long,
    val strings: MailCardStrings,
) {
    private val slots = mutableStateMapOf<String, MailCardSlot>()

    fun slot(id: String): MailCardSlot? = slots[id]

    /** Loads the card once; a Failed slot is retried by calling this again. */
    suspend fun ensure(ref: MailCardRef) {
        if (!ref.valid) return
        val cur = slots[ref.id]
        if (cur is MailCardSlot.Ready || cur is MailCardSlot.Loading) return
        slots[ref.id] = MailCardSlot.Loading
        slots[ref.id] = try {
            val a = api()
            MailCardSlot.Ready(MailCardController(MailCardState(a.get(ref.id), ref.nonce), a, now, strings::errorOf))
        } catch (e: kotlinx.coroutines.CancellationException) {
            slots.remove(ref.id); throw e
        } catch (e: Throwable) {
            MailCardSlot.Failed(strings.errorOf(e))
        }
    }

    /** Forget everything (sign-out, profile switch): edits are never carried to another person. */
    fun clear() = slots.clear()
}

/** The chat screen provides its registry here; a screen that does not draw the card provides none. */
val LocalMailCards = compositionLocalOf<MailCardRegistry?> { null }

/** The card of a message, or nothing when the host has no registry or the ref is malformed. */
@Composable
fun MailCardSlotView(ref: MailCardRef, modifier: Modifier = Modifier) {
    val reg = LocalMailCards.current ?: return
    if (!ref.valid) return
    LaunchedEffect(ref.id) { reg.ensure(ref) }
    when (val s = reg.slot(ref.id)) {
        is MailCardSlot.Ready -> MailCardPanel(s.controller, reg.strings, nowMs = { kotlin.time.Clock.System.now().toEpochMilliseconds() }, modifier = modifier)
        is MailCardSlot.Failed -> Surface(modifier.fillMaxWidth(), shape = MaterialTheme.shapes.large, tonalElevation = 1.dp) {
            Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Text(reg.strings.title, style = MaterialTheme.typography.labelLarge, color = MaterialTheme.colorScheme.primary)
                Text(s.message, color = MaterialTheme.colorScheme.error)
                // retry: the slot is Failed, so the next ensure() loads again
                var retry by remember { mutableStateOf(0) }
                LaunchedEffect(retry) { if (retry > 0) reg.ensure(ref) }
                OutlinedButton({ retry++ }) { Text(reg.strings.retry) }
            }
        }
        else -> Surface(modifier.fillMaxWidth(), shape = MaterialTheme.shapes.large, tonalElevation = 1.dp) {
            Text(reg.strings.loading, Modifier.padding(16.dp), style = MaterialTheme.typography.bodyMedium)
        }
    }
}
