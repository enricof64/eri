package io.github.enricof64.eri.phone.ui

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import io.github.enricof64.eri.phone.PhoneContainer
import io.github.enricof64.eri.phone.data.CallWatch
import io.github.enricof64.eri.phone.data.RoleGate
import io.github.enricof64.eri.phone.domain.SimPicker
import io.github.enricof64.eri.phone.domain.SimUi
import io.github.enricof64.eri.phone.domain.T9
import io.github.enricof64.eri.phone.domain.T9Hit
import kotlinx.coroutines.flow.collectLatest
import kotlinx.coroutines.flow.combine
import io.github.enricof64.eri.phone.data.PhoneCalls
import io.github.enricof64.eri.phone.domain.CaptureMode
import io.github.enricof64.eri.phone.domain.AfterCall
import io.github.enricof64.eri.phone.domain.CallChannel
import io.github.enricof64.eri.phone.domain.DialAction
import io.github.enricof64.eri.phone.domain.PhoneContact
import io.github.enricof64.eri.phone.domain.RecentCall
import io.github.enricof64.eri.shared.calls.PhoneNumbers
import io.github.enricof64.eri.shared.model.CallerInfo
import io.github.enricof64.eri.shared.model.MemoryAdd
import io.github.enricof64.eri.shared.model.TaskCreate
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.time.LocalDate

/** A call placed from here: when the app comes back, «dopo la chiamata» opens for it. */
data class PlacedCall(val number: String, val name: String?, val channel: CallChannel, val atMillis: Long)

data class PhoneUi(
    val contacts: List<PhoneContact> = emptyList(),
    val recents: List<RecentCall> = emptyList(),
    val loaded: Boolean = false,
    val connected: Boolean = false,
    /** Brain's card per match key (§189.5): fetched for the number on screen only. */
    val brain: Map<String, CallerInfo> = emptyMap(),
    val afterCall: PlacedCall? = null,
    val message: String? = null,
)

class PhoneViewModel(private val app: PhoneContainer) : ViewModel() {
    private val _ui = MutableStateFlow(PhoneUi())
    val ui: StateFlow<PhoneUi> = _ui.asStateFlow()
    val channels = app.channels.choices

    private var pending: PlacedCall? = null
    private val asked = HashSet<String>()

    val callState = app.callWatch.state
    val recorder = app.recorder
    /** The call placed from here that is (or was just) in progress: the live companion's subject. */
    private val _live = MutableStateFlow<PlacedCall?>(null)
    val live: StateFlow<PlacedCall?> = _live.asStateFlow()

    // Declared before init: Kotlin initialises properties in source order, and the
    // T9 combine() in init reads them (a later declaration is still null there).
    private val query = MutableStateFlow("")
    private val _index = MutableStateFlow<List<T9.Indexed>>(emptyList())
    private val _hits = MutableStateFlow<List<T9Hit>>(emptyList())
    val hits: StateFlow<List<T9Hit>> = _hits.asStateFlow()

    init {
        app.callWatch.start()
        app.recorder.refresh()
        viewModelScope.launch {
            var was = app.callWatch.state.value
            app.callWatch.state.collect { s ->
                if (s == CallWatch.State.OFFHOOK && was != CallWatch.State.OFFHOOK) pending?.let { _live.value = it }
                if (s == CallWatch.State.IDLE && was != CallWatch.State.IDLE) {
                    app.recorder.stop()
                    _live.value?.let { p -> pending = null; _live.value = null; _ui.update { it.copy(afterCall = p) } }
                }
                was = s
            }
        }
        viewModelScope.launch {
            app.messages.collect { m -> _ui.update { it.copy(message = m) } }
        }
        // T9 off the main thread: the index is built once per address book, each key press
        // only cancels the previous search and runs the new one on Default (SPEC §189.2)
        viewModelScope.launch {
            combine(query, _index) { q, ix -> q to ix }.collectLatest { (q, ix) ->
                val r = if (q.isEmpty()) emptyList() else withContext(Dispatchers.Default) { T9.search(q, ix) }
                _hits.value = r
            }
        }
    }

    /** The keypad's number changed: only a cheap state write on the main thread. */
    fun setQuery(number: String) { query.value = number }

    val sims = MutableStateFlow<List<SimUi>>(emptyList())
    val simChoices = app.sims.choices
    fun simFor(numbers: List<String>): String? = app.sims.simFor(numbers)
    fun setSim(numbers: List<String>, simId: String?) = app.sims.set(numbers, simId)

    val isDefault = MutableStateFlow(false)
    fun roleRequestIntent() = RoleGate.requestIntent(app.context)
    fun roleAvailable() = RoleGate.available(app.context)

    /** Deletes call-log rows; false = no WRITE_CALL_LOG (only the default dialer can get it on a sideloaded app). */
    fun deleteCalls(ids: List<Long>): Boolean {
        val n = app.provider.deleteCalls(ids)
        if (n >= 0) reload()
        return n >= 0
    }

