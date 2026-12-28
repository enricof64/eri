// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone.people

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.verticalScroll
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
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.enricof64.eri.phone.domain.PersonCardView
import io.github.enricof64.eri.phone.domain.PersonCards
import io.github.enricof64.eri.phone.domain.PersonHeatmap
import io.github.enricof64.eri.phone.resources.*
import io.github.enricof64.eri.ui.components.Avatar
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.components.BrainCard
import io.github.enricof64.eri.ui.components.BrainChip
import io.github.enricof64.eri.ui.components.BrainSearchField
import io.github.enricof64.eri.ui.components.Overline
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import kotlinx.datetime.LocalDate
import org.jetbrains.compose.resources.StringResource
import org.jetbrains.compose.resources.pluralStringResource
import org.jetbrains.compose.resources.stringResource

/**
 * The PERSON PAGE: what the phone's own address book cannot show about a person. Written once here (Compose Multiplatform) so that
 * iOS gets it too. The names and numbers are NOT edited here: [onEditContact] hands over to the phone's own contact editor (null
 * hides the button on a host that has none). While the phone is locked ([unlocked] false) nothing private is loaded or drawn.
 *
 * The card header is drawn from [PersonCards] (the call screen's rule: what a locked phone may not show is withheld); each part
 * below loads on its own and disappears alone when the server has it off.
 */
@Composable
fun PersonPageScreen(
    controller: PersonPageController,
    unlocked: Boolean,
    nicknameFirst: Boolean,
    onBack: () -> Unit,
    onEditContact: (() -> Unit)? = null,
    onOpenPerson: (Long) -> Unit = {},
    modifier: Modifier = Modifier,
) {
    val c = BrainTheme.colors
    val ui by controller.state.collectAsStateWithLifecycle()
    LaunchedEffect(unlocked) { if (unlocked) controller.start() }
    val savedMsg = stringResource(Res.string.pp_saved)
    val failedMsg = stringResource(Res.string.pp_notice_failed)
    val offlineMsg = stringResource(Res.string.pp_notice_offline)
    val notice = when (ui.notice) { PersonNotice.Saved -> savedMsg; PersonNotice.Failed -> failedMsg; PersonNotice.Offline -> offlineMsg; null -> null }
    LaunchedEffect(ui.notice) { if (ui.notice != null) { kotlinx.coroutines.delay(2200); controller.consumeNotice() } }

    Column(modifier.fillMaxSize().background(c.bg)) {
        Row(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 8.dp), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            BrainButton(stringResource(Res.string.pp_back), onBack, filled = false)
            Spacer(Modifier.weight(1f))
            if (onEditContact != null) BrainButton(stringResource(Res.string.pp_edit_contact), onEditContact, filled = false)
        }
        if (notice != null) Text(notice, style = BrainType.meta, color = c.t2, modifier = Modifier.padding(horizontal = 16.dp, vertical = 4.dp))
        if (!unlocked) {
            Text(stringResource(Res.string.pp_locked), style = BrainType.body, color = c.t2, modifier = Modifier.padding(16.dp))
            return@Column
        }
        Column(Modifier.weight(1f).verticalScroll(rememberScrollState()).padding(horizontal = 16.dp, vertical = 8.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
            HeaderCard(controller, ui, nicknameFirst, onEditContact)
            val self = (ui.card as? Part.Ready)?.value?.isSelf == true
            if (!self) {
                SummaryCard(controller, ui)
            }
            PartCard(Res.string.pp_relations, ui.tree) { RelationsBody(controller, ui, it, onOpenPerson) }
            if (!self) {
                PartCard(Res.string.pp_commitments, ui.commitments) { CommitmentsBody(controller, it) }
                PartCard(Res.string.pp_timeline, ui.interactions) { TimelineBody(controller, ui, it) }
                PartCard(Res.string.pp_heat, ui.heat) { HeatBody(controller, ui, it) }
                PartCard(Res.string.pp_photos, ui.photos) { PhotosBody(it) }
                DuplicatesCard(controller, ui, onOpenPerson)
            }
        }
    }
}

// ── pieces ──────────────────────────────────────────────────────────────────────

