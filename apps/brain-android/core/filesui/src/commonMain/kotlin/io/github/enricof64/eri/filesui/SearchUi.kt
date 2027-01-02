// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Description
import androidx.compose.material.icons.rounded.Folder
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Icon
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.ListItem
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.produceState
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.platform.LocalSoftwareKeyboardController
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.files.AskState
import io.github.enricof64.eri.files.Entry
import io.github.enricof64.eri.files.FilesAction
import io.github.enricof64.eri.files.FilesError
import io.github.enricof64.eri.files.FilesGate
import io.github.enricof64.eri.files.FilesLoad
import io.github.enricof64.eri.files.LocalSearchIndex
import io.github.enricof64.eri.files.SearchReducer
import io.github.enricof64.eri.files.SearchSource
import io.github.enricof64.eri.files.SearchState
import io.github.enricof64.eri.files.SpaceRole
import io.github.enricof64.eri.filesui.resources.*
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.withContext
import org.jetbrains.compose.resources.stringResource

/**
 * Board 3: search. File names and paths are searched in what this phone already knows (the cached folders) at once and on the
 * server in parallel; with no connection the phone's own list is the answer and says so. "Ask" (a question answered from the
 * contents) appears only when the backend has the capability: the native server has none, so it is hidden there.
 */
@Composable
internal fun SearchTab(env: FilesEnv, openFolder: (Entry) -> Unit, open: (PreviewRequest) -> Unit) {
    var q by rememberSaveable { mutableStateOf("") }
    var ask by rememberSaveable { mutableStateOf(false) }
    val canAsk = FilesGate.allowed(FilesAction.ASK, env.backend.capabilities, SpaceRole.READ)
    // built once when the screen opens: reading the cached pages is not done per keystroke
    val index by produceState<LocalSearchIndex?>(null, env) { value = withContext(Dispatchers.Default) { env.repo.localIndex() } }
    Column(Modifier.fillMaxSize()) {
        if (canAsk) Row(Modifier.padding(horizontal = 16.dp)) {
            FilterChip(!ask, { ask = false }, { Text(stringResource(Res.string.search_mode_names)) })
            FilterChip(ask, { ask = true }, { Text(stringResource(Res.string.search_mode_ask)) }, Modifier.padding(start = 8.dp))
        }
        OutlinedTextField(
            q, { q = it }, singleLine = true,
            label = { Text(stringResource(if (ask && canAsk) Res.string.ask_hint else Res.string.search_hint)) },
            modifier = Modifier.fillMaxWidth().padding(16.dp),
        )
        // the keyboard goes away when a result is opened: it would cover half of the file
        val focus = LocalFocusManager.current
        val keyboard = LocalSoftwareKeyboardController.current
        val hideKeyboard = { focus.clearFocus(); keyboard?.hide(); Unit }
        val openFolderQuiet: (Entry) -> Unit = { hideKeyboard(); openFolder(it) }
        val openQuiet: (PreviewRequest) -> Unit = { hideKeyboard(); open(it) }
        if (ask && canAsk) AskPane(env, q, openFolderQuiet, openQuiet) else NamesPane(env, q, index, openFolderQuiet, openQuiet)
    }
}

