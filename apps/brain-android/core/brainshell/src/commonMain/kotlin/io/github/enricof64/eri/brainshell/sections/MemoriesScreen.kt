// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.brainshell.sections

import io.github.enricof64.eri.ui.theme.BrainFontSize
import io.github.enricof64.eri.ui.theme.assistantLabel
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.ime
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Add
import androidx.compose.material.icons.rounded.Delete
import androidx.compose.material.icons.rounded.Edit
import androidx.compose.material.icons.rounded.Psychology
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.enricof64.eri.brainshell.resources.*
import io.github.enricof64.eri.shared.model.FileDoc
import io.github.enricof64.eri.shared.model.MemoryItem
import io.github.enricof64.eri.shared.model.MemoryProvenanceUi
import io.github.enricof64.eri.shared.model.MemoryQuery
import io.github.enricof64.eri.shared.model.percentDecode
import io.github.enricof64.eri.today.errorMessage
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.components.BrainChip
import io.github.enricof64.eri.ui.components.BrainSearchField
import io.github.enricof64.eri.ui.platform.rememberToaster
import io.github.enricof64.eri.ui.theme.BrainPalette
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import kotlinx.serialization.json.JsonPrimitive
import org.jetbrains.compose.resources.pluralStringResource
import org.jetbrains.compose.resources.stringResource
import kotlin.math.abs
import kotlin.math.round

/** Category → data colour (accents only on dots), theme-aware. Unknown categories get t3. */
fun memoryCategoryColor(category: String?, p: BrainPalette): Color = when (category?.lowercase()) {
    "finance", "personal", "preferences", "preferenze" -> p.amber
    "health", "salute" -> p.rose
    "work", "lavoro", "travel", "people", "persone" -> p.lilac
    "homelab", "coding", "home", "casa" -> p.aqua
    else -> p.t3
}

/** A score with two decimals and a point (the platform's own number format can be handed in instead). */
fun twoDecimals(x: Double): String {
    val cents = round(abs(x) * 100).toLong()
    return (if (x < 0) "-" else "") + "${cents / 100}.${(cents % 100).toString().padStart(2, '0')}"
}

/**
 * Memorie (SPEC §166, §407, 552): the list with search, the «to review» chip, the people / category / tag chips and the
 * «Remember» button; a memory open (read, fix, confirm, delete, where it comes from with its source document); a new memory.
 * Drawn by ERI Brain on Android (also in the Work shell, for one space) and on iOS.
 *
 * @param dayLabel how a date reads in the list (Android: «today», «3 days ago»); null = the short date of the sections.
 * @param scoreLabel how a search score reads next to the date.
 * @param imePadding lift the editing fields above the keyboard (iOS: the shell consumes nothing while it is up; Android's window does).
 */
@Composable
fun MemoriesScreen(
    controller: MemoriesController,
    dayLabel: ((String) -> String)? = null,
    scoreLabel: (Double) -> String = ::twoDecimals,
    imePadding: Boolean = false,
) {
    val ui by controller.state.collectAsStateWithLifecycle()
    var adding by rememberSaveable { mutableStateOf(false) }
    LaunchedEffect(controller) { controller.start() }

    // a toast per change; a failure says why in the one short sentence every screen uses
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
        controller.noticeShown()
    }

    ListDetail(
        hasSelection = ui.selected != null,
        onCloseDetail = { controller.select(null) },
        list = { _ ->
            MemoriesList(
                ui, controller.scopeUsers, controller::setQuery, { controller.reload(); controller.loadReview() }, controller::select,
                onAdd = { adding = true }, onReview = controller::toggleReview, dayLabel = dayLabel, scoreLabel = scoreLabel,
            )
        },
        detail = { wide -> ui.selected?.let { MemoryDetail(it, wide, ui.busy, controller, imePadding) } },
        emptyDetail = { EmptyHint(Icons.Rounded.Psychology, stringResource(Res.string.mem_pick)) },
    )

    ui.doc?.let { DocumentDialog(it, ui.docPage, controller::closeDocument) }

    if (adding) AddMemoryDialog(controller.scopeUsers, ui.facets.categories.map { it.name }, onDismiss = { adding = false }) { t, c, u ->
        controller.add(t, c, u); adding = false
    }
}

