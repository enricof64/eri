package io.github.enricof64.eri.brainshell.sections

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.ime
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Add
import androidx.compose.material.icons.rounded.Delete
import androidx.compose.material.icons.rounded.Edit
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.brainshell.resources.*
import io.github.enricof64.eri.shared.model.MemoryItem
import io.github.enricof64.eri.shared.model.MemoryProvenanceUi
import io.github.enricof64.eri.shared.model.percentDecode
import io.github.enricof64.eri.today.errorMessage
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.components.BrainCard
import io.github.enricof64.eri.ui.components.BrainChip
import io.github.enricof64.eri.ui.components.BrainListRow
import io.github.enricof64.eri.ui.components.BrainOutlineIconButton
import io.github.enricof64.eri.ui.components.BrainSearchField
import io.github.enricof64.eri.ui.components.DataDot
import io.github.enricof64.eri.ui.components.Overline
import io.github.enricof64.eri.ui.components.SkeletonLine
import io.github.enricof64.eri.ui.platform.rememberToaster
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import kotlinx.coroutines.delay
import org.jetbrains.compose.resources.stringResource

/**
 * Memorie, as Android's: the list with search and the «N to review» chip, a memory open (read, fix, confirm, delete, where it
 * comes from), a new memory (SPEC §407). [onQuery] runs a new search; the field waits 400 ms after the last key.
 */
@Composable
fun MemoriesSection(loader: Loader<List<MemoryItem>>, onQuery: (String) -> Unit, controller: MemoriesController) {
    val ui by controller.state.collectAsState()
    var adding by remember { mutableStateOf(false) }

    // a toast per change; the sentence is the same short one every screen uses for a failure
    val toast = rememberToaster()
    val sSaved = stringResource(Res.string.mem_msg_saved)
    val sUpdated = stringResource(Res.string.mem_msg_updated)
    val sConfirmed = stringResource(Res.string.mem_msg_confirmed)
    val sFromDoc = stringResource(Res.string.mem_msg_from_document)
    val sDeleted = stringResource(Res.string.mem_msg_deleted)
    val failed = (ui.notice as? MemoryNotice.Failed)?.let { errorMessage(it.kind) }
    LaunchedEffect(ui.notice) {
        val n = ui.notice ?: return@LaunchedEffect
        toast(
            when (n) {
                is MemoryNotice.Ok -> when (n.what) {
                    MemoryNotice.Done.SAVED -> sSaved; MemoryNotice.Done.UPDATED -> sUpdated; MemoryNotice.Done.CONFIRMED -> sConfirmed
                    MemoryNotice.Done.FROM_DOCUMENT -> sFromDoc; MemoryNotice.Done.DELETED -> sDeleted
                }
                is MemoryNotice.Failed -> failed.orEmpty()
            },
        )
        if (n is MemoryNotice.Ok && n.what == MemoryNotice.Done.SAVED) adding = false
        controller.noticeShown()
    }
    // the queue behind the chip is looked at once per open
    LaunchedEffect(controller) { controller.loadReview() }

    val open = ui.selected
    when {
        adding -> NewMemoryPage(busy = ui.busy, onBack = { adding = false }, onSave = controller::add)
        open != null -> MemoryDetailPage(open, ui.busy, controller)
        else -> MemoriesList(loader, onQuery, controller, ui, onAdd = { adding = true })
    }
}

@Composable
private fun MemoriesList(loader: Loader<List<MemoryItem>>, onQuery: (String) -> Unit, controller: MemoriesController, ui: MemoriesUi, onAdd: () -> Unit) {
    val load by loader.state.collectAsState()
    var q by remember { mutableStateOf("") }
    // the first load is the empty query below (an effect on Unit as well would load twice)
    LaunchedEffect(q) {
        if (q.isNotBlank()) delay(400)
        onQuery(q.trim())
    }
    val add = stringResource(Res.string.mem_new_title)
    SectionFrame(
        stringResource(Res.string.sec_memories_title),
        trailing = { BrainOutlineIconButton(Icons.Rounded.Add, add, onAdd) },
    ) {
        Column(Modifier.fillMaxSize()) {
            BrainSearchField(q, { q = it }, stringResource(Res.string.sec_memories_search), Modifier.padding(horizontal = 16.dp).padding(bottom = 8.dp))
            val toReview = ui.review?.size ?: 0
            if (toReview > 0 || ui.showReview) {
                Row(Modifier.padding(horizontal = 16.dp).padding(bottom = 8.dp)) {
                    BrainChip(stringResource(Res.string.mem_to_review, toReview), ui.showReview, controller::toggleReview, dot = BrainTheme.colors.amber)
                }
            }
            Box(Modifier.weight(1f)) {
                if (ui.showReview) {
                    val review = ui.review
                    when {
                        review == null -> Column(Modifier.padding(horizontal = 20.dp), verticalArrangement = Arrangement.spacedBy(14.dp)) {
                            repeat(3) { SkeletonLine(if (it % 2 == 0) 0.9f else 0.7f, height = 16.dp) }
                        }
                        review.isEmpty() -> EmptyText(stringResource(Res.string.mem_review_empty))
                        else -> MemoryRows(review, controller)
                    }
                } else {
                    LoadBox(load, { loader.refresh(); controller.loadReview() }) { items ->
                        if (items.isEmpty()) EmptyText(stringResource(Res.string.sec_memories_empty)) else MemoryRows(items, controller)
                    }
                }
            }
        }
    }
}

