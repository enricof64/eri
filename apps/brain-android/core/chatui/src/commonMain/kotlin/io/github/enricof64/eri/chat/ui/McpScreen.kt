// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.ui

import io.github.enricof64.eri.ui.theme.Radii
import io.github.enricof64.eri.ui.theme.BrainFontSize
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.rounded.Add
import androidx.compose.material.icons.rounded.Delete
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material.icons.rounded.Warning
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.FilterChip
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Switch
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
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chat.automation.McpServerForm
import io.github.enricof64.eri.chat.automation.McpState
import io.github.enricof64.eri.chat.automation.McpViewModel
import io.github.enricof64.eri.chatui.resources.cancel
import io.github.enricof64.eri.chatui.resources.catalog_configured_plain
import io.github.enricof64.eri.chatui.resources.catalog_configured_web
import io.github.enricof64.eri.chatui.resources.catalog_integrated
import io.github.enricof64.eri.chatui.resources.delete
import io.github.enricof64.eri.chatui.resources.error_not_found
import io.github.enricof64.eri.chatui.resources.mcp_add
import io.github.enricof64.eri.chatui.resources.mcp_auth_header
import io.github.enricof64.eri.chatui.resources.mcp_base_url
import io.github.enricof64.eri.chatui.resources.mcp_change_secret
import io.github.enricof64.eri.chatui.resources.mcp_delete
import io.github.enricof64.eri.chatui.resources.mcp_delete_text
import io.github.enricof64.eri.chatui.resources.mcp_detail_meta
import io.github.enricof64.eri.chatui.resources.mcp_disabled
import io.github.enricof64.eri.chatui.resources.mcp_empty
import io.github.enricof64.eri.chatui.resources.mcp_enabled
import io.github.enricof64.eri.chatui.resources.mcp_intro
import io.github.enricof64.eri.chatui.resources.mcp_last_error
import io.github.enricof64.eri.chatui.resources.mcp_last_ok
import io.github.enricof64.eri.chatui.resources.mcp_name
import io.github.enricof64.eri.chatui.resources.mcp_no_approvals
import io.github.enricof64.eri.chatui.resources.mcp_no_encryption
import io.github.enricof64.eri.chatui.resources.mcp_no_secret
import io.github.enricof64.eri.chatui.resources.mcp_offer_to_eri
import io.github.enricof64.eri.chatui.resources.mcp_offer_to_eri_hint
import io.github.enricof64.eri.chatui.resources.mcp_openapi_hint
import io.github.enricof64.eri.chatui.resources.mcp_read_only
import io.github.enricof64.eri.chatui.resources.mcp_reason_allowlist
import io.github.enricof64.eri.chatui.resources.mcp_reason_approvals
import io.github.enricof64.eri.chatui.resources.mcp_reason_denied
import io.github.enricof64.eri.chatui.resources.mcp_reason_disabled
import io.github.enricof64.eri.chatui.resources.mcp_refresh_tools
import io.github.enricof64.eri.chatui.resources.mcp_retry
import io.github.enricof64.eri.chatui.resources.mcp_risk_read
import io.github.enricof64.eri.chatui.resources.mcp_risk_write
import io.github.enricof64.eri.chatui.resources.mcp_secret
import io.github.enricof64.eri.chatui.resources.mcp_secret_empty_removes
import io.github.enricof64.eri.chatui.resources.mcp_secret_hint
import io.github.enricof64.eri.chatui.resources.mcp_secret_set
import io.github.enricof64.eri.chatui.resources.mcp_shared
import io.github.enricof64.eri.chatui.resources.mcp_spec_url
import io.github.enricof64.eri.chatui.resources.mcp_spec_url_hint
import io.github.enricof64.eri.chatui.resources.mcp_test
import io.github.enricof64.eri.chatui.resources.mcp_test_failed
import io.github.enricof64.eri.chatui.resources.mcp_test_ok
import io.github.enricof64.eri.chatui.resources.mcp_title
import io.github.enricof64.eri.chatui.resources.mcp_tool_needs_approval
import io.github.enricof64.eri.chatui.resources.mcp_tools
import io.github.enricof64.eri.chatui.resources.mcp_tools_count
import io.github.enricof64.eri.chatui.resources.mcp_transport
import io.github.enricof64.eri.chatui.resources.mcp_transport_auto
import io.github.enricof64.eri.chatui.resources.mcp_transport_http
import io.github.enricof64.eri.chatui.resources.mcp_transport_sse
import io.github.enricof64.eri.chatui.resources.mcp_trusted
import io.github.enricof64.eri.chatui.resources.mcp_trusted_hint
import io.github.enricof64.eri.chatui.resources.mcp_type
import io.github.enricof64.eri.chatui.resources.mcp_type_mcp
import io.github.enricof64.eri.chatui.resources.mcp_type_openapi
import io.github.enricof64.eri.chatui.resources.mcp_url
import io.github.enricof64.eri.chatui.resources.save
import io.github.enricof64.eri.chatui.resources.studio_src_add
import io.github.enricof64.eri.chatui.resources.studio_src_added
import io.github.enricof64.eri.chatui.resources.studio_src_agents_only
import io.github.enricof64.eri.chatui.resources.studio_src_connected
import io.github.enricof64.eri.chatui.resources.studio_src_fixed_url
import io.github.enricof64.eri.chatui.resources.studio_src_group_custom
import io.github.enricof64.eri.chatui.resources.studio_src_group_eri
import io.github.enricof64.eri.chatui.resources.studio_src_group_home
import io.github.enricof64.eri.chatui.resources.studio_src_group_remote
import io.github.enricof64.eri.chatui.resources.studio_src_lead
import io.github.enricof64.eri.chatui.resources.studio_src_make_agent
import io.github.enricof64.eri.chatui.resources.studio_src_missing
import io.github.enricof64.eri.chatui.resources.studio_src_name_hint
import io.github.enricof64.eri.chatui.resources.studio_src_offer_hint
import io.github.enricof64.eri.chatui.resources.studio_src_offered
import io.github.enricof64.eri.chatui.resources.studio_src_saved
import io.github.enricof64.eri.chatui.resources.studio_src_secret_note
import io.github.enricof64.eri.chatui.resources.studio_src_state_error
import io.github.enricof64.eri.chatui.resources.studio_src_state_no_tools
import io.github.enricof64.eri.chatui.resources.studio_src_state_off
import io.github.enricof64.eri.chatui.resources.studio_src_state_ok
import io.github.enricof64.eri.chatui.resources.studio_src_state_pending
import io.github.enricof64.eri.chatui.resources.studio_src_test_discover
import io.github.enricof64.eri.chatui.resources.studio_src_used_by_list
import io.github.enricof64.eri.chatui.resources.studio_src_used_by
import io.github.enricof64.eri.chatui.resources.Res
import io.github.enricof64.eri.chatui.relativeAge
import org.jetbrains.compose.resources.pluralStringResource
import org.jetbrains.compose.resources.stringResource
import androidx.compose.runtime.collectAsState
import androidx.compose.ui.platform.LocalUriHandler
import io.github.enricof64.eri.shared.automation.McpProbe
import io.github.enricof64.eri.shared.automation.McpServer
import io.github.enricof64.eri.shared.automation.McpTool
import io.github.enricof64.eri.shared.automation.McpToolSetting
import io.github.enricof64.eri.shared.automation.McpServerType
import io.github.enricof64.eri.shared.automation.McpTransport
import io.github.enricof64.eri.ui.theme.Space
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.ui.draw.clip
import androidx.compose.ui.unit.sp
import androidx.compose.material.icons.rounded.Home
import androidx.compose.material.icons.rounded.AccountTree
import androidx.compose.material.icons.rounded.FolderOpen
import androidx.compose.material.icons.rounded.Code
import androidx.compose.material.icons.automirrored.rounded.MenuBook
import androidx.compose.material.icons.rounded.Restaurant
import androidx.compose.material.icons.automirrored.rounded.TrendingUp
import androidx.compose.material.icons.rounded.Favorite
import androidx.compose.material.icons.rounded.Movie
import androidx.compose.material.icons.rounded.Style
import androidx.compose.material.icons.rounded.Api
import androidx.compose.material.icons.rounded.Extension
import io.github.enricof64.eri.chat.studio.SourceState
import io.github.enricof64.eri.chat.studio.Studio
import io.github.enricof64.eri.shared.automation.McpFieldKind
import io.github.enricof64.eri.shared.automation.McpTemplate
import io.github.enricof64.eri.shared.history.ChatAgent
import androidx.compose.material.icons.rounded.SmartToy

