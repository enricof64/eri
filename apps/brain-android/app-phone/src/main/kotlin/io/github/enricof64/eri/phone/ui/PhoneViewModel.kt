// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone.ui

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import kotlinx.coroutines.flow.drop
import io.github.enricof64.eri.phone.PhoneContainer
import io.github.enricof64.eri.phone.data.CallWatch
import io.github.enricof64.eri.phone.data.RoleGate
import io.github.enricof64.eri.phone.domain.SelfContacts
import io.github.enricof64.eri.phone.domain.SimPicker
import io.github.enricof64.eri.phone.domain.SimUi
import io.github.enricof64.eri.phone.domain.T9Search
import io.github.enricof64.eri.phone.domain.T9Hit
import io.github.enricof64.eri.phone.data.PhoneCalls
import io.github.enricof64.eri.phone.domain.CaptureMode
import io.github.enricof64.eri.phone.domain.CallChannel
import io.github.enricof64.eri.phone.domain.DialAction
import io.github.enricof64.eri.phone.domain.PhoneContact
import io.github.enricof64.eri.phone.domain.RecentCall
import io.github.enricof64.eri.shared.calls.PhoneNumbers
import io.github.enricof64.eri.shared.model.CallerInfo
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/** A call placed from here: when the app comes back, «dopo la chiamata» opens for it. */
data class PlacedCall(val number: String, val name: String?, val channel: CallChannel, val atMillis: Long)

data class PhoneUi(
    val contacts: List<PhoneContact> = emptyList(),
    val recents: List<RecentCall> = emptyList(),
    val loaded: Boolean = false,
    val connected: Boolean = false,
    /** Brain's card per match key (§189.5): fetched for the number on screen only. */
    val brain: Map<String, CallerInfo> = emptyMap(),
    /** Match keys whose card above is a SAVED copy (the server was not reached) → when it was saved (epoch ms). */
    val brainSavedAt: Map<String, Long> = emptyMap(),
    val afterCall: PlacedCall? = null,
    val message: String? = null,
    /** Recenti was last looked at (epoch ms): the missed-calls badge counts what came after. */
    val missedSeenAt: Long = 0L,
)

class PhoneViewModel(private val app: PhoneContainer) : ViewModel() {
    private val _ui = MutableStateFlow(PhoneUi())

    /**
     * Every coroutine of this ViewModel runs under this handler (p2.7: a SecurityException in the
     * reload coroutine crashed the app at launch). An uncaught error is logged and the screen
     * degrades — shows what it has — instead of the process dying.
     */
    private val guard = kotlinx.coroutines.CoroutineExceptionHandler { _, e ->
        android.util.Log.w("EriPhone", "coroutine failed, degrading", e)
        _ui.update { it.copy(loaded = true) }
    }
    private val safeScope = kotlinx.coroutines.CoroutineScope(viewModelScope.coroutineContext + guard)
    val ui: StateFlow<PhoneUi> = _ui.asStateFlow()
    val channels = app.channels.choices

    /** The owner's own numbers: left out of the lists of people to call. Fetched once per start; the last known set applies at once. */
    private var selfKeys: Set<String> = app.selfKeys.get()
    private var selfAsked = false

    private var pending: PlacedCall? = null
    private val asked = HashSet<String>()

    val callState = app.callWatch.state
    val recorder = app.recorder
    /** The call placed from here that is (or was just) in progress: the live companion's subject. */
    private val _live = MutableStateFlow<PlacedCall?>(null)
    val live: StateFlow<PlacedCall?> = _live.asStateFlow()

    val sims = MutableStateFlow<List<SimUi>>(emptyList())
    val simChoices = app.sims.choices
    val isDefault = MutableStateFlow(false)

