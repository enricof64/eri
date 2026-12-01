// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.debug

import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.compose.runtime.getValue
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.width
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.remember
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.foundation.background
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chat.agents.AgentsState
import io.github.enricof64.eri.chat.artifacts.ArtifactLibraryState
import io.github.enricof64.eri.chat.automation.AutomationSource
import io.github.enricof64.eri.chat.automation.McpViewModel
import io.github.enricof64.eri.chat.automation.SchedulesViewModel
import io.github.enricof64.eri.chat.code.CodeSource
import io.github.enricof64.eri.chat.code.CodeViewModel
import io.github.enricof64.eri.chat.history.HistoryState
import io.github.enricof64.eri.chat.studio.StudioState
import io.github.enricof64.eri.chat.studio.StudioTab
import io.github.enricof64.eri.chat.ui.AgentPickerSheet
import io.github.enricof64.eri.chat.ui.ArtifactsPage
import io.github.enricof64.eri.chat.ui.McpScreen
import io.github.enricof64.eri.chat.ui.StudioSkills
import io.github.enricof64.eri.chat.ui.CodePage
import io.github.enricof64.eri.chat.ui.ConversationPane
import io.github.enricof64.eri.chat.ui.HistoryPane
import io.github.enricof64.eri.chat.ui.HistoryPaneActions
import io.github.enricof64.eri.chat.ui.ProjectsPage
import io.github.enricof64.eri.chat.ui.ProjectsPageActions
import io.github.enricof64.eri.chat.ui.SchedulesScreen
import io.github.enricof64.eri.chat.ui.StudioActions
import io.github.enricof64.eri.chat.ui.StudioPage
import io.github.enricof64.eri.shared.automation.McpOverview
import io.github.enricof64.eri.shared.automation.McpServer
import io.github.enricof64.eri.shared.automation.McpServerList
import io.github.enricof64.eri.shared.automation.McpServerType
import io.github.enricof64.eri.shared.automation.McpTemplate
import io.github.enricof64.eri.shared.automation.McpTemplateList
import io.github.enricof64.eri.shared.automation.ScheduleList
import io.github.enricof64.eri.shared.history.AgentPresetCard
import io.github.enricof64.eri.shared.history.AgentTemplate
import io.github.enricof64.eri.shared.history.AgentTemplates
import io.github.enricof64.eri.shared.history.ArtifactSummary
import io.github.enricof64.eri.shared.history.ChatAgent
import io.github.enricof64.eri.shared.history.CodeBadges
import io.github.enricof64.eri.shared.history.CodeCatalog
import io.github.enricof64.eri.shared.history.CodeCapabilities
import io.github.enricof64.eri.shared.history.CodeModelList
import io.github.enricof64.eri.shared.history.CodeProject
import io.github.enricof64.eri.shared.history.HistoryConversation
import io.github.enricof64.eri.shared.history.HistoryProject
import java.lang.reflect.Proxy

/** A fake of interface [T] answering by method name from [answers] (suspend funs return directly). */
@Suppress("UNCHECKED_CAST")
inline fun <reified T> fake(answers: Map<String, Any?>): T =
    Proxy.newProxyInstance(T::class.java.classLoader, arrayOf(T::class.java)) { _, m, _ ->
        if (m.name in answers) answers[m.name] else when (m.returnType) {
            java.lang.Boolean.TYPE -> false
            Int::class.javaPrimitiveType -> 0
            else -> throw IllegalStateException("gallery: ${m.name} not faked")
        }
    } as T

object GalleryPages {
    private val now = System.currentTimeMillis() / 1000.0

    val agents = listOf(
        ChatAgent("agenda", name = "ERI Agenda", description = "Organizza giornate e settimane: impegni, spazi liberi, eventi.", emoji = "📅", visibility = "everyone"),
        ChatAgent("chef", name = "ERI Chef", description = "Ricettario di casa, tempi, temperature, spesa.", emoji = "👨‍🍳", tools = List(8) { "t$it" }),
        ChatAgent("finance", name = "ERI Finance", description = "Patrimonio, movimenti, risparmio e rischi.", emoji = "📈", tools = List(6) { "t$it" }),
        ChatAgent("health", name = "ERI Health", description = "Sonno, HRV, esami e farmaci.", emoji = "🩺", tools = List(10) { "t$it" }),
        GalleryData.media.copy(tools = List(6) { "t$it" }, source = "openwebui"),
        ChatAgent("tarot", name = "ERI Tarot", description = "Registra e analizza le tue letture di tarocchi.", emoji = "🔮", tools = List(13) { "t$it" }),
    )

