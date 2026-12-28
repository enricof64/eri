// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone.incall

import android.content.Intent
import android.os.Bundle
import android.os.PowerManager
import android.widget.Toast
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import io.github.enricof64.eri.shared.profile.assistantName
import androidx.activity.enableEdgeToEdge
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import io.github.enricof64.eri.phone.BuildConfig
import io.github.enricof64.eri.phone.MainActivity
import io.github.enricof64.eri.phone.R
import io.github.enricof64.eri.phone.data.EriPill
import io.github.enricof64.eri.phone.domain.AudioRoute
import io.github.enricof64.eri.phone.domain.CallChannel
import io.github.enricof64.eri.phone.domain.CallModel
import io.github.enricof64.eri.phone.domain.CallPhase
import io.github.enricof64.eri.phone.domain.CallState
import io.github.enricof64.eri.phone.domain.CallUi
import io.github.enricof64.eri.phone.data.NoteCall
import io.github.enricof64.eri.phone.data.PostCallHost
import io.github.enricof64.eri.phone.domain.CaptureMode
import io.github.enricof64.eri.phone.domain.PostCall
import io.github.enricof64.eri.phone.domain.RecorderAvailability
import io.github.enricof64.eri.phone.phoneContainerOrNull
import io.github.enricof64.eri.phone.ui.SafeCallScreen
import io.github.enricof64.eri.phone.ui.AfterCallSheet
import io.github.enricof64.eri.phone.ui.CallActions
import io.github.enricof64.eri.phone.ui.CallScreen
import io.github.enricof64.eri.phone.ui.PhoneViewModel
import io.github.enricof64.eri.phone.ui.PlacedCall
import io.github.enricof64.eri.shared.model.CallerLookup
import io.github.enricof64.eri.ui.theme.BrainAppTheme

/**
 * The in-call screen of the default dialer (P2): over the lock screen, turning the screen
 * on for an incoming call, the proximity sensor switching it off at the ear. When the
 * last call ends it shows «Dopo la chiamata», then closes.
 */
