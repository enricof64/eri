// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.ui.maps

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Add
import androidx.compose.material.icons.rounded.Delete
import androidx.compose.material.icons.rounded.Draw
import androidx.compose.material.icons.rounded.Map
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.RadioButton
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalConfiguration
import org.jetbrains.compose.resources.stringResource
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.core.onboarding.generated.resources.*
import io.github.enricof64.eri.shared.work.CodeMaps
import io.github.enricof64.eri.shared.work.CodeMapsApi
import io.github.enricof64.eri.shared.work.MapsBudget
import io.github.enricof64.eri.shared.work.MapsDiagram
import io.github.enricof64.eri.shared.work.MapsPick
import io.github.enricof64.eri.shared.work.MapsView
import io.github.enricof64.eri.shared.profile.ProfileStore
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.components.BrainChip
import io.github.enricof64.eri.ui.components.BrainSegmented
import io.github.enricof64.eri.ui.components.Overline
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.ktor.client.HttpClient
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import java.text.DateFormat
import java.util.Date
import java.util.Locale

/**
 * «Mappe» of a work project (SPEC §181, §185, §188.5), shared by ERI Chat and ERI Brain:
 * the map's state, «Apri la mappa» (the Floorplan page, shown by the app's own locked
 * WebView through [viewer]: JavaScript only, no file access, no network), «Genera /
 * Aggiorna» with the model and the language, the automatic refresh (code permission),
 * this month's spend on the project's budget (SPEC §181.16) and — for an owner or admin of
 * the space — the project's «solo locale» override, and Archify's diagrams on demand
 * (SPEC §181.17: the list, «Nuovo diagramma», delete), as on the web. [viewer] shows a page
 * (the map or a diagram) with its title.
 */
