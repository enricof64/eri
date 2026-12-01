// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.ui

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import io.github.enricof64.eri.messaggi.MessaggiContainer
import io.github.enricof64.eri.messaggi.data.NativeSmsSender
import io.github.enricof64.eri.messaggi.domain.ChatMessage
import io.github.enricof64.eri.messaggi.domain.ComposerChannel
import io.github.enricof64.eri.messaggi.domain.PendingSms
import io.github.enricof64.eri.messaggi.domain.RoomMatcher
import io.github.enricof64.eri.shared.calls.PhoneNumbers
import kotlinx.coroutines.flow.SharingStarted
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.flow.stateIn

/**
 * Obj 2's "the destination is a new number" case: a native SMS was (or is about to be) sent to a
 * number with no Matrix room at all yet — `mautrix-gmessages` only creates one once it notices
 * the traffic itself, which this app has no way to trigger directly. This screen shows the
 * local-only [PendingSms] bubble(s) and keeps watching the normal, already-running sync loop
 * (see [io.github.enricof64.eri.messaggi.data.MatrixSyncEngine]: no extra polling of its own) for
 * a portal that matches [number] to appear, so `MessaggiApp` can swap over to the real
 * [ConversationHost] the moment one does. Cancelled for free when the screen is left
 * (`viewModelScope` dies with it) — no manual timeout needed.
 *
 * Whether that newly-created room's ghost actually carries [number] itself (as opposed to a
 * saved contact name) for [RoomMatcher] to recognize is the live homeserver's own call, not
 * this class's — see [RoomMatcher]'s doc and the module README for what was verified in
 * Postgres: likely for a genuinely new number (nothing saved anywhere yet to show instead), far
 * from guaranteed for one that already has a name somewhere Google Messages reads from.
 */
class PendingComposeViewModel(
    private val app: MessaggiContainer,
    private val number: String,
    private val channel: ComposerChannel.NativeSms,
) : ViewModel() {
    private val matchKey: String = PhoneNumbers.matchKey(number) ?: number

    /** This lane carries plain text only today (see this class's own doc) so nothing here ever
     * actually plays a voice note — but [ConversationScreen] takes an [AudioPlaybackController]
     * unconditionally (see [ConversationViewModel.audioController]'s own doc on why that moved
     * out of a plain `remember`), so this screen needs one too, built and released the same
     * config-change-safe way. */
    val audioController = AudioPlaybackController(viewModelScope, app.appContext)

    override fun onCleared() {
        audioController.release()
    }

    val messages: StateFlow<List<ChatMessage>> = app.pendingSms.byKey
        .map { byKey -> byKey[matchKey].orEmpty().sortedBy { it.timestampMillis }.map { it.toChatMessage(MY_SMS_SENDER_NAME) } }
        .stateIn(viewModelScope, SharingStarted.WhileSubscribed(5_000), emptyList())

    /** Non-null once a room matching [number] shows up in the live chat list. */
    val foundRoomId: StateFlow<String?> = app.engine.rooms
        .map { rooms -> RoomMatcher.findExisting(rooms, number)?.roomId }
        .stateIn(viewModelScope, SharingStarted.WhileSubscribed(5_000), null)

    fun send(body: String) {
        val text = body.trim()
        if (text.isEmpty()) return
        val e164 = PhoneNumbers.toE164(number) ?: number
        val localId = app.pendingSms.add(matchKey, text)
        NativeSmsSender.send(app.appContext, channel.subscriptionId, e164, text) { success ->
            app.pendingSms.updateState(matchKey, localId, if (success) PendingSms.State.SENT else PendingSms.State.FAILED)
        }
    }

    private companion object {
        const val MY_SMS_SENDER_NAME = "Tu"
    }
}