/** A part: its title, and while loading / failing / off the short honest line; an off part draws nothing at all. */
@Composable
private fun <T> PartCard(title: StringResource, part: Part<T>, body: @Composable (T) -> Unit) {
    if (part is Part.Off) return
    val c = BrainTheme.colors
    BrainCard {
        Overline(stringResource(title))
        Spacer(Modifier.height(8.dp))
        when (part) {
            is Part.Loading -> Text("…", style = BrainType.bodySmall, color = c.t3)
            is Part.Failed -> Text(stringResource(Res.string.pp_failed), style = BrainType.bodySmall, color = c.t3)
            is Part.Ready -> body(part.value)
            Part.Off -> {}
        }
    }
}

@Composable
private fun HeaderCard(controller: PersonPageController, ui: PersonPageUi, nicknameFirst: Boolean, onEditContact: (() -> Unit)?) {
    val c = BrainTheme.colors
    val card = (ui.card as? Part.Ready)?.value
    BrainCard {
        if (card == null) {
            Text(
                if (ui.card is Part.Loading) "…" else stringResource(if (ui.card is Part.Off) Res.string.pp_off else Res.string.pp_failed),
                style = BrainType.bodySmall, color = c.t3,
            )
            if (ui.card is Part.Failed) BrainButton(stringResource(Res.string.pp_retry), { controller.refresh() }, filled = false)
            return@BrainCard
        }
        val v = PersonCards.view(card, "", nicknameFirst, unlocked = true)
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
            Avatar(initials(v.names.main), size = 48.dp)
            Column(Modifier.weight(1f)) {
                Text(v.names.main, style = BrainType.cardTitle, color = c.t1)
                v.names.sub?.let { Text(it, style = BrainType.meta, color = c.t3) }
            }
        }
        if (ui.cachedAt != null) Text(stringResource(Res.string.pp_offline_copy), style = BrainType.meta, color = c.t3, modifier = Modifier.padding(top = 6.dp))
        Spacer(Modifier.height(8.dp))
        if (v.isSelf) {
            Text(stringResource(Res.string.pp_me_on), style = BrainType.bodySmall, color = c.t2)
            Spacer(Modifier.height(8.dp))
            BrainButton(stringResource(Res.string.pp_me_clear), { controller.setSelf(false) }, filled = false, enabled = !ui.busy)
        } else {
            CardFacts(v)
            Spacer(Modifier.height(8.dp))
            Text(stringResource(Res.string.pp_me_hint), style = BrainType.meta, color = c.t3)
            BrainButton(stringResource(Res.string.pp_me), { controller.setSelf(true) }, filled = false, enabled = !ui.busy)
        }
        if (onEditContact != null) Text(stringResource(Res.string.pp_edit_contact_hint), style = BrainType.meta, color = c.t3, modifier = Modifier.padding(top = 8.dp))
    }
}

/** The last time, the birthday and the notes marked important: the same facts, the same strings, as the call screen's card. */
@Composable
private fun CardFacts(v: PersonCardView) {
    val c = BrainTheme.colors
    Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
        v.last?.let { l ->
            val ch = when (l.channel) {
                "call" -> stringResource(Res.string.card_ch_call); "message" -> stringResource(Res.string.card_ch_message)
                "mail" -> stringResource(Res.string.card_ch_mail); "meeting", "event" -> stringResource(Res.string.card_ch_meeting)
                else -> stringResource(Res.string.card_ch_other)
            }
            Overline(stringResource(Res.string.card_last_time))
            Text(dmy(l.date) + " · " + ch + (l.text?.takeIf { it.isNotBlank() }?.let { " — $it" } ?: ""), style = BrainType.bodySmall, color = c.t1)
        }
        v.birthdayMonthDay?.let { md ->
            val p = md.split('-')
            Text(stringResource(Res.string.card_birthday, if (p.size == 2) "${p[1]}.${p[0]}" else md), style = BrainType.bodySmall, color = c.t1)
        }
        v.birthdayInDays?.takeIf { it in 0..14 }?.let { Text(pluralStringResource(Res.plurals.brain_birthday, it, it), style = BrainType.meta, color = c.amber) }
        if (v.notes.isNotEmpty()) {
            Overline(stringResource(Res.string.card_notes))
            v.notes.forEach { Text(it, style = BrainType.bodySmall, color = c.t1) }
        }
    }
}