/**
 * Memorie (redesign v1): title + count, search pill, category chips (and the
 * scope users / tags when there are any), divider rows, «Ricorda» pill.
 */
@Composable
private fun MemoriesList(
    ui: MemoriesUi,
    scopeUsers: List<String>,
    setQuery: (MemoryQuery, Long) -> Unit,
    reload: () -> Unit,
    select: (MemoryItem) -> Unit,
    onAdd: () -> Unit,
    onReview: () -> Unit,
    dayLabel: ((String) -> String)?,
    scoreLabel: (Double) -> String,
) {
    val c = BrainTheme.colors
    Box(Modifier.fillMaxSize()) {
        Column(Modifier.fillMaxSize()) {
            val count = (ui.list as? Load.Loaded)?.value?.size
            Column(Modifier.padding(start = 20.dp, end = 20.dp, top = 22.dp, bottom = 12.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                Text(stringResource(Res.string.sec_memories_title), style = BrainType.screenTitle, color = c.t1)
                Text(
                    count?.let { pluralStringResource(Res.plurals.mem_count, it, it) + if (it >= ui.query.limit) "+" else "" } ?: stringResource(Res.string.mem_subtitle),
                    style = BrainType.bodySmall.copy(fontSize = BrainFontSize.s13_5), color = c.t2,
                )
            }
            var text by rememberSaveable { mutableStateOf(ui.query.text) }
            BrainSearchField(text, { text = it; setQuery(ui.query.copy(text = it), 500) }, stringResource(Res.string.mem_search), Modifier.padding(horizontal = 16.dp))
            Spacer(Modifier.height(10.dp))
            // SPEC §166: «Da rivedere» — conflicts with a document and unconfirmed chat facts
            val toReview = ui.review?.size ?: 0
            if (toReview > 0 || ui.showReview) ChipLine {
                BrainChip(stringResource(Res.string.mem_to_review, toReview), ui.showReview, onReview, dot = BrainTheme.colors.amber)
            }
            if (scopeUsers.size > 1) ChipLine {
                scopeUsers.forEach { u ->
                    BrainChip(u.replaceFirstChar(Char::titlecase), (ui.query.userId ?: scopeUsers.first()) == u, { setQuery(ui.query.copy(userId = u, category = null, tag = null), 0) })
                }
            }
            if (ui.facets.categories.isNotEmpty()) ChipLine {
                BrainChip(stringResource(Res.string.notif_all), ui.query.category == null, { setQuery(ui.query.copy(category = null), 0) })
                ui.facets.categories.forEach { f ->
                    val sel = ui.query.category == f.name
                    BrainChip(f.name, sel, { setQuery(ui.query.copy(category = if (sel) null else f.name), 0) }, dot = memoryCategoryColor(f.name, c))
                }
            }
            if (ui.facets.tags.isNotEmpty()) ChipLine {
                ui.facets.tags.take(25).forEach { f ->
                    val sel = ui.query.tag == f.name
                    BrainChip("#${f.name}", sel, { setQuery(ui.query.copy(tag = if (sel) null else f.name), 0) })
                }
            }
            LoadBox(ui.list, onRefresh = reload) { items ->
                if (items.isEmpty()) EmptyHint(Icons.Rounded.Psychology, stringResource(if (ui.showReview) Res.string.mem_review_empty else Res.string.mem_none_filters))
                else LazyColumn(Modifier.fillMaxSize(), contentPadding = ListBottomPadding) {
                    items(items, key = { it.id }) { m -> MemoryRow(m, selected = m.id == ui.selected?.id, dayLabel, scoreLabel) { select(m) } }
                }
            }
        }
        BrainButton(
            stringResource(Res.string.mem_remember), onAdd, icon = Icons.Rounded.Add, height = 46.dp,
            modifier = Modifier.align(Alignment.BottomEnd).padding(16.dp),
        )
    }
}

@Composable
private fun ChipLine(content: @Composable () -> Unit) {
    Row(
        Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()).padding(horizontal = 16.dp, vertical = 4.dp),
        horizontalArrangement = Arrangement.spacedBy(6.dp),
    ) { content() }
}

