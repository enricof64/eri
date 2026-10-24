package io.github.enricof64.eri.ui.profile

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.AutoAwesome
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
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
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.container
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.net.SkillsApi
import io.github.enricof64.eri.shared.skills.CatalogSkill
import io.github.enricof64.eri.shared.skills.SkillEntry
import io.github.enricof64.eri.shared.skills.SkillsCatalog
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.Space
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.launch
import java.util.Locale

private const val FIRST_ROWS = 8

/**
 * Profili → «Skill di ERI» (SPEC brain-assist §42, §42.11): the catalog of the
 * active profile's skills — installed ones and the install's hub — for ERI
 * (chat) or ERI Code. One switch per skill turns it on for the side shown
 * (a hub skill is installed in the same tap); when on, its mode and «also in
 * the other side». Writing and importing from a URL stay on the web (Studio
 * → Skill). Hidden when the server has no skills (404) or the profile is a
 * shared account (403).
 */
@Composable
fun SkillsSettingsCard(activeProfileId: String?) {
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    var side by remember { mutableStateOf(SkillEntry.TARGET_CHAT) }
    var data by remember(activeProfileId) { mutableStateOf<SkillsCatalog?>(null) }
    var hidden by remember(activeProfileId) { mutableStateOf(false) }
    var error by remember(activeProfileId) { mutableStateOf<String?>(null) }
    var busy by remember { mutableStateOf(false) }
    var reload by remember { mutableIntStateOf(0) }
    var showAll by remember(side) { mutableStateOf(false) }
    val lang = remember { Locale.getDefault().language.ifBlank { null } }

    suspend fun api(): SkillsApi? {
        val st = ctx.container.profiles.state.value
        val p = st.profiles.firstOrNull { it.id == activeProfileId } ?: return null
        val token = ctx.container.profiles.token(p.id) ?: return null
        return SkillsApi(p.serverUrl, token, ctx.container.http)
    }

    LaunchedEffect(activeProfileId, side, reload) {
        if (activeProfileId == null) return@LaunchedEffect
        try {
            data = api()?.catalog(side, lang); error = null
        } catch (e: CancellationException) {
            throw e
        } catch (e: BrainApiException) {
            if (e.status == 403 || (e.status == 404 && data == null && e.code == "http_404")) hidden = true
            else error = "Catalogo non disponibile: ${e.message}"
        } catch (e: Exception) {
            error = e.message ?: "errore"
        }
    }

    fun act(block: suspend (SkillsApi) -> Unit) {
        busy = true
        scope.launch {
            try {
                val a = api() ?: return@launch
                block(a)
                data = a.catalog(side, lang); error = null
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                error = e.message ?: "errore"
            } finally {
                busy = false
            }
        }
    }

    fun toggle(s: CatalogSkill, on: Boolean) = act { a ->
        when {
            s.id != null -> a.setState(s.id!!, enabled = on, where = side)
            on && s.hubId != null -> a.install(s.hubId!!, where = side, lang = lang)
            else -> Unit
        }
    }

    if (hidden || activeProfileId == null) return
    Surface(
        color = MaterialTheme.colorScheme.surfaceContainer, shape = MaterialTheme.shapes.large,
        modifier = Modifier.fillMaxWidth().padding(horizontal = Space.lg),
    ) {
        Column(Modifier.padding(Space.lg)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Icon(Icons.Rounded.AutoAwesome, null, tint = BrainTheme.colors.t2, modifier = Modifier.size(28.dp))
                Spacer(Modifier.width(Space.lg))
                Column(Modifier.weight(1f)) {
                    Text("Skill di ERI", style = MaterialTheme.typography.titleSmall)
                    Text(
                        "Accendi le skill che vuoi, per ERI o per ERI Code.",
                        style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
            }
            Spacer(Modifier.height(Space.md))
            Row(horizontalArrangement = Arrangement.spacedBy(Space.sm)) {
                FilterChip(
                    selected = side == SkillEntry.TARGET_CHAT, onClick = { side = SkillEntry.TARGET_CHAT },
                    label = { Text("ERI") },
                )
                FilterChip(
                    selected = side == SkillEntry.TARGET_CODE, onClick = { side = SkillEntry.TARGET_CODE },
                    label = { Text("ERI Code") },
                )
            }
            val d = data
            if (d == null) {
                if (error == null) {
                    Spacer(Modifier.height(Space.sm))
                    Text("Carico…", style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant)
                }
            } else {
                val list = d.skills
                if (list.isEmpty()) {
                    Spacer(Modifier.height(Space.md))
                    Text(emptyHint(d), style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant)
                } else if (d.hub.error != null) {
                    Spacer(Modifier.height(Space.sm))
                    Text("Catalogo online non raggiungibile ora: vedi solo le skill installate.",
                        style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                }
                // the ones already on first: what is active is what matters
                val sorted = list.sortedByDescending { it.activeFor(side) }
                val shown = if (showAll) sorted else sorted.take(FIRST_ROWS)
                shown.forEach { s -> SkillRow(s, side, busy, ::toggle, ::act) }
                if (!showAll && sorted.size > FIRST_ROWS) {
                    TextButton(onClick = { showAll = true }) { Text("Mostra tutte (${sorted.size})") }
                }
            }
            error?.let {
                Spacer(Modifier.height(Space.sm))
                Text(it, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.error)
                TextButton(onClick = { error = null; reload++ }) { Text("Riprova") }
            }
        }
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun SkillRow(
    s: CatalogSkill, side: String, busy: Boolean,
    toggle: (CatalogSkill, Boolean) -> Unit, act: (suspend (SkillsApi) -> Unit) -> Unit,
) {
    val on = s.activeFor(side)
    Spacer(Modifier.height(Space.md))
    Row(verticalAlignment = Alignment.CenterVertically) {
        Column(Modifier.weight(1f)) {
            Text(s.name, style = MaterialTheme.typography.bodyMedium)
            if (s.description.isNotBlank()) {
                Text(s.description, style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 1, overflow = TextOverflow.Ellipsis)
            }
            if (!s.installed) {
                Text("Da installare", style = MaterialTheme.typography.labelSmall, color = BrainTheme.colors.t2)
            }
        }
        Spacer(Modifier.width(Space.md))
        Switch(checked = on, enabled = !busy, onCheckedChange = { toggle(s, it) })
    }
    val id = s.id
    if (on && id != null) {
        val other = if (side == SkillEntry.TARGET_CHAT) SkillEntry.TARGET_CODE else SkillEntry.TARGET_CHAT
        val both = s.target == SkillEntry.TARGET_BOTH
        FlowRow(horizontalArrangement = Arrangement.spacedBy(Space.sm)) {
            FilterChip(
                selected = s.mode == SkillEntry.MODE_ALWAYS, enabled = !busy && (s.chars ?: 0) <= ALWAYS_MAX,
                onClick = { act { it.setState(id, mode = SkillEntry.MODE_ALWAYS) } },
                label = { Text("Sempre attiva") },
            )
            FilterChip(
                selected = s.mode == SkillEntry.MODE_ON_REQUEST, enabled = !busy,
                onClick = { act { it.setState(id, mode = SkillEntry.MODE_ON_REQUEST) } },
                label = { Text("Su richiesta") },
            )
            FilterChip(
                selected = s.mode == SkillEntry.MODE_CATALOG, enabled = !busy,
                onClick = { act { it.setState(id, mode = SkillEntry.MODE_CATALOG) } },
                label = { Text("Solo se la nomino") },
            )
            FilterChip(
                selected = both, enabled = !busy,
                onClick = { act { it.setState(id, target = if (both) side else SkillEntry.TARGET_BOTH) } },
                label = { Text(if (other == SkillEntry.TARGET_CODE) "Anche in ERI Code" else "Anche in ERI") },
            )
        }
    }
}

/** The server's default cap for an always-on skill (the server refuses longer ones anyway). */
private const val ALWAYS_MAX = 6000

private fun emptyHint(d: SkillsCatalog): String = when {
    !d.hub.configured -> "Nessuna skill qui. Si aggiungono dal web: Chat → Studio → Skill → Importa."
    d.hub.error != null -> "Catalogo non raggiungibile ora. Riprova tra poco."
    else -> "Nessuna skill per questa parte. Altre si importano dal web: Chat → Studio → Skill."
}