private sealed interface McpPage {
    data object List : McpPage
    /** The manual form; [type] preset by an «any MCP / any OpenAPI» template. */
    data class Add(val type: String = McpServerType.MCP) : McpPage
    data class Template(val id: String) : McpPage
    data class Detail(val id: String) : McpPage
}

/** A full-screen page (redesign v1): ←, the action(s), the large title and an optional subtitle. */
@Composable
fun AutomationScaffold(
    title: String,
    onBack: () -> Unit,
    modifier: Modifier = Modifier,
    subtitle: String? = null,
    actions: @Composable () -> Unit = {},
    content: @Composable () -> Unit,
) {
    Column(modifier.fillMaxSize().background(io.github.enricof64.eri.ui.theme.BrainTheme.colors.bg)) {
        PageTopBar(title, onBack, subtitle = subtitle) { Row { actions() } }
        content()
    }
}

/** A notice on a page (sources off, no approvals…): s2, radius 16, amber warning icon. */
@Composable
fun Banner(text: String) {
    val c = io.github.enricof64.eri.ui.theme.BrainTheme.colors
    Row(
        Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 4.dp).clip(RoundedCornerShape(Radii.field)).background(c.s2).padding(14.dp),
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        Icon(Icons.Rounded.Warning, null, Modifier.size(18.dp), tint = c.amber)
        Text(text, style = io.github.enricof64.eri.ui.theme.BrainType.meta, color = c.t1)
    }
}

@Composable
private fun SwitchRow(label: String, checked: Boolean, enabled: Boolean = true, supporting: String? = null, onChange: (Boolean) -> Unit) {
    Row(Modifier.fillMaxWidth().padding(vertical = Space.xs), verticalAlignment = Alignment.CenterVertically) {
        Column(Modifier.weight(1f)) {
            Text(label, style = MaterialTheme.typography.bodyLarge)
            supporting?.let { Text(it, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant) }
        }
        Switch(checked = checked, onCheckedChange = onChange, enabled = enabled)
    }
}

/**
 * «Strumenti MCP» / the Studio's «Sorgenti di strumenti» (SPEC §19.8):
 * connected MCP/OpenAPI servers, their tools and the per-tool policy, the
 * templates to add one. [embedded] = inside the Agent Studio (its top bar and
 * tabs are above, the list has no bar of its own).
 */