    // T9 off the main thread (SPEC §189.12): declared before init, which starts it. Every
    // property of this class is declared above the init block (InitOrderTest checks it):
    // Kotlin initialises in source order, so a later one is still null when init runs.
    private val t9 = T9Search(safeScope)
    /** §189.26: the Wi-Fi question waiting for the person (number, outgoing, handle). */
    data class WifiPrompt(val number: String, val outgoing: Boolean, val handle: android.telecom.PhoneAccountHandle?, val canSwitch: Boolean)
    private val _wifiPrompt = MutableStateFlow<WifiPrompt?>(null)
    val wifiPrompt: StateFlow<WifiPrompt?> = _wifiPrompt.asStateFlow()
    val hits: StateFlow<List<T9Hit>> = t9.hits

    init {
        // §189.32: the linked profile is known at once (the call screen's VM never reloads)
        safeScope.launch { app.profiles.state.collect { st -> _ui.update { it.copy(connected = st.active != null) } } }
        app.callWatch.start()
        app.recorder.refresh()
        // §895: a WhatsApp missed call noticed (or the switch flipped) shows up in Recenti at once; the first value is the initial load
        safeScope.launch { app.waMissed.changes.drop(1).collect { reload() } }
        safeScope.launch {
            var was = app.callWatch.state.value
            app.callWatch.state.collect { s ->
                if (s == CallWatch.State.OFFHOOK && was != CallWatch.State.OFFHOOK) pending?.let { _live.value = it }
                // §189.30: as the secondary dialer, the meter follows the system's call state
                if (!RoleGate.isDefault(app.context)) app.recorder.meterFollows(s == CallWatch.State.OFFHOOK)
                if (s == CallWatch.State.IDLE && was != CallWatch.State.IDLE) {
                    app.recorder.stop()
                    _live.value?.let { p -> pending = null; _live.value = null; showAfterCall(p) }
                }
                was = s
            }
        }
        safeScope.launch {
            app.messages.collect { m -> _ui.update { it.copy(message = m) } }
        }
        t9.start()
    }

    /** The keypad's number changed: only a cheap state write on the main thread. */
    fun setQuery(number: String) = t9.query(number)

    fun simFor(numbers: List<String>): String? = app.sims.simFor(numbers)
    fun setSim(numbers: List<String>, simId: String?) = app.sims.set(numbers, simId)

    fun roleRequestIntent() = RoleGate.requestIntent(app.context)
    fun roleAvailable() = RoleGate.available(app.context)

    /** Deletes call-log rows; false = no WRITE_CALL_LOG (only the default dialer can get it on a sideloaded app). */
    fun deleteCalls(ids: List<Long>): Boolean {
        // WhatsApp rows live in our own store, not in the call log (§895)
        val wa = ids.filter { io.github.enricof64.eri.phone.domain.WaMissed.isWaRow(it) }
        if (wa.isNotEmpty()) app.waMissed.remove(wa)
        val rest = ids - wa.toSet()
        val n = if (rest.isEmpty()) 0 else app.provider.deleteCalls(rest)
        if (n >= 0) reload()
        return n >= 0
    }

    fun deleteAllCalls(): Boolean {
        app.waMissed.clear()
        val n = app.provider.deleteAllCalls()
        if (n >= 0) reload()
        return n >= 0
    }

    fun addContactIntent(number: String) = app.provider.addContactIntent(number)

    fun markMissedSeen() {
        safeScope.launch(Dispatchers.IO) {
            app.provider.markMissedSeen()
            val at = app.provider.missedSeenAt
            _ui.update { it.copy(missedSeenAt = at) }
        }
    }

    fun voicemail(): PhoneCalls.Outcome = app.calls.voicemail()

    fun canBlock() = app.blocker.available()
    fun isBlocked(number: String) = app.blocker.isBlocked(number)
    fun setBlocked(number: String, block: Boolean): Boolean = if (block) app.blocker.block(number) else app.blocker.unblock(number)