@Composable
private fun MemoryRows(items: List<MemoryItem>, controller: MemoriesController) {
    LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(bottom = Space.xxl)) {
        items(items, key = { it.id }) { m ->
            val c = BrainTheme.colors
            val date = (m.updatedAt ?: m.createdAt)?.take(10)?.let { shortDate(it) }
            val badge = MemoryRules.badge(m)
            BrainListRow(
                title = m.memory,
                meta = listOfNotNull(m.category, date, badge?.let { badgeText(it) }).joinToString(" · ").ifBlank { null },
                leading = { DataDot(when (badge) { MemoryBadge.CONFLICT -> c.rose; MemoryBadge.TO_CONFIRM -> c.amber; else -> c.t3 }) },
                onClick = { controller.select(m) },
            )
        }
    }
}

@Composable
private fun badgeText(b: MemoryBadge): String = stringResource(
    when (b) {
        MemoryBadge.CONFLICT -> Res.string.mem_badge_conflict
        MemoryBadge.CONFIRMED -> Res.string.mem_badge_confirmed
        MemoryBadge.TO_CONFIRM -> Res.string.mem_badge_to_confirm
    },
)

/** The text field of the two edit pages: lifted above the keyboard (the shell consumes nothing while it is up). */
@Composable
private fun EditField(value: String, onChange: (String) -> Unit, label: String, modifier: Modifier = Modifier) {
    OutlinedTextField(value, onChange, modifier.fillMaxWidth().heightIn(min = 140.dp), label = { Text(label) })
}

@Composable
private fun NewMemoryPage(busy: Boolean, onBack: () -> Unit, onSave: (String) -> Unit) {
    var text by remember { mutableStateOf("") }
    DetailPage(stringResource(Res.string.mem_new_title), onBack) {
        Column(Modifier.windowInsetsPadding(WindowInsets.ime)) {
            Text(stringResource(Res.string.mem_new_blurb), style = BrainType.bodySmall, color = BrainTheme.colors.t2, modifier = Modifier.padding(bottom = 12.dp))
            EditField(text, { text = it }, stringResource(Res.string.mem_new_hint))
            Row(Modifier.fillMaxWidth().padding(top = 12.dp), horizontalArrangement = Arrangement.End) {
                BrainButton(stringResource(Res.string.mem_save), { onSave(text) }, enabled = text.isNotBlank() && !busy)
            }
        }
    }
}