/** Divider row: text 15.5 + meta (category dot · category · date). */
@Composable
private fun MemoryRow(m: MemoryItem, selected: Boolean, dayLabel: ((String) -> String)?, scoreLabel: (Double) -> String, onClick: () -> Unit) {
    val c = BrainTheme.colors
    Column(Modifier.fillMaxWidth().background(if (selected) c.s2 else Color.Transparent).clickable(onClick = onClick)) {
        Column(Modifier.padding(horizontal = 20.dp, vertical = 14.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Text(m.memory, style = BrainType.body.copy(fontSize = BrainFontSize.s15_5, lineHeight = 22.sp), color = c.t1, maxLines = 3, overflow = TextOverflow.Ellipsis)
            Row(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalAlignment = Alignment.CenterVertically) {
                val date = (m.validFrom ?: m.updatedAt ?: m.createdAt)?.let { dayLabel?.invoke(it) ?: shortDate(it.take(10)) }
                m.category?.let {
                    Box(Modifier.size(6.dp).clip(CircleShape).background(memoryCategoryColor(it, c)))
                }
                Text(listOfNotNull(m.category, date, m.score?.let(scoreLabel)).joinToString(" · "), style = BrainType.meta, color = c.t3, maxLines = 1)
            }
            // SPEC §166: where it comes from, and the review state in words
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
                Text(sourceText(m), style = BrainType.meta, color = c.t2, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f, fill = false))
                MemoryRules.badge(m)?.let { Text(badgeText(it).uppercase(), style = BrainType.meta, color = badgeColor(m, c)) }
            }
        }
        HorizontalDivider(Modifier.padding(horizontal = 20.dp), thickness = 1.dp, color = c.line)
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun MemoryDetail(m: MemoryItem, wide: Boolean, busy: Boolean, controller: MemoriesController, imePadding: Boolean) {
    var editing by remember(m.id) { mutableStateOf(false) }
    var draft by remember(m.id, m.memory) { mutableStateOf(m.memory) }
    var confirmDelete by remember { mutableStateOf(false) }
    Column(Modifier.fillMaxSize().then(if (imePadding) Modifier.windowInsetsPadding(WindowInsets.ime) else Modifier)) {
        DetailTopBar(stringResource(Res.string.mem_title), wide, onBack = { controller.select(null) }) {
            IconButton(onClick = { editing = !editing; draft = m.memory }) { Icon(Icons.Rounded.Edit, stringResource(Res.string.mem_fix)) }
            IconButton(onClick = { confirmDelete = true }, enabled = !busy) { Icon(Icons.Rounded.Delete, stringResource(Res.string.mem_delete), tint = MaterialTheme.colorScheme.error) }
        }
        Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(horizontal = Space.gutter, vertical = Space.md)) {
            if (editing) {
                OutlinedTextField(draft, { draft = it }, Modifier.fillMaxWidth().heightIn(min = 140.dp), label = { Text(stringResource(Res.string.mem_text)) })
                Row(Modifier.fillMaxWidth().padding(top = Space.sm), horizontalArrangement = Arrangement.End) {
                    TextButton(onClick = { editing = false }) { Text(stringResource(Res.string.action_cancel)) }
                    Button(onClick = { controller.update(m, draft); editing = false }, enabled = MemoryRules.canSave(m, draft) && !busy) { Text(stringResource(Res.string.action_save)) }
                }
            } else {
                Text(m.memory, style = MaterialTheme.typography.titleLarge)
            }
            Spacer(Modifier.height(Space.xl))
            FlowRow(horizontalArrangement = Arrangement.spacedBy(Space.sm), verticalArrangement = Arrangement.spacedBy(Space.sm)) {
                m.category?.let { Tag(it, memoryCategoryColor(it, BrainTheme.colors)) }
                m.tags.forEach { Tag("#$it", BrainTheme.colors.t2) }
            }
            Spacer(Modifier.height(Space.lg))
            ProvenanceCard(m, busy, controller)
            Spacer(Modifier.height(Space.lg))
            MetaLine(stringResource(Res.string.mem_user), m.userId)
            MetaLine(stringResource(Res.string.mem_valid_from), m.validFrom)
            MetaLine(stringResource(Res.string.mem_created), m.createdAt?.take(16)?.replace('T', ' '))
            MetaLine(stringResource(Res.string.mem_updated_at), m.updatedAt?.take(16)?.replace('T', ' '))
            MetaLine(stringResource(Res.string.mem_source), listOfNotNull(m.source, m.sourceTitle).joinToString(" · ").ifBlank { null })
            (m.metadata?.get("evidence") as? JsonPrimitive)?.content?.let {
                Spacer(Modifier.height(Space.md))
                Text(stringResource(Res.string.mem_evidence), style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
                Text("“$it”", style = MaterialTheme.typography.bodyMedium)
            }
            Spacer(Modifier.height(Space.xxl))
        }
    }
    if (confirmDelete) ConfirmDialog(
        stringResource(Res.string.mem_delete_title),
        stringResource(Res.string.mem_delete_body),
        stringResource(Res.string.mem_delete), onConfirm = { controller.delete(m) }, onDismiss = { confirmDelete = false }, destructive = true,
    )
}

@Composable
private fun AddMemoryDialog(users: List<String>, categories: List<String>, onDismiss: () -> Unit, onSave: (String, String?, String?) -> Unit) {
    var text by rememberSaveable { mutableStateOf("") }
    var category by rememberSaveable { mutableStateOf<String?>(null) }
    var user by rememberSaveable { mutableStateOf<String?>(null) }
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(stringResource(Res.string.mem_new)) },
        text = {
            Column {
                OutlinedTextField(text, { text = it }, Modifier.fillMaxWidth().heightIn(min = 120.dp), placeholder = { Text(stringResource(Res.string.mem_new_example)) })
                Spacer(Modifier.height(Space.sm))
                Text(stringResource(Res.string.mem_category), style = MaterialTheme.typography.labelMedium)
                ChipRow((listOf("personal", "finance", "health", "homelab", "work", "travel") + categories).distinct().take(14),
                    category, { it }, { category = it }, allLabel = stringResource(Res.string.mem_none), gutter = 0.dp)
                if (users.size > 1) {
                    Text(stringResource(Res.string.mem_whose), style = MaterialTheme.typography.labelMedium)
                    ChipRow(users, user ?: users.first(), { it.replaceFirstChar(Char::titlecase) }, { user = it }, allLabel = null, gutter = 0.dp)
                }
            }
        },
        confirmButton = { TextButton(onClick = { onSave(text, category, user) }, enabled = text.isNotBlank()) { Text(stringResource(Res.string.action_save)) } },
        dismissButton = { TextButton(onClick = onDismiss) { Text(stringResource(Res.string.action_cancel)) } },
    )
}