@Composable
private fun SummaryCard(controller: PersonPageController, ui: PersonPageUi) {
    val card = (ui.card as? Part.Ready) ?: return
    val c = BrainTheme.colors
    val s = ui.summary
    var editing by rememberSaveable { mutableStateOf(false) }
    var draft by rememberSaveable { mutableStateOf("") }
    BrainCard {
        Overline(stringResource(Res.string.pp_summary))
        Spacer(Modifier.height(8.dp))
        if (editing) {
            Box(Modifier.fillMaxWidth().background(c.s2).padding(12.dp)) {
                BasicTextField(
                    draft, { draft = it.take(4000) }, Modifier.fillMaxWidth(),
                    textStyle = BrainType.bodySmall.copy(color = c.t1), cursorBrush = SolidColor(c.t1),
                )
                if (draft.isEmpty()) Text(stringResource(Res.string.pp_summary_hint), style = BrainType.bodySmall, color = c.t3)
            }
            Spacer(Modifier.height(8.dp))
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                BrainButton(stringResource(Res.string.pp_summary_save), { controller.saveSummary(draft); editing = false }, enabled = !ui.busy)
                BrainButton(stringResource(Res.string.pp_summary_cancel), { editing = false }, filled = false)
            }
        } else {
            if (s?.text == null) Text(stringResource(Res.string.pp_summary_none), style = BrainType.bodySmall, color = c.t3)
            else {
                Text(s.text, style = BrainType.bodySmall, color = c.t1)
                Text(stringResource(if (s.pinned) Res.string.pp_summary_yours else Res.string.pp_summary_machine), style = BrainType.meta, color = c.t3, modifier = Modifier.padding(top = 4.dp))
                if (s.stale) Text(stringResource(Res.string.pp_summary_stale), style = BrainType.meta, color = c.amber)
            }
            Spacer(Modifier.height(8.dp))
            FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                BrainButton(stringResource(Res.string.pp_summary_regenerate), { controller.regenerateSummary() }, filled = false, enabled = !ui.busy && s?.pinned != true)
                BrainButton(stringResource(Res.string.pp_summary_edit), { draft = s?.text.orEmpty(); editing = true }, filled = false)
                if (s?.pinned == true) BrainButton(stringResource(Res.string.pp_summary_unpin), { controller.unpinSummary() }, filled = false, enabled = !ui.busy)
                if (s?.text != null) BrainButton(stringResource(Res.string.pp_summary_clear), { controller.clearSummary() }, filled = false, enabled = !ui.busy)
            }
        }
    }
}

// ── relations ───────────────────────────────────────────────────────────────────

@Composable
internal fun relName(code: String): String = when (code) {
    "partner" -> stringResource(Res.string.pp_r_partner); "spouse" -> stringResource(Res.string.pp_r_spouse); "parent" -> stringResource(Res.string.pp_r_parent)
    "child" -> stringResource(Res.string.pp_r_child); "sibling" -> stringResource(Res.string.pp_r_sibling); "grandparent" -> stringResource(Res.string.pp_r_grandparent)
    "grandchild" -> stringResource(Res.string.pp_r_grandchild); "uncle_aunt" -> stringResource(Res.string.pp_r_uncle_aunt); "nibling" -> stringResource(Res.string.pp_r_nibling)
    "cousin" -> stringResource(Res.string.pp_r_cousin); "parent_in_law" -> stringResource(Res.string.pp_r_parent_in_law); "child_in_law" -> stringResource(Res.string.pp_r_child_in_law)
    "sibling_in_law" -> stringResource(Res.string.pp_r_sibling_in_law); "friend" -> stringResource(Res.string.pp_r_friend); "colleague" -> stringResource(Res.string.pp_r_colleague)
    "neighbour" -> stringResource(Res.string.pp_r_neighbour); "acquaintance" -> stringResource(Res.string.pp_r_acquaintance)
    else -> stringResource(Res.string.pp_r_other)
}

