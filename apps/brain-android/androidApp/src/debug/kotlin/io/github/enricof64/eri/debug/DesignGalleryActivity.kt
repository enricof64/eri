// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.debug

import android.graphics.Color as AndroidColor
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.SystemBarStyle
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.setValue
import androidx.compose.material.icons.rounded.Search
import androidx.compose.material.icons.rounded.CalendarMonth
import androidx.compose.material.icons.rounded.Info
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import androidx.lifecycle.viewmodel.compose.viewModel
import io.github.enricof64.eri.container
import io.github.enricof64.eri.ui.AssistViewModel
import io.github.enricof64.eri.ui.HomeScreen
import io.github.enricof64.eri.ui.TodayViewModel
import io.github.enricof64.eri.ui.components.BrainCard
import io.github.enricof64.eri.ui.components.BrainCardHeader
import io.github.enricof64.eri.ui.components.BrainChip
import io.github.enricof64.eri.ui.components.BrainRing
import io.github.enricof64.eri.ui.components.BrainSearchField
import io.github.enricof64.eri.ui.components.BrainSegmented
import io.github.enricof64.eri.ui.components.BrainSparkline
import io.github.enricof64.eri.ui.components.OrbMode
import io.github.enricof64.eri.ui.components.OrbStyle
import io.github.enricof64.eri.ui.components.Overline
import io.github.enricof64.eri.ui.components.VoiceOrb
import io.github.enricof64.eri.ui.components.rememberVoiceVisuals
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.ThemeMode
import io.github.enricof64.eri.ui.theme.TimeOfDay
import kotlin.math.abs
import kotlin.math.max
import kotlin.math.pow
import kotlin.math.sin
import io.github.enricof64.eri.brainshell.nav.AppSection
import io.github.enricof64.eri.brainshell.nav.ShellTab
import io.github.enricof64.eri.brainshell.nav.SectionNav

/**
 * DEBUG ONLY — design gallery for emulator screenshots of the redesign
 * (light/dark shell, orb states, shared components), without a profile:
 *
 *   adb shell am start -n io.github.enricof64.eri/.debug.DesignGalleryActivity \
 *       --es theme dark|light --es screen shell|orbs|kit|pill [--es tab ALTRO] [--es section FINANZA]
 *       [--es phase IDLE|LISTENING|HEARING|THINKING|SPEAKING|ERROR] [--es local 1] [--es partial "…"]   (pill; local = answered on the phone)
 *   screen orblocal: the orb answering from the server vs from the phone, side by side
 *       [--es sample today|chat|agenda|memorie|altro] [--es view DAY|WEEK|MONTH]   (sample data, no server)
 */
class DesignGalleryActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        val dark = intent.getStringExtra("theme") != "light"
        val bar = if (dark) SystemBarStyle.dark(AndroidColor.TRANSPARENT) else SystemBarStyle.light(AndroidColor.TRANSPARENT, AndroidColor.TRANSPARENT)
        enableEdgeToEdge(statusBarStyle = bar, navigationBarStyle = bar)
        super.onCreate(savedInstanceState)
        val screen = intent.getStringExtra("screen") ?: "shell"
        val tab = ShellTab.entries.firstOrNull { it.name == intent.getStringExtra("tab") } ?: ShellTab.OGGI
        val section = AppSection.entries.firstOrNull { it.name == intent.getStringExtra("section") }
        val app = container
        setContent {
            BrainTheme(if (dark) ThemeMode.DARK else ThemeMode.LIGHT) {
              androidx.compose.material3.Surface(Modifier.fillMaxSize(), color = BrainTheme.colors.bg) {
                when (screen) {
                    "orbs" -> OrbGallery()
                    "kit" -> KitGallery()
                    "pill" -> PillGallery(intent.getStringExtra("phase") ?: "LISTENING", onDevice = intent.getStringExtra("local") == "1",
                        partial = intent.getStringExtra("partial"))
                    "orblocal" -> OrbLocalGallery()
                    else -> {
                        val todayVm = viewModel { TodayViewModel(app) }
                        val assistVm = viewModel { AssistViewModel(app, applicationContext) }
                        if (section != null) SectionNav.open(SectionNav.Request(section))
                        // phase 2: real screens with sample data (no server)
                        if (intent.getStringExtra("sample") != null) {
                            androidx.compose.runtime.LaunchedEffect(Unit) {
                                todayVm.preview(io.github.enricof64.eri.ui.GallerySamples.todayUi(), io.github.enricof64.eri.ui.GallerySamples.extras())
                                if (intent.getStringExtra("sample") == "chat") assistVm.preview(io.github.enricof64.eri.ui.GallerySamples.conversation())
                            }
                        }
                        // phase 3: Agenda (view = DAY|WEEK|MONTH) and Memorie with sample data
                        if (intent.getStringExtra("sample") == "agenda") {
                            val cal = viewModel { io.github.enricof64.eri.ui.sections.CalendarViewModel(app) }
                            val v = io.github.enricof64.eri.brainshell.sections.AgendaView.entries.firstOrNull { it.name == intent.getStringExtra("view") }
                                ?: io.github.enricof64.eri.brainshell.sections.AgendaView.DAY
                            androidx.compose.runtime.LaunchedEffect(v) { cal.preview(io.github.enricof64.eri.ui.GallerySamples3.events(), v) }
                        }
                        if (intent.getStringExtra("sample") == "memorie") {
                            val mem = viewModel { io.github.enricof64.eri.ui.sections.MemoriesViewModel(app) }
                            androidx.compose.runtime.LaunchedEffect(Unit) { mem.preview(io.github.enricof64.eri.ui.GallerySamples3.memories(), io.github.enricof64.eri.ui.GallerySamples3.facets()) }
                        }
                        // phase 4: «Altro» sub-sections with sample data (open them with --es section …)
                        if (intent.getStringExtra("sample") == "altro") {
                            val ctx = this@DesignGalleryActivity
                            val n = viewModel { io.github.enricof64.eri.ui.sections.NotificationsViewModel(app, ctx.applicationContext) }
                            val h = viewModel { io.github.enricof64.eri.ui.sections.HealthViewModel(app) }
                            val f = viewModel { io.github.enricof64.eri.ui.sections.FinanceViewModel(app) }
                            val sy = viewModel { io.github.enricof64.eri.ui.sections.SystemViewModel(app) }
                            val co = viewModel { io.github.enricof64.eri.ui.sections.ContactsViewModel(app) }
                            androidx.compose.runtime.LaunchedEffect(Unit) {
                                kotlinx.coroutines.delay(300) // after the first (failing, no profile) loads
                                n.preview(io.github.enricof64.eri.ui.GallerySamples4.notifications())
                                h.preview(io.github.enricof64.eri.ui.GallerySamples4.health())
                                f.preview(io.github.enricof64.eri.ui.GallerySamples4.finance())
                                sy.preview(io.github.enricof64.eri.ui.GallerySamples4.system())
                                co.preview(io.github.enricof64.eri.ui.GallerySamples4.contacts())
                            }
                        }
                        HomeScreen(
                            if (intent.getStringExtra("sample") != null) io.github.enricof64.eri.shared.profile.Profile("sample", "Alice") else null,
                            todayVm, assistVm, onProfileClick = {}, initialTab = tab,
                        )
                    }
                }
              }
            }
        }
    }
}

/** The prototype's fake levels (orb.js drive()): mic while listening, ERI's voice while speaking. */
private fun fakeLevel(mode: OrbMode, t: Double): Float = when (mode) {
    OrbMode.LISTENING -> (0.28 + 0.32 * abs(sin(t * 3.1)) * (0.6 + 0.4 * sin(t * 0.9)) + 0.18 * sin(t * 13) * sin(t * 5.7) + 0.12 * max(0.0, sin(t * 1.7))).toFloat()
    OrbMode.SPEAKING -> {
        val syl = max(0.0, sin(t * 8.5)).pow(0.6)
        val phrase = if (sin(t * 0.7) > -0.55) 1.0 else 0.15
        (syl * (0.55 + 0.45 * sin(t * 1.3)) * phrase + 0.08).toFloat()
    }
    else -> 0f
}.coerceIn(0f, 1f)

private fun now() = System.nanoTime() / 1e9

