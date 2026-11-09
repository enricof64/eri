package io.github.enricof64.eri.phone.ui

import android.Manifest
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
import androidx.compose.foundation.clickable
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.ui.draw.clip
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
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.AccessTime
import androidx.compose.material.icons.rounded.AutoAwesome
import androidx.compose.material.icons.rounded.Person
import androidx.compose.material.icons.rounded.PersonOutline
import androidx.compose.material.icons.rounded.Star
import androidx.compose.material.icons.rounded.StarBorder
import androidx.compose.material.icons.outlined.AutoAwesome
import androidx.compose.material.icons.outlined.AccessTime
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LifecycleEventEffect
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.enricof64.eri.phone.PhoneContainer
import io.github.enricof64.eri.phone.R
import io.github.enricof64.eri.phone.data.PhoneCalls
import io.github.enricof64.eri.phone.domain.CallChannel
import io.github.enricof64.eri.phone.domain.ChannelChoices
import io.github.enricof64.eri.phone.domain.PhoneContact
import io.github.enricof64.eri.phone.domain.T9
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.components.BrainCard
import io.github.enricof64.eri.ui.components.BrainCardHeader
import io.github.enricof64.eri.ui.components.BrainNavBar
import io.github.enricof64.eri.ui.components.EriOrb
import io.github.enricof64.eri.ui.components.NavSlot
import io.github.enricof64.eri.ui.components.OrbMode
import io.github.enricof64.eri.ui.components.OrbStyle
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType

enum class Tab { FAVOURITES, RECENTS, KEYPAD, CONTACTS, ERI }

private val PERMISSIONS = arrayOf(Manifest.permission.READ_CONTACTS, Manifest.permission.READ_CALL_LOG, Manifest.permission.CALL_PHONE, Manifest.permission.READ_PHONE_STATE)

/**
 * ERI Telefono, P1 (SPEC §188): a secondary dialer. Keypad behind the orb in
 * the middle of the nav bar, favourites, recents, contacts; «Chiama con» per
 * contact; the Brain's card; an in-call PREVIEW; «dopo la chiamata».
 */
