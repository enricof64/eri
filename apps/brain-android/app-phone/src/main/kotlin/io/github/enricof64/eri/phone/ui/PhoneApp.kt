// SPDX-License-Identifier: MPL-2.0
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
import androidx.compose.foundation.layout.fillMaxHeight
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
import io.github.enricof64.eri.phone.data.ContactsWriter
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
import io.github.enricof64.eri.phone.phoneContainer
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
import io.github.enricof64.eri.phone.data.EriChatCall
import io.github.enricof64.eri.phone.data.EriPill
import io.github.enricof64.eri.phone.domain.AssistantFavourite
import io.github.enricof64.eri.shared.model.AssistantNames
import io.github.enricof64.eri.shared.profile.assistantName
import io.github.enricof64.eri.phone.data.PhoneCalls
import io.github.enricof64.eri.phone.data.RoleGate
import io.github.enricof64.eri.phone.data.FullScreen
import io.github.enricof64.eri.phone.domain.CallChannel
import io.github.enricof64.eri.phone.domain.ChannelChoices
import io.github.enricof64.eri.phone.domain.PhoneContact
import io.github.enricof64.eri.phone.domain.RecorderAvailability
import io.github.enricof64.eri.phone.domain.Recents
import io.github.enricof64.eri.phone.domain.RecentKind
import io.github.enricof64.eri.shared.calls.PhoneNumbers
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.phone.resources.*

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
 * ERI Phone (SPEC §189). Bottom bar: Preferiti · Recenti · Tastiera · Contatti. The orb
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
    val confirmCall by app.callConfirm.on.collectAsStateWithLifecycle()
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
    // the person page (relations, timeline, commitments...) over the contact: the person's number and the saved contact it came from (null = none)
    var personPage by remember { mutableStateOf<Pair<Long, PhoneContact?>?>(null) }
    var preview by remember { mutableStateOf<Pair<String, String>?>(null) }
    var callLogHelp by remember { mutableStateOf(false) }
    var pendingDelete by remember { mutableStateOf<(() -> Boolean)?>(null) }
    var installed by remember { mutableStateOf(vm.installedWhatsApps()) }
    var hasClone by remember { mutableStateOf(false) }
    // contact editor (§189.18): (the loaded contact or a blank one, its contact id)
    var editing by remember { mutableStateOf<Pair<ContactDraft, Long?>?>(null) }
    var contactProblem by remember { mutableStateOf<ContactsWriter.Loaded?>(null) }
    // SPEC §319: the number being added to an existing contact («Add number»: blank), and the picker's number
    var addingNumber by remember { mutableStateOf<String?>(null) }
    var pickingFor by remember { mutableStateOf<String?>(null) }
    var accounts by remember { mutableStateOf(emptyList<ContactAccount>()) }
    var pendingSave by remember { mutableStateOf<ContactDraft?>(null) }
    var confirmDeleteContact by remember { mutableStateOf<PhoneContact?>(null) }
    var pendingDeleteId by remember { mutableStateOf<Long?>(null) }
    // a favourites/contact write waiting for WRITE_CONTACTS (asked the first time, like the editor's save)
    var pendingWrite by remember { mutableStateOf<(() -> Unit)?>(null) }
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
    var showPerms by rememberSaveable { mutableStateOf(false) }
    var granted by remember { mutableStateOf(PERMISSIONS.associateWith { app.provider.has(it) }) }
    val ask = rememberLauncherForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) {
        PermissionStatus.markAsked(ctx, PERMISSIONS.toList())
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
    val saveFailed = stringResource(Res.string.contact_save_failed)
    val writeDenied = stringResource(Res.string.contact_write_denied)
    val callDeleted = stringResource(Res.string.call_deleted)
    val favouriteFailed = stringResource(R.string.favourite_failed)
    val undoLabel = stringResource(Res.string.undo)
    fun saveContact(d: ContactDraft) {
        val before = editing?.first?.takeIf { it.rawId != null }
        val ok = writer.save(before, d)
        if (ok) { editing = null; addingNumber = null; vm.reload() } else Toast.makeText(ctx, saveFailed, Toast.LENGTH_SHORT).show()
    }
    val askContacts = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { ok ->
        val d = pendingSave; pendingSave = null
        val del = pendingDeleteId; pendingDeleteId = null
        val w = pendingWrite; pendingWrite = null
        if (ok) w?.invoke()
        if (ok && del != null && writer.delete(del)) vm.reload()
        if (ok && d != null) saveContact(d) else if (!ok) Toast.makeText(ctx, writeDenied, Toast.LENGTH_LONG).show()
    }
    // The system questions come after one sentence that says what they are for (they used to open with no context).
    var explainPermissions by rememberSaveable { mutableStateOf(granted.values.any { !it }) }
    if (explainPermissions) {
        AlertDialog(
            onDismissRequest = { explainPermissions = false },
            text = { Text(stringResource(R.string.perm_intro)) },
            confirmButton = { TextButton(onClick = { explainPermissions = false; ask.launch(PERMISSIONS) }) { Text(stringResource(R.string.perm_intro_continue)) } },
            dismissButton = { TextButton(onClick = { explainPermissions = false }) { Text(stringResource(R.string.perm_intro_not_now)) } },
        )
    }
    if (showPerms) PermissionsDialog(onDismiss = { showPerms = false }, onChanged = { granted = PERMISSIONS.associateWith { app.provider.has(it) }; vm.reload() })
    LifecycleEventEffect(Lifecycle.Event.ON_RESUME) {
        installed = vm.installedWhatsApps()
        hasClone = io.github.enricof64.eri.phone.data.WhatsAppClone.find(ctx) != null
        granted = PERMISSIONS.associateWith { app.provider.has(it) }
        vm.onResume()
    }
    LaunchedEffect(dialRequest) { dialRequest?.let { number = it; vm.setQuery(it); switchTab(Tab.KEYPAD); settings = false; onDialHandled() } }
    LaunchedEffect(tabRequest) { tabRequest?.let { switchTab(it); settings = false; onTabHandled() } }
    val failed = stringResource(Res.string.call_failed)
    val previewName = stringResource(Res.string.preview_name)
    val noPill = stringResource(Res.string.pill_missing, assistantLabel())
    val noVoicemail = stringResource(Res.string.no_voicemail)
    val blockedToast = stringResource(Res.string.blocked_done)
    var blockTick by remember { mutableStateOf(0) }
    fun setBlocked(n: String, b: Boolean) { if (vm.setBlocked(n, b)) { blockTick++; if (b) Toast.makeText(ctx, blockedToast, Toast.LENGTH_SHORT).show() } }
    // seeing Recenti (also with the app brought back to it, or a call arriving while it is open)
    // marks the missed calls seen: the badge goes, and as default dialer the call log + Telecom notification too
    val newestMissed = ui.recents.firstOrNull { it.kind == RecentKind.MISSED }?.atMillis ?: 0L
    LaunchedEffect(tab, isDefault, newestMissed) { if (tab == Tab.RECENTS) vm.markMissedSeen() }
    fun call(n: String, name: String?, ch: CallChannel?, numbers: List<String> = listOf(n), simOv: String? = simOverride) {
        // §189.30: the call screen grows out of the avatar the call was started from
        io.github.enricof64.eri.phone.domain.CallOrigin.arm(name ?: n, System.currentTimeMillis())
        val out = vm.call(n, name, ch, numbers, simOv)
        if (out is PhoneCalls.Outcome.Failed) Toast.makeText(ctx, failed, Toast.LENGTH_SHORT).show()
    }
    fun pill(n: String? = null) {
        val i = EriPill.intent(ctx, BuildConfig.SECOND_BRAIN_PACKAGE, n)
        if (i == null) Toast.makeText(ctx, noPill, Toast.LENGTH_SHORT).show() else runCatching { ctx.startActivity(i) }
    }
    // The assistant's name as cached from /v1/me (never stored by this app): re-read when the profile state changes.
    val profileState by app.profiles.state.collectAsStateWithLifecycle()
    // video-call invites: hidden unless the server says `video_calls` (default off, also offline)
    val videoCap = io.github.enricof64.eri.ui.video.rememberVideoCapability(app.profiles, app.http)
    var videoInvite by remember { mutableStateOf<io.github.enricof64.eri.ui.video.VideoInviteRequest?>(null) }
    val assistantName = remember(profileState) { app.profiles.assistantName() }
    // This app never read /v1/me, so a profile imported from another app kept the name it had then (or none → ERI).
    // Refresh it (cached in the profile, same call as the other apps) at start, on every resume and when Favourites/Keypad
    // open (also for the car contact, which has to follow a rename made while the app was closed); short timeout, off the UI path, a failure keeps the last cached name.
    val nameProfileId = profileState.active?.id
    val nameResumes = remember { androidx.compose.runtime.mutableIntStateOf(0) }
    LifecycleEventEffect(Lifecycle.Event.ON_RESUME) { nameResumes.intValue++ }
    var nameLastAt by remember { mutableStateOf<Long?>(null) }
    androidx.compose.runtime.LaunchedEffect(nameProfileId, nameResumes.intValue, tab == Tab.FAVOURITES || tab == Tab.KEYPAD) {
        val id = nameProfileId ?: return@LaunchedEffect
        val now = System.currentTimeMillis()
        if (!AssistantFavourite.refreshDue(nameLastAt, now)) return@LaunchedEffect
        nameLastAt = now
        // `/v1/me` straight (not refreshAssistantName, which hides a failure behind the cached name): a failure is
        // logged and does NOT start the 30 s throttle, so the next tab switch or resume asks again.
        try {
            val me = kotlinx.coroutines.withTimeout(AssistantFavourite.REFRESH_TIMEOUT_MS) { app.repository.apiFor(id).me() }
            app.repository.applyMe(id, me)
        } catch (e: kotlinx.coroutines.CancellationException) {
            throw e
        } catch (e: Exception) {
            nameLastAt = null
            android.util.Log.w("EriPhone", "assistant name refresh failed: ${e::class.simpleName} ${(e as? io.github.enricof64.eri.shared.net.BrainApiException)?.code.orEmpty()}")
        }
    }
    // The car contact (opt-in) follows the name, the sign-in and the permissions: re-decided whenever one of them changes or on resume.
    androidx.compose.runtime.LaunchedEffect(assistantName, nameProfileId, nameResumes.intValue) {
        kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.IO) { runCatching { io.github.enricof64.eri.phone.carcall.AssistantCarSync.sync(app) } }
    }
    val noAccount = androidx.compose.ui.res.stringResource(R.string.assistant_call_no_account, AssistantNames.isolate(assistantName))
    fun callAssistant() {
        val chat = EriChatCall.intent(ctx, BuildConfig.CHAT_PACKAGE)
        when (AssistantFavourite.tap(hasProfile = profileState.active != null, chatInstalled = chat != null)) {
            // the call runs inside this app (own call screen, same assistant socket as Chat's voice mode)
            AssistantFavourite.Tap.START_CALL -> runCatching {
                ctx.startActivity(android.content.Intent(ctx, io.github.enricof64.eri.phone.assistantcall.AssistantCallActivity::class.java))
            }
            // no account on this phone: ERI Chat may have one
            AssistantFavourite.Tap.CHAT_CALL -> runCatching { ctx.startActivity(chat) }
            AssistantFavourite.Tap.NO_ACCOUNT -> Toast.makeText(ctx, noAccount, Toast.LENGTH_LONG).show()
        }
    }
    fun withWrite(run: () -> Unit) {
        if (writer.canWrite()) run() else { pendingWrite = run; askContacts.launch(Manifest.permission.WRITE_CONTACTS) }
    }
    fun setStarred(id: Long, on: Boolean, then: () -> Unit = {}) = withWrite {
        if (app.contactReader.setStarred(id, on)) { vm.reload(); then() } else Toast.makeText(ctx, favouriteFailed, Toast.LENGTH_LONG).show()
    }
    // contact id + the numbers to choose from, while the «which number?» sheet is open
    var pickingFavourite by remember { mutableStateOf<Pair<Long, io.github.enricof64.eri.phone.domain.FavouriteNumberChoice.Decision.Ask>?>(null) }
    fun editToAdd(contactId: Long, number: String) {
        val r = writer.loadResult(contactId)
        if (r is ContactsWriter.Loaded.Ok) { accounts = writer.accounts(); addingNumber = number; editing = r.draft to contactId } else contactProblem = r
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
    val sent = stringResource(Res.string.recording_sent)
    val sendFailed = stringResource(Res.string.recording_failed)
    val startFailed = stringResource(R.string.recording_failed_start)
    val wifiSwitchFailed = stringResource(Res.string.wifi_switch_failed)
    val wifiStillOn = stringResource(Res.string.wifi_still_on)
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
        BackHandler { editing = null; addingNumber = null }
        ContactEditor(draft, accounts, groupsOf = { writer.groups(it) }, onSave = { d ->
            if (writer.canWrite()) saveContact(d) else { pendingSave = d; askContacts.launch(Manifest.permission.WRITE_CONTACTS) }
        }, onCancel = { editing = null; addingNumber = null }, addNumber = addingNumber)
        return
    }
    pickingFor?.let { n ->
        BackHandler { pickingFor = null }
        ContactPickerScreen(n, ui.contacts, onPick = { ct -> pickingFor = null; editToAdd(ct.id, n) }, onCancel = { pickingFor = null })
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
        listOfNotNull(ct.name.takeIf { it.isNotBlank() }, ct.relation?.takeIf { it.isNotBlank() }, ct.lastTalk?.date?.let { stringResource(Res.string.brain_last, it) })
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
    // opening a card (from the search results, say) must not leave the search field's keyboard up over it
    val focusManager = androidx.compose.ui.platform.LocalFocusManager.current
    val keyboard = androidx.compose.ui.platform.LocalSoftwareKeyboardController.current
    LaunchedEffect(ct) { if (ct != null) { focusManager.clearFocus(); keyboard?.hide() } }
    // The two-pane layout exists for the whole tab (even with nothing selected — the "Seleziona
    // una persona" empty state), not only once a contact is open: gating this on `ct != null`
    // would make the Fold fall back to the full-width list until the first tap, and the empty
    // state's own `else` branch dead code.
    val wideDetailTab = wide && (tab == Tab.RECENTS || tab == Tab.CONTACTS || tab == Tab.KEYPAD || tab == Tab.FAVOURITES)
    val overlayContact = ct?.takeIf { !wideDetailTab }

    pickingFavourite?.let { (id, ask) ->
        FavouriteNumberSheet(ask.options, ask.preselected, onDismiss = { pickingFavourite = null }, onPick = { n ->
            pickingFavourite = null
            // the choice is stored first (needs no permission), then the contact is starred like before
            app.provider.favouriteNumbers.set(id, n)
            setStarred(id, true) { schedaViewTick++ }
        })
    }

    @Composable
    fun scheda(opened: PhoneContact, wideP: Boolean, onBackP: (() -> Unit)?) {
        // the freshly loaded contact when there is one: its numbers are re-ordered after the person picks another favourite
        val ctP = if (opened.id >= 0) ui.contacts.firstOrNull { it.id == opened.id } ?: opened else opened
        ContactSchedaScreen(
            contact = ctP, view = schedaView, channel = ChannelChoices.channelFor(choices, ctP.numbers),
            installed = installed, hasClone = hasClone, brain = vm.brainOf(ctP.numbers.first()), brainSavedAt = vm.brainSavedAtOf(ctP.numbers.first()), connected = ui.connected,
            recents = ui.recents, simLabel = { id -> if (sims.size >= 2) sims.firstOrNull { it.id == id }?.let { io.github.enricof64.eri.phone.domain.SimPicker.short(it) } else null },
            wide = wideP, onBack = onBackP,
            onEdit = if (ctP.id >= 0) ({
                val r = writer.loadResult(ctP.id)
                if (r is ContactsWriter.Loaded.Ok) { open = null; accounts = writer.accounts(); editing = r.draft to ctP.id }
                else contactProblem = r
            }) else null,
            onChannel = { vm.setChannel(ctP, it) },
            sims = sims, sim = simChoices.let { vm.simFor(ctP.numbers) }, onSim = { vm.setSim(ctP.numbers, it) },
            // the SIM is the one chosen on this card («SIM per questo contatto»): the keypad's per-call override must not leak in
            onCall = { n, ch -> if (!wideP) open = null; call(n, ctP.name, ch, ctP.numbers, simOv = null) },
            onVideo = { n -> if (!app.calls.video(n, vm.simFor(ctP.numbers))) Toast.makeText(ctx, R.string.video_failed, Toast.LENGTH_SHORT).show() },
            onAddContact = if (ctP.id < 0) ({ open = null; addContact(ctP.numbers.first()) }) else null,
            onAddToExisting = if (ctP.id < 0) ({ open = null; pickingFor = ctP.numbers.first() }) else null,
            onAddNumber = if (ctP.id >= 0) ({ open = null; editToAdd(ctP.id, "") }) else null,
            onInviteVideo = if (videoCap.enabled) ({
                videoInvite = io.github.enricof64.eri.ui.video.VideoInviteRequest(io.github.enricof64.eri.ui.video.VideoInviteMode.SEND,
                    io.github.enricof64.eri.phone.domain.VideoInviteNumbers.candidates(schedaView?.phones.orEmpty(), ctP.numbers), ctP.name)
            }) else null,
            onPill = { pill(ctP.numbers.first()) },
            onLinked = { a, row -> app.contactReader.linkedIntent(a, row)?.let { runCatching { ctx.startActivity(it) } } },
            onCloneChat = { n -> if (!wideP) open = null; call(n ?: ctP.numbers.first(), ctP.name, CallChannel.WHATSAPP_CLONE, ctP.numbers, simOv = null) },
            onPreferred = if (ctP.id >= 0) ({ n -> app.provider.favouriteNumbers.set(ctP.id, n); schedaViewTick++; vm.reload() }) else null,
            onEriMessaggi = { number ->
                EriMessaggiLink.intent(ctx, BuildConfig.MESSAGGI_PACKAGE, PhoneNumbers.toE164(number) ?: number)
                    ?.let { runCatching { ctx.startActivity(it) } }
            },
            onStar = if (ctP.id >= 0) ({ on ->
                // several numbers: the person says WHICH one becomes the favourite (one number = starred straight away)
                val d = if (on) io.github.enricof64.eri.phone.domain.FavouriteNumberChoice.decide(schedaView?.phones.orEmpty(), ctP.numbers) else null
                if (d is io.github.enricof64.eri.phone.domain.FavouriteNumberChoice.Decision.Ask) pickingFavourite = ctP.id to d
                else setStarred(ctP.id, on) { schedaViewTick++ }
            }) else null,
            onShare = schedaView?.let { v -> { app.contactReader.shareIntent(v)?.let { runCatching { ctx.startActivity(it) } }; Unit } },
            blocked = if (vm.canBlock()) blockTick.let { vm.isBlocked(ctP.numbers.first()) } else null,
            onBlock = { b -> setBlocked(ctP.numbers.first(), b) },
            alwaysRecord = if (app.recorder.enabled) autoChosen.let { app.autoRecord.isChosen(ctP.numbers) } else null,
            onAlwaysRecord = { on -> app.autoRecord.setChosen(ctP.numbers, on) },
            onDelete = if (ctP.id >= 0) ({ confirmDeleteContact = ctP }) else null,
            onPerson = vm.brainOf(ctP.numbers.first())?.contact?.id?.toLongOrNull()?.let { pid -> { personPage = pid to ctP } },
            modifier = Modifier.fillMaxSize(),
        )
    }

    Box(Modifier.fillMaxSize().background(c.bg)) {
        // DESIGN.md §4: the NavigationRail replaces the floating bottom pill entirely on the
        // Fold — never both at once (stage 1, #202, explicitly deferred this; no stage since
        // built it, so every tab's own wide list+detail split kept the pill underneath until
        // now). `settings = false` on a rail tap: it is the only always-visible nav surface on
        // the Fold, so picking a destination while Impostazioni is open must also leave it,
        // same as tapping a tab would if the pill were still there to tap.
        Row(Modifier.fillMaxSize()) {
            if (wide) PhoneNavRail(
                selected = tab.ordinal, missed = Recents.unseenMissed(ui.recents, ui.missedSeenAt, System.currentTimeMillis()),
                settingsOpen = settings,
                onSelect = { settings = false; switchTab(Tab.entries[it]) },
                onOrbTap = { pill(number.takeIf { tab == Tab.KEYPAD && it.isNotEmpty() }) },
                onOrbLongPress = { pill(number.takeIf { tab == Tab.KEYPAD && it.isNotEmpty() }) },
                onTune = { settings = true },
            )
            Box(Modifier.weight(1f).fillMaxSize()) {
                Column(Modifier.fillMaxSize().statusBarsPadding()) {
                    if (settings) {
                        BackHandler { settings = false }
                        SettingsHeader(stringResource(Res.string.open_settings)) { settings = false }
                        EriScreen(app, vm, ui.connected, isDefault, assistantName, onConnect, onPreview = { settings = false; preview = (previewName to "+00 000 000 000") },
                            onPermissions = { showPerms = true })
                        return@Column
                    }
                    Header(stringResource(when (tab) {
                        Tab.KEYPAD -> R.string.app_title; Tab.RECENTS -> R.string.tab_recents
                        Tab.CONTACTS -> R.string.tab_contacts; Tab.FAVOURITES -> R.string.tab_favourites
                    }), onTune = { settings = true },
                        onDeleteSweep = if (tab == Tab.RECENTS && ui.recents.isNotEmpty()) ({ confirmClearAll = true }) else null,
                        // DESIGN.md §4 (Fold, list panes): the large title drops to 28sp when the pane is this narrow,
                        // and `tune` itself drops out — it now lives at the bottom of PhoneNavRail, to its left.
                        titleSize = if (wideDetailTab) 28.sp else 32.sp, showTune = !wideDetailTab)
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
                                        onAddContact = { addContact(it) }, onAddToExisting = { pickingFor = it }, onOrbLongPress = { pill(number) },
                                        onVoicemail = { if (vm.voicemail() is PhoneCalls.Outcome.Failed) Toast.makeText(ctx, noVoicemail, Toast.LENGTH_SHORT).show() },
                                        compact = wideDetailTab,
                                        assistantName = assistantName, onAssistant = ::callAssistant,
                                        onVideo = if (videoCap.enabled) ({ n ->
                                            videoInvite = io.github.enricof64.eri.ui.video.VideoInviteRequest(
                                                if (n.isBlank()) io.github.enricof64.eri.ui.video.VideoInviteMode.HOST else io.github.enricof64.eri.ui.video.VideoInviteMode.SEND,
                                                if (n.isBlank()) emptyList() else listOf(n), nameOf(n))
                                        }) else null,
                                        // The Fold's list pane has no floating pill under it any more (PhoneNavRail
                                        // is to its left, not underneath): 40dp plain breathing room, not the old
                                        // 140dp pill clearance. Narrow's 110dp (full-screen, pill still at the
                                        // bottom there) is untouched.
                                        modifier = Modifier.padding(bottom = (if (wideDetailTab) 40.dp else 110.dp) + navBottom),
                                    )
                                }
                                if (wideDetailTab) Row(Modifier.fillMaxSize()) {
                                    // DESIGN.md §4: list pane 400dp, detail pane the rest — not a 50/50 split
                                    // (keeps the detail's cards clear of the hinge, which sits past 84+400=484dp).
                                    Box(Modifier.width(400.dp).fillMaxHeight()) { keypad() }
                                    Box(Modifier.weight(1f)) { if (detailTarget != null) scheda(detailTarget, wideP = true, onBackP = null) else ContactSchedaEmptyState() }
                                } else keypad()
                            }
                            Tab.RECENTS -> {
                                val list: @Composable () -> Unit = {
                                    RecentsScreen(ui.recents, granted[Manifest.permission.READ_CALL_LOG] == true, { ask.launch(PERMISSIONS) },
                                        onCall = { r -> if (r.source == io.github.enricof64.eri.phone.domain.WaMissed.SOURCE) openWhatsApp(ctx) else call(r.number, r.name, null) },
                                        onOpen = { r ->
                                            if (r.source == io.github.enricof64.eri.phone.domain.WaMissed.SOURCE) {
                                                // a name matched to exactly one contact opens that contact; otherwise WhatsApp itself
                                                val linked = r.contactId?.let { id -> ui.contacts.firstOrNull { it.id == id } }
                                                if (linked != null) open = linked else openWhatsApp(ctx)
                                                return@RecentsScreen
                                            }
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
                                        onAddContact = { addContact(it) }, onAddToExisting = { pickingFor = it },
                                        verdictOf = { n -> ChannelChoices.keyOf(n)?.let { lookups[it] } },
                                        blocked = if (vm.canBlock()) ({ n -> blockTick.let { vm.isBlocked(n) } }) else null,
                                        onBlock = { n, b -> setBlocked(n, b) },
                                        confirmCall = confirmCall,
                                        simLabel = { id -> if (sims.size >= 2) sims.firstOrNull { it.id == id }?.let { io.github.enricof64.eri.phone.domain.SimPicker.short(it) } else null },
                                        wide = wide, selectedId = selectedRecentId, onSelect = { selectedRecentId = it })
                                }
                                if (wideDetailTab) Row(Modifier.fillMaxSize()) {
                                    Box(Modifier.width(400.dp).fillMaxHeight()) { list() }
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
                                    Box(Modifier.width(400.dp).fillMaxHeight()) { list() }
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
                                    Box(Modifier.width(400.dp).fillMaxHeight()) {
                                        FavouritesListScreen(ui.contacts, granted[Manifest.permission.READ_CONTACTS] == true, { ask.launch(PERMISSIONS) },
                                            { ct -> ChannelChoices.channelFor(choices, ct.numbers) }, { open = it },
                                            wide = true, selectedId = selectedContactId, onSelect = { selectedContactId = it },
                                            assistantName = assistantName, onAssistant = ::callAssistant)
                                    }
                                    Box(Modifier.weight(1f)) { if (ct != null) scheda(ct, wideP = true, onBackP = null) else ContactSchedaEmptyState() }
                                } else FavouritesScreen(ui.contacts, granted[Manifest.permission.READ_CONTACTS] == true, { ask.launch(PERMISSIONS) },
                                    { ct -> ChannelChoices.channelFor(choices, ct.numbers) },
                                    onCall = { ct -> call(ct.numbers.first(), ct.name, null, ct.numbers) }, onOpen = { open = it },
                                    onAdd = { switchTab(Tab.CONTACTS) }, onRemove = { ct -> setStarred(ct.id, false) },
                                    assistantName = assistantName, onAssistant = ::callAssistant)
                            }
                        }
                    }
                }
                SnackbarHost(snackbar, Modifier.align(Alignment.BottomCenter).padding(bottom = (if (wide) 16.dp else 94.dp) + navBottom))
                // The overlay Scheda is a full-screen page like the contact editor (narrow only —
                // every Fold tab, Favourites included, shows it in the detail pane instead, and
                // `wide` never gets here with a non-null overlay: PhoneNavRail is to the left
                // instead, drawn once above, outside this weighted pane).
                if (!wide && !settings && overlayContact == null) PhoneNavBar(
                    selected = tab.ordinal, missed = Recents.unseenMissed(ui.recents, ui.missedSeenAt, System.currentTimeMillis()),
                    onSelect = { switchTab(Tab.entries[it]) }, bottomInset = navBottom,
                    onOrbTap = { pill(number.takeIf { tab == Tab.KEYPAD && it.isNotEmpty() }) },
                    onOrbLongPress = { pill(number.takeIf { tab == Tab.KEYPAD && it.isNotEmpty() }) },
                    modifier = Modifier.align(Alignment.BottomCenter),
                )
                overlayContact?.let { c ->
                    BackHandler { open = null }
                    scheda(c, wideP = false, onBackP = { open = null })
                }
                personPage?.let { (pid, from) ->
                    BackHandler { personPage = null }
                    Box(Modifier.fillMaxSize().background(c.bg)) {
                        PersonPageOverlay(
                            pid, app,
                            // «edit name and numbers»: ERI Phone's own editor (it writes the phone's contacts); only for a saved contact
                            onEdit = from?.takeIf { it.id >= 0 }?.let { ct -> {
                                val r = writer.loadResult(ct.id)
                                if (r is ContactsWriter.Loaded.Ok) { personPage = null; open = null; accounts = writer.accounts(); editing = r.draft to ct.id }
                                else contactProblem = r
                            } },
                            onOpenPerson = { id -> personPage = id to null },
                            onClose = { personPage = null },
                        )
                    }
                }
            }
        }
    }

    io.github.enricof64.eri.ui.video.VideoInviteDialogs(videoInvite, videoCap, app.profiles, app.http, onDone = { videoInvite = null })
    ui.afterCall?.let { p ->
        val appCtx = androidx.compose.ui.platform.LocalContext.current.phoneContainer
        val info = vm.brainOf(p.number)
        var lookupGaveUp by remember(p.number) { mutableStateOf(false) }
        LaunchedEffect(p.number) { kotlinx.coroutines.delay(2_500); lookupGaveUp = true }
        AfterCallSheet(
            who = p.name ?: p.number,
            call = io.github.enricof64.eri.phone.data.NoteCall(p.number, p.name, outgoing = true, startedAtMillis = p.atMillis,
                endedAtMillis = System.currentTimeMillis()),
            contactKnown = when {
                info != null -> info.contact?.id?.isNotBlank() == true
                !ui.connected || lookupGaveUp -> false
                else -> null
            },
            host = remember { io.github.enricof64.eri.phone.data.PostCallHost(appCtx) },
            onDismiss = { vm.dismissAfterCall() },
        )
    }
    if (confirmClearAll) AlertDialog(
        onDismissRequest = { confirmClearAll = false },
        confirmButton = { TextButton({ confirmClearAll = false; delete { vm.deleteAllCalls() } }) { Text(stringResource(Res.string.delete_all_calls)) } },
        dismissButton = { TextButton({ confirmClearAll = false }) { Text(stringResource(Res.string.cancel)) } },
        title = { Text(stringResource(Res.string.clear_all_title)) },
        text = { Text(stringResource(Res.string.clear_all_body)) },
    )
    confirmDeleteContact?.let { ct ->
        AlertDialog(
            onDismissRequest = { confirmDeleteContact = null },
            confirmButton = { TextButton({
                confirmDeleteContact = null; open = null
                if (selectedContactId == ct.id) selectedContactId = null
                val run = { if (writer.delete(ct.id)) vm.reload() }
                if (writer.canWrite()) run() else { pendingDeleteId = ct.id; askContacts.launch(Manifest.permission.WRITE_CONTACTS) }
            }) { Text(stringResource(Res.string.delete_contact)) } },
            dismissButton = { TextButton({ confirmDeleteContact = null }) { Text(stringResource(Res.string.cancel)) } },
            title = { Text(stringResource(Res.string.delete_contact_title, ct.name)) },
            text = { Text(stringResource(Res.string.delete_contact_body)) },
        )
    }
    contactProblem?.let { p ->
        val davx = ctx.packageManager.getLaunchIntentForPackage("at.bitfire.davdroid")
        AlertDialog(
            onDismissRequest = { contactProblem = null },
            confirmButton = { TextButton({ contactProblem = null }) { Text(stringResource(Res.string.ok)) } },
            dismissButton = if (p is ContactsWriter.Loaded.ReadOnlyBook && davx != null) ({
                TextButton({ contactProblem = null; runCatching { ctx.startActivity(davx) } }) { Text(stringResource(R.string.open_davx)) }
            }) else null,
            text = { Text(stringResource(when (p) {
                ContactsWriter.Loaded.OnlyAppAccounts -> R.string.contact_read_only
                ContactsWriter.Loaded.ReadOnlyBook -> R.string.contact_book_read_only
                else -> R.string.contact_load_failed
            })) },
        )
    }
    if (callLogHelp) AlertDialog(
        onDismissRequest = { callLogHelp = false },
        confirmButton = { TextButton({ callLogHelp = false }) { Text(stringResource(Res.string.ok)) } },
        title = { Text(stringResource(Res.string.call_log_write_title)) },
        text = { Text(stringResource(Res.string.call_log_write_body)) },
    )
}