@Composable
private fun OrbGallery() {
    val c = BrainTheme.colors
    val tod = TimeOfDay.now()
    Column(
        Modifier.fillMaxSize().background(c.bg).safeDrawingPadding().verticalScroll(rememberScrollState()).padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(14.dp),
    ) {
        Text("EriOrb v2", style = BrainType.screenTitle, color = c.t1)
        Overline("Nav 84 · top bar 28 · status 52 — bias ${tod.name.lowercase()}")
        OrbMode.entries.forEach { m ->
            val v = rememberVoiceVisuals(m, { fakeLevel(m, now()) }, { fakeLevel(m, now()) }, haptics = false)
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(14.dp)) {
                VoiceOrb(v, size = 84.dp, style = OrbStyle.Nav.copy(bias = tod.bias))
                VoiceOrb(v, size = 52.dp, style = OrbStyle.Status)
                VoiceOrb(v, size = 28.dp, style = OrbStyle.TopBar.copy(bias = tod.bias))
                VoiceOrb(v, size = 46.dp, style = OrbStyle.Voice)
                Text(m.name, style = BrainType.overline, color = c.t2)
            }
        }
        Overline("Hero 250 · interattivo, anelli")
        val hv = rememberVoiceVisuals(OrbMode.LISTENING, { fakeLevel(OrbMode.LISTENING, now()) }, { 0f }, haptics = false)
        VoiceOrb(hv, size = 250.dp, style = OrbStyle.Hero.copy(bias = tod.bias), modifier = Modifier.align(Alignment.CenterHorizontally))
    }
}

/** The «answered on the phone» cue: the same orb, server (left) and phone (right), per mode. */
@Composable
private fun OrbLocalGallery() {
    val c = BrainTheme.colors
    val tod = TimeOfDay.now()
    Column(
        Modifier.fillMaxSize().background(c.bg).safeDrawingPadding().verticalScroll(rememberScrollState()).padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Text("EriOrb · sul telefono", style = BrainType.screenTitle, color = c.t1)
        Overline("Sinistra: risponde il server · destra: risponde il telefono")
        listOf(OrbMode.THINKING, OrbMode.SPEAKING, OrbMode.IDLE).forEach { m ->
            val server = rememberVoiceVisuals(m, { fakeLevel(m, now()) }, { fakeLevel(m, now()) }, haptics = false)
            val phone = rememberVoiceVisuals(m, { fakeLevel(m, now()) }, { fakeLevel(m, now()) }, haptics = false, onDevice = true)
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(16.dp)) {
                VoiceOrb(server, size = 120.dp, style = OrbStyle.Voice.copy(bias = tod.bias))
                VoiceOrb(phone, size = 120.dp, style = OrbStyle.Voice.copy(bias = tod.bias))
                Column {
                    VoiceOrb(server, size = 46.dp, style = OrbStyle.Voice.copy(bias = tod.bias))
                    VoiceOrb(phone, size = 46.dp, style = OrbStyle.Voice.copy(bias = tod.bias))
                }
                Text(m.name, style = BrainType.overline, color = c.t2)
            }
        }
    }
}

