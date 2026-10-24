package io.github.enricof64.eri.notes.ui

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.res.pluralStringResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.lifecycle.ViewModel
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewModelScope
import io.github.enricof64.eri.notes.R
import io.github.enricof64.eri.notes.sync.NotesRemote
import io.github.enricof64.eri.shared.notes.TrashedNote
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

/** The «Cestino» folder (SPEC §74.5): the notes in Nextcloud's trash bin. Online only. */
data class NotesTrashState(
    val loaded: Boolean = false,
    /** false = this Nextcloud has no trash bin (deletes there are permanent). */
    val available: Boolean = true,
    val items: List<TrashedNote> = emptyList(),
    val retentionDays: Int = 30,
    val error: String? = null,
)

class NotesTrashViewModel(
    private val remote: NotesRemote,
    /** After a restore: sync, so the note comes back to the phone. */
    private val afterRestore: suspend () -> Unit,
    private val describe: (Throwable) -> String = { it.message ?: it::class.simpleName ?: "error" },
) : ViewModel() {
    private val _state = MutableStateFlow(NotesTrashState())
    val state: StateFlow<NotesTrashState> = _state.asStateFlow()

    fun load() {
        viewModelScope.launch {
            try {
                val t = remote.trash()
                _state.value = NotesTrashState(loaded = true, available = t.available, items = t.items, retentionDays = t.retentionDays)
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _state.update { it.copy(loaded = true, error = describe(e)) }
            }
        }
    }

    fun restore(item: TrashedNote) = act { remote.restoreFromTrash(item.id); runCatching { afterRestore() } }
    fun purge(item: TrashedNote) = act { remote.purgeFromTrash(item.id) }
    fun empty() = act { remote.emptyTrash() }

    private fun act(block: suspend () -> Unit) {
        viewModelScope.launch {
            try {
                block()
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _state.update { it.copy(error = describe(e)) }
            }
            load()
        }
    }
}

/** Whole days left before the purge (0 = today), or null. */
internal fun noteDaysLeft(purgeAfter: Double?, now: Double): Int? =
    purgeAfter?.let { val d = (it - now) / 86400.0; if (d <= 0) 0 else kotlin.math.ceil(d).toInt() }

@Composable
internal fun NotesTrashScreen(vm: NotesTrashViewModel, onBack: () -> Unit) {
    val s by vm.state.collectAsStateWithLifecycle()
    LaunchedEffect(Unit) { vm.load() }
    BackHandler(onBack = onBack)
    var purging by remember { mutableStateOf<TrashedNote?>(null) }
    var emptying by remember { mutableStateOf(false) }
    val c = BrainTheme.colors
    Column(Modifier.fillMaxSize().background(c.bg).statusBarsPadding()) {
        Row(Modifier.fillMaxWidth().padding(horizontal = 8.dp, vertical = 6.dp), verticalAlignment = Alignment.CenterVertically) {
            IconButton(onClick = onBack) { Icon(Icons.AutoMirrored.Rounded.ArrowBack, stringResource(R.string.trash_back)) }
            Text(stringResource(R.string.trash_title), style = BrainType.cardTitle, color = c.t1, modifier = Modifier.weight(1f))
            if (s.items.isNotEmpty()) TextButton(onClick = { emptying = true }) {
                Text(stringResource(R.string.trash_empty_all), color = MaterialTheme.colorScheme.error)
            }
        }
        val note = when {
            !s.available -> stringResource(R.string.trash_unavailable)
            else -> stringResource(R.string.trash_sub, s.retentionDays)
        }
        Text(note, style = BrainType.meta, color = c.t3, modifier = Modifier.padding(horizontal = 20.dp, vertical = 4.dp))
        s.error?.let { Text(it, style = BrainType.meta, color = MaterialTheme.colorScheme.error, modifier = Modifier.padding(horizontal = 20.dp)) }
        when {
            !s.loaded -> Column(Modifier.fillMaxWidth().padding(32.dp), horizontalAlignment = Alignment.CenterHorizontally) { CircularProgressIndicator() }
            s.items.isEmpty() && s.available -> Text(stringResource(R.string.trash_empty), style = BrainType.body, color = c.t3,
                modifier = Modifier.padding(20.dp))
            else -> {
                val now = System.currentTimeMillis() / 1000.0
                LazyColumn(contentPadding = PaddingValues(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                    items(s.items, key = { it.id }) { item ->
                        val shape = RoundedCornerShape(16.dp)
                        Column(Modifier.fillMaxWidth().clip(shape).background(c.s1).border(1.dp, c.line, shape).padding(14.dp)) {
                            Text(item.title.ifBlank { stringResource(R.string.untitled) }, style = BrainType.cardTitle, color = c.t1,
                                maxLines = 2, overflow = TextOverflow.Ellipsis)
                            val sub = listOfNotNull(item.category.takeIf { it.isNotBlank() },
                                noteDaysLeft(item.purgeAfter, now)?.let { pluralStringResource(R.plurals.trash_days_left, it, it) })
                            if (sub.isNotEmpty()) Text(sub.joinToString(" · "), style = BrainType.meta, color = c.t3)
                            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.End) {
                                TextButton(onClick = { vm.restore(item) }) { Text(stringResource(R.string.trash_restore)) }
                                TextButton(onClick = { purging = item }) {
                                    Text(stringResource(R.string.trash_purge), color = MaterialTheme.colorScheme.error)
                                }
                            }
                        }
                    }
                }
            }
        }
    }
    purging?.let { item ->
        Confirm(stringResource(R.string.trash_purge), stringResource(R.string.trash_purge_text, item.title),
            onDismiss = { purging = null }) { vm.purge(item) }
    }
    if (emptying) {
        Confirm(stringResource(R.string.trash_empty_all), stringResource(R.string.trash_empty_text),
            onDismiss = { emptying = false }) { vm.empty() }
    }
}

@Composable
private fun Confirm(title: String, text: String, onDismiss: () -> Unit, onConfirm: () -> Unit) {
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(title) },
        text = { Text(text) },
        confirmButton = { TextButton(onClick = { onConfirm(); onDismiss() }) { Text(title, color = MaterialTheme.colorScheme.error) } },
        dismissButton = { TextButton(onClick = onDismiss) { Text(stringResource(R.string.trash_cancel)) } },
    )
}
