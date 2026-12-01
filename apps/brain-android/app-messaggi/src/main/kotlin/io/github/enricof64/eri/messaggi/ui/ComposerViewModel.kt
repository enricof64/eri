// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.ui

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import io.github.enricof64.eri.messaggi.MessaggiContainer
import io.github.enricof64.eri.messaggi.data.MatrixApiException
import io.github.enricof64.eri.messaggi.data.NativeSmsSims
import io.github.enricof64.eri.messaggi.data.StartChatResult
import io.github.enricof64.eri.messaggi.domain.ChatCategory
import io.github.enricof64.eri.messaggi.domain.ComposerChannel
import io.github.enricof64.eri.messaggi.domain.ComposerContact
import io.github.enricof64.eri.messaggi.domain.RoomMatcher
import io.github.enricof64.eri.shared.calls.PhoneNumbers
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/** Where [ComposerViewModel.confirm] landed. */
sealed interface ComposerResult {
    data class OpenRoom(val roomId: String) : ComposerResult
    /** Obj 2's native-SMS lane — [wasNewNumber] is whether *no* room existed for this number at
     * the moment the owner confirmed (decides whether the destination screen auto-opens a room that
     * appears later, see `PendingComposeHost`'s doc: a number that already had a room is left
     * alone on its own native-SMS lane even if one is found, since that lane was chosen on
     * purpose to bypass the bridge). */
    data class PendingCompose(val number: String, val channel: ComposerChannel.NativeSms, val wasNewNumber: Boolean) : ComposerResult
}

data class ComposerUi(
    val query: String = "",
    val channels: List<ComposerChannel> = emptyList(),
    val selectedChannelId: String? = null,
    val contacts: List<ComposerContact> = emptyList(),
    val sending: Boolean = false,
    val status: String? = null,
    /** Restyle stage 4 addition: the UNFILTERED category list, needed only so the "INVIA CON"
     * grid can reuse [messagingAppIndexForCategory]/[shortChipLabel] (stage 1/2's own account
     * badge + short-label logic) instead of re-deriving a parallel version of either — see
     * [ComposerScreen]'s own doc. No existing consumer of [ComposerUi] read this before this
     * stage; adding it does not change [confirm]/[resolvedNumberFor] or anything else below. */
    val categories: List<ChatCategory> = emptyList(),
)

/**
 * "Nuovo messaggio" (Obj 1), Google-Messages-style: a live-filtered address-book search ("A:")
 * plus a "Con:" channel chip, replacing the old radio-button [NewChatDialog]/`NewChatSheet`.
 *
 * [prefillNumber]/[autoConfirm] cover Obj 3's one-shot router hand-off (`compose_number` with no
 * local room match): the screen opens already showing that number, and — once [channels] has
 * loaded — [confirm] fires automatically exactly once for it, on whatever [ComposerPrefs] last
 * remembered as the default BRIDGE channel (never the native-SMS lane: a router hand-off from
 * `app-phone` is a judgment call about *which bridge*, see this class's own [defaultBridgeChannel],
 * not about bypassing one on purpose — only an explicit tap on the native-SMS chip ever does
 * that). Guarded by [autoConfirmed] so recomposition/config changes can never resend it.
 */
