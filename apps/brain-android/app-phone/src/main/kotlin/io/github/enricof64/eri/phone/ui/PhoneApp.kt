package io.github.enricof64.eri.phone.ui

import android.Manifest
import android.os.Build
import android.widget.Toast
import androidx.activity.compose.BackHandler
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.animation.AnimatedContent
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.slideInVertically
import androidx.compose.animation.togetherWith
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.asPaddingValues
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.navigationBars
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.rounded.DeleteSweep
import androidx.compose.material.icons.rounded.Tune
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.SnackbarDuration
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.SnackbarResult
import androidx.compose.runtime.rememberCoroutineScope
import kotlinx.coroutines.launch
import io.github.enricof64.eri.phone.domain.ContactAccount
import io.github.enricof64.eri.phone.domain.ContactDraft
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LifecycleEventEffect
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.enricof64.eri.phone.BuildConfig
import io.github.enricof64.eri.phone.PhoneContainer
import io.github.enricof64.eri.phone.R
import io.github.enricof64.eri.phone.data.CallWatch
import io.github.enricof64.eri.phone.data.EriMessaggiLink
import io.github.enricof64.eri.phone.data.EriPill
import io.github.enricof64.eri.phone.data.PhoneCalls
import io.github.enricof64.eri.phone.data.RoleGate
import io.github.enricof64.eri.phone.data.FullScreen
import io.github.enricof64.eri.phone.domain.CallChannel
import io.github.enricof64.eri.phone.domain.ChannelChoices
import io.github.enricof64.eri.phone.domain.PhoneContact
import io.github.enricof64.eri.phone.domain.RecorderAvailability
import io.github.enricof64.eri.phone.domain.Recents
import io.github.enricof64.eri.shared.calls.PhoneNumbers
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.components.BrainCard
import io.github.enricof64.eri.ui.components.BrainCardHeader
import io.github.enricof64.eri.ui.components.BrainSwitch
import io.github.enricof64.eri.ui.components.EriOrb
import io.github.enricof64.eri.ui.components.OrbStyle
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType

enum class Tab { FAVOURITES, RECENTS, KEYPAD, CONTACTS }

/**
 * Fold open (DESIGN.md §4). `app-phone` has no dependency on `androidApp`'s WindowSizeClass
 * helper (`ListDetailBreakpoint`), so the same 840dp threshold is mirrored here rather than
 * pulling that module in for one number.
 */
private const val FOLD_BREAKPOINT_DP = 840

private val PERMISSIONS = buildList {
    add(Manifest.permission.READ_CONTACTS); add(Manifest.permission.READ_CALL_LOG)
    add(Manifest.permission.CALL_PHONE); add(Manifest.permission.READ_PHONE_STATE); add(Manifest.permission.READ_PHONE_NUMBERS)
    add(Manifest.permission.BLUETOOTH_CONNECT)
    if (Build.VERSION.SDK_INT >= 33) add(Manifest.permission.POST_NOTIFICATIONS)
}.toTypedArray()

/**
 * ERI Telefono (SPEC §189). Bottom bar: Preferiti · Recenti · Tastiera · Contatti. The orb
 * is the call button on the keypad and, at the top right of every screen, the way to ERI:
 * tap = ERI's page (profile, default phone, screening, recording), long press = the ERI
 * pill with the calls profile.
 */