@Composable
fun McpScreen(
    vm: McpViewModel,
    onClose: () -> Unit,
    onNotice: (String) -> Unit,
    modifier: Modifier = Modifier,
    embedded: Boolean = false,
    /** The user's agents, to say which use a server. */
    agents: List<ChatAgent> = emptyList(),
    /** «Crea agente» on a server's detail; null = not offered. */
    onMakeAgent: ((McpServer) -> Unit)? = null,
    /** The web integration state; null = web links not available. */
    integrations: io.github.enricof64.eri.shared.model.Integrations? = null,
    /** The language of the server's labels (templates): `it` or `en`. */
    lang: String = "en",
    /** The platform's back gesture: Android passes `{ h -> BackHandler(onBack = h) }`, iOS has none (every page has its own «‹»). */
    back: @Composable (onBack: () -> Unit) -> Unit = {},
) {
    val st by vm.state.collectAsState()
    var page by remember { mutableStateOf<McpPage>(McpPage.List) }
    LaunchedEffect(Unit) { vm.notices.collect(onNotice) }
    LaunchedEffect(Unit) { vm.loadTemplates(lang) }
    back { if (page == McpPage.List) onClose() else page = McpPage.List }
    val savedText = stringResource(Res.string.studio_src_saved)

    when (val p = page) {
        McpPage.List -> if (embedded) {
            McpList(st, vm, agents, integrations, onOpen = { page = McpPage.Detail(it.id) }, onAdd = { page = McpPage.Add() },
                onTemplate = { t -> page = if (t.custom) McpPage.Add(t.type) else McpPage.Template(t.id) }, modifier = modifier)
        } else AutomationScaffold(stringResource(Res.string.mcp_title), onClose, modifier, actions = {
            ChatIconButton(Icons.Rounded.Refresh, stringResource(Res.string.mcp_retry), { vm.refresh() })
        }) {
            McpList(st, vm, agents, integrations, onOpen = { page = McpPage.Detail(it.id) }, onAdd = { page = McpPage.Add() },
                onTemplate = { t -> page = if (t.custom) McpPage.Add(t.type) else McpPage.Template(t.id) })
        }
        is McpPage.Add -> AutomationScaffold(stringResource(Res.string.mcp_add), { page = McpPage.List }, modifier) {
            McpAddForm(st, vm, p.type) { s -> page = McpPage.Detail(s.id) }
        }
        is McpPage.Template -> {
            val t = st.templates?.templates?.firstOrNull { it.id == p.id }
            AutomationScaffold(t?.name ?: stringResource(Res.string.mcp_add),
                { vm.clearTemplateProbe(); page = McpPage.List }, modifier) {
                if (t == null) Text(stringResource(Res.string.error_not_found), Modifier.padding(Space.lg))
                else McpTemplateForm(st, vm, t, lang) { s -> onNotice(savedText); page = McpPage.Detail(s.id) }
            }
        }
        is McpPage.Detail -> {
            val server = st.servers.firstOrNull { it.id == p.id }
            AutomationScaffold(server?.name ?: stringResource(Res.string.mcp_title), { page = McpPage.List }, modifier) {
                if (server == null) Text(stringResource(Res.string.error_not_found), Modifier.padding(Space.lg))
                else McpDetail(st, server, vm, agents, onMakeAgent) { page = McpPage.List }
            }
        }
    }
}

@Composable
private fun sourceStateLabel(s: McpServer): Pair<String, androidx.compose.ui.graphics.Color> {
    val state = Studio.sourceState(s)
    val text = stringResource(when (state) {
        SourceState.OFF -> Res.string.studio_src_state_off
        SourceState.ERROR -> Res.string.studio_src_state_error
        SourceState.PENDING -> Res.string.studio_src_state_pending
        SourceState.NO_TOOLS -> Res.string.studio_src_state_no_tools
        SourceState.OK -> Res.string.studio_src_state_ok
    })
    val color = when (state) {
        SourceState.OK -> io.github.enricof64.eri.ui.theme.BrainTheme.colors.t2
        SourceState.ERROR -> io.github.enricof64.eri.ui.theme.BrainTheme.colors.rose
        else -> io.github.enricof64.eri.ui.theme.BrainTheme.colors.amber
    }
    return text to color
}

@Composable
private fun templateGroupLabel(g: String): String = when (g) {
    "eri" -> stringResource(Res.string.studio_src_group_eri)
    "home" -> stringResource(Res.string.studio_src_group_home)
    "remote" -> stringResource(Res.string.studio_src_group_remote)
    else -> stringResource(Res.string.studio_src_group_custom)
}