@Composable
private fun KitGallery() {
    val c = BrainTheme.colors
    Column(
        Modifier.fillMaxSize().background(c.bg).safeDrawingPadding().verticalScroll(rememberScrollState()).padding(14.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        Text("Componenti", style = BrainType.screenTitle, color = c.t1)
        BrainSearchField("", {}, "Cerca nelle memorie…")
        BrainSegmented(listOf("Giorno", "Settimana", "Mese"), 1, {})
        Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            BrainChip("Tutte", true, {})
            BrainChip("Family", false, {}, dot = c.family)
            BrainChip("Lavoro", false, {}, dot = c.work)
        }
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
            io.github.enricof64.eri.ui.components.BrainButton("Chatta", {}, height = 32.dp)
            io.github.enricof64.eri.ui.components.BrainButton("Modifica", {}, filled = false, height = 32.dp)
            var on by androidx.compose.runtime.remember { androidx.compose.runtime.mutableStateOf(true) }
            io.github.enricof64.eri.ui.components.BrainSwitch(on, { on = it })
            io.github.enricof64.eri.ui.components.BrainSwitch(false, {})
        }
        io.github.enricof64.eri.ui.components.BrainStepsPill(
            "3 passaggi · 24 s",
            listOf(
                io.github.enricof64.eri.ui.components.BrainStep(androidx.compose.material.icons.Icons.Rounded.Search, "Cerca nelle memorie", "4 s"),
                io.github.enricof64.eri.ui.components.BrainStep(androidx.compose.material.icons.Icons.Rounded.CalendarMonth, "Legge l'agenda", "6 s"),
                io.github.enricof64.eri.ui.components.BrainStep(androidx.compose.material.icons.Icons.Rounded.Info, "Ti chiede quale giorno", "14 s", attention = true),
            ),
            expanded = true, onToggle = {},
        )
        io.github.enricof64.eri.ui.components.BrainDashedEmpty {
            io.github.enricof64.eri.ui.components.EriOrb(size = 52.dp, style = OrbStyle.Status)
            Text("Nessuna attività pianificata", style = BrainType.cardTitle, color = c.t1)
            Text("«Ogni lunedì alle 8 mandami il riassunto della settimana»", style = BrainType.meta, color = c.t3)
            io.github.enricof64.eri.ui.components.BrainButton("Nuova attività", {})
        }
        BrainCard {
            BrainCardHeader("Patrimonio")
            Spacer(Modifier.height(12.dp))
            Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.Bottom) {
                Text("125.000 €", style = BrainType.bigNumber, color = c.t1, modifier = Modifier.weight(1f))
                BrainSparkline(listOf(128.0, 129.0, 127.0, 130.0, 128.0, 127.0, 128.0, 126.0, 127.0, 125.0, 126.0, 125.0), c.rose)
            }
        }
        BrainCard {
            BrainCardHeader("Salute")
            Spacer(Modifier.height(10.dp))
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceEvenly) {
                BrainRing(0.64f, c.amber) { Text("6.420", style = BrainType.cardTitle, color = c.t1) }
                BrainRing(0.9f, c.lilac) { Text("7h 12", style = BrainType.cardTitle, color = c.t1) }
                BrainRing(0.58f, c.aqua) { Text("58", style = BrainType.cardTitle, color = c.t1) }
            }
        }
    }
}

/** The assistant pill over a fake app background, in one voice phase (debug screenshots). */
@Composable
private fun PillGallery(phaseName: String, onDevice: Boolean = false, partial: String? = null) {
    val phase = io.github.enricof64.eri.shared.assist.voice.VoicePhase.entries.firstOrNull { it.name == phaseName }
        ?: io.github.enricof64.eri.shared.assist.voice.VoicePhase.LISTENING
    val c = BrainTheme.colors
    val state = io.github.enricof64.eri.shared.assist.voice.VoiceState(
        phase = phase, connected = true,
        // SPEC §91: `--es partial "…"` = what is being said, before the final transcript
        transcript = if (phase == io.github.enricof64.eri.shared.assist.voice.VoicePhase.IDLE || partial != null) "" else "Che tempo fa domani a Torino?",
        partialTranscript = partial.orEmpty(),
        answer = if (phase == io.github.enricof64.eri.shared.assist.voice.VoicePhase.SPEAKING) "Domani a Torino 19 gradi e sole, vento debole da ovest." else "",
        status = if (phase == io.github.enricof64.eri.shared.assist.voice.VoicePhase.THINKING) "Cerco il meteo…" else null,
        error = if (phase == io.github.enricof64.eri.shared.assist.voice.VoicePhase.ERROR) "Server non raggiungibile" else null,
        onDevice = onDevice, tier = if (onDevice) 1 else null,
    )
    val mode = when (phase) {
        io.github.enricof64.eri.shared.assist.voice.VoicePhase.LISTENING, io.github.enricof64.eri.shared.assist.voice.VoicePhase.HEARING -> OrbMode.LISTENING
        io.github.enricof64.eri.shared.assist.voice.VoicePhase.SPEAKING -> OrbMode.SPEAKING
        else -> OrbMode.IDLE
    }
    androidx.compose.foundation.layout.Box(Modifier.fillMaxSize().background(c.bg)) {
        // a stand-in for the app under the pill
        Column(Modifier.fillMaxSize().safeDrawingPadding().padding(20.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
            Text("Calendario", style = BrainType.screenTitle, color = c.t1)
            repeat(4) { BrainCard { BrainCardHeader("Evento ${it + 1}") } }
        }
        androidx.compose.foundation.layout.Box(Modifier.align(Alignment.BottomCenter).safeDrawingPadding()) {
            io.github.enricof64.eri.assist.PillPreview(state, expanded = phase == io.github.enricof64.eri.shared.assist.voice.VoicePhase.SPEAKING,
                inputLevel = { fakeLevel(mode, now()) }, outputLevel = { fakeLevel(mode, now()) })
        }
    }
}