@Composable
private fun sideName(side: String?): String? = when (side) {
    "maternal" -> stringResource(Res.string.pp_side_maternal); "paternal" -> stringResource(Res.string.pp_side_paternal); else -> null
}

@Composable
private fun RelationsBody(controller: PersonPageController, ui: PersonPageUi, t: PersonPage.TreeView, onOpenPerson: (Long) -> Unit) {
    val c = BrainTheme.colors
    var adding by rememberSaveable { mutableStateOf(false) }
    Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
        if (t.empty) Text(stringResource(Res.string.pp_rel_none), style = BrainType.bodySmall, color = c.t3)
        t.family.forEach { RelationRow(it, onOpenPerson) { } }
        if (t.others.isNotEmpty()) {
            Overline(stringResource(Res.string.pp_rel_others))
            t.others.forEach { RelationRow(it, onOpenPerson) { BrainChip(stringResource(Res.string.pp_rel_remove), false, { controller.removeRelation(it) }) } }
        }
        if (t.proposed.isNotEmpty()) {
            Overline(stringResource(Res.string.pp_rel_proposed))
            Text(stringResource(Res.string.pp_rel_proposed_hint), style = BrainType.meta, color = c.t3)
            t.proposed.forEach { e ->
                RelationRow(e, onOpenPerson) {
                    BrainChip(stringResource(Res.string.pp_rel_confirm), true, { controller.confirmRelation(e) })
                    BrainChip(stringResource(Res.string.pp_rel_remove), false, { controller.removeRelation(e) })
                }
            }
        }
        if (t.around.isNotEmpty()) {
            Overline(stringResource(Res.string.pp_rel_around))
            t.around.forEach { Text(it.personName + " · " + relName(it.type) + " · " + it.otherName, style = BrainType.meta, color = c.t2) }
        }
        FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            BrainButton(stringResource(Res.string.pp_rel_propose), { controller.proposeRelations() }, filled = false, enabled = !ui.busy)
            BrainButton(stringResource(Res.string.pp_rel_add), { adding = !adding; if (adding) controller.loadPeople() }, filled = false)
        }
        if (adding) AddRelation(controller, ui) { adding = false }
    }
}

@Composable
private fun RelationRow(e: PersonPage.TreeEntry, onOpen: (Long) -> Unit, actions: @Composable () -> Unit) {
    val c = BrainTheme.colors
    Column(Modifier.fillMaxWidth().clickable { onOpen(e.personId) }.padding(vertical = 4.dp)) {
        Text(e.name.ifBlank { "#${e.personId}" }, style = BrainType.bodySmall, color = c.t1)
        Text(listOfNotNull(relName(e.rel), sideName(e.side)).joinToString(" · "), style = BrainType.meta, color = c.t3)
        FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) { actions() }
    }
}

@Composable
private fun AddRelation(controller: PersonPageController, ui: PersonPageUi, done: () -> Unit) {
    val c = BrainTheme.colors
    var q by rememberSaveable { mutableStateOf("") }
    var picked by remember { mutableStateOf<PeopleDirectory.Person?>(null) }
    var type by rememberSaveable { mutableStateOf("friend") }
    var side by rememberSaveable { mutableStateOf<String?>(null) }
    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Overline(stringResource(Res.string.pp_rel_add_type))
        Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            REL_TYPES.forEach { r -> BrainChip(relName(r), type == r, { type = r }) }
        }
        if (type in setOf("grandparent", "uncle_aunt", "cousin")) {
            Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                BrainChip(stringResource(Res.string.pp_side_maternal), side == "maternal", { side = if (side == "maternal") null else "maternal" })
                BrainChip(stringResource(Res.string.pp_side_paternal), side == "paternal", { side = if (side == "paternal") null else "paternal" })
            }
        }
        Overline(stringResource(Res.string.pp_rel_add_pick))
        val chosen = picked
        if (chosen != null) Text(chosen.name, style = BrainType.bodySmall, color = c.t1)
        else {
            BrainSearchField(q, { q = it }, stringResource(Res.string.pp_search_hint))
            val list = ((ui.people as? Part.Ready)?.value ?: emptyList()).let { PeopleDirectory.filter(it, q) }.take(6)
            list.forEach { p -> Text(p.name, style = BrainType.bodySmall, color = c.t1, modifier = Modifier.fillMaxWidth().clickable { picked = p }.padding(vertical = 8.dp)) }
        }
        BrainButton(stringResource(Res.string.pp_rel_add_save), {
            picked?.let { controller.addRelation(it.id, type, side); done() }
        }, enabled = picked != null && !ui.busy)
    }
}

