package io.github.enricof64.eri.chat.ui

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Add
import androidx.compose.material.icons.rounded.Map
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.RadioButton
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
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import io.github.enricof64.eri.chat.R
import io.github.enricof64.eri.chat.artifacts.ArtifactWebView
import io.github.enricof64.eri.chat.chatContainer
import io.github.enricof64.eri.chat.projects.CodeMaps
import io.github.enricof64.eri.chat.projects.CodeMapsApi
import io.github.enricof64.eri.chat.projects.MapsPick
import io.github.enricof64.eri.chat.projects.MapsView
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.components.BrainSegmented
import io.github.enricof64.eri.ui.components.Overline
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import java.text.DateFormat
import java.util.Date
import java.util.Locale

/**
 * «Mappe» of a work project (SPEC §181, §185): the map's state, «Apri la mappa» (the
 * Floorplan page in the artifacts' locked WebView: JavaScript only, no file access, no
 * network), «Genera / Aggiorna» with the model and the language, as on the web.
 */
@Composable
fun CodeMapsPane(spaceId: String, projectId: String, modifier: Modifier = Modifier) {
    val ctx = LocalContext.current
    val app = ctx.chatContainer
    val scope = rememberCoroutineScope()
    var view by remember(projectId) { mutableStateOf<MapsView?>(null) }
    var error by remember(projectId) { mutableStateOf<String?>(null) }
    var reload by remember { mutableIntStateOf(0) }
    var pick by remember(projectId) { mutableStateOf<MapsPick?>(null) }
    var busy by remember { mutableStateOf(false) }
    var html by remember { mutableStateOf<String?>(null) }
    val uiLang = Locale.getDefault().language

    suspend fun api(): CodeMapsApi? {
        val p = app.profiles.state.value.active ?: return null
        val token = app.profiles.token(p.id) ?: return null
        return CodeMapsApi(p.serverUrl, token, app.http, spaceId)
    }

    LaunchedEffect(projectId, reload) {
        while (true) {
            val r = runCatching { api()?.state(projectId) }
            r.onSuccess { v -> view = v; error = null }.onFailure { e -> error = e.message ?: e::class.simpleName }
            // a job is running: follow it like the web tab does
            if (view?.active != true) break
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
        item("title") { Overline(stringResource(R.string.maps_floorplan), Modifier.padding(top = 10.dp, bottom = 2.dp)) }
        when {
            v == null && error == null -> item("loading") { CircularProgressIndicator(Modifier.padding(8.dp)) }
            v == null -> item("error") { Muted(stringResource(R.string.maps_error_load, error ?: "")) }
            else -> {
                item("phase") { Text(phaseText(v), style = BrainType.bodySmall, color = c.t1) }
                if (v.hasMap) item("facts") { Muted(factsText(v)) }
                if (v.error.isNotBlank()) item("job-error") { Muted(stringResource(R.string.maps_last_failed, v.error)) }
                if (v.hasMap) item("open") {
                    BrainButton(stringResource(R.string.maps_open), icon = Icons.Rounded.Map, height = 40.dp, enabled = !busy, onClick = {
                        busy = true
                        scope.launch {
                            runCatching { api()?.viewHtml(projectId) }
                                .onSuccess { html = it }
                                .onFailure { e -> error = e.message }
                            busy = false
                        }
                    })
                }
                v.action?.let { action ->
                    val p = CodeMaps.pick(v.choices, uiLang, pick)
                    item("model") { WpOverline(stringResource(R.string.maps_choice_model)) }
                    item("model-local") { Choice(stringResource(R.string.maps_choice_local), p.model == "local", true) { pick = p.copy(model = "local") } }
                    item("model-cloud") {
                        val label = v.choices.cloudLabel.ifBlank { stringResource(R.string.maps_choice_haiku) }
                        Choice(label, p.model == "cloud", v.choices.cloudAvailable) { pick = p.copy(model = "cloud") }
                    }
                    item("model-note") {
                        Muted(when {
                            !v.choices.cloudAvailable && v.choices.cloudReason == "policy" -> stringResource(R.string.maps_cloud_policy)
                            p.model == "cloud" -> stringResource(R.string.maps_next_cloud, v.choices.cloudLabel.ifBlank { "Claude Haiku" })
                            v.hasMap -> stringResource(R.string.maps_next_refresh)
                            else -> stringResource(R.string.maps_next_local)
                        })
                    }
                    item("lang") { WpOverline(stringResource(R.string.maps_choice_language)) }
                    item("lang-pick") {
                        val langs = v.choices.languages
                        BrainSegmented(langs.map { it.uppercase() }, langs.indexOf(p.language).coerceAtLeast(0),
                            onSelect = { i -> pick = p.copy(language = langs[i]) })
                    }
                    item("generate") {
                        BrainButton(stringResource(if (action == "update") R.string.maps_update else R.string.maps_generate),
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
                if (error != null) item("error-late") { Muted(stringResource(R.string.maps_error_load, error ?: "")) }
                if (v.history.isNotEmpty()) {
                    item("history") { WpOverline(stringResource(R.string.maps_history)) }
                    v.history.forEachIndexed { i, h ->
                        item("h$i") { Muted(listOfNotNull(h.commit.ifBlank { null }, h.generatedAt?.let(::date), h.model.ifBlank { null },
                            h.language.uppercase().ifBlank { null }).joinToString(" · ")) }
                    }
                }
                item("web-note") { Muted(stringResource(R.string.maps_web_note)) }
            }
        }
    }

    html?.let { page ->
        Dialog(onDismissRequest = { html = null }, properties = DialogProperties(usePlatformDefaultWidth = false)) {
            BackHandler { html = null }
            Column(Modifier.fillMaxSize().background(c.bg)) {
                PageTopBar(stringResource(R.string.maps_floorplan), { html = null })
                Box(Modifier.fillMaxSize()) {
                    ArtifactWebView(
                        html = page,
                        documentKey = System.identityHashCode(page),
                        background = MaterialTheme.colorScheme.surface,
                        onRendererGone = { html = null },
                        modifier = Modifier.fillMaxSize(),
                    )
                }
            }
        }
    }
}

@Composable
private fun phaseText(v: MapsView): String = when (v.phase) {
    "active" -> when (v.state) {
        "waiting" -> stringResource(R.string.maps_waiting)
        "running" -> stringResource(R.string.maps_running, v.calls ?: 0)
        else -> stringResource(R.string.maps_queued, v.position ?: 1)
    }
    "ready" -> stringResource(R.string.maps_ready)
    "failed" -> stringResource(R.string.maps_failed)
    "unavailable" -> when (v.reason) {
        "no_repo" -> stringResource(R.string.maps_reason_no_repo)
        "no_local_repo" -> stringResource(R.string.maps_reason_no_local_repo)
        else -> stringResource(R.string.maps_reason_not_configured)
    }
    else -> stringResource(if (v.action != null) R.string.maps_none_generate else R.string.maps_none)
}

@Composable
private fun factsText(v: MapsView): String = listOfNotNull(
    stringResource(R.string.maps_commit, v.commit, v.generatedAt?.let(::date) ?: "—"),
    when {
        v.behind == null -> null
        v.stale -> stringResource(R.string.maps_behind, v.behind ?: 0)
        else -> stringResource(R.string.maps_current)
    },
    v.model.ifBlank { null },
    v.language.uppercase().ifBlank { null },
).joinToString(" · ")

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