@Composable
private fun McpList(
    st: McpState,
    vm: McpViewModel,
    agents: List<ChatAgent>,
    integrations: io.github.enricof64.eri.shared.model.Integrations? = null,
    onOpen: (McpServer) -> Unit,
    onAdd: () -> Unit,
    onTemplate: (McpTemplate) -> Unit,
    modifier: Modifier = Modifier,
) {
    val templates = st.templates
    val c = io.github.enricof64.eri.ui.theme.BrainTheme.colors
    LazyColumn(modifier.fillMaxSize(), contentPadding = PaddingValues(bottom = 28.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        item("intro") {
            Text(stringResource(if (templates != null) Res.string.studio_src_lead else Res.string.mcp_intro), style = io.github.enricof64.eri.ui.theme.BrainType.meta,
                color = c.t2, modifier = Modifier.padding(horizontal = 20.dp, vertical = 4.dp))
        }
        st.overview?.let { ov ->
            if (!ov.enabled) item("off") { Banner(stringResource(Res.string.mcp_disabled)) }
            if (!ov.approvalsAvailable) item("appr") { Banner(stringResource(Res.string.mcp_no_approvals)) }
            if (ov.canManage && !ov.encryptionAvailable) item("enc") { Banner(stringResource(Res.string.mcp_no_encryption)) }
            if (!st.canManage) item("ro") { Banner(stringResource(Res.string.mcp_read_only)) }
        }
        if (st.loading && st.servers.isEmpty()) item("load") { Loading() }
        st.error?.let { e -> item("err") { Text(e, color = c.rose, style = io.github.enricof64.eri.ui.theme.BrainType.meta, modifier = Modifier.padding(horizontal = 20.dp)) } }
        if (!st.loading && st.error == null && st.servers.isEmpty()) {
            item("empty") { Text(stringResource(Res.string.mcp_empty), Modifier.padding(horizontal = 20.dp), style = io.github.enricof64.eri.ui.theme.BrainType.bodySmall, color = c.t2) }
        }
        if (st.servers.isNotEmpty()) item("conn-h") { PageOverline(stringResource(Res.string.studio_src_connected)) }
        items(st.servers, key = { it.id }) { s ->
            val shape = RoundedCornerShape(Radii.tile)
            Row(
                Modifier.fillMaxWidth().padding(horizontal = 16.dp).clip(shape).background(c.s1).border(1.dp, c.line, shape)
                    .clickable { onOpen(s) }.padding(horizontal = 16.dp, vertical = 14.dp),
                verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp),
            ) {
                Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        Text(s.name, style = io.github.enricof64.eri.ui.theme.BrainType.cardTitle, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis,
                            modifier = Modifier.weight(1f, fill = false))
                        KindTag(if (s.type == McpServerType.OPENAPI) "OpenAPI" else "MCP")
                        if (s.shared) KindTag(stringResource(Res.string.mcp_shared))
                    }
                    Text(s.url, style = io.github.enricof64.eri.ui.theme.BrainType.mono.copy(fontWeight = androidx.compose.ui.text.font.FontWeight.Normal, fontSize = BrainFontSize.s11_5),
                        color = c.t3, maxLines = 1, overflow = TextOverflow.Ellipsis)
                    val (stateText, stateColor) = sourceStateLabel(s)
                    val using = Studio.agentsUsing(agents, s.slug, s.type).size
                    Text(listOfNotNull(
                        stringResource(Res.string.mcp_tools_count, s.toolsAvailable, s.toolsCount),
                        stateText,
                        stringResource(if (s.offerToEri) Res.string.studio_src_offered else Res.string.studio_src_agents_only),
                        if (using > 0) pluralStringResource(Res.plurals.studio_src_used_by, using, using) else null,
                    ).joinToString(" · "), style = io.github.enricof64.eri.ui.theme.BrainType.meta.copy(fontSize = BrainFontSize.s12), color = stateColor)
                    s.lastError?.let { Text(stringResource(Res.string.mcp_last_error, it), style = io.github.enricof64.eri.ui.theme.BrainType.meta.copy(fontSize = BrainFontSize.s12),
                        color = c.rose, maxLines = 2, overflow = TextOverflow.Ellipsis) }
                }
                io.github.enricof64.eri.ui.components.BrainSwitch(checked = s.enabled, onCheckedChange = { vm.setEnabled(s, it) }, enabled = s.canManage && st.canManage)
            }
        }
        if (templates != null) {
            // already-added templates are the «Collegate» cards above: list only what can still be added
            Studio.groupTemplates(templates.templates.filterNot { it.added }, templates.groups)
                .filter { (_, list) -> list.isNotEmpty() }.forEach { (group, list) ->
                item("tg-$group") { PageOverline(stringResource(Res.string.studio_src_add) + " · " + templateGroupLabel(group)) }
                item("tl-$group") {
                    val manage = st.canManage && templates.canManage
                    val shape = RoundedCornerShape(Radii.card)
                    Column(Modifier.fillMaxWidth().padding(horizontal = 16.dp).clip(shape).background(c.s1).border(1.dp, c.line, shape).padding(horizontal = 16.dp, vertical = 4.dp)) {
                        list.forEachIndexed { i, t ->
                            val integrated = if (t.added) null else integrations?.let { Studio.integratedFor(t.id, it.items) }
                            val uri = LocalUriHandler.current
                            Row(
                                Modifier.fillMaxWidth().then(if (manage && integrated == null) Modifier.clickable { onTemplate(t) } else Modifier).padding(vertical = 12.dp),
                                verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp),
                            ) {
                                Icon(sourceIcon(t.id + " " + t.name), null, Modifier.size(21.dp), tint = c.t2)
                                Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(3.dp)) {
                                    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                                        Text(t.name, style = io.github.enricof64.eri.ui.theme.BrainType.bodySmall.copy(fontSize = BrainFontSize.s14_5, fontWeight = androidx.compose.ui.text.font.FontWeight.Medium),
                                            color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f, fill = false))
                                        Text(if (t.type == McpServerType.OPENAPI) "OpenAPI" else "MCP", style = io.github.enricof64.eri.ui.theme.BrainType.mono.copy(fontSize = BrainFontSize.s11), color = c.t3)
                                    }
                                    if (t.description.isNotBlank()) Text(t.description, style = io.github.enricof64.eri.ui.theme.BrainType.meta, color = c.t3,
                                        maxLines = 2, overflow = TextOverflow.Ellipsis)
                                    if (integrated != null) {
                                        integrated.webPath?.let { path ->
                                            WebLinks.of(integrations?.webBase, path)?.let { link ->
                                                Text(stringResource(Res.string.catalog_configured_web), style = io.github.enricof64.eri.ui.theme.BrainType.meta.copy(fontSize = BrainFontSize.s11),
                                                    color = c.aqua, modifier = Modifier.clickable { runCatching { uri.openUri(link) } })
                                            } ?: Text(stringResource(Res.string.catalog_configured_plain), style = io.github.enricof64.eri.ui.theme.BrainType.meta.copy(fontSize = BrainFontSize.s11), color = c.t3)
                                        } ?: Text(stringResource(Res.string.catalog_configured_plain), style = io.github.enricof64.eri.ui.theme.BrainType.meta.copy(fontSize = BrainFontSize.s11), color = c.t3)
                                    }
                                }
                                when {
                                    t.added -> Text(stringResource(Res.string.studio_src_added), style = io.github.enricof64.eri.ui.theme.BrainType.mono.copy(fontSize = BrainFontSize.s11), color = c.t2)
                                    integrated != null -> Text(stringResource(Res.string.catalog_integrated), style = io.github.enricof64.eri.ui.theme.BrainType.mono.copy(fontSize = BrainFontSize.s11), color = c.aqua)
                                    manage -> Icon(Icons.Rounded.Add, null, Modifier.size(20.dp), tint = c.t3)
                                }
                            }
                            if (i < list.lastIndex) Box(Modifier.fillMaxWidth().height(1.dp).background(c.line))
                        }
                    }
                }
            }
        } else if (st.canManage) item("add") {
            io.github.enricof64.eri.ui.components.BrainButton(stringResource(Res.string.mcp_add), onClick = onAdd, icon = Icons.Rounded.Add,
                modifier = Modifier.padding(horizontal = 16.dp, vertical = 8.dp))
        }
    }
}