// ── commitments ─────────────────────────────────────────────────────────────────

@Composable
private fun CommitmentsBody(controller: PersonPageController, cm: PersonPage.Commitments) {
    val c = BrainTheme.colors
    if (cm.isEmpty) { Text(stringResource(Res.string.pp_cm_none), style = BrainType.bodySmall, color = c.t3); return }
    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        @Composable fun group(title: StringResource, rows: List<PersonPage.Commitment>, actions: @Composable (PersonPage.Commitment) -> Unit) {
            if (rows.isEmpty()) return
            Overline(stringResource(title))
            rows.forEach { r ->
                Column(Modifier.fillMaxWidth()) {
                    Text(r.text, style = BrainType.bodySmall, color = c.t1)
                    r.due?.let {
                        val late = r.dueState == PersonPage.DueState.OVERDUE
                        Text(stringResource(if (late) Res.string.pp_cm_overdue else Res.string.pp_cm_due, dmy(it)), style = BrainType.meta, color = if (late) c.rose else c.t3)
                    }
                    FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) { actions(r) }
                }
            }
        }
        group(Res.string.pp_cm_proposed, cm.proposed) { r ->
            BrainChip(stringResource(Res.string.pp_cm_confirm), true, { controller.setCommitment(r.id, "open") })
            BrainChip(stringResource(Res.string.pp_cm_dismiss), false, { controller.setCommitment(r.id, "dismissed") })
        }
        val open: @Composable (PersonPage.Commitment) -> Unit = { r ->
            BrainChip(stringResource(Res.string.pp_cm_done), false, { controller.setCommitment(r.id, "done") })
            BrainChip(stringResource(Res.string.pp_cm_dismiss), false, { controller.setCommitment(r.id, "dismissed") })
        }
        group(Res.string.pp_cm_mine, cm.mine, open)
        group(Res.string.pp_cm_theirs, cm.theirs, open)
        group(Res.string.pp_cm_closed, cm.closed) { }
    }
}

// ── timeline ────────────────────────────────────────────────────────────────────

@Composable
private fun kindName(k: String): String = when (k) {
    "call" -> stringResource(Res.string.pp_k_call); "message" -> stringResource(Res.string.pp_k_message); "mail" -> stringResource(Res.string.pp_k_mail)
    "meeting" -> stringResource(Res.string.pp_k_meeting); "event" -> stringResource(Res.string.pp_k_event); "note" -> stringResource(Res.string.pp_k_note)
    "photo" -> stringResource(Res.string.pp_k_photo); else -> k
}