@OptIn(ExperimentalLayoutApi::class)
@Composable
fun CodeMapsPane(
    profiles: ProfileStore,
    http: HttpClient,
    spaceId: String,
    projectId: String,
    modifier: Modifier = Modifier,
    viewer: @Composable (html: String, title: String, onClose: () -> Unit) -> Unit,
) {
    val scope = rememberCoroutineScope()
    var view by remember(projectId) { mutableStateOf<MapsView?>(null) }
    var error by remember(projectId) { mutableStateOf<String?>(null) }
    var reload by remember { mutableIntStateOf(0) }
    var pick by remember(projectId) { mutableStateOf<MapsPick?>(null) }
    var busy by remember { mutableStateOf(false) }
    var html by remember { mutableStateOf<String?>(null) }
    var htmlTitle by remember { mutableStateOf("") }
    // SPEC §181.17: the «Nuovo diagramma» draft
    var question by remember(projectId) { mutableStateOf("") }
    var dtype by remember(projectId) { mutableStateOf("") }
    var dpick by remember(projectId) { mutableStateOf<MapsPick?>(null) }
    val uiLang = (LocalConfiguration.current.locales[0] ?: Locale.ROOT).language

    suspend fun api(): CodeMapsApi? {
        val p = profiles.state.value.active ?: return null
        val token = profiles.token(p.id) ?: return null
        return CodeMapsApi(p.serverUrl, token, http, spaceId)
    }

    /** A change through the API, then a reload of the state (errors shown in the pane). */
    fun act(block: suspend () -> Unit) {
        busy = true
        scope.launch {
            runCatching { block() }.onFailure { e -> error = e.message ?: e::class.simpleName }
            busy = false
            reload++
        }
    }

    LaunchedEffect(projectId, reload) {
        while (true) {
            val r = runCatching { api()?.state(projectId) }
            r.onSuccess { v -> view = v; error = null }.onFailure { e -> error = e.message ?: e::class.simpleName }
            // a job is running: follow it like the web tab does
            if (view?.active != true && view?.diagramJob?.phase != "active") break
            delay(6_000)
        }
    }

    val c = BrainTheme.colors
    LazyColumn(
        modifier.fillMaxSize(),
        contentPadding = PaddingValues(start = 16.dp, end = 16.dp, top = 8.dp, bottom = 28.dp),
        verticalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        val v = view
        item("title") { Overline(stringResource(Res.string.maps_floorplan), Modifier.padding(top = 10.dp, bottom = 2.dp)) }
        when {
            v == null && error == null -> item("loading") { CircularProgressIndicator(Modifier.padding(8.dp)) }
            v == null -> item("error") { Muted(stringResource(Res.string.maps_error_load, error ?: "")) }
            else -> {
                item("phase") { Text(phaseText(v), style = BrainType.bodySmall, color = c.t1) }
                if (v.hasMap) item("facts") { Muted(factsText(v)) }
                if (v.hasMap && v.fallback.isNotBlank()) item("fallback") { Muted(fallbackText(v.fallback)) }
                if (v.error.isNotBlank()) item("job-error") { Muted(stringResource(Res.string.maps_last_failed, v.error)) }
                if (v.hasMap) item("open") {
                    BrainButton(stringResource(Res.string.maps_open), icon = Icons.Rounded.Map, height = 40.dp, enabled = !busy, onClick = {
                        busy = true
                        scope.launch {
                            runCatching { api()?.viewHtml(projectId) }
                                .onSuccess { htmlTitle = ""; html = it }
                                .onFailure { e -> error = e.message }
                            busy = false
                        }
                    })
                }
                v.action?.let { action ->
                    val p = CodeMaps.pick(v.choices, uiLang, pick)
                    item("model") { WpOverline(stringResource(Res.string.maps_choice_model)) }
                    item("model-local") { Choice(stringResource(Res.string.maps_choice_local), p.model == "local", true) { pick = p.copy(model = "local") } }
                    item("model-cloud") {
                        val label = v.choices.cloudLabel.ifBlank { stringResource(Res.string.maps_choice_haiku) }
                        Choice(label, p.model == "cloud", v.choices.cloudAvailable) { pick = p.copy(model = "cloud") }
                    }
                    item("model-note") {
                        Muted(when {
                            !v.choices.cloudAvailable && v.choices.cloudReason == "policy" -> stringResource(Res.string.maps_cloud_policy)
                            p.model == "cloud" -> stringResource(Res.string.maps_next_cloud, v.choices.cloudLabel.ifBlank { "Claude Haiku" }) // i18n-ok: product name
                            v.hasMap -> stringResource(Res.string.maps_next_refresh)
                            else -> stringResource(Res.string.maps_next_local)
                        })
                    }
                    item("lang") { WpOverline(stringResource(Res.string.maps_choice_language)) }
                    item("lang-pick") {
                        val langs = v.choices.languages
                        BrainSegmented(langs.map { it.uppercase() }, langs.indexOf(p.language).coerceAtLeast(0),
                            onSelect = { i -> pick = p.copy(language = langs[i]) })
                    }
                    item("generate") {
                        BrainButton(stringResource(if (action == "update") Res.string.maps_update else Res.string.maps_generate),
                            icon = if (action == "update") Icons.Rounded.Refresh else Icons.Rounded.Add, height = 40.dp, enabled = !busy,
                            onClick = {
                                busy = true
                                scope.launch {
                                    runCatching { api()?.generate(projectId, p) }
                                        .onFailure { e -> error = e.message }
                                    busy = false
                                    reload++
                                }
                            })
                    }
                }
                // SPEC §181.16: the automatic refresh and the month's spend, as on the web
                if (v.canAuto || v.auto.enabled) {
                    item("auto") { WpOverline(stringResource(Res.string.maps_auto_title)) }
                    item("auto-toggle") {
                        ToggleRow(stringResource(Res.string.maps_auto_toggle), v.auto.enabled, v.canAuto && !busy) { on ->
                            act { api()?.setAuto(projectId, on) }
                        }
                    }
                    if (v.auto.enabled && v.canAuto && (v.choices.cloudAvailable || v.auto.model == "cloud")) item("auto-cloud") {
                        ToggleRow(stringResource(Res.string.maps_auto_cloud), v.auto.model == "cloud", v.choices.cloudAvailable && !busy) { on ->
                            act { api()?.setAuto(projectId, true, on) }
                        }
                    }
                    item("auto-note") { Muted(autoText(v)) }
                }
                if (v.budget.show) item("budget") { Muted(budgetText(v.budget)) }
                if (error != null) item("error-late") { Muted(stringResource(Res.string.maps_error_load, error ?: "")) }
                if (v.history.isNotEmpty()) {
                    item("history") { WpOverline(stringResource(Res.string.maps_history)) }
                    v.history.forEachIndexed { i, h ->
                        item("h$i") { Muted(listOfNotNull(h.commit.ifBlank { null }, h.generatedAt?.let(::date), h.model.ifBlank { null },
                            h.language.uppercase().ifBlank { null }).joinToString(" · ")) }
                    }
                }
                if (v.canManage) item("local-only") {
                    Row(Modifier.fillMaxWidth().padding(top = 10.dp), verticalAlignment = Alignment.CenterVertically) {
                        Column(Modifier.weight(1f)) {
                            Text(stringResource(Res.string.maps_local_only), style = BrainType.bodySmall, color = c.t1)
                            Muted(stringResource(Res.string.maps_local_only_body))
                        }
                        Switch(checked = v.localOnly, enabled = !busy, onCheckedChange = { on ->
                            busy = true
                            scope.launch {
                                runCatching { api()?.setLocalOnly(projectId, on) }.onFailure { e -> error = e.message }
                                busy = false
                                reload++
                            }
                        })
                    }
                } else if (v.localOnly) item("local-only-note") { Muted(stringResource(Res.string.maps_local_only_set)) }
                // SPEC §181.17: Archify's diagrams on demand
                item("diagrams") { WpOverline(stringResource(Res.string.maps_diagrams)) }
                val j = v.diagramJob
                if (j.phase == "active") item("d-job") {
                    Muted(when {
                        j.checking -> stringResource(Res.string.maps_diagram_checking)
                        j.state == "running" -> stringResource(Res.string.maps_diagram_running, j.question, j.calls ?: 0)
                        j.state == "waiting" -> stringResource(Res.string.maps_waiting)
                        else -> stringResource(Res.string.maps_diagram_queued, j.question, j.position ?: 1)
                    })
                }
                if (j.phase == "failed") item("d-failed") { Muted(stringResource(Res.string.maps_diagram_failed, j.error)) }
                if (v.diagrams.isEmpty() && j.phase != "active") item("d-none") { Muted(stringResource(Res.string.maps_diagram_none)) }
                v.diagrams.forEach { g ->
                    item("d-${g.slug}") {
                        DiagramRow(g, canDelete = v.canAuto && !busy, onOpen = {
                            busy = true
                            scope.launch {
                                runCatching { api()?.diagramHtml(projectId, g.slug) }
                                    .onSuccess { htmlTitle = g.title; html = it }
                                    .onFailure { e -> error = e.message }
                                busy = false
                            }
                        }, onDelete = { act { api()?.deleteDiagram(projectId, g.slug) } })
                    }
                }
                if (v.diagramsFull) item("d-full") { Muted(stringResource(Res.string.maps_diagram_full)) }
                if (v.canDraw && !v.diagramsFull) {
                    val p = CodeMaps.pick(v.choices, uiLang, dpick ?: MapsPick(v.diagramModel, ""))
                    item("d-new") { WpOverline(stringResource(Res.string.maps_diagram_new)) }
                    item("d-question") {
                        OutlinedTextField(question, { question = it.take(500) }, minLines = 2, maxLines = 4,
                            label = { Text(stringResource(Res.string.maps_diagram_question)) },
                            placeholder = { Text(stringResource(Res.string.maps_diagram_placeholder)) },
                            modifier = Modifier.fillMaxWidth())
                    }
                    item("d-types") {
                        FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                            (listOf("") + CodeMaps.DIAGRAM_TYPES).forEach { t ->
                                BrainChip(diagramTypeLabel(t), selected = dtype == t, onClick = { dtype = t })
                            }
                        }
                    }
                    item("d-model-local") { Choice(stringResource(Res.string.maps_choice_local), p.model == "local", true) { dpick = p.copy(model = "local") } }
                    item("d-model-cloud") {
                        Choice(v.choices.cloudLabel.ifBlank { stringResource(Res.string.maps_choice_haiku) }, p.model == "cloud",
                            v.choices.cloudAvailable) { dpick = p.copy(model = "cloud") }
                    }
                    item("d-model-note") {
                        Muted(if (p.model == "cloud") stringResource(Res.string.maps_diagram_next_cloud, v.choices.cloudLabel.ifBlank { "Claude Haiku" }) // i18n-ok: product name
                            else stringResource(Res.string.maps_diagram_next_local))
                    }
                    item("d-lang") {
                        val langs = v.choices.languages
                        BrainSegmented(langs.map { it.uppercase() }, langs.indexOf(p.language).coerceAtLeast(0),
                            onSelect = { i -> dpick = p.copy(language = langs[i]) })
                    }
                    item("d-draw") {
                        BrainButton(stringResource(Res.string.maps_diagram_draw), icon = Icons.Rounded.Draw, height = 40.dp,
                            enabled = !busy && question.trim().length >= 3, onClick = {
                                val q = question
                                act { api()?.newDiagram(projectId, q, dtype, p); question = ""; dtype = "" }
                            })
                    }
                }
                item("d-hint") { Muted(stringResource(Res.string.maps_diagram_hint)) }
            }
        }
    }

    html?.let { page -> viewer(page, htmlTitle.ifBlank { stringResource(Res.string.maps_floorplan) }) { html = null } }
}