@Composable
fun PhoneApp(app: PhoneContainer, vm: PhoneViewModel, dialRequest: String?, onDialHandled: () -> Unit, onConnect: () -> Unit,
             tabRequest: Tab? = null, onTabHandled: () -> Unit = {}) {
    val c = BrainTheme.colors
    val ctx = LocalContext.current
    val ui by vm.ui.collectAsStateWithLifecycle()
    val choices by vm.channels.collectAsStateWithLifecycle()
    val simChoices by app.sims.choices.collectAsStateWithLifecycle()
    val hits by vm.hits.collectAsStateWithLifecycle()
    val sims by vm.sims.collectAsStateWithLifecycle()
    val isDefault by vm.isDefault.collectAsStateWithLifecycle()
    val lookups by app.lookups.map.collectAsStateWithLifecycle()
    val autoChosen by app.autoRecord.chosen.collectAsStateWithLifecycle()
    var tab by rememberSaveable { mutableStateOf(Tab.KEYPAD) }
    var settings by rememberSaveable { mutableStateOf(false) }
    var number by rememberSaveable { mutableStateOf("") }
    var simOverride by rememberSaveable { mutableStateOf<String?>(null) }
    var open by remember { mutableStateOf<PhoneContact?>(null) }
    var preview by remember { mutableStateOf<Pair<String, String>?>(null) }
    var callLogHelp by remember { mutableStateOf(false) }
    var pendingDelete by remember { mutableStateOf<(() -> Boolean)?>(null) }
    var installed by remember { mutableStateOf(vm.installedWhatsApps()) }
    var hasClone by remember { mutableStateOf(false) }
    // contact editor (§189.18): (the loaded contact or a blank one, its contact id)
    var editing by remember { mutableStateOf<Pair<ContactDraft, Long?>?>(null) }
    var accounts by remember { mutableStateOf(emptyList<ContactAccount>()) }
    var pendingSave by remember { mutableStateOf<ContactDraft?>(null) }
    var confirmDeleteContact by remember { mutableStateOf<PhoneContact?>(null) }
    var pendingDeleteId by remember { mutableStateOf<Long?>(null) }
    var confirmClearAll by remember { mutableStateOf(false) }
    // swipe-to-delete with undo: rows hidden now, deleted when the snackbar goes away
    var hidden by remember { mutableStateOf(emptySet<Long>()) }
    // Fold open (DESIGN.md §4): Recenti (stage 2) and Contatti (stage 3) select a row (s2)
    // instead of navigating away/calling; the right-hand detail pane itself (stage 4, the
    // restyled Scheda contatto) is wired below, where `wideDetailTab`/`scheda(...)` are defined.
    val wide = LocalConfiguration.current.screenWidthDp >= FOLD_BREAKPOINT_DP
    var selectedRecentId by rememberSaveable { mutableStateOf<Long?>(null) }
    var selectedContactId by rememberSaveable { mutableStateOf<Long?>(null) }
    // A contact left open on one Fold tab must not turn into a full-screen overlay (hiding the
    // nav pill) the moment the tab changes to Tastiera/Preferiti, nor silently follow the person
    // from Recenti's selection into Contatti with the wrong row highlighted: every tab switch
    // starts the new tab with nothing selected.
    fun switchTab(t: Tab) { tab = t; open = null; selectedRecentId = null; selectedContactId = null }
    val snackbar = remember { SnackbarHostState() }
    val scope = rememberCoroutineScope()
    var granted by remember { mutableStateOf(PERMISSIONS.associateWith { app.provider.has(it) }) }
    val ask = rememberLauncherForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) {
        granted = PERMISSIONS.associateWith { p -> app.provider.has(p) }
        vm.reload()
    }
    // WRITE_CALL_LOG only when the person deletes something (hard-restricted: may be refused)
    val askWrite = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { ok ->
        val run = pendingDelete; pendingDelete = null
        if (!ok || run?.invoke() != true) callLogHelp = true
    }
    fun delete(run: () -> Boolean) {
        if (app.provider.has(Manifest.permission.WRITE_CALL_LOG)) { if (!run()) callLogHelp = true }
        else { pendingDelete = run; askWrite.launch(Manifest.permission.WRITE_CALL_LOG) }
    }
    val writer = app.contactsWriter
    val saveFailed = stringResource(R.string.contact_save_failed)
    val writeDenied = stringResource(R.string.contact_write_denied)
    val callDeleted = stringResource(R.string.call_deleted)
    val undoLabel = stringResource(R.string.undo)
    fun saveContact(d: ContactDraft) {
        val before = editing?.first?.takeIf { it.rawId != null }
        val ok = writer.save(before, d)
        if (ok) { editing = null; vm.reload() } else Toast.makeText(ctx, saveFailed, Toast.LENGTH_SHORT).show()
    }
    val askContacts = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { ok ->
        val d = pendingSave; pendingSave = null
        val del = pendingDeleteId; pendingDeleteId = null
        if (ok && del != null && writer.delete(del)) vm.reload()
        if (ok && d != null) saveContact(d) else if (!ok) Toast.makeText(ctx, writeDenied, Toast.LENGTH_LONG).show()
    }
    LaunchedEffect(Unit) { if (granted.values.any { !it }) ask.launch(PERMISSIONS) }
    LifecycleEventEffect(Lifecycle.Event.ON_RESUME) {
        installed = vm.installedWhatsApps()
        hasClone = io.github.enricof64.eri.phone.data.WhatsAppClone.find(ctx) != null
        granted = PERMISSIONS.associateWith { app.provider.has(it) }
        vm.onResume()
    }
    LaunchedEffect(dialRequest) { dialRequest?.let { number = it; vm.setQuery(it); switchTab(Tab.KEYPAD); settings = false; onDialHandled() } }
    LaunchedEffect(tabRequest) { tabRequest?.let { switchTab(it); settings = false; onTabHandled() } }
    val failed = stringResource(R.string.call_failed)
    val previewName = stringResource(R.string.preview_name)
    val noPill = stringResource(R.string.pill_missing)
    val noVoicemail = stringResource(R.string.no_voicemail)
    val blockedToast = stringResource(R.string.blocked_done)
    var blockTick by remember { mutableStateOf(0) }
    fun setBlocked(n: String, b: Boolean) { if (vm.setBlocked(n, b)) { blockTick++; if (b) Toast.makeText(ctx, blockedToast, Toast.LENGTH_SHORT).show() } }
    LaunchedEffect(tab, isDefault) { if (tab == Tab.RECENTS && isDefault) vm.markMissedSeen() }
    fun call(n: String, name: String?, ch: CallChannel?, numbers: List<String> = listOf(n)) {
        // §189.30: the call screen grows out of the avatar the call was started from
        io.github.enricof64.eri.phone.domain.CallOrigin.arm(name ?: n, System.currentTimeMillis())
        val out = vm.call(n, name, ch, numbers, simOverride)
        if (out is PhoneCalls.Outcome.Failed) Toast.makeText(ctx, failed, Toast.LENGTH_SHORT).show()
    }
    fun pill(n: String? = null) {
        val i = EriPill.intent(ctx, BuildConfig.SECOND_BRAIN_PACKAGE, n)
        if (i == null) Toast.makeText(ctx, noPill, Toast.LENGTH_SHORT).show() else runCatching { ctx.startActivity(i) }
    }
    fun addContact(n: String) {
        accounts = writer.accounts()
        editing = ContactDraft(rows = listOf(io.github.enricof64.eri.phone.domain.DataRow(io.github.enricof64.eri.phone.domain.Mime.NAME),
            io.github.enricof64.eri.phone.domain.DataRow(io.github.enricof64.eri.phone.domain.Mime.PHONE, mapOf("data1" to n, "data2" to "2"))),
            account = writer.defaultAccount(accounts)) to null
    }
    fun nameOf(n: String): String? = ui.contacts.firstOrNull { ct -> ct.numbers.any { ChannelChoices.keyOf(it) != null && ChannelChoices.keyOf(it) == ChannelChoices.keyOf(n) } }?.name

    val live by vm.live.collectAsStateWithLifecycle()
    val callState by vm.callState.collectAsStateWithLifecycle()
    val recAvail by vm.recorder.availability.collectAsStateWithLifecycle()
    val recState by vm.recorder.state.collectAsStateWithLifecycle()
    val meteringNow by vm.recorder.metering.collectAsStateWithLifecycle()
    val sent = stringResource(R.string.recording_sent)
    val sendFailed = stringResource(R.string.recording_failed)
    val startFailed = stringResource(R.string.recording_failed_start)
    val wifiSwitchFailed = stringResource(R.string.wifi_switch_failed)
    val wifiStillOn = stringResource(R.string.wifi_still_on)
    LaunchedEffect(ui.message) {
        val m = when (ui.message) {
            "recording_sent" -> sent
            "recording_failed" -> sendFailed
            "recording_failed_start" -> startFailed
            "wifi_switch_failed" -> wifiSwitchFailed
            "wifi_still_on" -> wifiStillOn
            else -> null
        }
        if (m != null) { Toast.makeText(ctx, m, Toast.LENGTH_LONG).show(); vm.consumeMessage() }
    }
    // P1 companion only as a secondary dialer: as the default, InCallActivity is the real screen
    val wifiPrompt by vm.wifiPrompt.collectAsStateWithLifecycle()
    wifiPrompt?.let { w -> WifiRecordDialog(w.canSwitch, onSwitch = { vm.switchToCellularAndRecord { app.wifiGuard.voiceOnWifi() } },
        onDismiss = { vm.dismissWifiPrompt() }) }
    val liveCall = live
    if (!isDefault && liveCall != null && callState == CallWatch.State.OFFHOOK) {
        LaunchedEffect(liveCall.number) { vm.brainFor(liveCall.number) }
        BackHandler { vm.closeLive() }
        InCallScreen(liveCall.name ?: liveCall.number, liveCall.number, LiveControls(
            sinceMillis = app.callWatch.offHookSince.takeIf { it > 0 } ?: liveCall.atMillis,
            realLevels = { vm.recorder.levels.value },
            recording = recState?.finished == false,
            recorder = if (!ui.connected && recAvail == RecorderAvailability.READY) RecorderAvailability.OFF else recAvail,
            onRecord = { vm.toggleRecording() },
            onRecorderHelp = { if (recAvail == RecorderAvailability.NO_PERMISSION) vm.recorder.requestPermission() },
            onSystemScreen = { vm.showSystemInCall() },
            onClose = { vm.closeLive() },
            metering = meteringNow,
        ), brain = vm.brainOf(liveCall.number)) {}
        return
    }
    editing?.let { (draft, _) ->
        BackHandler { editing = null }
        ContactEditor(draft, accounts, groupsOf = { writer.groups(it) }, onSave = { d ->
            if (writer.canWrite()) saveContact(d) else { pendingSave = d; askContacts.launch(Manifest.permission.WRITE_CONTACTS) }
        }, onCancel = { editing = null })
        return
    }
    preview?.let { (name, n) ->
        BackHandler { preview = null }
        InCallScreen(name, n, brain = vm.brainOf(n)) {
            preview = null
            vm.showAfterCall(PlacedCall(n, name, CallChannel.CELLULAR, System.currentTimeMillis()), fromCallScreen = true)
        }
        return
    }

    LaunchedEffect(number) { if (number.count(Char::isDigit) >= 9) vm.brainFor(number) }
    val brainLine = vm.brainOf(number)?.contact?.let { ct ->
        listOfNotNull(ct.name.takeIf { it.isNotBlank() }, ct.relation?.takeIf { it.isNotBlank() }, ct.lastTalk?.date?.let { stringResource(R.string.brain_last, it) })
            .joinToString(" · ").ifBlank { null }
    }
    val navBottom = with(LocalDensity.current) { WindowInsets.navigationBars.asPaddingValues().calculateBottomPadding() }

    // p2.10 (DESIGN.md §3/§4): the restyled «Scheda contatto» — ONE source of truth (`open`,
    // already set by every tap-through: Keypad's onOpenHit, Recenti's ⓘ/row, Contatti's row,
    // Favourites' long-press/Fold row). On the Fold (`wide`) with the Contatti/Recenti/Tastiera/
    // Favourites tab active it is the right-hand detail pane (§4); everywhere else (narrow) it is
    // a full-screen overlay with a back button, like the contact editor.
    val ct = open
    // p2.11 (DESIGN.md §4 Tastiera): on the Fold there is no row to tap — typing IS the
    // selection — so the live top T9 match stands in for `ct` when nothing was explicitly
    // opened. Narrow Keypad is untouched: `overlayContact` below still gates on `ct` alone, so a
    // match while dialling on a normal phone never force-opens the full-screen Scheda.
    val keypadMatch = if (wide && tab == Tab.KEYPAD) hits.firstOrNull()?.contact else null
    val detailTarget = ct ?: keypadMatch
    var schedaViewTick by remember(detailTarget?.id) { mutableStateOf(0) }
    val schedaView by androidx.compose.runtime.produceState<io.github.enricof64.eri.phone.domain.ContactView?>(null, detailTarget?.id, schedaViewTick) {
        value = detailTarget?.id?.let { id -> kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.IO) { app.contactReader.read(id) } }
    }
    LaunchedEffect(detailTarget?.id) { detailTarget?.numbers?.firstOrNull()?.let { vm.brainFor(it) } }
    // The two-pane layout exists for the whole tab (even with nothing selected — the "Seleziona
    // una persona" empty state), not only once a contact is open: gating this on `ct != null`
    // would make the Fold fall back to the full-width list until the first tap, and the empty
    // state's own `else` branch dead code.
    val wideDetailTab = wide && (tab == Tab.RECENTS || tab == Tab.CONTACTS || tab == Tab.KEYPAD || tab == Tab.FAVOURITES)
    val overlayContact = ct?.takeIf { !wideDetailTab }

    @Composable
    fun scheda(ctP: PhoneContact, wideP: Boolean, onBackP: (() -> Unit)?) {
        ContactSchedaScreen(
            contact = ctP, view = schedaView, channel = ChannelChoices.channelFor(choices, ctP.numbers),
            installed = installed, hasClone = hasClone, brain = vm.brainOf(ctP.numbers.first()), connected = ui.connected,
            recents = ui.recents, simLabel = { id -> if (sims.size >= 2) sims.firstOrNull { it.id == id }?.let { io.github.enricof64.eri.phone.domain.SimPicker.short(it) } else null },
            wide = wideP, onBack = onBackP,
            onEdit = if (ctP.id >= 0) ({
                val d = writer.load(ctP.id)
                if (d != null) { open = null; accounts = writer.accounts(); editing = d to ctP.id }
            }) else null,
            onChannel = { vm.setChannel(ctP, it) },
            sims = sims, sim = simChoices.let { vm.simFor(ctP.numbers) }, onSim = { vm.setSim(ctP.numbers, it) },
            onCall = { n, ch -> if (!wideP) open = null; call(n, ctP.name, ch, ctP.numbers) },
            onVideo = { n -> if (!app.calls.video(n, vm.simFor(ctP.numbers))) Toast.makeText(ctx, R.string.video_failed, Toast.LENGTH_SHORT).show() },
            onAddContact = if (ctP.id < 0) ({ open = null; addContact(ctP.numbers.first()) }) else null,
            onPill = { pill(ctP.numbers.first()) },
            onLinked = { a, row -> app.contactReader.linkedIntent(a, row)?.let { runCatching { ctx.startActivity(it) } } },
            onCloneChat = { if (!wideP) open = null; call(ctP.numbers.first(), ctP.name, CallChannel.WHATSAPP_CLONE, ctP.numbers) },
            onEriMessaggi = { number ->
                EriMessaggiLink.intent(ctx, BuildConfig.MESSAGGI_PACKAGE, PhoneNumbers.toE164(number) ?: number)
                    ?.let { runCatching { ctx.startActivity(it) } }
            },
            onStar = if (ctP.id >= 0) ({ on -> if (app.contactReader.setStarred(ctP.id, on)) { schedaViewTick++; vm.reload() } }) else null,
            onShare = schedaView?.let { v -> { app.contactReader.shareIntent(v)?.let { runCatching { ctx.startActivity(it) } }; Unit } },
            blocked = if (vm.canBlock()) blockTick.let { vm.isBlocked(ctP.numbers.first()) } else null,
            onBlock = { b -> setBlocked(ctP.numbers.first(), b) },
            alwaysRecord = if (app.recorder.enabled) autoChosen.let { app.autoRecord.isChosen(ctP.numbers) } else null,
            onAlwaysRecord = { on -> app.autoRecord.setChosen(ctP.numbers, on) },
            onDelete = if (ctP.id >= 0) ({ confirmDeleteContact = ctP }) else null,
            modifier = Modifier.fillMaxSize(),
        )
    }

    Box(Modifier.fillMaxSize().background(c.bg)) {
        Column(Modifier.fillMaxSize().statusBarsPadding()) {
            if (settings) {
                BackHandler { settings = false }
                SettingsHeader(stringResource(R.string.tab_eri)) { settings = false }
                EriScreen(app, vm, ui.connected, isDefault, onConnect, onPreview = { settings = false; preview = (previewName to "+00 000 000 000") },
                    onPermissions = { ask.launch(PERMISSIONS) })
                return@Column
            }
            Header(stringResource(when (tab) {
                Tab.KEYPAD -> R.string.app_title; Tab.RECENTS -> R.string.tab_recents
                Tab.CONTACTS -> R.string.tab_contacts; Tab.FAVOURITES -> R.string.tab_favourites
            }), onTune = { settings = true },
                onDeleteSweep = if (tab == Tab.RECENTS && ui.recents.isNotEmpty()) ({ confirmClearAll = true }) else null,
                // DESIGN.md §4 (Fold, list panes): the large title drops to 28sp when the pane is this narrow
                titleSize = if (wideDetailTab) 28.sp else 32.sp)
            AnimatedContent(tab, Modifier.weight(1f), transitionSpec = {
                (fadeIn() + slideInVertically { it / 24 }) togetherWith fadeOut()
            }, label = "tab") { t ->
                when (t) {
                    Tab.KEYPAD -> {
                        val keypad: @Composable () -> Unit = {
                            KeypadScreen(
                                number, { number = it; vm.setQuery(it) }, if (number.isEmpty()) emptyList() else hits,
                                { h -> ChannelChoices.channelFor(choices, h.contact.numbers) },
                                onCall = { n, name, ch -> call(n, name ?: nameOf(n), ch) },
                                onOpenHit = { open = it.contact },
                                brainLine = brainLine, hasWhatsApp = installed.isNotEmpty(),
                                sims = sims, sim = simOverride, onSim = { simOverride = it },
                                onAddContact = { addContact(it) }, onOrbLongPress = { pill(number) },
                                onVoicemail = { if (vm.voicemail() is PhoneCalls.Outcome.Failed) Toast.makeText(ctx, noVoicemail, Toast.LENGTH_SHORT).show() },
                                compact = wideDetailTab,
                                // DESIGN.md §4: the floating nav pill stays visible in the list pane too — the
                                // list panes' own ~140dp clearance, not the narrow-overlay's 110dp (p2.10).
                                modifier = Modifier.padding(bottom = (if (wideDetailTab) 140.dp else 110.dp) + navBottom),
                            )
                        }
                        if (wideDetailTab) Row(Modifier.fillMaxSize()) {
                            Box(Modifier.weight(1f)) { keypad() }
                            Box(Modifier.weight(1f)) { if (detailTarget != null) scheda(detailTarget, wideP = true, onBackP = null) else ContactSchedaEmptyState() }
                        } else keypad()
                    }
                    Tab.RECENTS -> {
                        val list: @Composable () -> Unit = {
                            RecentsScreen(ui.recents, granted[Manifest.permission.READ_CALL_LOG] == true, { ask.launch(PERMISSIONS) },
                                onCall = { r -> call(r.number, r.name, null) },
                                onOpen = { r ->
                                    open = ui.contacts.firstOrNull { c -> c.numbers.any { ChannelChoices.keyOf(it) == ChannelChoices.keyOf(r.number) } }
                                        ?: PhoneContact(-r.id, r.name ?: r.number, listOf(r.number))
                                },
                                onDelete = { ids -> delete { vm.deleteCalls(ids) } },
                                hidden = hidden,
                                onSwipeDelete = { ids ->
                                    hidden = hidden + ids
                                    scope.launch {
                                        val r = snackbar.showSnackbar(callDeleted, undoLabel, duration = SnackbarDuration.Short)
                                        if (r == SnackbarResult.ActionPerformed) hidden = hidden - ids.toSet()
                                        else delete { vm.deleteCalls(ids).also { ok -> if (!ok) hidden = hidden - ids.toSet() } }
                                    }
                                },
                                onAddContact = { addContact(it) },
                                verdictOf = { n -> ChannelChoices.keyOf(n)?.let { lookups[it] } },
                                blocked = if (vm.canBlock()) ({ n -> blockTick.let { vm.isBlocked(n) } }) else null,
                                onBlock = { n, b -> setBlocked(n, b) },
                                simLabel = { id -> if (sims.size >= 2) sims.firstOrNull { it.id == id }?.let { io.github.enricof64.eri.phone.domain.SimPicker.short(it) } else null },
                                wide = wide, selectedId = selectedRecentId, onSelect = { selectedRecentId = it })
                        }
                        if (wideDetailTab) Row(Modifier.fillMaxSize()) {
                            Box(Modifier.weight(1f)) { list() }
                            Box(Modifier.weight(1f)) { if (ct != null) scheda(ct, wideP = true, onBackP = null) else ContactSchedaEmptyState() }
                        } else list()
                    }
                    Tab.CONTACTS -> {
                        val list: @Composable () -> Unit = {
                            ContactsScreen(ui.contacts, granted[Manifest.permission.READ_CONTACTS] == true, { ask.launch(PERMISSIONS) },
                                { c -> ChannelChoices.channelFor(choices, c.numbers) }, { open = it },
                                wide = wide, selectedId = selectedContactId, onSelect = { selectedContactId = it })
                        }
                        if (wideDetailTab) Row(Modifier.fillMaxSize()) {
                            Box(Modifier.weight(1f)) { list() }
                            Box(Modifier.weight(1f)) { if (ct != null) scheda(ct, wideP = true, onBackP = null) else ContactSchedaEmptyState() }
                        } else list()
                    }
                    Tab.FAVOURITES -> {
                        // DESIGN.md §4: "Preferiti: shows only favourites" — on the Fold this is
                        // the same filtered single-column list as Recenti/Contatti (tap selects,
                        // the Scheda opens in the detail pane), NOT the phone's 3-column grid
                        // (that grid, and its tap-to-call, are a phone-only layout choice). The
                        // selection id space is shared with Contatti's (`selectedContactId`,
                        // already cleared on every tab switch and contact delete) rather than a
                        // fourth saveable var — both tabs select the same [PhoneContact.id].
                        if (wideDetailTab) Row(Modifier.fillMaxSize()) {
                            Box(Modifier.weight(1f)) {
                                FavouritesListScreen(ui.contacts, granted[Manifest.permission.READ_CONTACTS] == true, { ask.launch(PERMISSIONS) },
                                    { ct -> ChannelChoices.channelFor(choices, ct.numbers) }, { open = it },
                                    wide = true, selectedId = selectedContactId, onSelect = { selectedContactId = it })
                            }
                            Box(Modifier.weight(1f)) { if (ct != null) scheda(ct, wideP = true, onBackP = null) else ContactSchedaEmptyState() }
                        } else FavouritesScreen(ui.contacts, granted[Manifest.permission.READ_CONTACTS] == true, { ask.launch(PERMISSIONS) },
                            { ct -> ChannelChoices.channelFor(choices, ct.numbers) },
                            onCall = { ct -> call(ct.numbers.first(), ct.name, null, ct.numbers) }, onOpen = { open = it },
                            onAdd = { switchTab(Tab.CONTACTS) })
                    }
                }
            }
        }
        SnackbarHost(snackbar, Modifier.align(Alignment.BottomCenter).padding(bottom = 94.dp + navBottom))
        // The overlay Scheda is a full-screen page like the contact editor (narrow only now —
        // every `wideDetailTab` tab, Favourites included, shows it in the detail pane instead):
        // no bottom pill under it.
        if (!settings && overlayContact == null) PhoneNavBar(
            selected = tab.ordinal, missed = Recents.missedCount(ui.recents, System.currentTimeMillis() - 86_400_000L),
            onSelect = { switchTab(Tab.entries[it]) }, bottomInset = navBottom,
            onOrbTap = { pill(number.takeIf { tab == Tab.KEYPAD && it.isNotEmpty() }) },
            onOrbLongPress = { pill(number.takeIf { tab == Tab.KEYPAD && it.isNotEmpty() }) },
            modifier = Modifier.align(Alignment.BottomCenter),
        )
        overlayContact?.let { c ->
            BackHandler { open = null }
            scheda(c, wideP = false, onBackP = { open = null })
        }
    }

    ui.afterCall?.let { p ->
        AfterCallSheet(
            who = p.name ?: p.number, connected = ui.connected,
            canNoteContact = vm.brainOf(p.number)?.contact?.id?.isNotBlank() == true,
            onAction = { a, note, done -> vm.afterCall(p, note, a, done) },
            onDismiss = { vm.dismissAfterCall() },
        )
    }
    if (confirmClearAll) AlertDialog(
        onDismissRequest = { confirmClearAll = false },
        confirmButton = { TextButton({ confirmClearAll = false; delete { vm.deleteAllCalls() } }) { Text(stringResource(R.string.delete_all_calls)) } },
        dismissButton = { TextButton({ confirmClearAll = false }) { Text(stringResource(R.string.cancel)) } },
        title = { Text(stringResource(R.string.clear_all_title)) },
        text = { Text(stringResource(R.string.clear_all_body)) },
    )
    confirmDeleteContact?.let { ct ->
        AlertDialog(
            onDismissRequest = { confirmDeleteContact = null },
            confirmButton = { TextButton({
                confirmDeleteContact = null; open = null
                if (selectedContactId == ct.id) selectedContactId = null
                val run = { if (writer.delete(ct.id)) vm.reload() }
                if (writer.canWrite()) run() else { pendingDeleteId = ct.id; askContacts.launch(Manifest.permission.WRITE_CONTACTS) }
            }) { Text(stringResource(R.string.delete_contact)) } },
            dismissButton = { TextButton({ confirmDeleteContact = null }) { Text(stringResource(R.string.cancel)) } },
            title = { Text(stringResource(R.string.delete_contact_title, ct.name)) },
            text = { Text(stringResource(R.string.delete_contact_body)) },
        )
    }
    if (callLogHelp) AlertDialog(
        onDismissRequest = { callLogHelp = false },
        confirmButton = { TextButton({ callLogHelp = false }) { Text(stringResource(R.string.ok)) } },
        title = { Text(stringResource(R.string.call_log_write_title)) },
        text = { Text(stringResource(R.string.call_log_write_body)) },
    )
}