/** Overline of a page section: Mono 11, 20 dp from the edge. */
@Composable
fun PageOverline(text: String) {
    io.github.enricof64.eri.ui.components.Overline(text, Modifier.padding(start = 20.dp, end = 20.dp, top = 14.dp, bottom = 2.dp))
}

/** The small Mono tag of a source (OpenAPI / MCP): s2, radius 5, 18 high. */
@Composable
fun KindTag(text: String) {
    val c = io.github.enricof64.eri.ui.theme.BrainTheme.colors
    Box(Modifier.height(18.dp).clip(RoundedCornerShape(5.dp)).background(c.s2).padding(horizontal = 6.dp), contentAlignment = Alignment.Center) {
        Text(text, style = io.github.enricof64.eri.ui.theme.BrainType.mono.copy(fontSize = BrainFontSize.s11, lineHeight = 14.sp), color = c.t2, maxLines = 1)
    }
}

/** A Material icon for a source template (the emojis are gone from the UI). */
fun sourceIcon(key: String): androidx.compose.ui.graphics.vector.ImageVector {
    val k = key.lowercase()
    return when {
        "home" in k || "assistant" in k -> Icons.Rounded.Home
        "n8n" in k || "flow" in k -> Icons.Rounded.AccountTree
        "paperless" in k || "document" in k -> Icons.Rounded.FolderOpen
        "github" in k || "forgejo" in k || "git" in k -> Icons.Rounded.Code
        "wiki" in k || "doc" in k -> Icons.AutoMirrored.Rounded.MenuBook
        "chef" in k -> Icons.Rounded.Restaurant
        "finance" in k -> Icons.AutoMirrored.Rounded.TrendingUp
        "health" in k -> Icons.Rounded.Favorite
        "media" in k -> Icons.Rounded.Movie
        "tarot" in k -> Icons.Rounded.Style
        "openapi" in k -> Icons.Rounded.Api
        else -> Icons.Rounded.Extension
    }
}

/**
 * Adds a server from a template: its fields (a secret as a password field,
 * never prefilled nor kept in the saved state), test and discover, save.
 */