@Composable
private fun phaseText(v: MapsView): String = when (v.phase) {
    "active" -> when (v.state) {
        "waiting" -> stringResource(Res.string.maps_waiting)
        "running" -> stringResource(Res.string.maps_running, v.calls ?: 0)
        else -> stringResource(Res.string.maps_queued, v.position ?: 1)
    }
    "ready" -> stringResource(Res.string.maps_ready)
    "failed" -> stringResource(Res.string.maps_failed)
    "unavailable" -> when (v.reason) {
        "no_repo" -> stringResource(Res.string.maps_reason_no_repo)
        "no_local_repo" -> stringResource(Res.string.maps_reason_no_local_repo)
        else -> stringResource(Res.string.maps_reason_not_configured)
    }
    else -> stringResource(if (v.action != null) Res.string.maps_none_generate else Res.string.maps_none)
}

@Composable
private fun factsText(v: MapsView): String = listOfNotNull(
    stringResource(Res.string.maps_commit, v.commit, v.generatedAt?.let(::date) ?: "—"),
    when {
        v.behind == null -> null
        v.stale -> stringResource(Res.string.maps_behind, v.behind ?: 0)
        else -> stringResource(Res.string.maps_current)
    },
    v.model.ifBlank { null },
    v.language.uppercase().ifBlank { null },
).joinToString(" · ")