/**
 * The large title of Preferiti/Recenti/Tastiera/Contatti (DESIGN.md §2): 32sp/600, −1.1
 * tracking, with `tune` → Impostazioni and (Recenti only, non-empty) `delete_sweep` as 40dp
 * outlined circles. The orb no longer lives here: it moved to [PhoneNavBar], raised in the
 * bottom pill, so it can be reached from every tab without hiding the title. [showTune] is
 * false on the Fold's list pane (DESIGN.md §4): `tune` moved to the bottom of [PhoneNavRail]
 * there, and showing it in both places would be a duplicate control, not a feature.
 */
@Composable
private fun Header(
    title: String, onTune: () -> Unit, onDeleteSweep: (() -> Unit)? = null,
    titleSize: androidx.compose.ui.unit.TextUnit = 32.sp, showTune: Boolean = true,
) {
    val c = BrainTheme.colors
    Row(Modifier.fillMaxWidth().padding(start = 20.dp, end = 12.dp, top = 8.dp, bottom = 8.dp),
        verticalAlignment = Alignment.CenterVertically) {
        Text(title, style = BrainType.display.copy(fontSize = titleSize, lineHeight = (titleSize.value * 1.0625f).sp), color = c.t1, modifier = Modifier.weight(1f))
        if (onDeleteSweep != null) {
            io.github.enricof64.eri.ui.components.BrainOutlineIconButton(Icons.Rounded.DeleteSweep, stringResource(Res.string.delete_all_calls), onDeleteSweep, size = 40.dp)
            if (showTune) Spacer(Modifier.width(8.dp))
        }
        if (showTune) io.github.enricof64.eri.ui.components.BrainOutlineIconButton(Icons.Rounded.Tune, stringResource(Res.string.open_settings), onTune, size = 40.dp)
    }
}

