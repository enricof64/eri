package io.github.enricof64.eri.messaggi.ui

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import io.github.enricof64.eri.messaggi.MessaggiContainer
import io.github.enricof64.eri.messaggi.data.MatrixApiException
import io.github.enricof64.eri.messaggi.data.StartChatResult
import io.github.enricof64.eri.messaggi.domain.ChatCategory
import io.github.enricof64.eri.messaggi.domain.ChatRoom
import io.github.enricof64.eri.messaggi.domain.MessagingAccount
import io.github.enricof64.eri.messaggi.push.MessaggiPushManager
import io.github.enricof64.eri.shared.calls.PhoneNumbers
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch

data class LoginUi(val loading: Boolean = false, val error: String? = null)

/** State of the "new chat" flow (P3 punch list point 2): pick an account, type an identifier,
 * send, wait for the bridge bot's reply. [error] doubles as a non-fatal informational slot too
 * (e.g. "no reply yet, the chat will show up on its own") — there is no separate state for that,
 * the dialog just stays open with that text instead of auto-closing. */
data class NewChatUi(val sending: Boolean = false, val error: String? = null)

/** Auth + the unified chat list; the sync loop itself lives in [MessaggiContainer.engine]
 * so it keeps running across configuration changes and is the single source of truth. */
class MessaggiViewModel(private val app: MessaggiContainer) : ViewModel() {
    val signInState = app.engine.signIn
    val rooms: StateFlow<List<ChatRoom>> = app.engine.rooms
    val categories: StateFlow<List<ChatCategory>> = app.engine.categories
    val accounts: StateFlow<List<MessagingAccount>> = app.engine.accounts
    val syncError = app.engine.syncError
    val hasSyncedOnce: StateFlow<Boolean> = app.engine.hasSyncedOnce

    private val _login = MutableStateFlow(LoginUi())
    val login: StateFlow<LoginUi> = _login.asStateFlow()

    private val _newChat = MutableStateFlow(NewChatUi())
    val newChat: StateFlow<NewChatUi> = _newChat.asStateFlow()

    fun signIn(homeserverUrl: String, username: String, password: String) {
        if (_login.value.loading) return
        _login.value = LoginUi(loading = true)
        viewModelScope.launch {
            try {
                app.engine.login(homeserverUrl, username, password)
                app.engine.start()
                // Real push notifications (SPEC): a no-op without a UnifiedPush distributor
                // already saved on this phone — see MessaggiPushManager's doc.
                MessaggiPushManager.registerAll(app.appContext)
                _login.value = LoginUi()
            } catch (e: MatrixApiException) {
                _login.value = LoginUi(error = e.message)
            } catch (e: Exception) {
                _login.value = LoginUi(error = e.message)
            }
        }
    }

    fun signOut() {
        viewModelScope.launch {
            // Tells the homeserver first (still has a valid token), then logs out — see
            // MessaggiPushManager.forget's own doc on why the order matters.
            MessaggiPushManager.forget(app.appContext)
            app.engine.logout()
        }
    }

    /** [onOpened] is only called once the bridge bot's reply actually named a room — see
     * [StartChatResult.Opened]. On [StartChatResult.Message] or [StartChatResult.Timeout] the
     * dialog stays open showing why, instead of closing onto nothing. */
    fun startChat(account: MessagingAccount, rawIdentifier: String, onOpened: (roomId: String) -> Unit) {
        val managementRoomId = account.managementRoomId
        if (_newChat.value.sending || managementRoomId == null) return
        val identifier = normalizedInternationalNumber(rawIdentifier)
        if (identifier == null) {
            _newChat.value = NewChatUi(error = REQUIRE_COUNTRY_CODE_MESSAGE)
            return
        }
        _newChat.value = NewChatUi(sending = true)
        viewModelScope.launch {
            try {
                when (val result = app.engine.startChat(managementRoomId, account.loginId, identifier)) {
                    is StartChatResult.Opened -> {
                        _newChat.value = NewChatUi()
                        onOpened(result.roomId)
                    }
                    is StartChatResult.Message -> _newChat.value = NewChatUi(error = result.text)
                    StartChatResult.Timeout -> _newChat.value = NewChatUi(error = NO_REPLY_YET_MESSAGE)
                }
            } catch (e: Exception) {
                _newChat.value = NewChatUi(error = e.message)
            }
        }
    }

    /** Resets the whole "new chat" state, not just [NewChatUi.error] — dismissing the dialog
     * while a `startChat` poll is still in flight must not leave `sending == true` stuck for the
     * next time it is opened (the poll itself keeps running in the background regardless; if it
     * eventually finds a room, `onOpened` still fires and the chat still opens — dismissing the
     * dialog early does not cancel the request that was actually sent to WhatsApp/SMS). */
    fun dismissNewChat() {
        _newChat.value = NewChatUi()
    }

    /** Requires an explicit country code ("+39...", "0039...") rather than guessing one for a
     * bare national-format number: `start-chat` creates a REAL chat on Enrico's real WhatsApp —
     * never worth risking a wrong guess (e.g. defaulting a 10-digit "0..." number to France when
     * Enrico typed an Italian number without its prefix). `null` means "ask Enrico to retype it
     * with a country code", never a silent best-effort guess. */
    private fun normalizedInternationalNumber(raw: String): String? {
        val trimmed = raw.trim()
        if (trimmed.isEmpty()) return null
        val hasExplicitCountryCode = trimmed.startsWith("+") || trimmed.replace(" ", "").startsWith("00")
        if (!hasExplicitCountryCode) return null
        return PhoneNumbers.toE164(trimmed)
    }

    private companion object {
        const val REQUIRE_COUNTRY_CODE_MESSAGE = "Scrivi il numero in formato internazionale, es. +39..."
        const val NO_REPLY_YET_MESSAGE = "Nessuna risposta dal bridge per ora: la chat comparirà da sola quando sarà pronta."
    }

    fun resumeSync() = app.engine.start()
    fun pauseSync() = app.engine.stop()

    /** P3 feedback point 2: long-press a chat row to pin/unpin it. */
    fun togglePin(room: ChatRoom) {
        viewModelScope.launch { app.engine.setPinned(room.roomId, !room.pinned) }
    }
}