    private val conversations = listOf(
        HistoryConversation("c1", title = "Stato scaricamento film Natale in India", agentId = "media", updatedAt = now - 60),
        HistoryConversation("c2", title = "Assistente — 14 ottobre", category = "assistant", channel = "voice", updatedAt = now - 3600),
        HistoryConversation("c6", title = "Mi dai tutti gli attuali link (url) del progetto acme care?", category = "code", channel = "code",
            code = io.github.enricof64.eri.shared.history.CodeLink("s1", path = "acme-care", mode = "worktree"), updatedAt = now - 2 * 3600),
        HistoryConversation("c3", title = "Settimana di lavoro", agentId = "agenda", updatedAt = now - 86400),
        HistoryConversation("c4", title = "Risotto ai funghi per 4", agentId = "chef", updatedAt = now - 2 * 86400),
        HistoryConversation("c5", title = "Analisi spese settembre", agentId = "finance", updatedAt = now - 3 * 86400),
    )

    private val projects = listOf(
        HistoryProject("p1", name = "Android", description = "Idee e bug dell'app", color = "#F4B860", conversationCount = 12),
        HistoryProject("p2", name = "Open WebUI", description = "Conversazioni importate da Open WebUI", color = "#B3A6FF", conversationCount = 91),
        HistoryProject("p3", name = "Casa", description = "Lavori, bollette, Home Assistant", color = "#7FD6C8", conversationCount = 7),
    )

    val history = HistoryState(projects = projects, items = conversations, seen = mapOf("c1" to now, "c3" to now, "c4" to now, "c5" to now), seenBaseline = now - 4000)

    val historyActions = HistoryPaneActions(
        onNewChat = {}, onOpen = {}, onCategory = {}, onScope = {}, onArchived = {}, onProject = {}, onQuery = {}, onLoadMore = {}, onRetry = {},
        onEditProject = {}, onDeleteProject = {}, onRename = {}, onPin = { _, _ -> }, onArchive = { _, _ -> }, onMove = {}, onDelete = {},
        onOpenStudio = {}, onOpenCode = {},
    )

    private val automation: AutomationSource = fake(mapOf(
        "mcpOverview" to McpOverview(enabled = true, canManage = true, approvalsAvailable = true, encryptionAvailable = true),
        "mcpServers" to McpServerList(canManage = true, servers = listOf(
            McpServer("s1", name = "ERI Chef", type = McpServerType.OPENAPI, url = "http://chef-agent:8000", toolsCount = 29, toolsAvailable = 29, canManage = true, lastOkAt = now),
            McpServer("s2", name = "ERI Finance", type = McpServerType.OPENAPI, url = "http://finance-agent:8000", toolsCount = 22, toolsAvailable = 22, canManage = true, lastOkAt = now),
            McpServer("s3", name = "Media Library", type = McpServerType.OPENAPI, url = "http://media-agent:8000", toolsCount = 81, toolsAvailable = 81, canManage = true, lastOkAt = now),
            McpServer("s4", name = "ERI Tarot", type = McpServerType.MCP, url = "http://tarot-mcp:8766/mcp", toolsCount = 50, toolsAvailable = 50, canManage = true, enabled = false),
        )),
        "mcpTemplates" to McpTemplateList(groups = listOf("home", "remote"), canManage = true, templates = listOf(
            McpTemplate("home-assistant", group = "home", name = "Home Assistant", description = "Il server MCP di Home Assistant."),
            McpTemplate("n8n", group = "home", name = "n8n", description = "I flussi di n8n come strumenti."),
            McpTemplate("paperless", group = "home", name = "Paperless-ngx", type = McpServerType.OPENAPI, description = "Archivio documenti, le scritture chiedono conferma."),
            McpTemplate("github", group = "remote", name = "GitHub", description = "Issue, PR, repository."),
            McpTemplate("deepwiki", group = "remote", name = "DeepWiki", description = "Documentazione dei repo pubblici."),
        )),
        "schedules" to ScheduleList(timezone = "Europe/Rome"),
    ))