/** DESIGN.md §3 "Impostazioni": back button + title at 22sp. */
@Composable
private fun SettingsHeader(title: String, onBack: () -> Unit) {
    val c = BrainTheme.colors
    Row(Modifier.fillMaxWidth().padding(start = 4.dp, end = 12.dp, top = 8.dp, bottom = 8.dp),
        verticalAlignment = Alignment.CenterVertically) {
        IconButton(onClick = onBack) { Icon(Icons.AutoMirrored.Rounded.ArrowBack, stringResource(Res.string.close), tint = c.t1) }
        Text(title, style = BrainType.screenTitle.copy(fontSize = 22.sp, lineHeight = 24.sp), color = c.t1, modifier = Modifier.weight(1f))
    }
}

/**
 * DESIGN.md §3 "Impostazioni" — stateful wrapper (stage 8/9 of the restyle): collects every
 * live flow/permission from [app]/[vm] and is the only place that reads or writes a
 * preference. All layout lives in [ImpostazioniScreen] (stateless, previewable).
 */
@Composable
private fun EriScreen(
    app: PhoneContainer, vm: PhoneViewModel, connected: Boolean, isDefault: Boolean, assistantName: String?,
    onConnect: () -> Unit, onPreview: () -> Unit, onPermissions: () -> Unit,
) {
    val ctx = LocalContext.current
    val roleLauncher = rememberLauncherForActivityResult(ActivityResultContracts.StartActivityForResult()) { vm.reload() }
    val spamOn by app.spam.on.collectAsStateWithLifecycle()
    // «Show the assistant as a contact (for the car)»: permissions and the role are asked only when the switch goes on
    var carOn by remember { mutableStateOf(io.github.enricof64.eri.phone.carcall.AssistantCarSync.enabled(ctx)) }
    fun carSync() { app.scope.launch(kotlinx.coroutines.Dispatchers.IO) { runCatching { io.github.enricof64.eri.phone.carcall.AssistantCarSync.sync(app) } } }
    fun carOff() { carOn = false; io.github.enricof64.eri.phone.carcall.AssistantCarSync.setEnabled(ctx, false); carSync() }
    val carRoleLauncher = rememberLauncherForActivityResult(ActivityResultContracts.StartActivityForResult()) {
        if (io.github.enricof64.eri.phone.carcall.AssistantCarSync.redirectionRoleHeld(ctx)) carSync() else carOff()
    }
    val carPermLauncher = rememberLauncherForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) { r ->
        if (r.values.all { it }) {
            if (io.github.enricof64.eri.phone.carcall.AssistantCarSync.redirectionRoleHeld(ctx)) carSync()
            else io.github.enricof64.eri.phone.carcall.AssistantCarSync.roleIntent(ctx)?.let { carRoleLauncher.launch(it) } ?: carOff()
        } else carOff()
    }
    // «Let <name> call me»: the ring comes by this app's own UnifiedPush registration; the microphone and notifications are asked now, in context
    val callsOn by app.assistantCalls.callsOn.collectAsStateWithLifecycle()
    val cardOn by app.assistantCalls.cardOn.collectAsStateWithLifecycle()
    val saver by app.assistantCalls.dataSaver.collectAsStateWithLifecycle()
    val confirmCall by app.callConfirm.on.collectAsStateWithLifecycle()
    val noPush = stringResource(R.string.assistant_calls_no_push)
    val callsPermLauncher = rememberLauncherForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) {
        (ctx as? android.app.Activity)?.let { act ->
            io.github.enricof64.eri.phone.push.PhonePushManager.enable(act) { ok -> if (!ok) Toast.makeText(ctx, noPush, Toast.LENGTH_LONG).show() }
        }
    }
    val cardPermLauncher = rememberLauncherForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) { carSync() }
    val carRationale = stringResource(R.string.car_contact_rationale, AssistantNames.isolate(AssistantFavourite.displayName(assistantName)))
    val recorderAvailability by app.recorder.availability.collectAsStateWithLifecycle()
    val replies by app.replies.list.collectAsStateWithLifecycle()
    val defaultReplies = listOf(stringResource(Res.string.reply_busy), stringResource(Res.string.reply_later), stringResource(Res.string.reply_driving))
    val voipMap by app.voipPrefs.map.collectAsStateWithLifecycle()
    val autoRecordMode by app.autoRecord.mode.collectAsStateWithLifecycle()
    var recordingOn by remember { mutableStateOf(app.recorder.enabled) }
    var meterOn by remember { mutableStateOf(app.recorder.meterEnabled) }
    var voipOn by remember { mutableStateOf(app.voipPrefs.enabled) }
    var waOn by remember { mutableStateOf(app.waMissed.enabled) }
    // Android's own «notification access» grant; read again each time the screen recomposes (after coming back from its settings page)
    val waAccess = androidx.core.app.NotificationManagerCompat.getEnabledListenerPackages(ctx).contains(ctx.packageName)
    var wifiAutoSwitch by remember { mutableStateOf(app.wifiGuard.autoSwitch) }
    var simDiag by remember { mutableStateOf<List<String>?>(null) }
    val writer = app.contactsWriter
    var accountChoices by remember { mutableStateOf(emptyList<io.github.enricof64.eri.phone.domain.ContactAccount>()) }
    var accountsShown by remember { mutableStateOf(emptySet<String>()) }
    fun refreshAccounts() {
        if (writer.canWrite() || app.provider.has(Manifest.permission.READ_CONTACTS)) runCatching {
            accountChoices = writer.allAccounts()
            accountsShown = io.github.enricof64.eri.phone.domain.ContactAccountPolicy.chooser(accountChoices, writer.shownKeys())
                .map { io.github.enricof64.eri.phone.domain.ContactAccountPolicy.key(it) }.toSet()
        }
    }
    androidx.compose.runtime.LaunchedEffect(Unit) { refreshAccounts() }
    // G4 (what the default dialer needs to ring at all) and §189.25 (full-screen intent) are
    // re-read each recomposition, same as the pre-restyle screen did — no new state to track.
    val notificationsOff = isDefault && !androidx.core.app.NotificationManagerCompat.from(ctx).areNotificationsEnabled()
    val phoneStateMissing = isDefault && !app.provider.has(Manifest.permission.READ_PHONE_STATE)
    val fsiMissing = !FullScreen.allowed(ctx)

    ImpostazioniScreen(
        connected = connected, isDefault = isDefault, roleAvailable = vm.roleAvailable(),
        notificationsOff = notificationsOff, phoneStateMissing = phoneStateMissing, fsiMissing = fsiMissing,
        spamOn = spamOn, replies = replies, defaultReplies = defaultReplies,
        recorder = recorderAvailability, recordingOn = recordingOn, wifiAutoSwitch = wifiAutoSwitch,
        meterOn = meterOn, meterNeedsShizuku = !app.recorder.shellReady(),
        voipOn = voipOn, voipMap = voipMap, autoRecordMode = autoRecordMode,
        debug = BuildConfig.DEBUG, simDiag = simDiag, videoCapability = io.github.enricof64.eri.ui.video.rememberVideoCapability(app.profiles, app.http),
        onConnect = onConnect, onPreviewInCall = onPreview, onPermissions = onPermissions,
        onGrantNotifications = { runCatching {
            ctx.startActivity(android.content.Intent(android.provider.Settings.ACTION_APP_NOTIFICATION_SETTINGS)
                .putExtra(android.provider.Settings.EXTRA_APP_PACKAGE, ctx.packageName).addFlags(android.content.Intent.FLAG_ACTIVITY_NEW_TASK))
        } },
        onGrantPhoneState = onPermissions,
        onGrantFsi = { runCatching { ctx.startActivity(FullScreen.settings(ctx)) } },
        onMakeDefault = { vm.roleRequestIntent()?.let { roleLauncher.launch(it) } },
        onBackToSamsung = { runCatching { ctx.startActivity(RoleGate.manageDefaultsIntent()) } },
        onManageBlocked = { runCatching {
            ctx.startActivity(ctx.getSystemService(android.telecom.TelecomManager::class.java).createManageBlockedNumbersIntent()
                .addFlags(android.content.Intent.FLAG_ACTIVITY_NEW_TASK))
        } },
        waOn = waOn, waAccess = waAccess,
        onWaChange = { on -> waOn = on; app.waMissed.enabled = on; if (!on) app.waMissed.forgetInProgress() },
        onWaGrant = {
            waOn = true; app.waMissed.enabled = true // the person asked for it; it works as soon as Android's access is on
            runCatching { ctx.startActivity(android.content.Intent(android.provider.Settings.ACTION_NOTIFICATION_LISTENER_SETTINGS).addFlags(android.content.Intent.FLAG_ACTIVITY_NEW_TASK)) }
        },
        accountChoices = accountChoices, accountsShown = accountsShown,
        onAccountsShown = { writer.setShownKeys(it); refreshAccounts() },
        onSaveReplies = { app.replies.set(it) },
        onSpamChange = { app.spam.set(it) },
        confirmCallOn = confirmCall, onConfirmCall = { app.callConfirm.set(it) },
        assistantCallsOn = callsOn, assistantCardOn = cardOn, dataSaver = saver.name.lowercase(),
        onAssistantCalls = { on ->
            app.assistantCalls.setCalls(on)
            if (on) callsPermLauncher.launch(arrayOf(Manifest.permission.RECORD_AUDIO, Manifest.permission.POST_NOTIFICATIONS))
            else io.github.enricof64.eri.phone.push.PhonePushManager.disable(ctx)
        },
        onAssistantCard = { on ->
            app.assistantCalls.setCard(on)
            // starring the synced card needs the address book; without it the card still syncs, just not starred
            if (on) cardPermLauncher.launch(arrayOf(Manifest.permission.READ_CONTACTS, Manifest.permission.WRITE_CONTACTS)) else carSync()
        },
        onDataSaver = { v -> app.assistantCalls.setDataSaver(io.github.enricof64.eri.shared.net.lowdata.DataSaver.parse(v)) },
        carOn = carOn, carName = AssistantFavourite.displayName(assistantName),
        carAvailable = io.github.enricof64.eri.phone.carcall.AssistantCarSync.redirectionRoleAvailable(ctx),
        onCarChange = { on ->
            if (!on) carOff() else {
                carOn = true; io.github.enricof64.eri.phone.carcall.AssistantCarSync.setEnabled(ctx, true)
                Toast.makeText(ctx, carRationale, Toast.LENGTH_LONG).show()
                carPermLauncher.launch(arrayOf(Manifest.permission.READ_CONTACTS, Manifest.permission.WRITE_CONTACTS, Manifest.permission.RECORD_AUDIO))
            }
        },
        onRecordingChange = { recordingOn = it; app.recorder.enabled = it },
        onAllowShizukuRecording = { app.recorder.requestPermission() },
        onOpenShizuku = {
            ctx.packageManager.getLaunchIntentForPackage(io.github.enricof64.eri.phone.recording.ShizukuApp.PACKAGE)?.let { runCatching { ctx.startActivity(it) } }
        },
        onWifiAutoChange = { wifiAutoSwitch = it; app.wifiGuard.autoSwitch = it },
        onMeterChange = { meterOn = it; app.recorder.meterEnabled = it },
        onVoipChange = { voipOn = it; app.voipPrefs.enabled = it; io.github.enricof64.eri.phone.incall.VoipMonitorService.sync(ctx) },
        onVoipAppPref = { pkg, pref -> app.voipPrefs.set(pkg, pref) },
        onAutoRecordMode = { app.autoRecord.setMode(it) },
        onRunSimDiag = { simDiag = runCatching { app.calls.simSources().log }.getOrElse { listOf("error: ${it.message}") } },
        onOpenSimulator = { runCatching {
            ctx.startActivity(android.content.Intent().setClassName(ctx.packageName, "io.github.enricof64.eri.phone.debug.SimulatorActivity")
                .addFlags(android.content.Intent.FLAG_ACTIVITY_NEW_TASK))
        } },
        modifier = Modifier.fillMaxSize(),
    )
}


/** A WhatsApp row has no number to ring: it opens WhatsApp itself (§895), where the person calls back. */
private fun openWhatsApp(ctx: android.content.Context) {
    val pm = ctx.packageManager
    val i = io.github.enricof64.eri.phone.domain.WaMissed.PACKAGES.firstNotNullOfOrNull { pm.getLaunchIntentForPackage(it) } ?: return
    runCatching { ctx.startActivity(i.addFlags(android.content.Intent.FLAG_ACTIVITY_NEW_TASK)) }
}
