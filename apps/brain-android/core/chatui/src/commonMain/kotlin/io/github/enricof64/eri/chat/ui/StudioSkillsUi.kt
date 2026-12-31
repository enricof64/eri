// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.ui

import io.github.enricof64.eri.ui.theme.Radii
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.github.enricof64.eri.chatui.resources.studio_skills_all_off
import io.github.enricof64.eri.chatui.resources.studio_skills_all_on
import io.github.enricof64.eri.chatui.resources.studio_skills_always
import io.github.enricof64.eri.chatui.resources.studio_skills_catalog
import io.github.enricof64.eri.chatui.resources.studio_skills_collection
import io.github.enricof64.eri.chatui.resources.studio_skills_collection_count
import io.github.enricof64.eri.chatui.resources.studio_skills_empty
import io.github.enricof64.eri.chatui.resources.studio_skills_error
import io.github.enricof64.eri.chatui.resources.studio_skills_lead
import io.github.enricof64.eri.chatui.resources.studio_skills_learned
import io.github.enricof64.eri.chatui.resources.studio_skills_no_match
import io.github.enricof64.eri.chatui.resources.studio_skills_on_request
import io.github.enricof64.eri.chatui.resources.studio_skills_search
import io.github.enricof64.eri.chatui.resources.studio_skills_title
import io.github.enricof64.eri.chatui.resources.Res
import io.github.enricof64.eri.shared.BrainRepository
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.shared.skills.SkillEntry
import io.github.enricof64.eri.shared.skills.SkillsList
import io.github.enricof64.eri.shared.skills.matches
import io.github.enricof64.eri.ui.components.BrainSearchField
import io.github.enricof64.eri.ui.components.BrainChip
import io.github.enricof64.eri.ui.components.BrainSwitch
import io.github.enricof64.eri.ui.components.Overline
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.launch

/**
 * Studio → Skill (SPEC brain-assist §42, PR #194/#195, catalog §42.8): ERI's
 * skills for the active profile, each on or off and «Sempre attiva» / «Su
 * richiesta» / «Catalogo»; a search box (a catalog can hold hundreds) and,
 * per imported collection, «Attiva tutte» / «Spegni tutte». Writing and
 * importing skills (from a URL, a repository or a hub) stays on the web
 * (dashboard → Chat → Studio → Skill), and so do the versions and «Annulla»
 * of the procedures ERI learned (§159): here they carry a tag.
 */