@Composable
fun PhoneApp(app: PhoneContainer, vm: PhoneViewModel, dialRequest: String?, onDialHandled: () -> Unit, onConnect: () -> Unit) {
    val c = BrainTheme.colors
    val ctx = LocalContext.current
    val ui by vm.ui.collectAsStateWithLifecycle()
    val choices by vm.channels.collectAsStateWithLifecycle()
    var tab by rememberSaveable { mutableStateOf(Tab.KEYPAD) }
    var number by rememberSaveable { mutableStateOf("") }
    var open by remember { mutableStateOf<PhoneContact?>(null) }
    var preview by remember { mutableStateOf<Pair<String, String>?>(null) }
    var installed by remember { mutableStateOf(vm.installedWhatsApps()) }
    var granted by remember { mutableStateOf(PERMISSIONS.associateWith { app.provider.has(it) }) }
    val ask = rememberLauncherForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) {
        granted = PERMISSIONS.associateWith { p -> app.provider.has(p) }
        vm.reload()
    }
    LaunchedEffect(Unit) { if (granted.values.any { !it }) ask.launch(PERMISSIONS) }
    LifecycleEventEffect(Lifecycle.Event.ON_RESUME) {
        installed = vm.installedWhatsApps()
        granted = PERMISSIONS.associateWith { app.provider.has(it) }
        vm.onResume()
    }
    LaunchedEffect(dialRequest) {
        dialRequest?.let { number = it; tab = Tab.KEYPAD; onDialHandled() }
    }
    val failed = stringResource(R.string.call_failed)
    val previewName = stringResource(R.string.preview_name)
    fun call(n: String, name: String?, ch: CallChannel?, numbers: List<String> = listOf(n)) {
        val out = vm.call(n, name, ch, numbers)
        if (out is PhoneCalls.Outcome.Failed) Toast.makeText(ctx, failed, Toast.LENGTH_SHORT).show()
    }
    fun nameOf(n: String): String? = ui.contacts.firstOrNull { ct -> ct.numbers.any { ChannelChoices.keyOf(it) != null && ChannelChoices.keyOf(it) == ChannelChoices.keyOf(n) } }?.name

    val live by vm.live.collectAsStateWithLifecycle()
    val callState by vm.callState.collectAsStateWithLifecycle()
    val recAvail by vm.recorder.availability.collectAsStateWithLifecycle()
    val recState by vm.recorder.state.collectAsStateWithLifecycle()
    val sent = stringResource(R.string.recording_sent)
    val sendFailed = stringResource(R.string.recording_failed)
    val startFailed = stringResource(R.string.recording_failed_start)
    LaunchedEffect(ui.message) {
        val m = when (ui.message) {
            "recording_sent" -> sent
            "recording_failed" -> sendFailed
            "recording_failed_start" -> startFailed
            else -> null
        }
        if (m != null) { Toast.makeText(ctx, m, Toast.LENGTH_LONG).show(); vm.consumeMessage() }
    }
    val liveCall = live
    if (liveCall != null && callState == io.github.enricof64.eri.phone.data.CallWatch.State.OFFHOOK) {
        BackHandler { vm.closeLive() }
        InCallScreen(liveCall.name ?: liveCall.number, liveCall.number, LiveControls(
            sinceMillis = app.callWatch.offHookSince.takeIf { it > 0 } ?: liveCall.atMillis,
            realLevels = { vm.recorder.levels.value },
            recording = recState?.finished == false,
            recorder = if (!ui.connected && recAvail == io.github.enricof64.eri.phone.domain.RecorderAvailability.READY)
                io.github.enricof64.eri.phone.domain.RecorderAvailability.OFF else recAvail,
            onRecord = { vm.toggleRecording() },
            onRecorderHelp = {
                if (recAvail == io.github.enricof64.eri.phone.domain.RecorderAvailability.NO_PERMISSION) vm.recorder.requestPermission()
            },
            onSystemScreen = { vm.showSystemInCall() },
            onClose = { vm.closeLive() },
        )) {}
        return
    }

    preview?.let { (name, n) ->
        BackHandler { preview = null }
        InCallScreen(name, n) {
            preview = null
            vm.showAfterCall(PlacedCall(n, name, CallChannel.CELLULAR, System.currentTimeMillis()))
        }
        return
    }

    val hits = remember(number, ui.contacts) { if (number.isEmpty()) emptyList() else T9.search(number, ui.contacts) }
    LaunchedEffect(number) { if (number.count(Char::isDigit) >= 9) vm.brainFor(number) }
    val brainLine = vm.brainOf(number)?.contact?.let { ct ->
        listOfNotNull(ct.name.takeIf { it.isNotBlank() }, ct.relation?.takeIf { it.isNotBlank() }, ct.lastTalk?.date?.let { stringResource(R.string.brain_last, it) })
            .joinToString(" · ").ifBlank { null }
    }

    val navBottom = with(LocalDensity.current) { WindowInsets.navigationBars.asPaddingValues().calculateBottomPadding() }
    Box(Modifier.fillMaxSize().background(c.bg)) {
        Column(Modifier.fillMaxSize().statusBarsPadding()) {
            Header(tab)
            AnimatedContent(tab, Modifier.weight(1f), transitionSpec = {
                (fadeIn() + slideInVertically { it / 24 }) togetherWith fadeOut()
            }, label = "tab") { t ->
                when (t) {
                    Tab.KEYPAD -> KeypadScreen(
                        number, { number = it }, hits, { h -> vm.channelFor(h.contact.numbers) },
                        onCall = { n, name, ch -> call(n, name ?: nameOf(n), ch) },
                        onOpenHit = { open = it.contact },
                        brainLine = brainLine, hasWhatsApp = installed.isNotEmpty(),
                        modifier = Modifier.padding(bottom = 108.dp + navBottom),
                    )
                    Tab.RECENTS -> RecentsScreen(ui.recents, granted[Manifest.permission.READ_CALL_LOG] == true, { ask.launch(PERMISSIONS) },
                        onCall = { r -> call(r.number, r.name, null) },
                        onOpen = { r ->
                            open = ui.contacts.firstOrNull { ct -> ct.numbers.any { ChannelChoices.keyOf(it) == ChannelChoices.keyOf(r.number) } }
                                ?: PhoneContact(-r.id, r.name ?: r.number, listOf(r.number))
                        })
                    Tab.CONTACTS -> ContactsScreen(ui.contacts, granted[Manifest.permission.READ_CONTACTS] == true, { ask.launch(PERMISSIONS) },
                        { ct -> ChannelChoices.channelFor(choices, ct.numbers) }, { open = it })
                    Tab.FAVOURITES -> FavouritesScreen(ui.contacts, granted[Manifest.permission.READ_CONTACTS] == true, { ask.launch(PERMISSIONS) },
                        { ct -> ChannelChoices.channelFor(choices, ct.numbers) },
                        onCall = { ct -> call(ct.numbers.first(), ct.name, null, ct.numbers) }, onOpen = { open = it })
                    Tab.ERI -> EriScreen(ui.connected, onConnect, onPreview = { preview = (previewName to "+00 000 000 000") },
                        onPermissions = { ask.launch(PERMISSIONS) },
                        recorder = recAvail, recorderEnabled = vm.recorder.enabled,
                        onRecorderEnabled = { vm.recorder.enabled = it }, onRecorderPermission = { vm.recorder.requestPermission() })
                }
            }
        }
        BrainNavBar(
            left = listOf(
                NavSlot(stringResource(R.string.tab_favourites), Icons.Rounded.StarBorder, Icons.Rounded.Star),
                NavSlot(stringResource(R.string.tab_recents), Icons.Outlined.AccessTime, Icons.Rounded.AccessTime,
                    badge = io.github.enricof64.eri.phone.domain.Recents.missedCount(ui.recents, System.currentTimeMillis() - 86_400_000L)),
            ),
            right = listOf(
                NavSlot(stringResource(R.string.tab_contacts), Icons.Rounded.PersonOutline, Icons.Rounded.Person),
                NavSlot(stringResource(R.string.tab_eri), Icons.Outlined.AutoAwesome, Icons.Rounded.AutoAwesome),
            ),
            selected = when (tab) { Tab.FAVOURITES -> 0; Tab.RECENTS -> 1; Tab.CONTACTS -> 2; Tab.ERI -> 3; Tab.KEYPAD -> null },
            onSelect = { tab = listOf(Tab.FAVOURITES, Tab.RECENTS, Tab.CONTACTS, Tab.ERI)[it] },
            centerLabel = stringResource(R.string.tab_keypad), centerSelected = tab == Tab.KEYPAD,
            modifier = Modifier.align(Alignment.BottomCenter), bottomInset = navBottom,
        ) {
            Box(Modifier.padding(top = 2.dp)) {
                Box(Modifier.clip(CircleShape).clickable { tab = Tab.KEYPAD }) { EriOrb(size = 84.dp, mode = if (tab == Tab.KEYPAD) OrbMode.LISTENING else OrbMode.IDLE, style = OrbStyle.Nav) }
            }
        }
    }

    open?.let { ct ->
        LaunchedEffect(ct.id) { ct.numbers.firstOrNull()?.let { vm.brainFor(it) } }
        ContactSheet(
            contact = ct, channel = ChannelChoices.channelFor(choices, ct.numbers), installed = installed,
            brain = vm.brainOf(ct.numbers.first()), connected = ui.connected,
            onChannel = { vm.setChannel(ct, it) },
            onCall = { n, ch -> open = null; call(n, ct.name, ch, ct.numbers) },
            onPreview = { open = null; preview = ct.name to ct.numbers.first() },
            onDismiss = { open = null },
        )
    }
    ui.afterCall?.let { p ->
        AfterCallSheet(
            who = p.name ?: p.number, connected = ui.connected,
            canNoteContact = vm.brainOf(p.number)?.contact?.id?.isNotBlank() == true,
            onAction = { a, note, done -> vm.afterCall(p, note, a, done) },
            onDismiss = { vm.dismissAfterCall() },
        )
    }
}