@Composable
private fun TimelineBody(controller: PersonPageController, ui: PersonPageUi, all: List<PersonPage.Interaction>) {
    val c = BrainTheme.colors
    val months = PersonPage.timeline(all, ui.kind)
    var editing by remember { mutableStateOf<Long?>(null) }
    var draft by remember { mutableStateOf("") }
    Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
        Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            PersonHeatmap.KINDS.filter { k -> all.any { it.kind == k } }.forEach { k -> BrainChip(kindName(k), ui.kind == k, { controller.setKind(k) }) }
        }
        if (months.isEmpty()) Text(stringResource(Res.string.pp_timeline_none), style = BrainType.bodySmall, color = c.t3)
        months.take(6).forEach { m ->
            Overline(m.month)
            m.entries.take(30).forEach { e ->
                Column(Modifier.fillMaxWidth().padding(vertical = 2.dp)) {
                    val head = dmy(e.date) + " · " + kindName(e.kind)
                    Text(head, style = BrainType.meta, color = c.t3)
                    if (e.counts != null) Text("×${e.counts.n} (↓${e.counts.inbound} ↑${e.counts.outbound})", style = BrainType.bodySmall, color = c.t1)
                    if (e.title.isNotBlank()) Text(e.title, style = BrainType.bodySmall, color = c.t1)
                    if (editing == e.id) {
                        Box(Modifier.fillMaxWidth().background(c.s2).padding(10.dp)) {
                            BasicTextField(draft, { draft = it.take(300) }, Modifier.fillMaxWidth(), textStyle = BrainType.bodySmall.copy(color = c.t1), cursorBrush = SolidColor(c.t1))
                            if (draft.isEmpty()) Text(stringResource(Res.string.pp_ix_hint), style = BrainType.bodySmall, color = c.t3)
                        }
                        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            BrainChip(stringResource(Res.string.pp_ix_save), true, { controller.saveInteractionText(e.id, draft); editing = null })
                            BrainChip(stringResource(Res.string.pp_ix_clear), false, { controller.saveInteractionText(e.id, ""); editing = null })
                        }
                    } else {
                        if (e.text.isNotBlank()) Text(e.text, style = BrainType.meta, color = c.t2)
                        if (e.editable) BrainChip(stringResource(Res.string.pp_ix_edit), false, { draft = e.text; editing = e.id })
                    }
                }
            }
        }
    }
}

// ── heatmap ─────────────────────────────────────────────────────────────────────

@Composable
private fun HeatBody(controller: PersonPageController, ui: PersonPageUi, h: PersonPage.Heat) {
    val c = BrainTheme.colors
    val grid = remember(h) { PersonHeatmap.yearGrid(h.year, h.days) }
    val empty = h.days.isEmpty()
    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            BrainChip("‹", false, { controller.setHeatYear(ui.heatYear - 1) })
            Text(ui.heatYear.toString(), style = BrainType.cardTitle, color = c.t1)
            BrainChip("›", false, { controller.setHeatYear(ui.heatYear + 1) })
        }
        Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            PersonHeatmap.KINDS.forEach { k -> BrainChip(kindName(k), k in ui.heatKinds, { controller.toggleHeatKind(k) }) }
        }
        val tints = listOf(c.s2, c.aqua.copy(alpha = 0.3f), c.aqua.copy(alpha = 0.5f), c.aqua.copy(alpha = 0.75f), c.aqua)
        Canvas(Modifier.fillMaxWidth().height(72.dp)) {
            val cols = grid.weeks.size.coerceAtLeast(1)
            val cell = size.width / cols
            val side = minOf(cell, size.height / 7f)
            grid.weeks.forEachIndexed { x, col ->
                col.forEachIndexed { y, d ->
                    if (d != null) drawRect(tints[d.level], Offset(x * cell, y * side), Size(side * 0.82f, side * 0.82f))
                }
            }
        }
        if (empty) Text(stringResource(Res.string.pp_heat_none), style = BrainType.meta, color = c.t3)
        h.summary?.takeIf { !empty }?.let {
            Text(stringResource(Res.string.pp_heat_days, it.daysWithContact) + " · " + stringResource(Res.string.pp_heat_streak, it.longestStreak), style = BrainType.meta, color = c.t2)
        }
    }
}

// ── photos ──────────────────────────────────────────────────────────────────────

@Composable
private fun PhotosBody(p: PersonPage.Photos) {
    val c = BrainTheme.colors
    when {
        !p.linked -> Text(stringResource(Res.string.pp_photos_unlinked), style = BrainType.bodySmall, color = c.t3)
        p.days.isEmpty() -> Text(stringResource(Res.string.pp_photos_none), style = BrainType.bodySmall, color = c.t3)
        else -> {
            Text(pluralStringResource(Res.plurals.pp_photos_days, p.days.size, p.days.size) + if (p.more) " +" else "", style = BrainType.bodySmall, color = c.t1)
            Text(p.days.take(6).joinToString(" · ") { dmy(it) }, style = BrainType.meta, color = c.t3)
        }
    }
}