    private val code: CodeSource = fake(mapOf(
        "sessions" to emptyList<Any>(),
        "capabilities" to CodeCapabilities(),
        "models" to CodeModelList(),
        "catalog" to CodeCatalog(projects = listOf(
            CodeProject("second-brain", git = true, branch = "main", dirty = true, badges = CodeBadges(github = true, graph = true)),
            CodeProject("notes-app", git = true, branch = "main", dirty = true, badges = CodeBadges(github = true)),
            CodeProject("voice-hub", git = true, branch = "master", dirty = true),
            CodeProject("media-agent", git = true, branch = "main"),
            CodeProject("tarot-mcp", git = true, branch = "feat/eri-tarot"),
            CodeProject("home-dashboard", git = true, branch = "master", badges = CodeBadges(graph = true)),
            CodeProject("voice-stack"),
        )),
    ))

    private fun ev(json: String): kotlinx.serialization.json.JsonObject =
        io.github.enricof64.eri.shared.model.BrainJson.parseToJsonElement(json) as kotlinx.serialization.json.JsonObject

    /** A Code session in [phase] (SPEC §90), fictional project, no server. */
    private fun codeSession(phase: String): CodeSource {
        val fresh = phase == "new"
        val session = io.github.enricof64.eri.shared.history.CodeSession(
            id = "s1", title = if (fresh) "Nuova sessione" else "Dove sono i certificati di Caddy?", path = "acme-care", repo = "acme-care",
            branch = "eri/code/caddy-a1b2", model = "eri-high", status = if (fresh) "idle" else if (phase == "queued") "queued" else "running",
            permissionMode = "ask", permissionModes = listOf("ask", "auto", "plan"), hostTools = true, fullAccess = true,
            awaitingFirstMessage = fresh, usage = io.github.enricof64.eri.shared.history.CodeUsage(6, 84_000, 3_100, 61_000),
        )
        val llm = """"llm":{"model":"eri-high","upstream":"qwen-27b","calls":6,"last":{"prompt":15098,"cached":14565,"completion":193,"ttft_ms":1940,"tps":59.4}"""
        val activity = when (phase) {
            "prefill" -> """{"seq":9,"type":"activity","phase":"prefill","elapsed_ms":6200,$llm,"prefill":{"done":12330,"total":15800,"rate":1030,"estimated":true},"slots":{"busy":1,"total":2}}}"""
            "queued" -> """{"seq":9,"type":"activity","phase":"queued","elapsed_ms":42000,"position":2,"length":2,"ahead":[{"kind":"code","own":false,"state":"running"},{"kind":"code","own":true,"state":"queued","title":"Aggiorna le dipendenze"}]}"""
            "tool" -> """{"seq":9,"type":"activity","phase":"tool","elapsed_ms":3100,"tool":"bash","args":"ls -la /data/caddy/certificates",$llm}}"""
            "retry" -> """{"seq":9,"type":"activity","phase":"retrying","elapsed_ms":900,"attempt":1,"max":3,"delay_ms":8000,"error":"502 Bad Gateway",$llm}}"""
            "thinking" -> """{"seq":9,"type":"activity","phase":"thinking","elapsed_ms":7400,$llm,"think_tokens":412,"tps":61.8,"ttft_ms":2100}}"""
            "new" -> null
            else -> """{"seq":9,"type":"activity","phase":"generating","elapsed_ms":4200,$llm,"tokens":380,"think_tokens":120,"tps":64.2,"ttft_ms":3400}}"""
        }
        val delta = if (phase == "generating") "Il certificato si trova in " else ""
        val events = if (fresh) listOf(ev("""{"seq":1,"type":"created","mode":"worktree"}""")) else listOfNotNull(
            ev("""{"seq":1,"type":"created","mode":"worktree"}"""),
            ev("""{"seq":2,"type":"user_message","text":"Non modificare nulla! Guarda in caddy quale certificato usa wealth.example e dove si trova su disco."}"""),
            ev("""{"seq":3,"type":"status","status":"running"}"""),
            ev("""{"seq":4,"type":"step","step":{"id":"c1","kind":"tool","name":"host_read","args":"/etc/caddy/Caddyfile","status":"ok","ms":120}}"""),
            ev("""{"seq":5,"type":"step","step":{"id":"c2","kind":"tool","name":"host_exec","args":"ls /data/caddy/certificates","status":"ok","ms":340}}"""),
            ev("""{"seq":6,"type":"step","step":{"id":"t6","kind":"text","text":"Il sito usa un certificato ZeroSSL ottenuto con la sfida DNS-01."}}"""),
            ev("""{"seq":7,"type":"usage","llm_calls":6,"input":84000,"output":3100,"cache_read":61000}"""),
            ev("""{"seq":8,"type":"text_delta","delta":"$delta"}"""),
            activity?.let(::ev),
        )
        return fake(mapOf(
            "sessions" to listOf(session),
            "session" to session,
            "capabilities" to CodeCapabilities(),
            "snapshot" to io.github.enricof64.eri.shared.history.CodeEventsSnapshot(9, events),
            "events" to kotlinx.coroutines.flow.flow<kotlinx.serialization.json.JsonObject?> { kotlinx.coroutines.awaitCancellation() },
        ))
    }

