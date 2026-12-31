// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.ui.prefs

import io.github.enricof64.eri.ui.theme.BrainTheme
import android.app.TimePickerDialog
import android.content.Context
import android.content.Intent
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.AutoAwesome
import androidx.compose.material.icons.rounded.Key
import androidx.compose.material.icons.rounded.NotificationsActive
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import org.jetbrains.compose.resources.stringResource
import androidx.core.net.toUri
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.enricof64.eri.core.onboarding.generated.resources.*
import io.github.enricof64.eri.shared.model.IntegrationsUi
import io.github.enricof64.eri.shared.net.PersonPrefsApi
import io.github.enricof64.eri.shared.prefs.LinkedApp
import io.github.enricof64.eri.shared.prefs.MemoryAccessView
import io.github.enricof64.eri.shared.prefs.NotifyPrefsView
import io.github.enricof64.eri.shared.prefs.PaidModelRow
import io.github.enricof64.eri.shared.prefs.PrefsPatch
import io.github.enricof64.eri.shared.prefs.ProactiveEvent
import io.github.enricof64.eri.shared.prefs.ProactivePrefsView
import io.github.enricof64.eri.shared.prefs.hhmm
import io.github.enricof64.eri.shared.profile.Profile
import io.github.enricof64.eri.shared.profile.ProfileStore
import io.github.enricof64.eri.ui.components.BrainSegmented
import io.github.enricof64.eri.ui.components.SectionCard
import io.github.enricof64.eri.ui.theme.Space
import io.ktor.client.HttpClient
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonObject

// SPEC brain-assist §188.1, §188.3: the cards every app shows over the same server API
// as the web's Impostazioni. Edits go to the server; the last answer stays on the phone
// (ServerPrefsDoc) so the cards work offline. What is complex to edit on a phone opens
// the web page («Modifica sul web»).

/** The active profile and an API for it (null without a profile or a token). */
private class Active(val profile: Profile, val api: PersonPrefsApi)

@Composable
private fun rememberActive(profiles: ProfileStore, http: HttpClient): Active? {
    val st by profiles.state.collectAsStateWithLifecycle()
    val p = st.active ?: return null
    var token by remember(p.id) { mutableStateOf<String?>(null) }
    LaunchedEffect(p.id) { token = profiles.token(p.id) }
    val t = token ?: return null
    return remember(p.id, p.serverUrl, t) { Active(p, PersonPrefsApi(p.serverUrl, t, http)) }
}

@Composable
private fun rememberDoc(a: Active, name: String, load: suspend PersonPrefsApi.() -> JsonObject,
                        save: suspend PersonPrefsApi.(JsonObject) -> JsonObject): ServerPrefsDoc {
    val ctx = LocalContext.current
    val doc = remember(a.profile.id, name) { ServerPrefsDoc(ctx, a.profile.id, name, { a.api.load() }, { a.api.save(it) }) }
    LaunchedEffect(doc) { doc.refresh() }
    return doc
}

@Composable
private fun rememberWebBase(a: Active): String? {
    var base by remember(a.profile.id) { mutableStateOf<String?>(null) }
    LaunchedEffect(a.profile.id) { base = a.api.webBase() }
    return base
}