@Composable
private fun McpTemplateForm(st: McpState, vm: McpViewModel, t: McpTemplate, lang: String, onSaved: (McpServer) -> Unit) {
    var name by rememberSaveable(t.id) { mutableStateOf("") }
    // Not saveable on purpose: a secret value must not go to the saved instance state.
    var values by remember(t.id) { mutableStateOf(mapOf<String, String>()) }
    var offer by rememberSaveable(t.id) { mutableStateOf(t.offerToEri) }
    var tried by remember(t.id) { mutableStateOf(false) }
    val (filled, missing) = Studio.templateValues(t, values)
    val missingLabels = t.fields.filter { it.key in missing }.joinToString(", ") { it.label.ifBlank { it.key } }

    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(Space.lg), verticalArrangement = Arrangement.spacedBy(Space.sm)) {
        if (t.description.isNotBlank()) Text(t.description, style = MaterialTheme.typography.bodyMedium,
            color = MaterialTheme.colorScheme.onSurfaceVariant)
        t.url?.let { Text(stringResource(Res.string.studio_src_fixed_url, it), style = MaterialTheme.typography.bodySmall) }
        OutlinedTextField(name, { name = it }, label = { Text(stringResource(Res.string.studio_src_name_hint)) },
            placeholder = { Text(t.name) }, singleLine = true, modifier = Modifier.fillMaxWidth())
        t.fields.forEach { f ->
            val secret = f.kind == McpFieldKind.SECRET
            OutlinedTextField(
                values[f.key].orEmpty(), { v -> values = values + (f.key to v) },
                label = { Text(f.label.ifBlank { f.key } + if (f.required) " *" else "") },
                placeholder = if (f.placeholder.isNotBlank() || f.default.isNotBlank()) { { Text(f.placeholder.ifBlank { f.default }) } } else null,
                supportingText = if (f.help.isNotBlank()) { { Text(f.help) } } else null,
                singleLine = true,
                isError = tried && f.key in missing,
                visualTransformation = if (secret) PasswordVisualTransformation() else androidx.compose.ui.text.input.VisualTransformation.None,
                keyboardOptions = KeyboardOptions(keyboardType = when (f.kind) {
                    McpFieldKind.SECRET -> KeyboardType.Password
                    McpFieldKind.URL -> KeyboardType.Uri
                    else -> KeyboardType.Text
                }),
                modifier = Modifier.fillMaxWidth(),
            )
        }
        if (t.fields.any { it.kind == McpFieldKind.SECRET }) Text(stringResource(Res.string.studio_src_secret_note),
            style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        SwitchRow(stringResource(Res.string.mcp_offer_to_eri), offer, supporting = stringResource(Res.string.studio_src_offer_hint)) { offer = it }
        if (tried && missing.isNotEmpty()) Text(stringResource(Res.string.studio_src_missing, missingLabels),
            color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall)
        ProbeResult(st.probes[McpState.TEMPLATE_KEY])
        Row(horizontalArrangement = Arrangement.spacedBy(Space.sm), verticalAlignment = Alignment.CenterVertically) {
            OutlinedButton(onClick = { tried = true; if (missing.isEmpty()) vm.probeTemplate(t, filled) },
                enabled = McpState.TEMPLATE_KEY !in st.testing) { Text(stringResource(Res.string.studio_src_test_discover)) }
            FilledTonalButton(onClick = { tried = true; if (missing.isEmpty()) vm.addFromTemplate(t, filled, name, offer, lang, onSaved) },
                enabled = !st.saving) { Text(stringResource(Res.string.save)) }
            if (McpState.TEMPLATE_KEY in st.testing || st.saving) CircularProgressIndicator(Modifier.size(20.dp), strokeWidth = 2.dp)
        }
    }
}

@Composable
private fun ProbeResult(p: McpProbe?) {
    p ?: return
    val text = if (p.ok) stringResource(Res.string.mcp_test_ok, p.toolsCount, p.transport ?: "?", p.ms)
        else stringResource(Res.string.mcp_test_failed, p.error?.message ?: p.error?.code ?: "?")
    Text(text, style = MaterialTheme.typography.bodyMedium,
        color = if (p.ok) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.error, modifier = Modifier.padding(vertical = Space.xs))
}

@Composable
private fun transportLabel(t: String) = stringResource(when (t) {
    McpTransport.STREAMABLE_HTTP -> Res.string.mcp_transport_http
    McpTransport.SSE -> Res.string.mcp_transport_sse
    else -> Res.string.mcp_transport_auto
})

@Composable
private fun typeLabel(t: String) = stringResource(if (t == McpServerType.OPENAPI) Res.string.mcp_type_openapi else Res.string.mcp_type_mcp)

@Composable
private fun McpAddForm(st: McpState, vm: McpViewModel, initialType: String, onSaved: (McpServer) -> Unit) {
    var name by rememberSaveable { mutableStateOf("") }
    var url by rememberSaveable { mutableStateOf("") }
    var type by rememberSaveable { mutableStateOf(initialType) }
    var specUrl by rememberSaveable { mutableStateOf("") }
    var transport by rememberSaveable { mutableStateOf(McpTransport.AUTO) }
    var header by rememberSaveable { mutableStateOf("Authorization") }
    // Not saveable on purpose: the secret does not go to the saved instance state.
    var secret by remember { mutableStateOf("") }
    var offer by rememberSaveable { mutableStateOf(true) }
    val form = McpServerForm(name, url, transport, header, secret, offer, type, specUrl)
    val openApi = type == McpServerType.OPENAPI

    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(Space.lg), verticalArrangement = Arrangement.spacedBy(Space.sm)) {
        Text(stringResource(Res.string.mcp_type), style = MaterialTheme.typography.labelLarge)
        Row(horizontalArrangement = Arrangement.spacedBy(Space.sm)) {
            McpServerType.ALL.forEach { t -> FilterChip(selected = type == t, onClick = { type = t }, label = { Text(typeLabel(t)) }) }
        }
        if (openApi) Text(stringResource(Res.string.mcp_openapi_hint), style = MaterialTheme.typography.bodySmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant)
        OutlinedTextField(name, { name = it }, label = { Text(stringResource(Res.string.mcp_name)) }, singleLine = true, modifier = Modifier.fillMaxWidth())
        OutlinedTextField(url, { url = it }, label = { Text(stringResource(if (openApi) Res.string.mcp_base_url else Res.string.mcp_url)) }, singleLine = true,
            placeholder = { Text(if (openApi) "http://api.example.org:8000" else "https://mcp.example.org/mcp") },
            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri), modifier = Modifier.fillMaxWidth())
        if (openApi) {
            OutlinedTextField(specUrl, { specUrl = it }, label = { Text(stringResource(Res.string.mcp_spec_url)) }, singleLine = true,
                supportingText = { Text(stringResource(Res.string.mcp_spec_url_hint)) },
                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri), modifier = Modifier.fillMaxWidth())
        } else {
            Text(stringResource(Res.string.mcp_transport), style = MaterialTheme.typography.labelLarge)
            Row(horizontalArrangement = Arrangement.spacedBy(Space.sm)) {
                McpTransport.ALL.forEach { t -> FilterChip(selected = transport == t, onClick = { transport = t }, label = { Text(transportLabel(t)) }) }
            }
        }
        OutlinedTextField(header, { header = it }, label = { Text(stringResource(Res.string.mcp_auth_header)) }, singleLine = true, modifier = Modifier.fillMaxWidth())
        OutlinedTextField(secret, { secret = it }, label = { Text(stringResource(Res.string.mcp_secret)) }, singleLine = true,
            supportingText = { Text(stringResource(Res.string.mcp_secret_hint)) },
            visualTransformation = PasswordVisualTransformation(),
            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password), modifier = Modifier.fillMaxWidth())
        SwitchRow(stringResource(Res.string.mcp_offer_to_eri), offer, supporting = stringResource(Res.string.mcp_offer_to_eri_hint)) { offer = it }
        if (st.overview?.encryptionAvailable == false && secret.isNotBlank()) Banner(stringResource(Res.string.mcp_no_encryption))
        ProbeResult(st.probes[McpState.FORM_KEY])
        Row(horizontalArrangement = Arrangement.spacedBy(Space.sm), verticalAlignment = Alignment.CenterVertically) {
            OutlinedButton(onClick = { vm.probe(form) }, enabled = form.isValid && McpState.FORM_KEY !in st.testing) { Text(stringResource(Res.string.mcp_test)) }
            FilledTonalButton(onClick = { vm.create(form, onSaved) }, enabled = form.isValid && !st.saving) { Text(stringResource(Res.string.save)) }
            if (McpState.FORM_KEY in st.testing || st.saving) CircularProgressIndicator(Modifier.size(20.dp), strokeWidth = 2.dp)
        }
    }
}