/** SPEC §166: the badge colour — the word carries the meaning, the colour only repeats it. */
private fun badgeColor(m: MemoryItem, c: BrainPalette): Color = when {
    MemoryProvenanceUi.hasConflict(m) -> c.rose
    MemoryProvenanceUi.isConfirmed(m) -> c.aqua
    else -> c.amber
}

@Composable
private fun badgeText(b: MemoryBadge): String = stringResource(
    when (b) {
        MemoryBadge.CONFLICT -> Res.string.mem_badge_conflict
        MemoryBadge.CONFIRMED -> Res.string.mem_badge_confirmed
        MemoryBadge.TO_CONFIRM -> Res.string.mem_badge_to_confirm
    },
)

/** Source, confidence, conflict, and the review actions (Conferma, «Usa il documento»). */
@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun ProvenanceCard(m: MemoryItem, busy: Boolean, controller: MemoriesController) {
    val c = BrainTheme.colors
    var useDoc by remember(m.id) { mutableStateOf(false) }
    Column(verticalArrangement = Arrangement.spacedBy(Space.sm)) {
        Text(stringResource(Res.string.mem_source), style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(Space.sm)) {
            Text(sourceText(m), style = MaterialTheme.typography.bodyMedium, modifier = Modifier.weight(1f, fill = false))
            MemoryRules.badge(m)?.let { Text(badgeText(it).uppercase(), style = BrainType.meta, color = badgeColor(m, c)) }
        }
        MemoryProvenanceUi.confidencePct(m)?.let { Text(stringResource(Res.string.mem_confidence, it), style = BrainType.meta, color = c.t3) }
        m.provenance?.conflicts?.firstOrNull()?.let { cf ->
            val title = percentDecode(cf.title ?: cf.docId ?: "").ifBlank { "—" }
            val page = cf.page?.takeIf { it > 0 }?.let { stringResource(Res.string.mem_page, it) }.orEmpty()
            Text(
                stringResource(Res.string.mem_conflict, title, page, cf.memoryValue ?: "?", cf.documentValue ?: "?"),
                style = MaterialTheme.typography.bodyMedium, color = c.rose,
            )
        }
        FlowRow(horizontalArrangement = Arrangement.spacedBy(Space.sm), verticalArrangement = Arrangement.spacedBy(Space.sm)) {
            if (MemoryProvenanceUi.documentId(m) != null) TextButton(onClick = { controller.openDocument(m) }) { Text(stringResource(Res.string.mem_open_doc)) }
            if (MemoryProvenanceUi.hasConflict(m)) Button(onClick = { useDoc = true }, enabled = !busy) { Text(stringResource(Res.string.mem_use_doc)) }
            if (MemoryRules.canConfirm(m)) TextButton(onClick = { controller.confirm(m) }, enabled = !busy) { Text(stringResource(Res.string.mem_confirm)) }
        }
    }
    if (useDoc) {
        val cf = m.provenance?.conflicts?.firstOrNull()
        ConfirmDialog(
            stringResource(Res.string.mem_use_doc_title),
            stringResource(Res.string.mem_use_doc_body, cf?.memoryValue ?: "?", cf?.documentValue ?: "?"),
            stringResource(Res.string.mem_use_doc), onConfirm = { controller.useDocument(m); useDoc = false }, onDismiss = { useDoc = false },
        )
    }
}