@Composable
private fun autoText(v: MapsView): String {
    val a = v.auto
    if (!a.enabled) return stringResource(Res.string.maps_auto_hint)
    val due = a.dueAt
    return listOfNotNull(
        stringResource(if (a.model == "cloud") Res.string.maps_auto_on_cloud else Res.string.maps_auto_on_local),
        when {
            due != null -> stringResource(if (v.hasMap) Res.string.maps_auto_due else Res.string.maps_auto_due_first,
                DateFormat.getTimeInstance(DateFormat.SHORT).format(Date(due * 1000)))
            !v.hasMap -> stringResource(Res.string.maps_auto_first_night)
            else -> null
        },
        when (a.last) {
            "merge" -> stringResource(Res.string.maps_auto_last_merge)
            "weekly" -> stringResource(Res.string.maps_auto_last_weekly)
            "first" -> stringResource(Res.string.maps_auto_last_first)
            else -> null
        },
        a.error.ifBlank { null }?.let { stringResource(Res.string.maps_auto_error, it) },
    ).joinToString("\n")
}

@Composable
private fun budgetText(b: MapsBudget): String {
    val used = listOfNotNull(
        stringResource(Res.string.maps_budget_runs, b.runs),
        b.tokens.takeIf { it > 0 }?.let { stringResource(Res.string.maps_budget_tokens, String.format((LocalConfiguration.current.locales[0] ?: Locale.ROOT), "%,d", it)) },
        b.amount?.let { String.format((LocalConfiguration.current.locales[0] ?: Locale.ROOT), "%.2f %s", it, b.currency) },
    ).joinToString(" · ")
    val line = stringResource(Res.string.maps_budget_month, used)
    return when {
        b.paused -> line + "\n" + stringResource(Res.string.maps_budget_paused)
        b.blocked.isNotEmpty() -> line + "\n" + stringResource(Res.string.maps_budget_over)
        else -> line
    }
}