// ── duplicates and the merge ────────────────────────────────────────────────────

@Composable
private fun reasonName(r: PeopleDirectory.Reason) = stringResource(when (r) {
    PeopleDirectory.Reason.SAME_PHONE -> Res.string.pp_reason_same_phone
    PeopleDirectory.Reason.SAME_NAME -> Res.string.pp_reason_same_name
    PeopleDirectory.Reason.NICKNAME_NAME -> Res.string.pp_reason_nickname_name
})

@Composable
private fun mvName(k: String): String = when (k) {
    "notes" -> stringResource(Res.string.pp_mv_notes); "interactions" -> stringResource(Res.string.pp_mv_interactions)
    "commitments" -> stringResource(Res.string.pp_mv_commitments); "reminders" -> stringResource(Res.string.pp_mv_reminders)
    "tags" -> stringResource(Res.string.pp_mv_tags); "special_dates" -> stringResource(Res.string.pp_mv_special_dates)
    "aliases" -> stringResource(Res.string.pp_mv_aliases); "relations", "loop_relations" -> stringResource(Res.string.pp_mv_relations)
    "photo_links" -> stringResource(Res.string.pp_mv_photo_links); "event_links" -> stringResource(Res.string.pp_mv_event_links); else -> k
}

@Composable
private fun counts(m: Map<String, Int>): String {
    val parts = m.filterValues { it > 0 }.entries.map { it.value to mvName(it.key) }
    return parts.joinToString(", ") { "${it.first} ${it.second}" }
}

@Composable
private fun DuplicatesCard(controller: PersonPageController, ui: PersonPageUi, onOpenPerson: (Long) -> Unit) {
    if (ui.duplicates is Part.Off) return
    val c = BrainTheme.colors
    val me = (ui.card as? Part.Ready)?.value
    BrainCard {
        Overline(stringResource(Res.string.pp_dups))
        Spacer(Modifier.height(8.dp))
        val merge = ui.merge
        if (merge != null) { MergeBody(controller, merge, me?.name.orEmpty(), onOpenPerson); return@BrainCard }
        when (val d = ui.duplicates) {
            null -> BrainButton(stringResource(Res.string.pp_dups_find), { controller.findDuplicates() }, filled = false)
            Part.Loading -> Text("…", style = BrainType.bodySmall, color = c.t3)
            is Part.Failed -> Text(stringResource(Res.string.pp_failed), style = BrainType.bodySmall, color = c.t3)
            is Part.Ready -> {
                val others = d.value.flatMap { g -> g.members.filter { it.id != controller.id }.map { it to g.reasons } }
                if (others.isEmpty()) Text(stringResource(Res.string.pp_dups_none), style = BrainType.bodySmall, color = c.t3)
                others.forEach { (p, reasons) ->
                    Column(Modifier.fillMaxWidth().padding(vertical = 4.dp)) {
                        Text(p.name, style = BrainType.bodySmall, color = c.t1)
                        Text(reasons.map { reasonName(it) }.joinToString(" · "), style = BrainType.meta, color = c.t3)
                        BrainChip(stringResource(Res.string.pp_merge_with, p.name), false, { controller.previewMerge(p, keepThis = true) })
                    }
                }
            }
            Part.Off -> {}
        }
    }
}