    fun deleteAllCalls(): Boolean {
        val n = app.provider.deleteAllCalls()
        if (n >= 0) reload()
        return n >= 0
    }

    fun addContactIntent(number: String) = app.provider.addContactIntent(number)

    fun toggleRecording() {
        val p = _live.value ?: return
        if (app.recorder.state.value?.finished == false) app.recorder.stop()
        else app.recorder.start(p.number, outgoing = true) { mode ->
            if (mode == CaptureMode.FAILED) _ui.update { it.copy(message = "recording_failed_start") }
        }
    }

    fun showSystemInCall() = app.callWatch.showSystemInCall()
    fun closeLive() { _live.value = null }

    fun reload() {
        viewModelScope.launch {
            val (c, r) = withContext(Dispatchers.IO) { app.provider.contacts() to app.provider.recents() }
            if (c != _ui.value.contacts || _index.value.isEmpty()) _index.value = withContext(Dispatchers.Default) { T9.index(c) }
            sims.value = withContext(Dispatchers.IO) { app.calls.sims() }
            isDefault.value = RoleGate.isDefault(app.context)
            _ui.update { it.copy(contacts = c, recents = r, loaded = true, connected = app.profiles.state.value.active != null) }
        }
    }

    /** The app is in front again: a call placed from here has ended (or is in the background) → the after-call sheet. */
    fun onResume() {
        reload()
        app.appSettings.syncInBackground()
        app.callWatch.start()
        app.recorder.refresh()
        // no call state without READ_PHONE_STATE, and none for WhatsApp's own calls:
        // there «back in the app» stands for «call over»
        pending?.let { p ->
            if ((!app.callWatch.granted() || p.channel.isWhatsApp) && System.currentTimeMillis() - p.atMillis > 3_000) {
                pending = null
                _ui.update { it.copy(afterCall = p) }
            }
        }
    }

    fun channelFor(numbers: List<String>): CallChannel = app.channels.channelFor(numbers)

    fun setChannel(c: PhoneContact, channel: CallChannel) = app.channels.set(c.numbers, channel)

    fun installedWhatsApps(): Set<String> = app.provider.installedWhatsApps()

    /** Places the call (or opens WhatsApp); [channel] null = the contact's choice. */
    fun call(number: String, name: String?, channel: CallChannel? = null, numbers: List<String> = listOf(number), simOverride: String? = null): PhoneCalls.Outcome {
        val ch = channel ?: app.channels.channelFor(numbers)
        val action = app.calls.plan(number, ch, SimPicker.choose(sims.value, simOverride, app.sims.simFor(numbers)))
        val out = app.calls.execute(action)
        if (out is PhoneCalls.Outcome.Placed && action !is DialAction.Emergency) {
            pending = PlacedCall(number, name, if (action is DialAction.Cellular) CallChannel.CELLULAR else ch, System.currentTimeMillis())
        }
        return out
    }

    /** The Brain's caller card for [number] (once per number per session; silently nothing offline). */
    fun brainFor(number: String) {
        val key = PhoneNumbers.matchKey(number) ?: return
        if (!asked.add(key)) return
        viewModelScope.launch {
            val api = app.brain() ?: return@launch
            val info = runCatching { api.caller(number, timeoutMs = 4_000) }.getOrNull() ?: return@launch
            _ui.update { it.copy(brain = it.brain + (key to info)) }
        }
    }

    fun brainOf(number: String): CallerInfo? = PhoneNumbers.matchKey(number)?.let { _ui.value.brain[it] }

    fun showAfterCall(p: PlacedCall) = _ui.update { it.copy(afterCall = p) }
    fun dismissAfterCall() = _ui.update { it.copy(afterCall = null) }
    fun consumeMessage() = _ui.update { it.copy(message = null) }

    enum class AfterAction { REMEMBER, TASK, CONTACT_NOTE }

    fun afterCall(p: PlacedCall, note: String, action: AfterAction, done: (Boolean) -> Unit) {
        viewModelScope.launch {
            val ok = runCatching {
                val api = app.brain() ?: error("no profile")
                val who = p.name ?: p.number
                when (action) {
                    AfterAction.REMEMBER -> api.addMemory(MemoryAdd(AfterCall.memoryText(who, note, LocalDate.now()), tags = AfterCall.TAGS))
                    AfterAction.TASK -> api.addTask(TaskCreate(AfterCall.taskTitle(who, note), description = note.trim().ifEmpty { null }))
                    AfterAction.CONTACT_NOTE -> {
                        val id = brainOf(p.number)?.contact?.id?.takeIf { it.isNotBlank() } ?: error("no contact")
                        api.addContactNote(id, note.trim())
                    }
                }
            }.isSuccess
            done(ok)
        }
    }
}
