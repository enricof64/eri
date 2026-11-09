package io.github.enricof64.eri.messaggi.ui

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import io.github.enricof64.eri.messaggi.MessaggiContainer
import io.github.enricof64.eri.messaggi.data.MatrixApiException
import io.github.enricof64.eri.messaggi.domain.ChatRoom
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch

data class LoginUi(val loading: Boolean = false, val error: String? = null)

/** Auth + the unified chat list; the sync loop itself lives in [MessaggiContainer.engine]
 * so it keeps running across configuration changes and is the single source of truth. */
class MessaggiViewModel(private val app: MessaggiContainer) : ViewModel() {
    val signInState = app.engine.signIn
    val rooms: StateFlow<List<ChatRoom>> = app.engine.rooms
    val categories: StateFlow<List<String>> = app.engine.categories
    val syncError = app.engine.syncError
    val hasSyncedOnce: StateFlow<Boolean> = app.engine.hasSyncedOnce

    private val _login = MutableStateFlow(LoginUi())
    val login: StateFlow<LoginUi> = _login.asStateFlow()

    fun signIn(homeserverUrl: String, username: String, password: String) {
        if (_login.value.loading) return
        _login.value = LoginUi(loading = true)
        viewModelScope.launch {
            try {
                app.engine.login(homeserverUrl, username, password)
                app.engine.start()
                _login.value = LoginUi()
            } catch (e: MatrixApiException) {
                _login.value = LoginUi(error = e.message)
            } catch (e: Exception) {
                _login.value = LoginUi(error = e.message)
            }
        }
    }

    fun signOut() {
        viewModelScope.launch { app.engine.logout() }
    }

    fun resumeSync() = app.engine.start()
    fun pauseSync() = app.engine.stop()
}
