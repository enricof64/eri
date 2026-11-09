package io.github.enricof64.eri.messaggi.ui

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import io.github.enricof64.eri.messaggi.MessaggiContainer
import io.github.enricof64.eri.messaggi.domain.ChatMessage
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharingStarted
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.flow.stateIn
import kotlinx.coroutines.launch

data class ConversationUi(val sending: Boolean = false, val loadingOlder: Boolean = false, val error: String? = null)

class ConversationViewModel(private val app: MessaggiContainer, private val roomId: String) : ViewModel() {
    val messages: StateFlow<List<ChatMessage>> =
        app.engine.messages
            .map { it[roomId] ?: emptyList() }
            .stateIn(viewModelScope, SharingStarted.WhileSubscribed(5_000), emptyList())

    private val _ui = MutableStateFlow(ConversationUi())
    val ui: StateFlow<ConversationUi> = _ui.asStateFlow()

    init {
        app.engine.markRead(roomId)
    }

    fun send(body: String) {
        val text = body.trim()
        if (text.isEmpty() || _ui.value.sending) return
        _ui.value = _ui.value.copy(sending = true, error = null)
        viewModelScope.launch {
            try {
                app.engine.send(roomId, text)
                _ui.value = _ui.value.copy(sending = false)
            } catch (e: Exception) {
                _ui.value = _ui.value.copy(sending = false, error = e.message)
            }
        }
    }

    fun loadOlder() {
        if (_ui.value.loadingOlder) return
        _ui.value = _ui.value.copy(loadingOlder = true)
        viewModelScope.launch {
            app.engine.loadOlder(roomId)
            _ui.value = _ui.value.copy(loadingOlder = false)
        }
    }
}