private fun Context.openWeb(url: String?) {
    if (url == null || !url.startsWith("https://")) return
    runCatching {
        startActivity(Intent(Intent.ACTION_VIEW, url.toUri()).addCategory(Intent.CATEGORY_BROWSABLE)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
    }
}

@Composable
private fun WebLink(webBase: String?, section: String, label: String = stringResource(Res.string.pp_edit_on_web)) {
    val ctx = LocalContext.current
    val url = IntegrationsUi.link(webBase, IntegrationsUi.settingsPath(section)) ?: return
    TextButton(onClick = { ctx.openWeb(url) }) { Text(label) }
}

@Composable
private fun Muted(text: String) =
    Text(text, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)

@Composable
private fun ToggleRow(title: String, checked: Boolean, subtitle: String? = null, enabled: Boolean = true, onChange: (Boolean) -> Unit) {
    Row(verticalAlignment = Alignment.CenterVertically) {
        Column(Modifier.weight(1f)) {
            Text(title, style = MaterialTheme.typography.bodyLarge)
            subtitle?.let { Muted(it) }
        }
        Switch(checked = checked, onCheckedChange = onChange, enabled = enabled)
    }
}

@Composable
private fun TimeRow(title: String, value: String, enabled: Boolean = true, onPick: (String) -> Unit) {
    val ctx = LocalContext.current
    Row(
        Modifier.fillMaxWidth().clickable(enabled = enabled) {
            val (h, m) = value.split(':').map { it.toIntOrNull() ?: 0 }.let { (it.getOrNull(0) ?: 0) to (it.getOrNull(1) ?: 0) }
            TimePickerDialog(ctx, { _, hh, mm -> onPick(hhmm(hh, mm)) }, h, m, true).show()
        }.padding(vertical = Space.xs),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Text(title, style = MaterialTheme.typography.bodyLarge, modifier = Modifier.weight(1f))
        Text(value, style = MaterialTheme.typography.titleSmall, color = MaterialTheme.colorScheme.primary)
    }
}

@Composable
private fun DocStatus(st: DocState) {
    when {
        st.view == null && st.loading -> Muted(stringResource(Res.string.pp_loading))
        st.view == null && st.offline -> Muted(stringResource(Res.string.pp_offline_empty))
        st.offline && st.pending -> Muted(stringResource(Res.string.pp_offline_pending))
        st.offline -> Muted(stringResource(Res.string.pp_offline_copy))
    }
    st.error?.let { Muted(stringResource(Res.string.pp_error, it)) }
}

// ── «Canali delle notifiche» (/v1/app/notify/prefs) ─────────────────────────

@Composable
fun NotifyPrefsCard(profiles: ProfileStore, http: HttpClient, modifier: Modifier = Modifier) {
    val a = rememberActive(profiles, http) ?: return
    val doc = rememberDoc(a, "notify", { notifyPrefs() }, { putNotifyPrefs(it) })
    val st by doc.state.collectAsStateWithLifecycle()
    val scope = rememberCoroutineScope()
    val v = st.view?.let(NotifyPrefsView::parse)
    SectionCard(title = stringResource(Res.string.pp_notify_title), icon = Icons.Rounded.NotificationsActive,
        accent = BrainTheme.colors.aqua, modifier = modifier) {
        Column(verticalArrangement = Arrangement.spacedBy(Space.sm)) {
            DocStatus(st)
            if (v != null) {
                Muted(stringResource(Res.string.pp_notify_body))
                val labels = v.channels.map { channelLabel(it) }
                v.categories.forEach { (cat, ch) ->
                    Text(categoryLabel(cat), style = MaterialTheme.typography.bodyLarge)
                    BrainSegmented(labels, v.channels.indexOf(ch).coerceAtLeast(0), onSelect = { i ->
                        scope.launch { doc.change(NotifyPrefsView.channelPatch(cat, v.channels[i])) }
                    })
                }
                if (!v.whatsappAvailable) Muted(stringResource(Res.string.pp_notify_no_whatsapp))
                ToggleRow(stringResource(Res.string.pp_notify_briefing), v.briefingEnabled) { on ->
                    scope.launch { doc.change(PrefsPatch.field("briefing_enabled", on)) }
                }
                TimeRow(stringResource(Res.string.pp_notify_briefing_time), v.briefingTime, enabled = v.briefingEnabled) { t ->
                    scope.launch { doc.change(PrefsPatch.field("briefing_time", t)) }
                }
                val apps = listOf("brain" to "ERI Brain", "chat" to "ERI Chat", "notes" to "ERI Note", "tasks" to "ERI Task") // i18n-ok: product names
                    .mapNotNull { (k, n) -> v.pushApps[k]?.takeIf { it > 0 }?.let { "$n $it" } }
                Muted(if (apps.isEmpty()) stringResource(Res.string.pp_notify_no_devices)
                    else stringResource(Res.string.pp_notify_devices, apps.joinToString(" · ")))
            }
        }
    }
}

@Composable
private fun channelLabel(ch: String) = when (ch) {
    "whatsapp" -> stringResource(Res.string.pp_channel_whatsapp)
    "both" -> stringResource(Res.string.pp_channel_both)
    else -> stringResource(Res.string.pp_channel_push)
}

@Composable
private fun categoryLabel(cat: String) = when (cat) {
    "briefing" -> stringResource(Res.string.pp_cat_briefing)
    "reminder" -> stringResource(Res.string.pp_cat_reminder)
    "alert" -> stringResource(Res.string.pp_cat_alert)
    "message" -> stringResource(Res.string.pp_cat_message)
    "job" -> stringResource(Res.string.pp_cat_job)
    "approval" -> stringResource(Res.string.pp_cat_approval)
    else -> cat
}

// ── «ERI proattivo» (/v1/proactive/prefs, /events) ──────────────────────────

@Composable
fun ProactivePrefsCard(profiles: ProfileStore, http: HttpClient, modifier: Modifier = Modifier) {
    val a = rememberActive(profiles, http) ?: return
    val doc = rememberDoc(a, "proactive", { proactivePrefs() }, { putProactivePrefs(it) })
    val events = rememberDoc(a, "proactive_events", { proactiveEvents() }, { proactiveEvents() })
    val st by doc.state.collectAsStateWithLifecycle()
    val ev by events.state.collectAsStateWithLifecycle()
    val web = rememberWebBase(a)
    val scope = rememberCoroutineScope()
    var actionError by remember { mutableStateOf<String?>(null) }
    val v = st.view?.let(ProactivePrefsView::parse)
    SectionCard(title = stringResource(Res.string.pp_proactive_title), icon = Icons.Rounded.AutoAwesome,
        accent = BrainTheme.colors.lilac, modifier = modifier) {
        Column(verticalArrangement = Arrangement.spacedBy(Space.sm)) {
            DocStatus(st)
            if (v != null) {
                if (!v.serverEnabled) Muted(stringResource(Res.string.pp_proactive_server_off))
                ToggleRow(stringResource(Res.string.pp_proactive_enabled), v.enabled, stringResource(Res.string.pp_proactive_body)) { on ->
                    scope.launch { doc.change(PrefsPatch.field("enabled", on)) }
                }
                v.sources.forEach { (s, on) ->
                    ToggleRow(sourceLabel(s), on, enabled = v.enabled) { want ->
                        scope.launch { doc.change(ProactivePrefsView.source(s, want)) }
                    }
                }
                ToggleRow(stringResource(Res.string.pp_proactive_digest), v.digestEnabled, enabled = v.enabled) { on ->
                    scope.launch { doc.change(PrefsPatch.field("digest_enabled", on)) }
                }
                TimeRow(stringResource(Res.string.pp_proactive_digest_time), v.digestTime, enabled = v.enabled && v.digestEnabled) { t ->
                    scope.launch { doc.change(PrefsPatch.field("digest_time", t)) }
                }
                TimeRow(stringResource(Res.string.pp_proactive_quiet_start), v.quietStart, enabled = v.enabled) { t ->
                    scope.launch { doc.change(PrefsPatch.field("quiet_start", t)) }
                }
                TimeRow(stringResource(Res.string.pp_proactive_quiet_end), v.quietEnd, enabled = v.enabled) { t ->
                    scope.launch { doc.change(PrefsPatch.field("quiet_end", t)) }
                }
                Muted(stringResource(Res.string.pp_proactive_web_only, v.budgetHour, v.budgetDay,
                    v.listSizes["vip_senders"] ?: 0, v.listSizes["deny_senders"] ?: 0, v.listSizes["important_keywords"] ?: 0))
                WebLink(web, "proattivo")
            }
            // «Cosa ha fatto ERI oggi»
            val rows = ev.view?.let(ProactiveEvent::parseDay).orEmpty()
            Text(stringResource(Res.string.pp_proactive_today), style = MaterialTheme.typography.titleSmall)
            if (ev.view != null && rows.isEmpty()) Muted(stringResource(Res.string.pp_proactive_today_none))
            rows.take(20).forEach { e ->
                Column {
                    Text(e.title.ifBlank { sourceLabel(e.source) }, style = MaterialTheme.typography.bodyMedium)
                    Muted(listOfNotNull(sourceLabel(e.source), statusLabel(e.status),
                        e.count.takeIf { it > 1 }?.let { "×$it" }, e.actionSummary.ifBlank { null }).joinToString(" · "))
                    if (e.pending) Row {
                        if (e.acceptHere) TextButton(onClick = {
                            scope.launch {
                                actionError = runCatching { a.api.acceptProposal(e.id) }.exceptionOrNull()?.takeIf { it !is CancellationException }?.short()
                                events.refresh()
                            }
                        }) { Text(stringResource(Res.string.pp_proactive_accept)) }
                        else WebLink(web, "proattivo", stringResource(Res.string.pp_proactive_review_web))
                        TextButton(onClick = {
                            scope.launch {
                                actionError = runCatching { a.api.dismissProposal(e.id) }.exceptionOrNull()?.takeIf { it !is CancellationException }?.short()
                                events.refresh()
                            }
                        }) { Text(stringResource(Res.string.pp_proactive_dismiss)) }
                    }
                }
            }
            actionError?.let { Muted(stringResource(Res.string.pp_error, it)) }
        }
    }
}

@Composable
private fun sourceLabel(s: String) = when (s) {
    "infra" -> stringResource(Res.string.pp_source_infra)
    "mail" -> stringResource(Res.string.pp_source_mail)
    "documents" -> stringResource(Res.string.pp_source_documents)
    "calendar" -> stringResource(Res.string.pp_source_calendar)
    else -> s
}

@Composable
private fun statusLabel(s: String): String? = when (s) {
    "notified" -> stringResource(Res.string.pp_status_notified)
    "digest" -> stringResource(Res.string.pp_status_digest)
    "dropped", "ignored" -> stringResource(Res.string.pp_status_dropped)
    "" -> null
    else -> s
}

// ── «I miei modelli», «Accessi alle memorie», «Spazi», «Collega l'app» ──────

/**
 * The account pages of the web in the apps (§188.3): the models can be switched on and
 * off here; memory access, spaces (when [showSpaces]: ERI Brain has its own Spazi page)
 * and the linked phones are shown, and edited on the web.
 */
@Composable
fun AccountPagesCard(profiles: ProfileStore, http: HttpClient, modifier: Modifier = Modifier, showSpaces: Boolean = true) {
    val a = rememberActive(profiles, http) ?: return
    val web = rememberWebBase(a)
    val models = rememberDoc(a, "paid_models", { paidModels() }, { paidModels() })
    val access = rememberDoc(a, "memory_access", { memoryAccess() }, { memoryAccess() })
    val linked = rememberDoc(a, "linked_apps", { linkedApps() }, { linkedApps() })
    val spaces = if (showSpaces) rememberDoc(a, "spaces", { spaces() }, { spaces() }) else null
    val scope = rememberCoroutineScope()
    var toggleError by remember { mutableStateOf<String?>(null) }
    SectionCard(title = stringResource(Res.string.pp_account_title), icon = Icons.Rounded.Key,
        accent = BrainTheme.colors.amber, modifier = modifier) {
        Column(verticalArrangement = Arrangement.spacedBy(Space.sm)) {
            // I miei modelli
            val ms by models.state.collectAsStateWithLifecycle()
            Text(stringResource(Res.string.pp_models_title), style = MaterialTheme.typography.titleSmall)
            val rows = ms.view?.let(PaidModelRow::parse)
            when {
                ms.view == null && (ms.error != null) -> Muted(stringResource(Res.string.pp_models_unavailable))
                rows == null -> DocStatus(ms)
                rows.isEmpty() -> Muted(stringResource(Res.string.pp_models_none))
                else -> rows.forEach { m ->
                    ToggleRow(m.label, m.enabled, listOfNotNull(m.provider.ifBlank { null },
                        m.error.ifBlank { null }?.let { stringResource(Res.string.pp_models_error, it) }).joinToString(" · ").ifBlank { null }) { on ->
                        scope.launch {
                            toggleError = try {
                                a.api.setPaidModelEnabled(m.id, on); null
                            } catch (e: CancellationException) {
                                throw e
                            } catch (e: Exception) {
                                e.short()
                            }
                            models.refresh()
                        }
                    }
                }
            }
            toggleError?.let { Muted(stringResource(Res.string.pp_error, it)) }
            WebLink(web, "mymodels", stringResource(Res.string.pp_models_web))

            // Accessi alle memorie
            val acs by access.state.collectAsStateWithLifecycle()
            Text(stringResource(Res.string.pp_access_title), style = MaterialTheme.typography.titleSmall)
            val av = acs.view?.let(MemoryAccessView::parse)
            if (av == null) DocStatus(acs) else {
                if (av.isAdmin) Muted(stringResource(Res.string.pp_access_admin))
                av.mine.forEach { (scopeName, readers) ->
                    Muted(if (readers.isEmpty()) stringResource(Res.string.pp_access_only_you, scopeName)
                        else stringResource(Res.string.pp_access_readers, scopeName, readers.joinToString(", ")))
                }
                if (av.canRead.isNotEmpty()) Muted(stringResource(Res.string.pp_access_can_read,
                    av.canRead.joinToString(", ") { it.first }))
            }
            WebLink(web, "memaccess")

            // Spazi
            if (spaces != null) {
                val sps by spaces.state.collectAsStateWithLifecycle()
                Text(stringResource(Res.string.pp_spaces_title), style = MaterialTheme.typography.titleSmall)
                val list = sps.view?.let { spaceRows(it) }
                if (list == null) DocStatus(sps)
                else if (list.isEmpty()) Muted(stringResource(Res.string.pp_spaces_none))
                else list.forEach { (name, role) -> Muted(if (role.isBlank()) name else "$name · ${roleLabel(role)}") }
                WebLink(web, "spazi")
            }

            // Collega l'app
            val ls by linked.state.collectAsStateWithLifecycle()
            Text(stringResource(Res.string.pp_linked_title), style = MaterialTheme.typography.titleSmall)
            val apps = ls.view?.let(LinkedApp::parse)
            if (apps == null) DocStatus(ls)
            else if (apps.isEmpty()) Muted(stringResource(Res.string.pp_linked_none))
            else apps.forEach { x ->
                Muted(x.expiresAt?.let { stringResource(Res.string.pp_linked_row_expiry, x.device, it) } ?: x.device)
            }
            Muted(stringResource(Res.string.pp_linked_body))
            WebLink(web, "app", stringResource(Res.string.pp_linked_web))
        }
    }
}

/** `GET /v1/app/spaces`: the work spaces (name, role); the personal space is not listed. */
internal fun spaceRows(d: JsonObject): List<Pair<String, String>> =
    (d["spaces"] as? kotlinx.serialization.json.JsonArray).orEmpty().mapNotNull { it as? JsonObject }
        .filter { (it["kind"] as? kotlinx.serialization.json.JsonPrimitive)?.content != "personal" }
        .map { s ->
            fun f(k: String) = (s[k] as? kotlinx.serialization.json.JsonPrimitive)?.takeIf { it.isString }?.content.orEmpty()
            f("name").ifBlank { f("id") } to f("role")
        }

@Composable
private fun roleLabel(role: String) = when (role) {
    "owner" -> stringResource(Res.string.pp_role_owner)
    "admin" -> stringResource(Res.string.pp_role_admin)
    "member" -> stringResource(Res.string.pp_role_member)
    "viewer", "guest" -> stringResource(Res.string.pp_role_guest)
    else -> role
}