/**
 * The large title of Preferiti/Recenti/Tastiera/Contatti (DESIGN.md §2): 32sp/600, −1.1
 * tracking, with `tune` → Impostazioni and (Recenti only, non-empty) `delete_sweep` as 40dp
 * outlined circles. The orb no longer lives here: it moved to [PhoneNavBar], raised in the
 * bottom pill, so it can be reached from every tab without hiding the title.
 */
@Composable
private fun Header(title: String, onTune: () -> Unit, onDeleteSweep: (() -> Unit)? = null, titleSize: androidx.compose.ui.unit.TextUnit = 32.sp) {
    val c = BrainTheme.colors
    Row(Modifier.fillMaxWidth().padding(start = 20.dp, end = 12.dp, top = 8.dp, bottom = 8.dp),
        verticalAlignment = Alignment.CenterVertically) {
        Text(title, style = BrainType.display.copy(fontSize = titleSize, lineHeight = (titleSize.value * 1.0625f).sp), color = c.t1, modifier = Modifier.weight(1f))
        if (onDeleteSweep != null) {
            io.github.enricof64.eri.ui.components.BrainOutlineIconButton(Icons.Rounded.DeleteSweep, stringResource(R.string.delete_all_calls), onDeleteSweep, size = 40.dp)
            Spacer(Modifier.width(8.dp))
        }
        io.github.enricof64.eri.ui.components.BrainOutlineIconButton(Icons.Rounded.Tune, stringResource(R.string.open_settings), onTune, size = 40.dp)
    }
}

