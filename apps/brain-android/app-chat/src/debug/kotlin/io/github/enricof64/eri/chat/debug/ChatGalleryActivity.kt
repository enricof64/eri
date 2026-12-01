// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.debug

import android.graphics.Color as AndroidColor
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.SystemBarStyle
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.material3.Surface
import androidx.compose.ui.Modifier
import io.github.enricof64.eri.chat.conversation.ConversationState
import io.github.enricof64.eri.chat.conversation.ModelChoiceState
import io.github.enricof64.eri.chat.conversation.Role
import io.github.enricof64.eri.chat.conversation.UiMessage
import io.github.enricof64.eri.chat.ui.ConversationPane
import io.github.enricof64.eri.chat.ui.ConversationPaneActions
import io.github.enricof64.eri.chat.ui.ConversationPaneModel
import io.github.enricof64.eri.chat.ui.MessageActions
import io.github.enricof64.eri.chat.voice.VoiceChatUiState
import io.github.enricof64.eri.chat.voice.VoiceModeScreen
import io.github.enricof64.eri.shared.assist.voice.VoicePhase
import io.github.enricof64.eri.shared.assist.voice.VoiceState
import io.github.enricof64.eri.shared.history.AskOption
import io.github.enricof64.eri.shared.history.AskQuestion
import io.github.enricof64.eri.shared.history.AskRequest
import io.github.enricof64.eri.shared.history.ChatAgent
import io.github.enricof64.eri.shared.history.ChatContext
import io.github.enricof64.eri.shared.history.ChatStep
import io.github.enricof64.eri.shared.history.CodeModelInfo
import io.github.enricof64.eri.shared.history.HistoryConversation
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.ThemeMode
import io.github.enricof64.eri.ui.theme.TimeOfDay

/**
 * DEBUG ONLY — the ERI Chat redesign with fictional data, for emulator
 * screenshots in light and dark (no profile, no server):
 *
 *   adb shell am start -n io.github.enricof64.eri.chat.debug/io.github.enricof64.eri.chat.debug.ChatGalleryActivity \
 *       --es theme dark|light --es screen chat|phone|phone-offline|phone-thinking|offline-local|empty|empty-[agent-]sera[-anon]|popup|voice|drawer|agenti|studio|studio-modelli|studio-sorgenti|studio-skill|progetti|progetto|artefatti|pianificate|code|code-session[-prefill|-queued|-tool|-retry|-thinking|-new]|dictation|code-dictation
 */
class ChatGalleryActivity : ComponentActivity() {
    /** Italian like the handoff (the emulator speaks English). */
    override fun attachBaseContext(newBase: android.content.Context) {
        val cfg = android.content.res.Configuration(newBase.resources.configuration)
        cfg.setLocale(java.util.Locale.ITALIAN)
        super.attachBaseContext(newBase.createConfigurationContext(cfg))
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        val dark = intent.getStringExtra("theme") != "light"
        val bar = if (dark) SystemBarStyle.dark(AndroidColor.TRANSPARENT) else SystemBarStyle.light(AndroidColor.TRANSPARENT, AndroidColor.TRANSPARENT)
        enableEdgeToEdge(statusBarStyle = bar, navigationBarStyle = bar)
        super.onCreate(savedInstanceState)
        val screen = intent.getStringExtra("screen") ?: "chat"
        setContent {
            BrainTheme(if (dark) ThemeMode.DARK else ThemeMode.LIGHT) {
                Surface(Modifier.fillMaxSize(), color = BrainTheme.colors.bg) {
                    val chrome = Modifier.statusBarsPadding().navigationBarsPadding()
                    androidx.compose.runtime.CompositionLocalProvider(io.github.enricof64.eri.chat.ui.LocalComposerPlatform provides io.github.enricof64.eri.chat.ui.AndroidComposerPlatformProvider) {
                        when (screen) {
                            "voice" -> VoiceModeScreen(
                                ui = VoiceChatUiState(
                                    voice = VoiceState(phase = VoicePhase.LISTENING, transcript = "Che tempo fa domani a Torino?", inputLevel = 0.5f),
                                    starting = false, startedAt = System.currentTimeMillis() - 72_000,
                                ),
                                agentName = "ERI", outputLevel = { 0f }, onMinimize = {}, onMic = {}, onMute = {}, onEnd = {},
                            )
                            "empty" -> ConversationPane(GalleryData.model(empty = true), GalleryData.actions(), chrome)
                            // empty-[agent-]mattina|pomeriggio|sera|notte[-anon]: the greeting pinned to a time of day
                            in GalleryData.emptyVariants -> ConversationPane(GalleryData.emptyModel(screen), GalleryData.actions(), chrome)
                            "popup" -> ConversationPane(GalleryData.model(), GalleryData.actions(), chrome, popupOpen = true)
                            "chat" -> ConversationPane(GalleryData.model(), GalleryData.actions(), chrome)
                            // the phone's model picked in the selector / the server unreachable with the phone's model offered
                            "phone", "phone-offline" -> ConversationPane(GalleryData.phoneModel(offline = screen == "phone-offline"), GalleryData.actions(), chrome)
                            "phone-thinking", "offline-local" -> ConversationPane(GalleryData.phoneLive(offline = screen == "offline-local"), GalleryData.actions(), chrome)
                            // SPEC §91: the composer while dictating, the live text tentative in the field
                            "dictation" -> androidx.compose.runtime.CompositionLocalProvider(
                                io.github.enricof64.eri.chat.voice.LocalDictationPreview provides GalleryDictation.state,
                            ) { ConversationPane(GalleryData.model(), GalleryData.actions(), chrome) }
                            else -> GalleryPages.Screen(screen, chrome)
                        }
                    }
                }
            }
        }
    }
}