    private fun studioActions() = StudioActions(onClose = {}, onTab = {}, onChat = {}, onEdit = { _, _ -> }, onOpen = {}, onDuplicate = {},
        onExport = {}, onImport = {}, onInstall = {}, onMakeAgent = {}, onLoad = {}, onNotice = {})

    private val templates = AgentTemplates(
        templates = listOf(
            AgentTemplate("researcher", name = "Ricercatore", description = "Cerca sul web e nei documenti, cita le fonti."),
            AgentTemplate("writer", name = "Scrittore", description = "Scrive e rivede testi nel tuo tono."),
            AgentTemplate("tutor", name = "Tutor", description = "Spiega passo passo e verifica."),
            AgentTemplate("organizer", name = "Organizzatore", description = "Tiene in ordine task e calendario."),
            AgentTemplate("docs", name = "Esperto dei documenti", description = "Risponde solo dai documenti che gli dai."),
        ),
        presets = listOf(
            AgentPresetCard("agenda", name = "ERI Agenda", description = "Giornate e settimane, spazi liberi, eventi.", installedId = "agenda"),
            AgentPresetCard("chef", name = "ERI Chef", description = "Ricettario, tempi, temperature, spesa."),
            AgentPresetCard("finance", name = "ERI Finance", description = "Patrimonio, movimenti, rischi."),
            AgentPresetCard("tarot", name = "ERI Tarot", description = "Letture di tarocchi.", installedId = "tarot"),
        ),
    )