/** The back-navigable header of Impostazioni (unchanged for now: DESIGN.md §3 «Impostazioni» is a later PR). */
@Composable
private fun SettingsHeader(title: String, onBack: () -> Unit) {
    val c = BrainTheme.colors
    Row(Modifier.fillMaxWidth().padding(start = 4.dp, end = 12.dp, top = 8.dp, bottom = 8.dp),
        verticalAlignment = Alignment.CenterVertically) {
        IconButton(onClick = onBack) { Icon(Icons.AutoMirrored.Rounded.ArrowBack, stringResource(R.string.close), tint = c.t1) }
        Text(title, style = BrainType.screenTitle, color = c.t1, modifier = Modifier.weight(1f))
    }
}

/**
 * ERI's page (the orb at the top right): profile, «telefono predefinito» (P2 opt-in, with the
 * way back), «ID chiamante e spam» (screening role + online lookup), recording, preview,
 * limits, permissions.
 */
@Composable
private fun EriScreen(
    app: PhoneContainer, vm: PhoneViewModel, connected: Boolean, isDefault: Boolean,
    onConnect: () -> Unit, onPreview: () -> Unit, onPermissions: () -> Unit,
) {
    val c = BrainTheme.colors
    val ctx = LocalContext.current
    var confirmRole by remember { mutableStateOf(false) }
    val roleLauncher = rememberLauncherForActivityResult(ActivityResultContracts.StartActivityForResult()) { vm.reload() }
    val spamOn by app.spam.on.collectAsStateWithLifecycle()
    val recorder by app.recorder.availability.collectAsStateWithLifecycle()

    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(horizontal = 14.dp).padding(bottom = 40.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp)) {
        BrainCard {
            BrainCardHeader(stringResource(R.string.eri_profile_title), trailing = { EriOrb(size = 28.dp, style = OrbStyle.TopBar) })
            Spacer(Modifier.height(6.dp))
            Text(stringResource(if (connected) R.string.eri_connected else R.string.eri_not_connected), style = BrainType.bodySmall, color = c.t2)
            if (!connected) { Spacer(Modifier.height(10.dp)); BrainButton(stringResource(R.string.eri_connect), onConnect) }
            Spacer(Modifier.height(6.dp))
            Text(stringResource(R.string.pill_hint), style = BrainType.meta, color = c.t3)
        }
        BrainCard {
            BrainCardHeader(stringResource(R.string.role_title))
            Spacer(Modifier.height(6.dp))
            Text(stringResource(if (isDefault) R.string.role_on else R.string.role_off), style = BrainType.bodySmall, color = c.t2)
            Spacer(Modifier.height(10.dp))
            if (isDefault) BrainButton(stringResource(R.string.role_back), { runCatching { ctx.startActivity(RoleGate.manageDefaultsIntent()) } }, filled = false)
            else if (vm.roleAvailable()) BrainButton(stringResource(R.string.role_make), { confirmRole = true })
        }
        // G4: what the default dialer needs to ring at all, each with its deep link
        if (isDefault && !androidx.core.app.NotificationManagerCompat.from(ctx).areNotificationsEnabled()) BrainCard {
            BrainCardHeader(stringResource(R.string.notif_off_title))
            Spacer(Modifier.height(6.dp))
            Text(stringResource(R.string.notif_off_body), style = BrainType.bodySmall, color = c.t2)
            Spacer(Modifier.height(10.dp))
            BrainButton(stringResource(R.string.grant), { runCatching {
                ctx.startActivity(android.content.Intent(android.provider.Settings.ACTION_APP_NOTIFICATION_SETTINGS)
                    .putExtra(android.provider.Settings.EXTRA_APP_PACKAGE, ctx.packageName).addFlags(android.content.Intent.FLAG_ACTIVITY_NEW_TASK))
            } })
        }
        if (isDefault && !app.provider.has(Manifest.permission.READ_PHONE_STATE)) BrainCard {
            BrainCardHeader(stringResource(R.string.phone_state_title))
            Spacer(Modifier.height(6.dp))
            Text(stringResource(R.string.phone_state_body), style = BrainType.bodySmall, color = c.t2)
            Spacer(Modifier.height(10.dp))
            BrainButton(stringResource(R.string.grant), onPermissions)
        }
        if (isDefault) BrainCard {
            BrainCardHeader(stringResource(R.string.blocked_title))
            Spacer(Modifier.height(6.dp))
            BrainButton(stringResource(R.string.blocked_manage), { runCatching {
                ctx.startActivity(ctx.getSystemService(android.telecom.TelecomManager::class.java).createManageBlockedNumbersIntent()
                    .addFlags(android.content.Intent.FLAG_ACTIVITY_NEW_TASK))
            } }, filled = false)
        }
        // checked before AND after the switch: the owner's Fold had the appop on «deny» (§189.25)
        if (!FullScreen.allowed(ctx)) BrainCard {
            BrainCardHeader(stringResource(R.string.fsi_title))
            Spacer(Modifier.height(6.dp))
            Text(stringResource(R.string.fsi_body), style = BrainType.bodySmall, color = c.t2)
            Spacer(Modifier.height(10.dp))
            BrainButton(stringResource(R.string.grant), { runCatching { ctx.startActivity(FullScreen.settings(ctx)) } })
        }
        BrainCard {
            BrainCardHeader(stringResource(R.string.replies_title))
            Spacer(Modifier.height(6.dp))
            val replies by app.replies.list.collectAsStateWithLifecycle()
            val defaults = listOf(stringResource(R.string.reply_busy), stringResource(R.string.reply_later), stringResource(R.string.reply_driving))
            var draft by remember(replies) { mutableStateOf(replies.ifEmpty { defaults } + List((3 - replies.ifEmpty { defaults }.size).coerceAtLeast(0)) { "" }) }
            draft.forEachIndexed { i, t ->
                androidx.compose.material3.OutlinedTextField(t, { v -> draft = draft.toMutableList().also { it[i] = v.take(160) } },
                    Modifier.fillMaxWidth().padding(vertical = 3.dp), singleLine = true)
            }
            Spacer(Modifier.height(8.dp))
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                BrainButton(stringResource(R.string.save), { app.replies.set(draft) })
                if (draft.size < 5) BrainButton(stringResource(R.string.add_reply), { draft = draft + "" }, filled = false)
            }
        }
        BrainCard {
            BrainCardHeader(stringResource(R.string.spam_title), trailing = { BrainSwitch(spamOn, { app.spam.set(it) }, enabled = connected) })
            Spacer(Modifier.height(6.dp))
            Text(stringResource(R.string.spam_body), style = BrainType.bodySmall, color = c.t2)
        }
        BrainCard {
            var on by remember { mutableStateOf(app.recorder.enabled) }
            BrainCardHeader(stringResource(R.string.rec_title), trailing = { BrainSwitch(on, { on = it; app.recorder.enabled = it }) })
            Spacer(Modifier.height(6.dp))
            Text(stringResource(R.string.rec_body), style = BrainType.bodySmall, color = c.t2)
            Spacer(Modifier.height(6.dp))
            Text(stringResource(recorderReason(recorder)), style = BrainType.meta, color = c.t3)
            if (recorder == RecorderAvailability.NO_PERMISSION) {
                Spacer(Modifier.height(10.dp)); BrainButton(stringResource(R.string.rec_allow), { app.recorder.requestPermission() }, filled = false)
            }
            if (on) {
                var wifi by remember { mutableStateOf(app.wifiGuard.autoSwitch) }
                Spacer(Modifier.height(10.dp))
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(stringResource(R.string.wifi_auto_title), style = BrainType.bodySmall, color = c.t1, modifier = Modifier.weight(1f))
                    BrainSwitch(wifi, { wifi = it; app.wifiGuard.autoSwitch = it })
                }
                Text(stringResource(R.string.wifi_auto_body), style = BrainType.meta, color = c.t3)
            }
            // §189.25: Shizuku stops when USB is plugged/unplugged and at every reboot
            if (on && recorder == RecorderAvailability.NO_SHIZUKU) {
                Spacer(Modifier.height(8.dp))
                Text(stringResource(R.string.shizuku_guide), style = BrainType.meta, color = c.t2)
                Spacer(Modifier.height(8.dp))
                BrainButton(stringResource(R.string.shizuku_open), {
                    ctx.packageManager.getLaunchIntentForPackage(io.github.enricof64.eri.phone.recording.ShizukuApp.PACKAGE)?.let { runCatching { ctx.startActivity(it) } }
                }, filled = false)
            }
            if (!connected && on) Text(stringResource(R.string.rec_needs_profile), style = BrainType.meta, color = c.t3)
            if (on) {
                Spacer(Modifier.height(10.dp))
                val mode by app.autoRecord.mode.collectAsStateWithLifecycle()
                io.github.enricof64.eri.ui.components.Overline(stringResource(R.string.autorec_title))
                Spacer(Modifier.height(6.dp))
                val modes = io.github.enricof64.eri.phone.domain.AutoRecordMode.entries
                io.github.enricof64.eri.ui.components.BrainSegmented(
                    listOf(stringResource(R.string.autorec_off), stringResource(R.string.autorec_all), stringResource(R.string.autorec_unknown), stringResource(R.string.autorec_chosen)),
                    modes.indexOf(mode), { app.autoRecord.setMode(modes[it]) })
                Spacer(Modifier.height(6.dp))
                Text(stringResource(R.string.autorec_hint), style = BrainType.meta, color = c.t3)
            }
        }
        // §189.30: the orb with the real voices without recording (meter only, opt-in)
        BrainCard {
            var meter by remember { mutableStateOf(app.recorder.meterEnabled) }
            BrainCardHeader(stringResource(R.string.meter_title), trailing = { BrainSwitch(meter, { meter = it; app.recorder.meterEnabled = it }) })
            Spacer(Modifier.height(6.dp))
            Text(stringResource(R.string.meter_body), style = BrainType.bodySmall, color = c.t2)
            if (meter && !app.recorder.shellReady()) {
                Spacer(Modifier.height(6.dp))
                Text(stringResource(R.string.meter_needs_shizuku), style = BrainType.meta, color = c.t3)
            }
        }
        // §189.27: record other apps' calls (Teams, WhatsApp…), a quiet notification, no overlay
        BrainCard {
            var voipOn by remember { mutableStateOf(app.voipPrefs.enabled) }
            BrainCardHeader(stringResource(R.string.voip_title), trailing = {
                BrainSwitch(voipOn, { voipOn = it; app.voipPrefs.enabled = it; io.github.enricof64.eri.phone.incall.VoipMonitorService.sync(ctx) })
            })
            Spacer(Modifier.height(6.dp))
            Text(stringResource(R.string.voip_body), style = BrainType.bodySmall, color = c.t2)
            if (voipOn) {
                val voipMap by app.voipPrefs.map.collectAsStateWithLifecycle()
                Spacer(Modifier.height(10.dp))
                io.github.enricof64.eri.ui.components.Overline(stringResource(R.string.voip_apps))
                io.github.enricof64.eri.phone.domain.VoipApps.KNOWN.forEach { (pkg, label) ->
                    val pref = io.github.enricof64.eri.phone.domain.VoipPref.of(voipMap[pkg])
                    Row(Modifier.fillMaxWidth().padding(vertical = 4.dp), verticalAlignment = Alignment.CenterVertically) {
                        Text(label, style = BrainType.body, color = c.t1, modifier = Modifier.weight(1f))
                        val prefs = io.github.enricof64.eri.phone.domain.VoipPref.entries
                        io.github.enricof64.eri.ui.components.BrainSegmented(
                            listOf(stringResource(R.string.voip_ask), stringResource(R.string.voip_never)),
                            prefs.indexOf(pref), { app.voipPrefs.set(pkg, prefs[it]) }, modifier = Modifier.width(200.dp))
                    }
                }
            }
        }
        BrainCard {
            BrainCardHeader(stringResource(R.string.eri_preview_title))
            Spacer(Modifier.height(6.dp))
            Text(stringResource(R.string.eri_preview_body), style = BrainType.bodySmall, color = c.t2)
            Spacer(Modifier.height(10.dp))
            BrainButton(stringResource(R.string.preview_incall), onPreview, filled = false)
        }
        if (BuildConfig.DEBUG) BrainCard {
            // §189.28: what each Android SIM source returns (ids masked) — for a screenshot when the chip misbehaves
            var diag by remember { mutableStateOf<List<String>?>(null) }
            BrainCardHeader(stringResource(R.string.sim_diag_title))
            Spacer(Modifier.height(8.dp))
            BrainButton(stringResource(R.string.sim_diag_run), {
                diag = runCatching { app.calls.simSources().log }.getOrElse { listOf("error: ${it.message}") }
            }, filled = false)
            diag?.let { lines ->
                Spacer(Modifier.height(8.dp))
                Text(lines.joinToString("\n"), style = BrainType.mono, color = c.t2)
            }
        }
        if (BuildConfig.DEBUG) BrainCard {
            // G25: the debug-only call simulator (src/debug)
            BrainCardHeader("Simulatore chiamate (debug)")
            Spacer(Modifier.height(10.dp))
            BrainButton("Apri il simulatore", { runCatching {
                ctx.startActivity(android.content.Intent().setClassName(ctx.packageName, "io.github.enricof64.eri.phone.debug.SimulatorActivity")
                    .addFlags(android.content.Intent.FLAG_ACTIVITY_NEW_TASK))
            } }, filled = false)
        }
        BrainCard {
            BrainCardHeader(stringResource(R.string.eri_limits_title))
            Spacer(Modifier.height(6.dp))
            Text(stringResource(R.string.eri_limits_body), style = BrainType.bodySmall, color = c.t2)
        }
        BrainCard {
            BrainCardHeader(stringResource(R.string.eri_permissions_title))
            Spacer(Modifier.height(6.dp))
            Text(stringResource(R.string.eri_permissions_body), style = BrainType.bodySmall, color = c.t2)
            Spacer(Modifier.height(10.dp))
            BrainButton(stringResource(R.string.grant), onPermissions, filled = false)
        }
    }
    if (confirmRole) AlertDialog(
        onDismissRequest = { confirmRole = false },
        confirmButton = { TextButton({ confirmRole = false; vm.roleRequestIntent()?.let { roleLauncher.launch(it) } }) { Text(stringResource(R.string.role_make_short)) } },
        dismissButton = { TextButton({ confirmRole = false }) { Text(stringResource(R.string.cancel)) } },
        title = { Text(stringResource(R.string.role_warn_title)) },
        text = { Text(stringResource(R.string.role_warn_body)) },
    )
}