@Composable
private fun DocumentDialog(doc: Load<FileDoc>, page: Int?, onDismiss: () -> Unit) {
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text((doc as? Load.Loaded)?.value?.title?.ifBlank { null } ?: stringResource(Res.string.mem_document)) },
        text = {
            Column(Modifier.heightIn(max = 460.dp).verticalScroll(rememberScrollState())) {
                page?.takeIf { it > 0 }?.let { Text(stringResource(Res.string.mem_page_n, it), style = MaterialTheme.typography.labelMedium) }
                when (doc) {
                    is Load.Loaded -> Text(doc.value.text.ifBlank { stringResource(Res.string.mem_doc_no_text) }, style = MaterialTheme.typography.bodyMedium)
                    is Load.Failed -> Text(errorMessage(doc.kind))
                    Load.Loading -> Text("…")
                }
            }
        },
        confirmButton = { TextButton(onClick = onDismiss) { Text(stringResource(Res.string.kit_close)) } },
    )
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
            assistantLabel(),
        )
        "stated" -> stringResource(Res.string.mem_src_stated)
        "imported" -> stringResource(Res.string.mem_src_imported)
        "derived", "scenario" -> stringResource(Res.string.mem_src_derived)
        else -> stringResource(Res.string.mem_src_unknown)
    }
}