@Composable
private fun McpDetail(st: McpState, s: McpServer, vm: McpViewModel, agents: List<ChatAgent>, onMakeAgent: ((McpServer) -> Unit)?,
                      onDeleted: () -> Unit) {
    val manage = s.canManage && st.canManage
    var confirmDelete by rememberSaveable { mutableStateOf(false) }
    var editSecret by rememberSaveable { mutableStateOf(false) }
    LaunchedEffect(s.id) { if (s.id !in st.tools) vm.loadTools(s.id) }
    val tools = st.tools[s.id]

    LazyColumn(Modifier.fillMaxSize(), verticalArrangement = Arrangement.spacedBy(Space.xs)) {
        item("head") {
            Column(Modifier.padding(horizontal = Space.lg, vertical = Space.sm)) {
                Text(s.url, style = MaterialTheme.typography.bodyMedium)
                Text(stringResource(Res.string.mcp_detail_meta, s.slug,
                    if (s.type == McpServerType.OPENAPI) typeLabel(s.type) else transportLabel(s.detectedTransport ?: s.transport),
                    if (s.auth.configured) stringResource(Res.string.mcp_secret_set, s.auth.header) else stringResource(Res.string.mcp_no_secret)),
                    style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                s.serverInfo.name?.let { Text("${it} ${s.serverInfo.version.orEmpty()}".trim(), style = MaterialTheme.typography.bodySmall) }
                s.lastOkAt?.let { Text(stringResource(Res.string.mcp_last_ok, relativeAge(it.toDouble()).orEmpty()),
                    style = MaterialTheme.typography.bodySmall) }
                s.lastError?.let { Text(stringResource(Res.string.mcp_last_error, it), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.error) }
                SwitchRow(stringResource(Res.string.mcp_enabled), s.enabled, enabled = manage) { vm.setEnabled(s, it) }
                SwitchRow(stringResource(Res.string.mcp_offer_to_eri), s.offerToEri, enabled = manage,
                    supporting = stringResource(Res.string.mcp_offer_to_eri_hint)) { vm.setOfferToEri(s, it) }
                ProbeResult(st.probes[s.id])
                Row(horizontalArrangement = Arrangement.spacedBy(Space.sm), verticalAlignment = Alignment.CenterVertically) {
                    if (manage) OutlinedButton(onClick = { vm.test(s) }, enabled = s.id !in st.testing) { Text(stringResource(Res.string.mcp_test)) }
                    if (manage) TextButton(onClick = { editSecret = true }) { Text(stringResource(Res.string.mcp_change_secret)) }
                    if (s.id in st.testing) CircularProgressIndicator(Modifier.size(20.dp), strokeWidth = 2.dp)
                }
                if (st.overview?.approvalsAvailable == false) Banner(stringResource(Res.string.mcp_no_approvals))
                val using = Studio.agentsUsing(agents, s.slug, s.type)
                if (using.isNotEmpty()) Text(stringResource(Res.string.studio_src_used_by_list, using.joinToString(", ") { it.name }),
                    style = MaterialTheme.typography.bodySmall, modifier = Modifier.padding(top = Space.xs))
                onMakeAgent?.let { make ->
                    FilledTonalButton(onClick = { make(s) }, modifier = Modifier.padding(top = Space.sm)) {
                        Icon(Icons.Rounded.SmartToy, null, Modifier.size(18.dp)); Spacer(Modifier.width(6.dp))
                        Text(stringResource(Res.string.studio_src_make_agent))
                    }
                }
            }
        }
        item("tools-h") {
            Row(Modifier.fillMaxWidth().padding(horizontal = Space.lg), verticalAlignment = Alignment.CenterVertically) {
                Text(stringResource(Res.string.mcp_tools), style = MaterialTheme.typography.titleMedium, modifier = Modifier.weight(1f))
                if (s.id in st.toolsLoading) CircularProgressIndicator(Modifier.size(18.dp), strokeWidth = 2.dp)
                if (manage) IconButton(onClick = { vm.loadTools(s.id, refresh = true) }) { Icon(Icons.Rounded.Refresh, stringResource(Res.string.mcp_refresh_tools)) }
            }
            tools?.error?.let { Text(stringResource(Res.string.mcp_last_error, it.message.ifBlank { it.code }), color = MaterialTheme.colorScheme.error,
                style = MaterialTheme.typography.bodySmall, modifier = Modifier.padding(horizontal = Space.lg)) }
        }
        items(tools?.tools.orEmpty(), key = { "t-" + it.name }) { t -> ToolCard(t, manage) { setting -> vm.setTool(s.id, t, setting) } }
        if (manage) item("del") {
            TextButton(onClick = { confirmDelete = true }, modifier = Modifier.padding(Space.lg)) {
                Icon(Icons.Rounded.Delete, null, Modifier.size(18.dp)); Spacer(Modifier.width(6.dp))
                Text(stringResource(Res.string.mcp_delete), color = MaterialTheme.colorScheme.error)
            }
        }
    }
    if (confirmDelete) McpConfirmDialog(
        title = stringResource(Res.string.mcp_delete), text = stringResource(Res.string.mcp_delete_text, s.name),
        confirm = stringResource(Res.string.delete), onDismiss = { confirmDelete = false },
    ) { vm.delete(s, onDeleted) }
    if (editSecret) SecretDialog(s.auth.header, onDismiss = { editSecret = false }) { h, v -> vm.changeSecret(s, h, v) }
}

@Composable
private fun ToolCard(t: McpTool, manage: Boolean, onChange: (McpToolSetting) -> Unit) {
    Card(Modifier.fillMaxWidth().padding(horizontal = Space.lg)) {
        Column(Modifier.padding(Space.md)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Column(Modifier.weight(1f)) {
                    Text(t.title?.ifBlank { null } ?: t.name, style = MaterialTheme.typography.titleSmall)
                    Text(t.exposedName.ifBlank { t.name }, style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    t.method?.let { m -> Text("$m ${t.path.orEmpty()}", style = MaterialTheme.typography.labelSmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant) }
                }
                Switch(checked = t.enabled, onCheckedChange = { onChange(McpToolSetting(enabled = it)) }, enabled = manage)
            }
            t.description?.takeIf { it.isNotBlank() }?.let {
                Text(it, style = MaterialTheme.typography.bodySmall, maxLines = 3, overflow = TextOverflow.Ellipsis)
            }
            Row(horizontalArrangement = Arrangement.spacedBy(Space.sm), verticalAlignment = Alignment.CenterVertically) {
                FilterChip(selected = !t.isWrite, enabled = manage, onClick = { onChange(McpToolSetting(risk = "read")) },
                    label = { Text(stringResource(Res.string.mcp_risk_read)) })
                FilterChip(selected = t.isWrite, enabled = manage, onClick = { onChange(McpToolSetting(risk = "write")) },
                    label = { Text(stringResource(Res.string.mcp_risk_write)) })
            }
            if (t.isWrite) SwitchRow(stringResource(Res.string.mcp_trusted), t.trusted, enabled = manage,
                supporting = stringResource(Res.string.mcp_trusted_hint)) { onChange(McpToolSetting(trusted = it)) }
            val status = when {
                t.available && t.needsApproval -> stringResource(Res.string.mcp_tool_needs_approval)
                t.available -> null
                else -> stringResource(when (t.reason) {
                    "approvals_unavailable" -> Res.string.mcp_reason_approvals
                    "denied" -> Res.string.mcp_reason_denied
                    "not_in_allowlist" -> Res.string.mcp_reason_allowlist
                    else -> Res.string.mcp_reason_disabled
                })
            }
            status?.let { Text(it, style = MaterialTheme.typography.bodySmall,
                color = if (t.available) MaterialTheme.colorScheme.onSurfaceVariant else MaterialTheme.colorScheme.error) }
        }
    }
}

@Composable
private fun SecretDialog(currentHeader: String, onDismiss: () -> Unit, onSave: (String, String?) -> Unit) {
    var header by rememberSaveable { mutableStateOf(currentHeader) }
    var value by remember { mutableStateOf("") }
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(stringResource(Res.string.mcp_change_secret)) },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(Space.sm)) {
                OutlinedTextField(header, { header = it }, label = { Text(stringResource(Res.string.mcp_auth_header)) }, singleLine = true)
                OutlinedTextField(value, { value = it }, label = { Text(stringResource(Res.string.mcp_secret)) }, singleLine = true,
                    visualTransformation = PasswordVisualTransformation(),
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password))
                Text(stringResource(Res.string.mcp_secret_empty_removes), style = MaterialTheme.typography.bodySmall)
            }
        },
        confirmButton = { TextButton(onClick = { onSave(header, value.ifBlank { null }); onDismiss() }) { Text(stringResource(Res.string.save)) } },
        dismissButton = { TextButton(onClick = onDismiss) { Text(stringResource(Res.string.cancel)) } },
    )
}

/** A destructive confirmation: the action in the error colour, «Cancel» beside it. */
@Composable
private fun McpConfirmDialog(title: String, text: String, confirm: String, onDismiss: () -> Unit, onConfirm: () -> Unit) {
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(title) },
        text = { Text(text) },
        confirmButton = { TextButton(onClick = { onConfirm(); onDismiss() }) { Text(confirm, color = MaterialTheme.colorScheme.error) } },
        dismissButton = { TextButton(onClick = onDismiss) { Text(stringResource(Res.string.cancel)) } },
    )
}