    @Composable
    fun Screen(screen: String, chrome: Modifier) {
        when (screen) {
            "drawer" -> Box(Modifier.fillMaxSize()) {
                ConversationPane(GalleryData.model(), GalleryData.actions(), chrome)
                Box(Modifier.fillMaxSize().background(Color.Black.copy(alpha = 0.45f)))
                HistoryPane(history, "c1", "ERI Chat", false, historyActions, chrome.width(300.dp).fillMaxHeight(), userName = "Alice",
                    agentName = { id -> agents.firstOrNull { it.id == id }?.name })
            }
            "agenti" -> Box(Modifier.fillMaxSize()) {
                ConversationPane(GalleryData.model(), GalleryData.actions(), chrome)
                AgentPickerSheet(AgentsState(agents = agents), "ERI", currentId = "media", onPick = {}, onManage = {}, onDismiss = {})
            }
            "studio", "studio-modelli", "studio-sorgenti", "studio-skill" -> {
                val mcp = remember { McpViewModel(automation) { it.message ?: "?" } }
                val tab = when (screen) {
                    "studio-modelli" -> StudioTab.PRESETS
                    "studio-sorgenti" -> StudioTab.SOURCES
                    "studio-skill" -> StudioTab.SKILLS
                    else -> StudioTab.AGENTS
                }
                val actions = studioActions()
                StudioPage(tab, AgentsState(agents = agents), StudioState(templates = templates),
                    sources = { McpScreen(mcp, onClose = actions.onClose, onNotice = actions.onNotice, embedded = true, agents = agents, onMakeAgent = actions.onMakeAgent, integrations = null) },
                    skills = { StudioSkills() }, actions = actions, modifier = chrome)
            }
            "progetti" -> ProjectsPage(history, agents, "ERI", null,
                ProjectsPageActions(onClose = {}, onSelect = {}, onNewChat = {}, onEdit = {}, conversation = historyActions), chrome)
            // one project page (instructions, memory, artifacts, ⋮ menu): `--es screen progetto`
            "progetto" -> ProjectsPage(history.copy(filter = history.filter.copy(projectId = projects.first().id)), agents, "ERI", null,
                ProjectsPageActions(
                    onClose = {}, onSelect = {}, onNewChat = {}, onEdit = {}, conversation = historyActions,
                    onDelete = {}, onSaveInstructions = { _, _ -> }, onPickAgent = { _, _ -> },
                    onConvert = {}, onMerge = {},
                    memory = object : io.github.enricof64.eri.chat.ui.ProjectMemorySource {
                        override suspend fun list(p: HistoryProject) = listOf(
                            io.github.enricof64.eri.shared.model.MemoryItem("m1", memory = "Prefers short answers, with the numbers first."),
                            io.github.enricof64.eri.shared.model.MemoryItem("m2", memory = "The budget closes on the 15th."))
                        override suspend fun update(id: String, text: String) {}
                        override suspend fun delete(id: String) {}
                    },
                    libraryArtifacts = listOf(ArtifactSummary("a1", type = "chart", title = "Prezzo al m² per zona", updatedAt = now - 86400, conversationId = "c1", conversationTitle = "Prezzi")),
                ), chrome)
            "artefatti" -> ArtifactsPage(ArtifactLibraryState(items = listOf(
                ArtifactSummary("a1", type = "chart", title = "Prezzo al m² per zona a Torino", updatedAt = now - 5 * 86400, conversationTitle = "Prezzi immobili a Torino"),
                ArtifactSummary("a2", type = "html", title = "Prezzo al m² a Torino — mediana", latestVersion = 3, updatedAt = now - 5 * 86400, conversationTitle = "Prezzi immobili a Torino"),
                ArtifactSummary("a4", type = "pdf", title = "Riepilogo prezzi Torino", updatedAt = now - 5 * 86400, conversationTitle = "Prezzi immobili a Torino"),
                ArtifactSummary("a3", type = "markdown", title = "Cosa non posso fare — tool mancanti", updatedAt = now - 5 * 86400, conversationTitle = "Gestione download con Deluge"),
            )), onClose = {}, onRefresh = {}, onMore = {}, onOpen = {}, modifier = chrome)
            "pianificate" -> {
                val vm = remember { SchedulesViewModel(automation) { it.message ?: "?" } }
                SchedulesScreen(vm, onClose = {}, onOpenChat = {}, onNotice = {}, modifier = chrome)
            }
            "code" -> {
                val vm = remember { CodeViewModel(code, { it.message ?: "?" }) }
                LaunchedEffect(vm) { vm.newSession() }
                CodePage(vm, onClose = {}, modifier = chrome)
            }
            // SPEC §90: a session with the QuERI banner and the live activity line,
            // code-session[-prefill|-queued|-tool|-retry|-thinking|-new]
            // SPEC §91: the Code composer while dictating, with the live tentative text
            "code-dictation" -> {
                val vm = remember { CodeViewModel(codeSession("new"), { it.message ?: "?" }) }
                LaunchedEffect(vm) { vm.open("s1") }
                androidx.compose.runtime.CompositionLocalProvider(
                    io.github.enricof64.eri.chat.voice.LocalDictationPreview provides GalleryDictation.state,
                ) { CodePage(vm, onClose = {}, modifier = chrome) }
            }
            else -> if (screen.startsWith("code-session")) {
                val phase = screen.removePrefix("code-session").removePrefix("-").ifBlank { "generating" }
                val vm = remember { CodeViewModel(codeSession(phase), { it.message ?: "?" }) }
                LaunchedEffect(vm) { vm.open("s1") }
                // SPEC §92: the session in ERI Chat's view (the same pane as any chat), Code's extras plugged in
                val st by vm.state.collectAsStateWithLifecycle()
                val o = st.open
                val cs = io.github.enricof64.eri.chat.conversation.ConversationState(conversation = HistoryConversation("c6",
                    title = o?.session?.title ?: "", category = "code", channel = "code",
                    code = io.github.enricof64.eri.shared.history.CodeLink(sessionId = "s1", path = "acme-care")))
                ConversationPane(
                    io.github.enricof64.eri.chat.ui.ConversationPaneModel(io.github.enricof64.eri.chat.code.CodeChat.chatState(cs, o), emptyList(), null,
                        reasoning = false, reasoningModel = null, assistantName = "ERI Code", online = true, project = null,
                        extras = io.github.enricof64.eri.chat.ui.codeExtras(o, vm, onOpenCode = {}, onRetry = {})),
                    GalleryData.actions(), chrome,
                )
            }
        }
    }
}

/** SPEC §91: a dictation in progress for the gallery (recording, with a tentative text). */
object GalleryDictation {
    val state = io.github.enricof64.eri.shared.assist.voice.DictationState(
        phase = io.github.enricof64.eri.shared.assist.voice.DictationPhase.RECORDING,
        level = 0.55f, heardSpeech = true, elapsedMs = 4_200,
        partial = "ricordami di chiamare Bianca domani mattina per",
    )
}