@Composable
private fun fallbackText(code: String): String = when (code) {
    "budget.project_over", "budget.project_paused" -> stringResource(Res.string.maps_fallback_budget)
    "models.budget_exceeded" -> stringResource(Res.string.maps_fallback_key_budget)
    "policy" -> stringResource(Res.string.maps_fallback_policy)
    else -> stringResource(Res.string.maps_fallback_other, code)
}

@Composable
private fun DiagramRow(g: MapsDiagram, canDelete: Boolean, onOpen: () -> Unit, onDelete: () -> Unit) {
    Column(Modifier.fillMaxWidth().padding(vertical = 4.dp)) {
        Text(g.title, style = BrainType.bodySmall, color = BrainTheme.colors.t1)
        Muted(listOfNotNull(g.type.ifBlank { null }?.let { diagramTypeLabel(it) }, g.commit.ifBlank { null },
            g.generatedAt?.let(::date), g.model.ifBlank { null }).joinToString(" · "))
        if (g.fallback.isNotBlank()) Muted(fallbackText(g.fallback))
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp), modifier = Modifier.padding(top = 4.dp)) {
            BrainButton(stringResource(Res.string.maps_open), icon = Icons.Rounded.Map, height = 36.dp, onClick = onOpen)
            if (canDelete) BrainButton(stringResource(Res.string.maps_diagram_delete), icon = Icons.Rounded.Delete, height = 36.dp,
                onClick = onDelete)
        }
    }
}

@Composable
private fun diagramTypeLabel(t: String): String = when (t) {
    "architecture" -> stringResource(Res.string.maps_diagram_type_architecture)
    "workflow" -> stringResource(Res.string.maps_diagram_type_workflow)
    "sequence" -> stringResource(Res.string.maps_diagram_type_sequence)
    "dataflow" -> stringResource(Res.string.maps_diagram_type_dataflow)
    "lifecycle" -> stringResource(Res.string.maps_diagram_type_lifecycle)
    "erd" -> stringResource(Res.string.maps_diagram_type_erd)
    "class" -> stringResource(Res.string.maps_diagram_type_class)
    "tree" -> stringResource(Res.string.maps_diagram_type_tree)
    "timeline" -> stringResource(Res.string.maps_diagram_type_timeline)
    "waterfall" -> stringResource(Res.string.maps_diagram_type_waterfall)
    else -> stringResource(Res.string.maps_diagram_type_auto)
}

@Composable
private fun ToggleRow(label: String, checked: Boolean, enabled: Boolean, onChange: (Boolean) -> Unit) {
    Row(Modifier.fillMaxWidth().padding(vertical = 4.dp), verticalAlignment = Alignment.CenterVertically) {
        Text(label, style = BrainType.bodySmall, color = if (enabled) BrainTheme.colors.t1 else BrainTheme.colors.t3,
            modifier = Modifier.weight(1f))
        Switch(checked = checked, enabled = enabled, onCheckedChange = onChange)
    }
}

private fun date(sec: Long): String =
    DateFormat.getDateTimeInstance(DateFormat.MEDIUM, DateFormat.SHORT).format(Date(sec * 1000))

@Composable
private fun Choice(label: String, selected: Boolean, enabled: Boolean, onClick: () -> Unit) {
    Row(Modifier.fillMaxWidth().clickable(enabled = enabled, onClick = onClick), verticalAlignment = Alignment.CenterVertically) {
        RadioButton(selected = selected, onClick = onClick, enabled = enabled)
        Text(label, style = BrainType.bodySmall, color = if (enabled) BrainTheme.colors.t1 else BrainTheme.colors.t3)
    }
}

@Composable
private fun WpOverline(text: String) = Overline(text, Modifier.padding(top = 10.dp, bottom = 2.dp))

@Composable
private fun Muted(text: String) = Text(text, style = BrainType.meta, color = BrainTheme.colors.t3)