@Composable
fun StudioSkillsPanel(repository: BrainRepository, profileKey: String?) {
    val scope = rememberCoroutineScope()
    val active = profileKey
    var data by remember(active) { mutableStateOf<SkillsList?>(null) }
    var error by remember(active) { mutableStateOf<String?>(null) }
    var loading by remember(active) { mutableStateOf(true) }
    var busy by remember { mutableStateOf(false) }
    var query by remember(active) { mutableStateOf("") }
    val c = BrainTheme.colors

    // the same client as Android's tab: the active profile's `/v1/skills`
    suspend fun api() = repository.skills()

    LaunchedEffect(active) {
        try {
            data = api().list(); error = null
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            data = null; error = e.message ?: e::class.simpleName
        } finally {
            loading = false
        }
    }

    fun change(id: String, enabled: Boolean? = null, mode: String? = null) {
        busy = true
        scope.launch {
            try {
                val a = api()
                a.setState(id, enabled = enabled, mode = mode)
                data = a.list(); error = null   // where each sits in the prompt depends on all of them
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                error = e.message ?: e::class.simpleName
            } finally {
                busy = false
            }
        }
    }

    fun changeCollection(collection: String, enabled: Boolean) {
        busy = true
        scope.launch {
            try {
                val a = api()
                a.setCollection(collection, enabled)
                data = a.list(); error = null
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                error = e.message ?: e::class.simpleName
            } finally {
                busy = false
            }
        }
    }

    LazyColumn(contentPadding = PaddingValues(start = 16.dp, end = 16.dp, bottom = 28.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        item("lead") {
            Text(stringResource(Res.string.studio_skills_lead), style = BrainType.meta, color = c.t2, modifier = Modifier.padding(horizontal = 4.dp))
        }
        val d = data
        when {
            loading -> item("load") { Loading() }
            d == null || d.skills.isEmpty() -> item("empty") {
                Text(error?.let { stringResource(Res.string.studio_skills_error, it) } ?: stringResource(Res.string.studio_skills_empty),
                    style = BrainType.bodySmall, color = if (error != null) c.rose else c.t2, modifier = Modifier.padding(horizontal = 4.dp, vertical = 8.dp))
            }
            else -> {
                item("h") { Overline(stringResource(Res.string.studio_skills_title), Modifier.padding(start = 4.dp, top = 6.dp)) }
                if (d.skills.size > 5) item("search") {
                    BrainSearchField(query, { query = it }, stringResource(Res.string.studio_skills_search, d.skills.size))
                }
                val shown = d.skills.filter { it.matches(query) }
                if (shown.isEmpty()) item("none") {
                    Text(stringResource(Res.string.studio_skills_no_match), style = BrainType.bodySmall, color = c.t2,
                        modifier = Modifier.padding(horizontal = 4.dp, vertical = 8.dp))
                }
                val seenCols = mutableSetOf<String>()      // one header per collection (unique keys)
                shown.forEach { s ->
                    val col = s.collection
                    if (col != null && query.isBlank() && seenCols.add(col)) item("c-" + col) {
                        val all = d.skills.filter { it.collection == col }
                        Column(Modifier.padding(start = 4.dp, top = 10.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                            Overline(stringResource(Res.string.studio_skills_collection, col.substringAfter("github.com/")))
                            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                                Text(stringResource(Res.string.studio_skills_collection_count, all.count { it.enabled }, all.size),
                                    style = BrainType.meta, color = c.t3, modifier = Modifier.weight(1f))
                                BrainChip(stringResource(Res.string.studio_skills_all_on), selected = false,
                                    onClick = { if (!busy) changeCollection(col, true) })
                                BrainChip(stringResource(Res.string.studio_skills_all_off), selected = false,
                                    onClick = { if (!busy) changeCollection(col, false) })
                            }
                        }
                    }
                    item("s-" + s.id) {
                        val shape = RoundedCornerShape(Radii.tile)
                        Column(
                            Modifier.fillMaxWidth().clip(shape).background(c.s1).border(1.dp, c.line, shape).padding(horizontal = 16.dp, vertical = 14.dp),
                            verticalArrangement = Arrangement.spacedBy(10.dp),
                        ) {
                            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                                Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                                    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                        Text(s.name, style = BrainType.cardTitle, color = c.t1, modifier = Modifier.weight(1f, fill = false))
                                        KindTag(s.origin)
                                        // SPEC §159: a procedure ERI learned (read, edit and undo on the web)
                                        if (s.learned != null) KindTag(stringResource(Res.string.studio_skills_learned))
                                    }
                                    if (s.description.isNotBlank()) Text(s.description, style = BrainType.meta, color = c.t3, maxLines = 3)
                                }
                                BrainSwitch(checked = s.enabled, enabled = !busy, onCheckedChange = { change(s.id, enabled = it) })
                            }
                            if (s.enabled) Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                                val fits = s.chars <= d.limits.always
                                BrainChip(stringResource(Res.string.studio_skills_always), selected = s.mode == SkillEntry.MODE_ALWAYS,
                                    onClick = { if (!busy && fits) change(s.id, mode = SkillEntry.MODE_ALWAYS) })
                                BrainChip(stringResource(Res.string.studio_skills_on_request), selected = s.mode == SkillEntry.MODE_ON_REQUEST,
                                    onClick = { if (!busy) change(s.id, mode = SkillEntry.MODE_ON_REQUEST) })
                                BrainChip(stringResource(Res.string.studio_skills_catalog), selected = s.mode == SkillEntry.MODE_CATALOG,
                                    onClick = { if (!busy) change(s.id, mode = SkillEntry.MODE_CATALOG) })
                            }
                        }
                    }
                }
                error?.let { e -> item("err") { Text(e, style = BrainType.meta, color = c.rose, modifier = Modifier.padding(horizontal = 4.dp)) } }
            }
        }
    }
}