@Composable
private fun MemoryDetailPage(m: MemoryItem, busy: Boolean, controller: MemoriesController) {
    val c = BrainTheme.colors
    var editing by remember(m.id) { mutableStateOf(false) }
    var draft by remember(m.id, m.memory) { mutableStateOf(m.memory) }
    var confirmDelete by remember { mutableStateOf(false) }
    var useDoc by remember(m.id) { mutableStateOf(false) }
    DetailPage(stringResource(Res.string.mem_detail_title), onBack = { controller.select(null) }) {
        Column(Modifier.windowInsetsPadding(WindowInsets.ime), verticalArrangement = Arrangement.spacedBy(14.dp)) {
            if (editing) {
                EditField(draft, { draft = it }, stringResource(Res.string.mem_text))
                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(10.dp, Alignment.End)) {
                    BrainButton(stringResource(Res.string.mem_cancel), { editing = false; draft = m.memory }, filled = false)
                    BrainButton(stringResource(Res.string.mem_save), { controller.update(m, draft); editing = false }, enabled = MemoryRules.canSave(m, draft) && !busy)
                }
            } else {
                Text(m.memory, style = BrainType.screenTitle.copy(fontSize = BrainType.cardTitle.fontSize), color = c.t1)
                Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                    BrainButton(stringResource(Res.string.mem_fix), { editing = true; draft = m.memory }, filled = false, icon = Icons.Rounded.Edit)
                    BrainButton(stringResource(Res.string.mem_delete), { confirmDelete = true }, filled = false, icon = Icons.Rounded.Delete, enabled = !busy)
                }
            }
            val facets = listOfNotNull(m.category) + m.tags.map { "#$it" }
            if (facets.isNotEmpty()) Text(facets.joinToString("  "), style = BrainType.meta, color = c.t2)
            BrainCard {
                Overline(stringResource(Res.string.mem_source))
                Spacer(Modifier.height(6.dp))
                Text(sourceText(m), style = BrainType.body, color = c.t1)
                MemoryRules.badge(m)?.let { Text(badgeText(it).uppercase(), style = BrainType.meta, color = if (it == MemoryBadge.CONFLICT) c.rose else c.t2, modifier = Modifier.padding(top = 4.dp)) }
                MemoryProvenanceUi.confidencePct(m)?.let { Text(stringResource(Res.string.mem_confidence, "$it%"), style = BrainType.meta, color = c.t3, modifier = Modifier.padding(top = 4.dp)) }
                m.provenance?.conflicts?.firstOrNull()?.let { cf ->
                    val title = percentDecode(cf.title ?: cf.docId ?: "").ifBlank { "—" }
                    val page = cf.page?.takeIf { it > 0 }?.let { stringResource(Res.string.mem_page, it) }.orEmpty()
                    Text(
                        stringResource(Res.string.mem_conflict, title, page, cf.memoryValue ?: "?", cf.documentValue ?: "?"),
                        style = BrainType.bodySmall, color = c.rose, modifier = Modifier.padding(top = 8.dp),
                    )
                }
                Row(Modifier.padding(top = 12.dp), horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                    if (MemoryProvenanceUi.hasConflict(m)) BrainButton(stringResource(Res.string.mem_use_doc), { useDoc = true }, enabled = !busy)
                    if (MemoryRules.canConfirm(m)) BrainButton(stringResource(Res.string.mem_confirm), { controller.confirm(m) }, filled = false, enabled = !busy)
                }
            }
            MetaLine(stringResource(Res.string.mem_created), m.createdAt?.take(16)?.replace('T', ' '))
            MetaLine(stringResource(Res.string.mem_updated), m.updatedAt?.take(16)?.replace('T', ' '))
            Spacer(Modifier.height(Space.xxl))
        }
    }
    if (confirmDelete) AlertDialog(
        onDismissRequest = { confirmDelete = false },
        title = { Text(stringResource(Res.string.mem_delete_title)) },
        text = { Text(stringResource(Res.string.mem_delete_body)) },
        confirmButton = { TextButton(onClick = { confirmDelete = false; controller.delete(m) }) { Text(stringResource(Res.string.mem_delete), color = c.rose) } },
        dismissButton = { TextButton(onClick = { confirmDelete = false }) { Text(stringResource(Res.string.mem_cancel)) } },
    )
    if (useDoc) {
        val cf = m.provenance?.conflicts?.firstOrNull()
        AlertDialog(
            onDismissRequest = { useDoc = false },
            title = { Text(stringResource(Res.string.mem_use_doc_title)) },
            text = { Text(stringResource(Res.string.mem_use_doc_body, cf?.memoryValue ?: "?", cf?.documentValue ?: "?")) },
            confirmButton = { TextButton(onClick = { useDoc = false; controller.useDocument(m) }) { Text(stringResource(Res.string.mem_use_doc)) } },
            dismissButton = { TextButton(onClick = { useDoc = false }) { Text(stringResource(Res.string.mem_cancel)) } },
        )
    }
}

@Composable
private fun MetaLine(label: String, value: String?) {
    if (value.isNullOrBlank()) return
    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        Text(label, style = BrainType.meta, color = BrainTheme.colors.t3, modifier = Modifier.width(88.dp))
        Text(value, style = BrainType.meta, color = BrainTheme.colors.t2)
    }
}

/** Where the fact comes from, in words (the rules of [MemoryProvenanceUi.sourceLabel], localised). */
@Composable
private fun sourceText(m: MemoryItem): String {
    val p = m.provenance
    return when (p?.kind) {
        "document" -> {
            val title = percentDecode(p.title ?: p.docId?.substringAfterLast('/') ?: "").ifBlank { "—" }
            val page = p.page?.takeIf { it > 0 }?.let { stringResource(Res.string.mem_page, it) }.orEmpty()
            stringResource(Res.string.mem_src_document, title, page)
        }
        "conversation" -> stringResource(
            when (p.saidBy) { "assistant" -> Res.string.mem_src_chat_eri; "person" -> Res.string.mem_src_chat_you; else -> Res.string.mem_src_chat },
        )
        "stated" -> stringResource(Res.string.mem_src_stated)
        "imported" -> stringResource(Res.string.mem_src_imported)
        "derived", "scenario" -> stringResource(Res.string.mem_src_derived)
        else -> stringResource(Res.string.mem_src_unknown)
    }
}