@Composable
private fun Header(tab: Tab) {
    val c = BrainTheme.colors
    val title = when (tab) {
        Tab.KEYPAD -> R.string.app_title
        Tab.RECENTS -> R.string.tab_recents
        Tab.CONTACTS -> R.string.tab_contacts
        Tab.FAVOURITES -> R.string.tab_favourites
        Tab.ERI -> R.string.tab_eri
    }
    Row(Modifier.fillMaxWidth().padding(horizontal = 20.dp, vertical = 12.dp), verticalAlignment = Alignment.CenterVertically) {
        Text(stringResource(title), style = BrainType.screenTitle, color = c.t1, modifier = Modifier.weight(1f))
    }
}

/** ERI's tab: the profile, the permissions, the preview, and what is (not) possible — said plainly. */
@Composable
private fun EriScreen(
    connected: Boolean, onConnect: () -> Unit, onPreview: () -> Unit, onPermissions: () -> Unit,
    recorder: io.github.enricof64.eri.phone.domain.RecorderAvailability, recorderEnabled: Boolean,
    onRecorderEnabled: (Boolean) -> Unit, onRecorderPermission: () -> Unit,
) {
    val c = BrainTheme.colors
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(horizontal = 14.dp).padding(bottom = 140.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp)) {
        BrainCard {
            BrainCardHeader(stringResource(R.string.eri_profile_title), trailing = { EriOrb(size = 28.dp, style = OrbStyle.TopBar) })
            Spacer(Modifier.height(6.dp))
            Text(stringResource(if (connected) R.string.eri_connected else R.string.eri_not_connected), style = BrainType.bodySmall, color = c.t2)
            if (!connected) { Spacer(Modifier.height(10.dp)); BrainButton(stringResource(R.string.eri_connect), onConnect) }
        }
        BrainCard {
            BrainCardHeader(stringResource(R.string.eri_preview_title))
            Spacer(Modifier.height(6.dp))
            Text(stringResource(R.string.eri_preview_body), style = BrainType.bodySmall, color = c.t2)
            Spacer(Modifier.height(10.dp))
            BrainButton(stringResource(R.string.preview_incall), onPreview)
        }
        BrainCard {
            var on by remember { mutableStateOf(recorderEnabled) }
            BrainCardHeader(stringResource(R.string.rec_title), trailing = {
                io.github.enricof64.eri.ui.components.BrainSwitch(on, { on = it; onRecorderEnabled(it) })
            })
            Spacer(Modifier.height(6.dp))
            Text(stringResource(R.string.rec_body), style = BrainType.bodySmall, color = c.t2)
            Spacer(Modifier.height(6.dp))
            Text(stringResource(recorderReason(recorder)), style = BrainType.meta, color = c.t3)
            if (recorder == io.github.enricof64.eri.phone.domain.RecorderAvailability.NO_PERMISSION) {
                Spacer(Modifier.height(10.dp)); BrainButton(stringResource(R.string.rec_allow), onRecorderPermission, filled = false)
            }
            if (!connected && on) Text(stringResource(R.string.rec_needs_profile), style = BrainType.meta, color = c.t3)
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
}