class InCallActivity : ComponentActivity() {
    private var proximity: PowerManager.WakeLock? = null

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setShowWhenLocked(true)
        setTurnScreenOn(true)
        enableEdgeToEdge()
        // G13: the screen stays on during the call (the proximity sensor turns it off at the ear)
        window.addFlags(android.view.WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        answerFrom(intent)
        setContent {
            val assistant = androidx.compose.runtime.remember {
                io.github.enricof64.eri.phone.domain.AssistantFavourite.displayName(phoneContainerOrNull?.profiles?.assistantName())
            }
            androidx.compose.runtime.CompositionLocalProvider(io.github.enricof64.eri.phone.ui.LocalAssistantName provides assistant) {
                BrainAppTheme { Surface(color = MaterialTheme.colorScheme.background) { Screen() } }
            }
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        answerFrom(intent)
    }

    /** The incoming notification's «Rispondi» opens this activity with the call id. */
    private fun answerFrom(intent: Intent?) {
        if (intent?.action == ACTION_ANSWER) intent.getStringExtra(CallActionReceiver.EXTRA_ID)?.let { CallsRegistry.answer(it) }
    }

    companion object {
        const val ACTION_ANSWER = "io.github.enricof64.eri.phone.ANSWER"
        /** G11: Telecom asked for the in-call UI with the dialpad open. */
        const val EXTRA_DIALPAD = "io.github.enricof64.eri.phone.DIALPAD"
    }

    /** The screen goes dark at the ear: active/dialling on the earpiece only. */
    internal fun proximity(on: Boolean) {
        val pm = getSystemService(PowerManager::class.java) ?: return
        if (on) {
            if (proximity == null && pm.isWakeLockLevelSupported(PowerManager.PROXIMITY_SCREEN_OFF_WAKE_LOCK)) {
                proximity = pm.newWakeLock(PowerManager.PROXIMITY_SCREEN_OFF_WAKE_LOCK, "eri:incall").also {
                    it.setReferenceCounted(false); it.acquire(3 * 60 * 60 * 1000L)
                }
            }
        } else {
            // Plain release(), not RELEASE_FLAG_WAIT_FOR_NO_PROXIMITY: that flag keeps the
            // screen dark until the sensor reports "far" again, which is exactly the black
            // screen for several seconds a call leaves behind when the phone is still near a
            // face/pocket/case right as it ends (bug report, 2026-11-10) — the user has just
            // asked to see the screen (hanging up, switching to speaker...), there's nothing
            // left to protect against an accidental cheek-touch for.
            proximity?.let { if (it.isHeld) it.release() }
            proximity = null
        }
    }

    override fun onDestroy() {
        proximity(false)
        super.onDestroy()
    }

    @Composable
    private fun Screen() {
        val calls by CallsRegistry.ui.collectAsStateWithLifecycle()
        val audio by CallsRegistry.audio.collectAsStateWithLifecycle()
        val ctx = LocalContext.current
        val app = ctx.phoneContainerOrNull
        // G1: no container, or a crash loop during calls → the plain screen: only Telecom's controls
        if (app == null || SafeMode.active(ctx)) {
            LaunchedEffect(calls.isEmpty()) { if (calls.isEmpty()) { proximity(false); finish() } }
            val safeEarpiece = audio.route == AudioRoute.EARPIECE && CallModel.phase(CallModel.primary(calls)) == CallPhase.ACTIVE
            DisposableEffect(safeEarpiece) { proximity(safeEarpiece); onDispose { } }
            SafeCallScreen(calls, audio)
            return
        }
        FullScreenInner(app, calls, audio)
    }

    @Composable
    private fun FullScreenInner(app: io.github.enricof64.eri.phone.PhoneContainer, calls: List<io.github.enricof64.eri.phone.domain.CallUi>,
                                audio: io.github.enricof64.eri.phone.domain.AudioUi) {
        val vm = viewModel(key = "incall") { PhoneViewModel(app) }
        var keypadOpen by remember { mutableStateOf(intent?.getBooleanExtra(EXTRA_DIALPAD, false) == true) }
        var endCode by remember { mutableStateOf(-1) }
        LaunchedEffect(calls) { calls.firstOrNull { it.state == CallState.DISCONNECTED }?.let { endCode = it.disconnectCode } }
        val recState by app.recorder.state.collectAsStateWithLifecycle()
        val recAvail by app.recorder.availability.collectAsStateWithLifecycle()
        val ui by vm.ui.collectAsStateWithLifecycle()
        var after by remember { mutableStateOf<PlacedCall?>(null) }
        var lastShownCall by remember { mutableStateOf<CallUi?>(null) }
        var lastConnectedCall by remember { mutableStateOf<CallUi?>(null) }
        val p = CallModel.primary(calls)
        var lookup by remember { mutableStateOf<CallerLookup?>(null) }
        val startFailed = stringResource(R.string.recording_failed_start)
        val replies by app.replies.list.collectAsStateWithLifecycle()
        val metering by app.recorder.metering.collectAsStateWithLifecycle()
        val meterStatus by app.recorder.meterStatus.collectAsStateWithLifecycle()
        // video-call invite during the call: hidden unless the server offers `video_calls`
        val videoCap = io.github.enricof64.eri.ui.video.rememberVideoCapability(app.profiles, app.http)
        var videoInvite by remember { mutableStateOf<io.github.enricof64.eri.ui.video.VideoInviteRequest?>(null) }
        var contactOpen by remember { mutableStateOf(false) }
        var lastPhoto by remember { mutableStateOf<String?>(null) }
        var endedAt by remember { mutableStateOf(0L) }
        // §189.30: where the call was started (taken once, for the first call shown)
        val entry = remember { io.github.enricof64.eri.phone.domain.CallOrigin.take(System.currentTimeMillis()) }
        val photo by androidx.compose.runtime.produceState<String?>(null, p?.number) {
            value = p?.number?.takeIf { it.isNotBlank() && !p.emergency }?.let { n ->
                kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.IO) { app.provider.photoFor(n) }
            }
        }
        LaunchedEffect(photo) { if (photo != null) lastPhoto = photo }
        fun simsFor(id: String): List<io.github.enricof64.eri.phone.domain.SimUi> {
            val offered = CallsRegistry.accountsFor(id).map { it.id }.toSet()
            val all = app.calls.sims()
            return if (offered.isEmpty()) all else all.filter { it.id in offered }.ifEmpty { all }
        }

        LaunchedEffect(p?.number) {
            val n = p?.number?.takeIf { it.isNotBlank() } ?: return@LaunchedEffect
            vm.brainFor(n)
            lookup = if (p.emergency || app.provider.isContact(n)) null else app.lookup(n)
        }
        // §189.34 gap fix (bug report 2026-11-10): lastShownCall tracks ANY primary call so the
        // backdrop has something to show even for one that never reached ACTIVE (rejected while
        // RINGING, cancelled while DIALING) — see CallModel.lastShown. lastConnectedCall keeps the
        // old ACTIVE-only tracking for the sheet decision below, so that is unaffected.
        LaunchedEffect(p?.id, p?.state) {
            lastShownCall = CallModel.lastShown(lastShownCall, p)
            lastConnectedCall = CallModel.lastConnected(lastConnectedCall, p)
        }
        // G13: no proximity screen-off while the keypad is open (fingers near the sensor)
        val earpiece = audio.route == AudioRoute.EARPIECE && !keypadOpen && !contactOpen && CallModel.phase(p) in setOf(CallPhase.ACTIVE, CallPhase.DIALING)
        DisposableEffect(earpiece) { proximity(earpiece); onDispose { } }
        // §189.32: the contact page never hides a waiting call, a post-dial or SIM prompt, or a state change
        LaunchedEffect(CallModel.waiting(calls)?.id, p?.id, p?.state, p?.postDialWait, calls.size) {
            if (contactOpen) contactOpen = false
        }
        LaunchedEffect(calls.isEmpty()) {
            if (calls.isEmpty()) {
                endedAt = System.currentTimeMillis()
                proximity(false)
                // G17: Telecom took the call away (emergency): close quietly
                if (CallsRegistry.lostControl) { finish(); return@LaunchedEffect }
                // G16: let «Chiamata terminata» be read, by disconnect cause. The cause is the one the registry read from
                // the Call as it was removed when this screen's own snapshot missed the DISCONNECTED frame (it did not
                // fall to the 5 s «busy / rejected» bucket any more), and a call that connected goes to its popup at
                // once: see PostCall.sheetDelayMs.
                val code = if (endCode >= 0) endCode else CallsRegistry.lastEndCode
                kotlinx.coroutines.delay(PostCall.sheetDelayMs(lastConnectedCall != null, code))
                val l = lastConnectedCall?.let { PlacedCall(it.number, it.name, CallChannel.CELLULAR, it.connectedAtMillis) }
                // §189.32: once per call (the main screen will not offer it again) — only for a
                // call that actually connected (lastConnectedCall), which never connected has
                // nothing to follow up on. The ledger lives in SharedPreferences: read off the main thread.
                val handled = l != null && kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.IO) { app.afterCalls.handled(l.number, l.atMillis) }
                if (l != null && !isFinishing && !handled) after = l else finish()
            }
        }
        // §189.34: the backdrop shows the instant the call ends, not only once the sheet is ready —
        // the gap used to be a black window for the whole end-delay (G16: up to 5 s, usually 2 s)
        val afterView = CallModel.afterCallView(
            callsEmpty = calls.isEmpty(), hadACall = lastShownCall != null, lostControl = CallsRegistry.lostControl, sheetReady = after != null,
        )
        if (afterView != CallModel.AfterCallView.ON_CALL) {
            // the sheet's own call wins the identity shown behind it (call-waiting: A connects
            // and ends, B then rings and is rejected — the sheet is about A, not B)
            val l = after ?: lastShownCall?.let { PlacedCall(it.number, it.name, CallChannel.CELLULAR, it.connectedAtMillis) }
            if (afterView != CallModel.AfterCallView.NOTHING && l != null) {
                io.github.enricof64.eri.phone.ui.AfterCallBackdrop(l.name ?: l.number, l.number, lastPhoto,
                    if (l.atMillis > 0 && endedAt > l.atMillis) (endedAt - l.atMillis) / 1000 else 0)
            }
            if (afterView == CallModel.AfterCallView.BACKDROP_WITH_SHEET) after?.let { a ->
                // the popup is usable at once; «where it goes» fills in when the contact lookup (started at the first ring) answers
                val info = vm.brainOf(a.number)
                var lookupGaveUp by remember(a.number) { mutableStateOf(false) }
                LaunchedEffect(a.number) { kotlinx.coroutines.delay(2_500); lookupGaveUp = true }
                val known: Boolean? = when {
                    info != null -> info.contact?.id?.isNotBlank() == true
                    !ui.connected || lookupGaveUp -> false
                    else -> null
                }
                val host = remember { PostCallHost(app) }
                AfterCallSheet(
                    who = a.name ?: a.number,
                    call = NoteCall(a.number, a.name, outgoing = lastConnectedCall?.incoming == false, startedAtMillis = a.atMillis, endedAtMillis = endedAt),
                    contactKnown = known, host = host,
                    onDismiss = { app.afterCalls.mark(a.number); after = null; finish() },
                )
            }
            return
        }
        if (p == null) return
        // §189.32: «Scheda contatto» over the call; back returns to it (the call goes on)
        if (contactOpen) {
            val local by androidx.compose.runtime.produceState<io.github.enricof64.eri.phone.data.PhoneProvider.LocalDetails?>(null, p.number) {
                value = kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.IO) { app.provider.detailsFor(p.number) }
            }
            val noteLines by androidx.compose.runtime.produceState(emptyList<String>(), p.number) {
                value = io.github.enricof64.eri.phone.data.noteStatusLines(app, p.number)
            }
            io.github.enricof64.eri.phone.ui.ContactDetailScreen(
                name = p.name ?: p.number, number = p.number, info = vm.brainOf(p.number), local = local, noteLines = noteLines,
                onBack = { contactOpen = false },
                onEdit = local?.let { l -> { runCatching { startActivity(Intent(Intent.ACTION_EDIT, l.editUri)) }; Unit } },
            )
            return
        }
        val prompt by vm.wifiPrompt.collectAsStateWithLifecycle()
        prompt?.let { w -> io.github.enricof64.eri.phone.ui.WifiRecordDialog(w.canSwitch, onSwitch = {
            vm.switchToCellularAndRecord { CallsRegistry.ui.value.firstOrNull { it.id == p.id }?.onWifi == true }
        }, onDismiss = { vm.dismissWifiPrompt() }) }
        io.github.enricof64.eri.ui.video.VideoInviteDialogs(videoInvite, videoCap, app.profiles, app.http, onDone = { videoInvite = null })
        CallScreen(
            calls = calls, audio = audio, brain = vm.brainOf(p.number), lookup = lookup,
            recording = recState?.finished == false,
            recorder = if (!ui.connected && recAvail == RecorderAvailability.READY) RecorderAvailability.OFF else recAvail,
            realLevels = { app.recorder.levels.value },
            actions = CallActions(
                answer = CallsRegistry::answer,
                reject = CallsRegistry::reject,
                rejectWithMessage = CallsRegistry::rejectWithMessage,
                end = CallsRegistry::end,
                hold = { id, on -> if (on) CallsRegistry.hold(id) else CallsRegistry.unhold(id) },
                mute = CallsRegistry::mute,
                route = CallsRegistry::route,
                dtmfStart = CallsRegistry::dtmfStart,
                dtmfStop = CallsRegistry::dtmfStop,
                postDialContinue = { id -> CallsRegistry.postDialContinue(id, true) },
                answerAndEnd = CallsRegistry::answerAndEnd,
                split = CallsRegistry::split,
                bluetoothDevices = CallsRegistry::bluetoothDevices,
                routeTo = CallsRegistry::routeTo,
                merge = CallsRegistry::merge,
                swap = CallsRegistry::swap,
                addCall = {
                    startActivity(Intent(this, MainActivity::class.java).setAction(MainActivity.ACTION_ADD_CALL)
                        .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
                },
                record = {
                    if (recState?.finished == false) app.recorder.stop()
                    else vm.requestRecord(p.number, outgoing = !p.incoming, onWifi = p.onWifi, handle = CallsRegistry.handleOf(p.id))
                },
                recorderHelp = { if (recAvail == RecorderAvailability.NO_PERMISSION) app.recorder.requestPermission() },
                inviteVideo = if (videoCap.enabled) ({
                    // the contact's mobile when the address book has one, else the number of this call
                    val phones = runCatching { app.provider.detailsFor(p.number)?.let { app.contactReader.read(it.contactId)?.phones } }.getOrNull().orEmpty()
                    videoInvite = io.github.enricof64.eri.ui.video.VideoInviteRequest(io.github.enricof64.eri.ui.video.VideoInviteMode.SEND,
                        io.github.enricof64.eri.phone.domain.VideoInviteNumbers.candidates(phones, listOf(p.number)), p.name)
                }) else null,
                pill = { n -> EriPill.intent(this, BuildConfig.SECOND_BRAIN_PACKAGE, n)?.let { startActivity(it) } },
                selectAccount = { id, simId ->
                    (CallsRegistry.accountsFor(id) + app.calls.handles()).firstOrNull { it.id == simId }?.let { CallsRegistry.selectAccount(id, it) }
                },
            ),
            sims = simsFor(p.id),
            initialKeypad = keypadOpen,
            onKeypad = { keypadOpen = it },
            replyTexts = replies,
            metering = metering,
            entry = entry,
            onOpenContact = { contactOpen = true },
            meterStatus = meterStatus,
            recordingSinceMillis = recState?.startedAtMillis ?: 0,
        )
    }
}
