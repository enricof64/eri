package io.github.enricof64.eri.messaggi.ui

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import io.github.enricof64.eri.messaggi.MessaggiContainer
import io.github.enricof64.eri.messaggi.data.MatrixApiException
import io.github.enricof64.eri.messaggi.domain.ChatCategory
import io.github.enricof64.eri.messaggi.domain.ChatRoom
import io.github.enricof64.eri.messaggi.domain.LaunchTarget
import io.github.enricof64.eri.messaggi.domain.MuteDuration
import io.github.enricof64.eri.messaggi.push.MessaggiPushManager
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

data class LoginUi(val loading: Boolean = false, val error: String? = null)

/** Auth + the unified chat list; the sync loop itself lives in [MessaggiContainer.engine]
 * so it keeps running across configuration changes and is the single source of truth.
 *
 * "Nuovo messaggio" (Obj 1) and the router hand-off (Obj 3) now live in [ComposerViewModel] /
 * `MessaggiApp`'s own routing `LaunchedEffect` — this class only exposes the raw
 * [MessaggiContainer.pendingLaunch] signal and lets `MessaggiApp` clear it once acted on. */
class MessaggiViewModel(private val app: MessaggiContainer) : ViewModel() {
    val signInState = app.engine.signIn
    val rooms: StateFlow<List<ChatRoom>> = app.engine.rooms
    val categories: StateFlow<List<ChatCategory>> = app.engine.categories
    val syncError = app.engine.syncError
    val hasSyncedOnce: StateFlow<Boolean> = app.engine.hasSyncedOnce
    val pendingLaunch: StateFlow<LaunchTarget?> = app.pendingLaunch

    private val _login = MutableStateFlow(LoginUi())
    val login: StateFlow<LoginUi> = _login.asStateFlow()

    /** The "Sposta in Canali"/"Togli da Canali" manual override (feature request: "posso farlo
     * anche a mano io stesso dai settings della chat") — roomId -> override, read once from
     * [io.github.enricof64.eri.messaggi.data.RoomLocalPrefs] at construction (see
     * [io.github.enricof64.eri.messaggi.data.RoomLocalPrefs.allForceChannelOverrides]'s own doc on
     * why that scan happens exactly once) and kept in memory from then on, updated incrementally
     * by [setChannelOverride] — never re-scanned. */
    private val _channelOverrides = MutableStateFlow(app.roomPrefs.allForceChannelOverrides())
    val channelOverrides: StateFlow<Map<String, Boolean>> = _channelOverrides.asStateFlow()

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

    /** Roadmap item 4 ("Collega ERI" row in [SettingsScreen]): unlinks the ERI/brain-assist
     * profile — SEPARATE from [signOut] above, which only ever touches the Matrix session.
     * `app-phone`'s own Impostazioni has no equivalent row at all (connect-only); added here
     * because the task explicitly asks for a disconnect action and it is one call into
     * [io.github.enricof64.eri.shared.profile.ProfileStore.remove], already exercised by every
     * other app's "cambia profilo"/"rimuovi profilo" flow — not a new mechanism. */
    fun disconnectEri() {
        val id = app.profiles.state.value.active?.id ?: return
        viewModelScope.launch { app.profiles.remove(id) }
    }

    /** Clears the one-shot router target once `MessaggiApp`'s routing effect has acted on it
     * (opened a room, or opened the composer pre-filled) — see [LaunchTarget]'s doc. */
    fun clearPendingLaunch() {
        app.pendingLaunch.value = null
    }

    fun resumeSync() = app.engine.start()
    fun pauseSync() = app.engine.stop()

    /** P3 feedback point 2: long-press a chat row to pin/unpin it. */
    fun togglePin(room: ChatRoom) {
        viewModelScope.launch { app.engine.setPinned(room.roomId, !room.pinned) }
    }

    /** Swipe-actions "Archivia"/"Dearchivia" (feature request: "metterla in archivio"). */
    fun toggleArchive(room: ChatRoom) {
        viewModelScope.launch { app.engine.setArchived(room.roomId, !room.archived) }
    }

    /** Swipe-actions "Silenzia" (feature request: "per sempre, o per tipo 8 ore, 1 giorno, 1
     * settimana") — see [MatrixSyncEngine.setMuted]'s own doc. */
    fun muteRoom(room: ChatRoom, duration: MuteDuration) {
        viewModelScope.launch { app.engine.setMuted(room.roomId, duration) }
    }

    /** Swipe-actions "Silenzia" toggle's off state — lifts whichever mute (forever or still-timed)
     * is currently active. */
    fun unmuteRoom(room: ChatRoom) {
        viewModelScope.launch { app.engine.setMuted(room.roomId, null) }
    }

    /** Swipe-RIGHT action (feature request: "come su whatsapp... rimettere la chat come da
     * leggere") — forces [ChatRoom.manuallyMarkedUnread] on via the `m.marked_unread` account-data
     * event. The row's own toggle also calls this with `false` ("Segna come letto") when the room
     * is already showing unread — see [MessaggiViewModel.markRead]'s own doc on why that path
     * reuses the real mark-as-read flow instead of this one directly. */
    fun markRoomUnread(room: ChatRoom) {
        viewModelScope.launch { app.engine.setManuallyUnread(room.roomId, true) }
    }

    /** The "Segna come letto" half of the same swipe-right toggle, for a room ALREADY showing
     * unread (really, manually, or both) — reuses [io.github.enricof64.eri.messaggi.data.MatrixSyncEngine.markRead]
     * (the exact same "I've opened this and read it" flow [ConversationViewModel] fires on open:
     * a real read receipt AND clearing `m.marked_unread`), rather than a second, narrower local
     * flip here that would only ever touch the manual flag and leave a genuinely unread chat's
     * real count untouched. */
    fun markRead(room: ChatRoom) {
        app.engine.markRead(room.roomId)
    }

    /** Swipe-actions "Sposta in Canali"/"Togli da Canali" manual override — purely local, see
     * [channelOverrides]'s own doc; `null` clears back to the automatic power-level detection. */
    fun setChannelOverride(room: ChatRoom, override: Boolean?) {
        app.roomPrefs.setForceChannelFor(room.roomId, override)
        _channelOverrides.update { current -> if (override == null) current - room.roomId else current + (room.roomId to override) }
    }
}