@Composable
private fun NamesPane(env: FilesEnv, q: String, index: LocalSearchIndex?, openFolder: (Entry) -> Unit, open: (PreviewRequest) -> Unit) {
    var attempt by remember { mutableStateOf(0) }
    val remote by produceState<FilesLoad<List<Entry>>?>(null, q, env, attempt) {
        value = null
        if (q.isBlank()) return@produceState
        delay(300)
        value = env.repo.search(q)
    }
    val local = remember(index, q) { index?.search(q).orEmpty() }
    val state = SearchReducer.reduce(q, local, if (q.isBlank()) null else remote, index?.size ?: 0)
    when (state) {
        is SearchState.Idle -> {
            Text(stringResource(Res.string.search_start), Modifier.padding(horizontal = 24.dp, vertical = 8.dp), color = MaterialTheme.colorScheme.onSurfaceVariant)
            if (state.indexed > 0) Text(stringResource(Res.string.search_known, state.indexed), Modifier.padding(horizontal = 24.dp), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
        is SearchState.Searching -> {
            LinearProgressIndicator(Modifier.fillMaxWidth())
            ResultList(state.local, openFolder, open)
        }
        is SearchState.Results -> {
            when (state.source) {
                SearchSource.THIS_PHONE -> Banner(stringResource(Res.string.search_phone_only))
                SearchSource.SAVED_ANSWER -> state.offline?.let { Banner(offlineText(it), tone = io.github.enricof64.eri.ui.components.BrainTone.Offline) }
                SearchSource.SERVER -> Unit
            }
            ResultList(state.items, openFolder, open)
        }
        is SearchState.Empty -> Text(
            stringResource(if (state.online) Res.string.search_empty else Res.string.search_empty_offline),
            Modifier.padding(24.dp), color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
        is SearchState.Failed -> ErrorBox(state.error) { attempt++ }
    }
}

@Composable
private fun ResultList(items: List<Entry>, openFolder: (Entry) -> Unit, open: (PreviewRequest) -> Unit) {
    LazyColumn {
        items(items, key = { (it.item.space ?: "") + "/" + it.item.id }) { e ->
            ListItem(
                headlineContent = { Text(e.item.name, maxLines = 1, overflow = TextOverflow.Ellipsis) },
                supportingContent = { Text(e.path, maxLines = 1, overflow = TextOverflow.Ellipsis) },
                leadingContent = { Icon(if (e.item.isDir) Icons.Rounded.Folder else Icons.Rounded.Description, null) },
                modifier = Modifier.clickable {
                    if (e.item.isDir) { openFolder(e); return@clickable }
                    val files = items.filter { !it.item.isDir && it.item.space == e.item.space }
                    open(PreviewRequest(e.item.space.orEmpty(), files, files.indexOfFirst { it.item.id == e.item.id }.coerceAtLeast(0)))
                },
            )
        }
    }
}

/** The question mode: one call to the backend when the person submits, then the answer card and the files it came from. */
@Composable
private fun AskPane(env: FilesEnv, q: String, openFolder: (Entry) -> Unit, open: (PreviewRequest) -> Unit) {
    var submitted by rememberSaveable { mutableStateOf("") }
    var attempt by remember { mutableStateOf(0) }
    val state by produceState<AskState>(AskState.Idle, submitted, env, attempt) {
        if (submitted.isBlank()) { value = AskState.Idle; return@produceState }
        value = AskState.Working
        value = try { AskState.of(env.backend.ask(submitted)) } catch (e: CancellationException) { throw e } catch (e: FilesError) { AskState.of(e) }
    }
    Column(Modifier.padding(horizontal = 16.dp)) {
        androidx.compose.material3.TextButton({ submitted = q.trim() }, enabled = q.isNotBlank()) { Text(stringResource(Res.string.search_mode_ask)) }
        when (val s = state) {
            AskState.Idle -> Text(stringResource(Res.string.ask_start), color = MaterialTheme.colorScheme.onSurfaceVariant)
            AskState.Working -> LinearProgressIndicator(Modifier.fillMaxWidth())
            AskState.NothingFound -> Text(stringResource(Res.string.ask_nothing), color = MaterialTheme.colorScheme.onSurfaceVariant)
            AskState.Offline -> Text(stringResource(Res.string.ask_offline), color = MaterialTheme.colorScheme.onSurfaceVariant)
            is AskState.Failed -> ErrorBox(s.error) { attempt++ }
            is AskState.Answer -> Column {
                if (s.answer.text.isNotBlank()) Text(s.answer.text, style = MaterialTheme.typography.bodyLarge)
                if (s.answer.sources.isNotEmpty()) {
                    Text(stringResource(Res.string.ask_sources), style = MaterialTheme.typography.labelMedium, modifier = Modifier.padding(top = 12.dp))
                    s.answer.sources.forEach { src ->
                        ListItem(
                            headlineContent = { Text(src.path, maxLines = 1, overflow = TextOverflow.Ellipsis) },
                            supportingContent = { Text(src.snippet, maxLines = 2, overflow = TextOverflow.Ellipsis) },
                        )
                    }
                }
                val hits = s.answer.hits.map { Entry(it, it.path ?: it.name) }
                if (hits.isNotEmpty()) ResultList(hits, openFolder, open)
            }
        }
    }
}