    fun toggleRecording() {
        val p = _live.value ?: return
        if (app.recorder.state.value?.finished == false) app.recorder.stop()
        else requestRecord(p.number, outgoing = true, onWifi = app.wifiGuard.voiceOnWifi(), handle = null)
    }


    /** «Registra»: straight away, or — on Wi-Fi calling — ask to move the call to cellular (or say it cannot). */
    fun requestRecord(number: String, outgoing: Boolean, onWifi: Boolean, handle: android.telecom.PhoneAccountHandle?) {
        if (!onWifi) { startRecording(number, outgoing); return }
        safeScope.launch(Dispatchers.IO) {
            val can = app.wifiGuard.canSwitch(app.wifiGuard.subFor(handle))
            _wifiPrompt.value = WifiPrompt(number, outgoing, handle, can)
        }
    }

    fun dismissWifiPrompt() { _wifiPrompt.value = null }

    /** Confirmed: Wi-Fi calling off, wait (≤ 12 s) for the call to leave Wi-Fi, then record. */
    fun switchToCellularAndRecord(isOnWifi: () -> Boolean) {
        val p = _wifiPrompt.value ?: return
        _wifiPrompt.value = null
        safeScope.launch(Dispatchers.IO) {
            if (!app.wifiGuard.switchOff(app.wifiGuard.subFor(p.handle))) { _ui.update { it.copy(message = "wifi_switch_failed") }; return@launch }
            var waited = 0
            while (isOnWifi() && waited < 12_000) { kotlinx.coroutines.delay(500); waited += 500 }
            if (isOnWifi()) _ui.update { it.copy(message = "wifi_still_on") } else startRecording(p.number, p.outgoing)
        }
    }

    private fun startRecording(number: String, outgoing: Boolean) {
        app.recorder.start(number, outgoing) { mode ->
            if (mode == CaptureMode.FAILED) _ui.update { it.copy(message = "recording_failed_start") }
        }
    }

    fun showSystemInCall() = app.callWatch.showSystemInCall()
    fun closeLive() { _live.value = null }

    private fun refreshSelfKeys() {
        if (selfAsked) return
        selfAsked = true
        safeScope.launch {
            val api = app.brain() ?: return@launch
            val entries = runCatching { api.callerIndex().entries }.getOrNull() ?: return@launch
            // the «never record» list is refreshed from the same fetch, so an auto-record decision never waits for the server
            val never = io.github.enricof64.eri.phone.domain.NeverRecord.keys(entries)
            if (never != app.neverRecord.get()) app.neverRecord.set(never)
            val keys = SelfContacts.keys(entries)
            if (keys != selfKeys) {
                selfKeys = keys
                app.selfKeys.set(keys)
                reload()
            }
        }
    }