/** Fictional data of the gallery (the prototype's «Natale in India» chat). */
object GalleryData {
    val media = ChatAgent("media", name = "ERI media", description = "Film, serie e download: cerca, controlla lo stato, sceglie le release.",
        emoji = "🎬", starters = listOf("Stato download", "Cerca un film", "Novità in libreria"))

    private val steps = listOf(
        ChatStep(id = "r1", kind = ChatStep.REASONING, status = "ok", ms = 2000.0, text = "Controllo prima la libreria."),
        ChatStep(id = "t1", kind = ChatStep.TOOL, name = "media · cerca film", status = "ok", ms = 800.0),
        ChatStep(id = "t2", kind = ChatStep.TOOL, name = "media · stato download", status = "ok", ms = 1200.0),
        ChatStep(id = "r2", kind = ChatStep.REASONING, status = "ok", ms = 2000.0),
        ChatStep(id = "t3", kind = ChatStep.TOOL, name = "media · diagnostica blocchi", status = "ok", ms = 3000.0),
        ChatStep(id = "r3", kind = ChatStep.REASONING, status = "ok", ms = 6000.0),
        ChatStep(id = "t4", kind = ChatStep.TOOL, name = "media · release film", status = "ok", ms = 9000.0),
        ChatStep(id = "a1", kind = ChatStep.TOOL, name = "ask_user", status = "ok"),
    )

    private val answer = """
        Il film è in libreria ma senza file e non è in coda: non è bloccato, non è mai partito. Ho trovato tre release con audio italiano:

        1. **1080p AV1** · HerpCrew · 2,9 GB · 15 seeders. La migliore: Radarr la scarterebbe per il profilo, ma si può scaricare lo stesso.
        2. **DVDRip H264** · BaMax71 · 2,2 GB · solo 1 seeder
        3. **"Natale in India (2003 ITA)"** · 0,7 GB · qualità sconosciuta · 1 seeder
    """.trimIndent()

    fun model(empty: Boolean = false): ConversationPaneModel {
        val msgs = if (empty) emptyList() else listOf(
            UiMessage("u1", Role.USER, "Mi guardi lo stato di scaricamento del film Natale in India? Se è bloccato puoi cercarne un altro?"),
            UiMessage("a1", Role.ASSISTANT, answer, steps = steps, model = "eri-high", ask = AskRequest("ask1", listOf(
                AskQuestion("Release", "Quale ti scarico? Ti consiglio la prima.",
                    listOf(AskOption("Vai con la 1"), AskOption("La 2"), AskOption("La 3")), allowOther = false),
            ))),
        )
        val state = ConversationState(
            conversation = if (empty) null else HistoryConversation("c1", title = "Stato scaricamento film Natale in India"),
            newChatAgentId = if (empty) null else "media",
            messages = msgs,
            context = if (empty) null else ChatContext(usedTokens = 29_400, windowTokens = 121_000, condensations = 1),
        )
        return ConversationPaneModel(
            state, emptyList(), null, reasoning = false, reasoningModel = "eri-high", assistantName = "ERI", online = true, project = null,
            agents = listOf(media), agent = if (empty) null else media,
            modelChoice = ModelChoiceState(models = listOf(CodeModelInfo("eri", "ERI"), CodeModelInfo("eri-high", "ERI ragiona"))),
            voiceChatOffered = true,
        )
    }