class ComposerViewModel(
    private val app: MessaggiContainer,
    private val prefillNumber: String? = null,
    private val autoConfirm: Boolean = false,
) : ViewModel() {
    private val _ui = MutableStateFlow(ComposerUi(query = prefillNumber.orEmpty()))
    val ui: StateFlow<ComposerUi> = _ui.asStateFlow()

    private var autoConfirmed = false

    init {
        viewModelScope.launch {
            // Contacts/SIMs are loaded once (an address book or an inserted SIM does not change
            // mid-session often enough to justify re-reading them, same reasoning as
            // `AndroidContactNameResolver`'s own cache) — but [app.engine.accounts] keeps being
            // collected for as long as this screen is open, not just read once at startup: a
            // bridge login that finishes signing in WHILE the composer is already open (verified
            // live as a real sequence on 2026-11-09: gmessages pairing mid-session) must make its
            // channel appear without the owner having to close and reopen "Nuovo messaggio".
            val contacts = withContext(Dispatchers.IO) { app.contactResolver.contactsSnapshot() }
            val nativeSms = withContext(Dispatchers.IO) { NativeSmsSims.channel(app.appContext) }
            // Restyle stage 4: [app.engine.categories] joins [app.engine.accounts] here only so
            // [ComposerUi.categories] stays in lockstep with [ComposerUi.channels] for the "INVIA
            // CON" grid's badge/short-label lookup — both flows already update together (the same
            // RoomAccumulator recompute), so this adds no new emission timing to reason about.
            combine(app.engine.accounts, app.engine.categories) { accounts, categories -> accounts to categories }
                .collect { (accounts, categories) ->
                    val channels = accounts.map { ComposerChannel.Bridge(it) } + listOfNotNull(nativeSms)
                    // Keep whatever the owner already picked if it is still offered; only fall back to
                    // the remembered default on the very first emission (nothing picked yet).
                    val currentlySelected = _ui.value.selectedChannelId
                    val lastId = app.composerPrefs.lastChannelId
                    val selected = channels.firstOrNull { it.id == currentlySelected }
                        ?: channels.firstOrNull { it.id == lastId }
                        ?: channels.firstOrNull()
                    _ui.value = _ui.value.copy(contacts = contacts, channels = channels, categories = categories, selectedChannelId = selected?.id)
                }
        }
    }

    fun setQuery(text: String) {
        _ui.value = _ui.value.copy(query = text, status = null)
    }

    fun selectChannel(channel: ComposerChannel) {
        app.composerPrefs.lastChannelId = channel.id
        _ui.value = _ui.value.copy(selectedChannelId = channel.id, status = null)
    }

    val filteredContacts: List<ComposerContact> get() {
        val q = _ui.value.query.trim()
        if (q.isEmpty()) return _ui.value.contacts
        return _ui.value.contacts.filter { it.name.contains(q, ignoreCase = true) || it.number.contains(q) }
    }

    /** `null` when [raw] is not phone-shaped at all — the "Invia a +…" row is then simply not
     * shown (same "never guess" rule the rest of this module follows). */
    fun resolvedNumberFor(raw: String): String? = PhoneNumbers.toE164(raw)

    /** [identifier] is either a contact's raw number (tapped row) or [ComposerUi.query] itself
     * (the "Invia a +…" row, or Enter on a bare number) — [resolvedNumberFor] is run on it either
     * way, so a contact stored in national format still gets the same no-silent-guess treatment
     * a manually typed number does. */
    fun confirm(identifier: String, onResult: (ComposerResult) -> Unit) {
        val channel = _ui.value.channels.firstOrNull { it.id == _ui.value.selectedChannelId }
        val number = resolvedNumberFor(identifier)
        if (channel == null || number == null || _ui.value.sending) {
            _ui.value = _ui.value.copy(status = if (number == null) REQUIRE_COUNTRY_CODE_MESSAGE else _ui.value.status)
            return
        }
        when (channel) {
            is ComposerChannel.Bridge -> confirmBridge(channel, number, onResult)
            is ComposerChannel.NativeSms -> confirmNativeSms(channel, number, onResult)
        }
    }

    private fun confirmBridge(channel: ComposerChannel.Bridge, number: String, onResult: (ComposerResult) -> Unit) {
        val managementRoomId = channel.account.managementRoomId
        if (managementRoomId == null) {
            _ui.value = _ui.value.copy(status = NO_MANAGEMENT_ROOM_MESSAGE)
            return
        }
        _ui.value = _ui.value.copy(sending = true, status = null)
        viewModelScope.launch {
            try {
                when (val result = app.engine.startChat(managementRoomId, channel.account.loginId, number)) {
                    is StartChatResult.Opened -> { _ui.value = _ui.value.copy(sending = false); onResult(ComposerResult.OpenRoom(result.roomId)) }
                    is StartChatResult.Message -> _ui.value = _ui.value.copy(sending = false, status = result.text)
                    StartChatResult.Timeout -> _ui.value = _ui.value.copy(sending = false, status = NO_REPLY_YET_MESSAGE)
                }
            } catch (e: MatrixApiException) {
                _ui.value = _ui.value.copy(sending = false, status = e.message)
            } catch (e: Exception) {
                _ui.value = _ui.value.copy(sending = false, status = e.message)
            }
        }
    }

    /** Never sends an SMS itself (see [ComposerResult.PendingCompose]'s doc): the destination
     * screen owns the actual first `send()`, so "confirm" always means the same thing (open a
     * destination) no matter which channel was picked. */
    private fun confirmNativeSms(channel: ComposerChannel.NativeSms, number: String, onResult: (ComposerResult) -> Unit) {
        val existing = RoomMatcher.findExisting(app.engine.rooms.value, number)
        onResult(ComposerResult.PendingCompose(number, channel, wasNewNumber = existing == null))
    }

    /** Obj 3's one-shot auto-send — call once [ComposerUi.channels] is non-empty (see the
     * composable's own `LaunchedEffect`). A no-op past the first call, and a no-op with nothing
     * to send to (no bridge channel ever loaded — e.g. neither bridge is signed in yet) or
     * nothing worth auto-sending to a *default* channel for (never picks the native-SMS lane,
     * see the class doc). */
    fun maybeAutoConfirm(onResult: (ComposerResult) -> Unit) {
        if (!autoConfirm || autoConfirmed) return
        val number = prefillNumber ?: return
        val channel = defaultBridgeChannel() ?: return
        autoConfirmed = true
        selectChannel(channel)
        confirm(number, onResult)
    }

    private fun defaultBridgeChannel(): ComposerChannel.Bridge? {
        val bridges = _ui.value.channels.filterIsInstance<ComposerChannel.Bridge>()
        val lastId = app.composerPrefs.lastChannelId
        return bridges.firstOrNull { it.id == lastId } ?: bridges.firstOrNull()
    }

    private companion object {
        const val REQUIRE_COUNTRY_CODE_MESSAGE = "Scrivi il numero in formato internazionale, es. +39..."
        const val NO_REPLY_YET_MESSAGE = "Nessuna risposta dal bridge per ora: la chat comparirà da sola quando sarà pronta."
        const val NO_MANAGEMENT_ROOM_MESSAGE = "Questo bridge non ha ancora una chat di gestione: accedi prima dal bridge."
    }
}