@Composable
private fun MergeBody(controller: PersonPageController, m: MergeState, myName: String, onOpenPerson: (Long) -> Unit) {
    val c = BrainTheme.colors
    val keepThis = m.winnerId == controller.id
    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Text(stringResource(Res.string.pp_merge_title), style = BrainType.cardTitle, color = c.t1)
        Text(stringResource(Res.string.pp_merge_keep, if (keepThis) myName else m.other.name), style = BrainType.bodySmall, color = c.t1)
        when {
            m.done -> {
                Text(stringResource(Res.string.pp_merge_done), style = BrainType.bodySmall, color = c.t1)
                if (!keepThis) BrainButton(stringResource(Res.string.pp_merge_open_kept), { onOpenPerson(m.winnerId) })
                else BrainButton(stringResource(Res.string.pp_merge_cancel), { controller.cancelMerge() }, filled = false)
            }
            m.refused -> {
                Text(stringResource(Res.string.pp_merge_refused), style = BrainType.bodySmall, color = c.rose)
                BrainButton(stringResource(Res.string.pp_merge_cancel), { controller.cancelMerge() }, filled = false)
            }
            m.preview == null -> Text("…", style = BrainType.bodySmall, color = c.t3)
            else -> {
                val mv = counts(m.preview.moved); val dr = counts(m.preview.dropped)
                Overline(stringResource(Res.string.pp_merge_move)); Text(mv.ifBlank { stringResource(Res.string.pp_merge_nothing) }, style = BrainType.bodySmall, color = c.t1)
                if (dr.isNotBlank()) { Overline(stringResource(Res.string.pp_merge_drop)); Text(dr, style = BrainType.bodySmall, color = c.t1) }
                Text(stringResource(Res.string.pp_merge_note), style = BrainType.meta, color = c.t3)
                FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    BrainButton(stringResource(Res.string.pp_merge_confirm), { controller.confirmMerge() }, enabled = !m.busy)
                    BrainButton(stringResource(Res.string.pp_merge_swap), { controller.previewMerge(m.other, keepThis = !keepThis) }, filled = false, enabled = !m.busy)
                    BrainButton(stringResource(Res.string.pp_merge_cancel), { controller.cancelMerge() }, filled = false)
                }
            }
        }
    }
}

// ── the search that leads to a person ───────────────────────────────────────────

/** A simple search of the people the server knows; a tap opens the person page. NOT an address book. */
@Composable
fun PeopleSearchScreen(controller: PeopleSearchController, onBack: () -> Unit, onOpen: (Long) -> Unit, modifier: Modifier = Modifier) {
    val c = BrainTheme.colors
    val ui by controller.state.collectAsStateWithLifecycle()
    LaunchedEffect(Unit) { controller.start() }
    Column(modifier.fillMaxSize().background(c.bg).padding(horizontal = 16.dp, vertical = 8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            BrainButton(stringResource(Res.string.pp_back), onBack, filled = false)
            Text(stringResource(Res.string.pp_search_title), style = BrainType.cardTitle, color = c.t1)
        }
        BrainSearchField(ui.query, controller::setQuery, stringResource(Res.string.pp_search_hint))
        when (val l = ui.list) {
            Part.Loading -> Text("…", style = BrainType.bodySmall, color = c.t3)
            is Part.Failed -> Text(stringResource(Res.string.pp_failed), style = BrainType.bodySmall, color = c.t3)
            Part.Off -> Text(stringResource(Res.string.pp_off), style = BrainType.bodySmall, color = c.t3)
            is Part.Ready -> if (l.value.isEmpty()) Text(stringResource(Res.string.pp_search_none), style = BrainType.bodySmall, color = c.t3)
            else LazyColumn(Modifier.fillMaxSize()) {
                items(l.value, key = { it.id }) { p ->
                    Row(Modifier.fillMaxWidth().clickable { onOpen(p.id) }.padding(vertical = 10.dp), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                        Avatar(initials(p.name), size = 36.dp)
                        Column {
                            Text(p.name, style = BrainType.bodySmall, color = c.t1)
                            if (p.subtitle.isNotBlank()) Text(p.subtitle, style = BrainType.meta, color = c.t3)
                        }
                    }
                }
            }
        }
    }
}

// ── small pure helpers ──────────────────────────────────────────────────────────

internal fun initials(name: String): String =
    name.split(' ', '(').filter { it.isNotBlank() && it.first().isLetter() }.take(2).joinToString("") { it.first().uppercase() }.ifBlank { "?" }

/** `2026-12-20` → `20.12.2026` (the same day/month order every locale reads, like the birthday line). What cannot be read stays as it came. */
internal fun dmy(iso: String): String {
    val d = runCatching { LocalDate.parse(iso.take(10)) }.getOrNull() ?: return iso
    return "${d.dayOfMonth.toString().padStart(2, '0')}.${d.monthNumber.toString().padStart(2, '0')}.${d.year}"
}