    fun reload() {
        safeScope.launch {
            val (all, r0) = withContext(Dispatchers.IO) {
                val log = app.provider.recents()
                // WhatsApp calls the system logged itself (Android 16.1+/17), then the notification-derived ones minus any of those (SPEC §1008)
                val system = app.provider.whatsAppVoipRows(log.map { it.id }.toSet())
                val derived = io.github.enricof64.eri.phone.domain.WaCalls.withoutSystemDuplicates(app.waMissed.recents(), system)
                app.provider.contacts() to (log + system + derived).sortedByDescending { it.atMillis }
            }
            val c = SelfContacts.without(all, selfKeys)
            val r = io.github.enricof64.eri.phone.domain.WaCalls.link(r0, c)
            refreshSelfKeys()
            if (c != _ui.value.contacts || !t9.hasIndex) t9.index(c)
            sims.value = withContext(Dispatchers.IO) { app.calls.sims() }
            isDefault.value = RoleGate.isDefault(app.context)
            _ui.update { it.copy(contacts = c, recents = r, missedSeenAt = app.provider.missedSeenAt, loaded = true, connected = app.profiles.state.value.active != null) }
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
                showAfterCall(p)
            }
        }
    }

    fun channelFor(numbers: List<String>): CallChannel = app.channels.channelFor(numbers)

    fun setChannel(c: PhoneContact, channel: CallChannel) = app.channels.set(c.numbers, channel)

    fun installedWhatsApps(): Set<String> = app.provider.installedWhatsApps()

    /** Places the call (or opens WhatsApp); [channel] null = the contact's choice. */
    fun call(number: String, name: String?, channel: CallChannel? = null, numbers: List<String> = listOf(number), simOverride: String? = null): PhoneCalls.Outcome {
        val ch = channel ?: app.channels.channelFor(numbers)
        // always an explicit SIM when one is known (§189.25), never an emergency-only one
        val simId = SimPicker.resolve(sims.value, SimPicker.choose(sims.value, simOverride, app.sims.simFor(numbers)))
        val action = app.calls.plan(number, ch, simId)
        // §189.26: a call the auto-record rule will record goes out on cellular, if the person allowed switching
        if (action is DialAction.Cellular && !action.prefillOnly && app.wifiGuard.autoSwitch && app.recorder.enabled &&
            io.github.enricof64.eri.phone.domain.AutoRecord.should(app.autoRecord.mode.value, number, app.provider.isContact(number), false, app.autoRecord.chosen.value, app.neverRecord.get())) {
            safeScope.launch(Dispatchers.IO) {
                val sub = app.wifiGuard.subFor(app.calls.handles().firstOrNull { it.id == simId })
                if (io.github.enricof64.eri.phone.domain.WifiRecord.switchBeforeCall(true, true, app.recorder.wifiCalling(sub))) {
                    app.wifiGuard.switchOff(sub)
                    kotlinx.coroutines.delay(1_500) // IMS re-registers on LTE
                }
                withContext(Dispatchers.Main) { app.calls.execute(action) }
            }
            pending = PlacedCall(number, name, CallChannel.CELLULAR, System.currentTimeMillis())
            return PhoneCalls.Outcome.Placed(action)
        }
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
        safeScope.launch {
            val api = app.brain()
            val info = api?.let { runCatching { it.caller(number, timeoutMs = 4_000) }.getOrNull() }
            val profile = app.profiles.state.value.activeId
            if (info != null) {
                app.cardCache.put(profile, key, info)
                _ui.update { it.copy(brain = it.brain + (key to info), brainSavedAt = it.brainSavedAt - key) }
            } else {
                // not reached: the last saved card of this profile, with its age (never a card of another profile)
                val saved = app.cardCache.get(profile, key) ?: return@launch
                _ui.update { it.copy(brain = it.brain + (key to saved.first), brainSavedAt = it.brainSavedAt + (key to saved.second)) }
            }
        }
    }

    /** When the card for [number] was saved, if what is on screen is a saved copy and not a fresh answer. */
    fun brainSavedAtOf(number: String): Long? = PhoneNumbers.matchKey(number)?.let { _ui.value.brainSavedAt[it] }

    fun brainOf(number: String): CallerInfo? = PhoneNumbers.matchKey(number)?.let { _ui.value.brain[it] }

    /**
     * §189.32: offered once per call — not when ERI is the default phone app (its call screen
     * offers it), not when already handled there or here.
     */
    fun showAfterCall(p: PlacedCall, fromCallScreen: Boolean = false) {
        // WhatsApp calls never reach Telecom: only this screen can offer their sheet
        if (!fromCallScreen && !p.channel.isWhatsApp && RoleGate.isDefault(app.context)) return
        if (app.afterCalls.handled(p.number, p.atMillis)) return
        _ui.update { it.copy(afterCall = p) }
    }
    fun dismissAfterCall() {
        _ui.value.afterCall?.let { app.afterCalls.mark(it.number) }
        _ui.update { it.copy(afterCall = null) }
    }
    fun consumeMessage() = _ui.update { it.copy(message = null) }
}