    /** «Sul telefono»: picked ([offline] false, a local answer on screen) or offered by the offline banner. */
    fun phoneModel(offline: Boolean): ConversationPaneModel {
        val base = model()
        val msgs = if (offline) base.state.messages else listOf(
            UiMessage("u1", Role.USER, "Chi è il mio dentista?", offline = true),
            UiMessage("a1", Role.ASSISTANT, "Il tuo dentista è Alice Verdi, a Springfield.\n\n*Dalla cache del 7 ott 14:02 · Contatti*",
                offline = true, model = "local:Gemma 3n E2B"),
        )
        return ConversationPaneModel(
            base.state.copy(messages = msgs, offlineCopy = offline, phonePick = !offline, context = null),
            emptyList(), null, reasoning = false, reasoningModel = "eri-high", assistantName = "ERI", online = true, project = null,
            agents = listOf(media), agent = null,
            modelChoice = base.modelChoice.copy(localModel = "Gemma 3n E2B", selected = if (offline) null else io.github.enricof64.eri.chat.conversation.ChatModels.PHONE),
            voiceChatOffered = true,
        )
    }

    /**
     * The phone's model at work (the orb's «on the phone» cue): thinking after a
     * pick while online ([offline] false), or writing an answer with the server
     * unreachable ([offline] true).
     */
    fun phoneLive(offline: Boolean): ConversationPaneModel {
        val base = phoneModel(offline = false)
        val q = UiMessage("u2", Role.USER, "E quando ho l'appuntamento?", offline = true)
        val a = UiMessage("a2", Role.ASSISTANT, if (offline) "Martedì alle 9:30, nello studio di" else "", streaming = true, offline = true)
        return ConversationPaneModel(
            base.state.copy(messages = base.state.messages + q + a, busy = true, phonePick = !offline,
                offlineRoute = if (offline) io.github.enricof64.eri.chat.offline.ChatRoute.LOCAL else null),
            emptyList(), null, reasoning = false, reasoningModel = "eri-high", assistantName = "ERI", online = !offline, project = null,
            agents = listOf(media), agent = null,
            modelChoice = base.modelChoice.copy(selected = if (offline) null else io.github.enricof64.eri.chat.conversation.ChatModels.PHONE),
            voiceChatOffered = true,
        )
    }

    val emptyVariants: Set<String> = buildSet {
        for (who in listOf("", "agent-")) for (t in TimeOfDay.entries) for (anon in listOf("", "-anon")) {
            add("empty-$who${t.name.lowercase()}$anon")
        }
    }

    /** «empty-agent-sera-anon» → the empty chat of ERI media at 20:00 for a profile with no name. */
    fun emptyModel(screen: String): ConversationPaneModel {
        val parts = screen.removePrefix("empty-").split('-')
        val agent = parts.first() == "agent"
        val tod = TimeOfDay.valueOf(parts[if (agent) 1 else 0].uppercase())
        val base = model(empty = true)
        return ConversationPaneModel(
            base.state, emptyList(), null, reasoning = false, reasoningModel = "eri-high", assistantName = "ERI", online = true, project = null,
            agents = listOf(media), agent = if (agent) media else null,
            modelChoice = base.modelChoice, voiceChatOffered = true,
            userDisplayName = if (parts.last() == "anon") null else "Alice Rossi",
            timeOfDay = tod,
        )
    }

    fun actions(): ConversationPaneActions = ConversationPaneActions(
        onMenu = {}, onSend = { true }, onStop = {}, onLoadOlder = {}, onRetry = {}, onAttach = {}, onRemoveAttachment = {},
        onCancelEdit = {}, onRename = {}, onPin = {}, onArchive = {}, onMove = {}, onExport = {}, onDelete = {}, onPromoteAll = {}, onNotice = {},
        message = MessageActions(onCopy = {}, onShare = {}, onEdit = {}, onRegenerate = {}, onReadAloud = {}, onSwitchBranch = null, onPromote = null),
        onAnswerAsk = { _, _ -> }, onCondense = {}, onShowThinking = {},
    )
}
