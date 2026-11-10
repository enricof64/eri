package io.github.enricof64.eri.messaggi.ui

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import io.github.enricof64.eri.messaggi.MessaggiContainer
import io.github.enricof64.eri.messaggi.data.MatrixApiException
import io.github.enricof64.eri.messaggi.domain.ChatCategory
import io.github.enricof64.eri.messaggi.domain.ChatRoom
import io.github.enricof64.eri.messaggi.domain.LaunchTarget
import io.github.enricof64.eri.messaggi.push.MessaggiPushManager
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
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
}
