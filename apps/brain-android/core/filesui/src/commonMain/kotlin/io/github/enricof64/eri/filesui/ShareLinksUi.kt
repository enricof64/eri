// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

import androidx.compose.foundation.selection.toggleable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.filled.Link
import androidx.compose.material.icons.filled.MoreVert
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.ListItem
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Slider
import androidx.compose.material3.Surface
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalClipboardManager
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.stateDescription
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.Dialog
import io.github.enricof64.eri.files.CreatedShare
import io.github.enricof64.eri.files.FileItem
import io.github.enricof64.eri.files.FilesError
import io.github.enricof64.eri.files.FilesLoad
import io.github.enricof64.eri.files.ShareLink
import io.github.enricof64.eri.files.ShareConfig
import io.github.enricof64.eri.files.ShareLinksController
import io.github.enricof64.eri.files.ShareSettingsController
import io.github.enricof64.eri.files.ShareOptions
import io.github.enricof64.eri.files.ShareRules
import io.github.enricof64.eri.files.ShareUrl
import io.github.enricof64.eri.filesui.resources.*
import kotlinx.coroutines.launch
import org.jetbrains.compose.resources.stringResource

/** The text of a failed link call: the link-specific words for the codes the storage texts get wrong (quota, forbidden, offline), the common ones otherwise. */
@Composable
internal fun shareErrorText(e: FilesError): String = when {
    e is FilesError.Unreachable || e is FilesError.Timeout -> stringResource(Res.string.link_err_unreachable)
    e is FilesError.Forbidden -> stringResource(Res.string.link_err_forbidden)
    e is FilesError.NotFound -> stringResource(Res.string.link_err_not_found)
    e.code == "quota" -> stringResource(Res.string.link_err_quota)
    else -> stringResource(errorTextResource(e))
}

@Composable
private fun days(n: Int): String = if (n == 1) stringResource(Res.string.link_days_one) else stringResource(Res.string.link_days_other, n)

@Composable
internal fun ErrorLine(text: String) {
    Text(text, color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall,
        modifier = Modifier.padding(horizontal = 16.dp, vertical = 4.dp).semantics { liveRegion = LiveRegionMode.Polite })
}

/** The "copy" buttons say what they copy; the answer is a polite live region so a screen reader announces it. */
@Composable
private fun CopyButton(label: String, text: String, secret: Boolean = false, onCopied: (String) -> Unit) {
    val clip = LocalClipboardManager.current
    val copySecret = rememberSecretCopier()
    val done = stringResource(Res.string.link_copied)
    OutlinedButton({ if (secret) copySecret(text) else clip.setText(AnnotatedString(text)); onCopied(done) }) { Text(label) }
}

// ---------------------------------------------------------------------------------------------- create

private sealed interface Phase {
    data object Form : Phase
    data object Making : Phase
    data class Ready(val share: CreatedShare) : Phase
}

/**
 * "Share with link": expiry within the limits, a password (the server makes a strong one by default; a chosen one needs 12 characters),
 * then the link and the password, once. Offline, nothing can be made: the form says so and the button stays off.
 */
@Composable
internal fun ShareLinkDialog(env: FilesEnv, space: String, items: List<FileItem>, onClose: () -> Unit) {
    val scope = rememberCoroutineScope()
    val ctl = remember(env) { ShareLinksController(env.backend) { env.nowMs() / 1000 } }
    var phase by remember { mutableStateOf<Phase>(Phase.Form) }
    // the server's own range; the built-in one until it answers (or for a server that has no such route)
    var cfg by remember { mutableStateOf(ctl.config) }
    var daysValue by remember { mutableStateOf(ctl.config.defaultDays.toFloat()) }
    var own by remember { mutableStateOf(false) }
    var password by remember { mutableStateOf("") }
    var note by remember { mutableStateOf("") }
    var viewOnly by remember { mutableStateOf(false) }
    var failure by remember { mutableStateOf<FilesError?>(null) }
    var offline by remember { mutableStateOf(false) }
    // the same layer the browser reads through: a copy served from the cache means the server was not reached
    LaunchedEffect(env) {
        offline = when (val r = env.repo.spaces()) {
            is FilesLoad.Ready -> r.offline != null
            is FilesLoad.Failed -> r.error is FilesError.Unreachable || r.error is FilesError.Timeout
        }
    }
    // after the first read of the screen above, so a test that fails "the first call" still hits that one
    LaunchedEffect(ctl) { cfg = ctl.loadConfig(); daysValue = cfg.defaultDays.toFloat() }
    val n = daysValue.toInt().coerceIn(cfg.minDays, cfg.maxDays)
    val passwordShort = own && password.length < ShareRules.MIN_PASSWORD
    val title = if (items.size == 1) stringResource(Res.string.link_create_title, items[0].name) else stringResource(Res.string.link_create_title_many, items.size)
    Dialog(onClose, FullScreen) {
        Surface(Modifier.fillMaxSize()) {
            Column(Modifier.fillMaxSize().screenInsets()) {
                Row(Modifier.fillMaxWidth().padding(horizontal = 4.dp), verticalAlignment = Alignment.CenterVertically) {
                    IconButton(onClose) { Icon(Icons.AutoMirrored.Filled.ArrowBack, stringResource(Res.string.back)) }
                    Text(if (phase is Phase.Ready) stringResource(Res.string.link_ready_title) else title, style = MaterialTheme.typography.titleMedium, maxLines = 2, overflow = TextOverflow.Ellipsis,
                        modifier = Modifier.weight(1f).semantics { heading() })
                }
                if (phase is Phase.Making) LinearProgressIndicator(Modifier.fillMaxWidth())
                when (val p = phase) {
                    is Phase.Ready -> ShareReady(env, p.share, onClose)
                    else -> Column(Modifier.fillMaxWidth().weight(1f).verticalScroll(rememberScrollState()).padding(16.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
                        Text(stringResource(Res.string.link_create_note), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                        if (offline) ErrorLine(stringResource(Res.string.link_offline))
                        Text(stringResource(Res.string.link_expires_after, days(n)), style = MaterialTheme.typography.titleSmall)
                        val daysText = days(n)
                        val sliderLabel = stringResource(Res.string.link_expiry_slider)
                        if (cfg.minDays < cfg.maxDays) Slider(daysValue, { daysValue = it }, valueRange = cfg.minDays.toFloat()..cfg.maxDays.toFloat(), steps = (cfg.maxDays - cfg.minDays - 1).coerceAtLeast(0),
                            modifier = Modifier.semantics { contentDescription = sliderLabel; stateDescription = daysText })
                        ShareLimitsLines(cfg, modifier = Modifier)
                        Row(Modifier.fillMaxWidth().toggleable(own, role = Role.Switch, onValueChange = { own = it }), verticalAlignment = Alignment.CenterVertically) {
                            Text(stringResource(Res.string.link_password_own), Modifier.weight(1f))
                            Switch(own, null)
                        }
                        if (own) {
                            OutlinedTextField(password, { password = it }, singleLine = true, label = { Text(stringResource(Res.string.link_password_label)) }, isError = passwordShort,
                                supportingText = if (passwordShort) ({ Text(stringResource(Res.string.link_password_short)) }) else null, modifier = Modifier.fillMaxWidth())
                        } else {
                            Text(stringResource(Res.string.link_password_generated), style = MaterialTheme.typography.bodySmall)
                        }
                        OutlinedTextField(note, { note = it.take(ShareRules.MAX_NOTE) }, label = { Text(stringResource(Res.string.link_note_label)) }, modifier = Modifier.fillMaxWidth())
                        Row(Modifier.fillMaxWidth().toggleable(viewOnly, role = Role.Switch, onValueChange = { viewOnly = it }), verticalAlignment = Alignment.CenterVertically) {
                            Text(stringResource(Res.string.link_view_only), Modifier.weight(1f))
                            Switch(viewOnly, null)
                        }
                        failure?.let { ErrorLine(shareErrorText(it)) }
                        Button({
                            failure = null; phase = Phase.Making
                            scope.launch {
                                val o = ShareOptions(n, if (own) password else null, note, viewOnly)
                                when (val r = ctl.create(space, items.map { it.id }, o)) {
                                    is ShareLinksController.Created.Done -> phase = Phase.Ready(r.share)
                                    is ShareLinksController.Created.Failed -> { failure = r.error; phase = Phase.Form }
                                    is ShareLinksController.Created.Invalid -> phase = Phase.Form
                                }
                            }
                        }, enabled = phase is Phase.Form && !offline && !passwordShort, modifier = Modifier.fillMaxWidth()) {
                            Text(stringResource(if (phase is Phase.Making) Res.string.link_making else Res.string.link_make))
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun ShareReady(env: FilesEnv, share: CreatedShare, onClose: () -> Unit) {
    val base by env.shareBase.collectAsState()
    var copied by remember { mutableStateOf("") }
    val url = ShareUrl.pick(share.url, share.shareBase, base, share.urlPath)
    Column(Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).padding(16.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        if (url != null) {
            SelectionContainer { Text(url, style = MaterialTheme.typography.bodyMedium, fontFamily = FontFamily.Monospace) }
            CopyButton(stringResource(Res.string.link_copy_link), url) { copied = it }
        } else {
            ShareBaseForm(env)
        }
        share.password?.let { pw ->
            Text(stringResource(Res.string.link_password_once), style = MaterialTheme.typography.bodySmall)
            SelectionContainer { Text(pw, style = MaterialTheme.typography.titleMedium, fontFamily = FontFamily.Monospace) }
            CopyButton(stringResource(Res.string.link_copy_password), pw, secret = true) { copied = it }
        }
        Text(stringResource(Res.string.link_valid_until, FilesFormat.date(share.expires)), style = MaterialTheme.typography.bodySmall)
        ScanLabel(share.unscanned, withExplanation = true)
        if (copied.isNotEmpty()) Text(copied, style = MaterialTheme.typography.labelMedium, modifier = Modifier.semantics { liveRegion = LiveRegionMode.Polite })
        Button(onClose, Modifier.fillMaxWidth()) { Text(stringResource(Res.string.close)) }
    }
}

/** The address of the share page, asked once when nothing tells it; it is checked as the profile would store it. */
@Composable
private fun ShareBaseForm(env: FilesEnv) {
    val scope = rememberCoroutineScope()
    var text by remember { mutableStateOf("") }
    var bad by remember { mutableStateOf(false) }
    Text(stringResource(Res.string.link_no_base), style = MaterialTheme.typography.bodySmall)
    OutlinedTextField(text, { text = it; bad = false }, singleLine = true, isError = bad, label = { Text(stringResource(Res.string.link_base_label)) },
        supportingText = if (bad) ({ Text(stringResource(Res.string.link_base_invalid)) }) else null, modifier = Modifier.fillMaxWidth())
    OutlinedButton({
        val clean = ShareUrl.clean(text)
        if (clean == null) bad = true
        else { env.shareBase.value = clean; scope.launch { env.persistShareBase?.invoke(clean) } }
    }, enabled = text.isNotBlank()) { Text(stringResource(Res.string.link_base_save)) }
}

@Composable
private fun ScanLabel(unscanned: Boolean, withExplanation: Boolean = false) {
    if (unscanned) {
        Column {
            Text(stringResource(Res.string.link_unscanned), color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.labelLarge)
            if (withExplanation) Text(stringResource(Res.string.link_unscanned_explain), style = MaterialTheme.typography.bodySmall)
        }
    } else if (withExplanation) {
        Text(stringResource(Res.string.link_scan_clean), style = MaterialTheme.typography.labelMedium)
    }
}

// ---------------------------------------------------------------------------------------------- my links

private sealed interface LinkConfirm {
    data class Revoke(val link: ShareLink) : LinkConfirm
    data class NewPassword(val link: ShareLink) : LinkConfirm
}

/** The list of the links the person made (and those of the spaces they manage): state, expiry, downloads; extend, new password, revoke, copy. */
@Composable
internal fun MyLinksScreen(env: FilesEnv, onClose: () -> Unit) {
    val scope = rememberCoroutineScope()
    val nowSec = env.nowMs() / 1000
    val ctl = remember(env) { ShareLinksController(env.backend) { env.nowMs() / 1000 } }
    var listing by remember { mutableStateOf<ShareLinksController.Listing?>(null) }
    var reload by remember { mutableStateOf(0) }
    var failure by remember { mutableStateOf<FilesError?>(null) }
    var extend by remember { mutableStateOf<ShareLink?>(null) }
    var confirm by remember { mutableStateOf<LinkConfirm?>(null) }
    var newPassword by remember { mutableStateOf<ShareLink?>(null) }
    var cfg by remember { mutableStateOf(ctl.config) }
    var settings by remember { mutableStateOf(false) }
    var isAdmin by remember { mutableStateOf(false) }
    var copied by remember { mutableStateOf("") }
    val base by env.shareBase.collectAsState()
    LaunchedEffect(ctl, reload) { listing = ctl.list() }
    // the administrator's screen is offered only when the server says yes (it answers 403 to anybody else)
    LaunchedEffect(ctl) {
        cfg = ctl.loadConfig()
        isAdmin = ShareSettingsController(env.backend).load() is ShareSettingsController.Loaded.Ready
    }
    fun apply(call: suspend () -> ShareLinksController.Changed) {
        scope.launch {
            failure = null
            when (val r = call()) {
                is ShareLinksController.Changed.Done -> { if (r.link.password != null) newPassword = r.link }
                is ShareLinksController.Changed.LifetimeCap -> failure = FilesError.Other("lifetime_cap", 409)
                is ShareLinksController.Changed.Ended -> failure = FilesError.Other("not_active", 409)
                is ShareLinksController.Changed.Failed -> failure = r.error
                is ShareLinksController.Changed.Invalid -> Unit
            }
            reload++
        }
    }
    Dialog(onClose, FullScreen) {
        Surface(Modifier.fillMaxSize()) {
            Column(Modifier.fillMaxSize().screenInsets()) {
                Row(Modifier.fillMaxWidth().padding(horizontal = 4.dp), verticalAlignment = Alignment.CenterVertically) {
                    IconButton(onClose) { Icon(Icons.AutoMirrored.Filled.ArrowBack, stringResource(Res.string.back)) }
                    Text(stringResource(Res.string.links_title), style = MaterialTheme.typography.titleMedium, modifier = Modifier.weight(1f).semantics { heading() })
                    if (isAdmin) TextButton({ settings = true }) { Text(stringResource(Res.string.linkset_open)) }
                }
                ShareLimitsLines(cfg, usage = true)
                Text(stringResource(Res.string.links_note), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(horizontal = 16.dp))
                failure?.let { ErrorLine(shareErrorText(it)) }
                if (copied.isNotEmpty()) Text(copied, style = MaterialTheme.typography.labelMedium, modifier = Modifier.padding(horizontal = 16.dp).semantics { liveRegion = LiveRegionMode.Polite })
                when (val l = listing) {
                    null -> LinearProgressIndicator(Modifier.fillMaxWidth())
                    is ShareLinksController.Listing.Failed -> {
                        Column(Modifier.fillMaxWidth().padding(24.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
                            Text(stringResource(Res.string.link_list_failed), style = MaterialTheme.typography.bodyMedium)
                            ErrorLine(shareErrorText(l.error))
                            OutlinedButton({ listing = null; reload++ }) { Text(stringResource(Res.string.retry)) }
                        }
                    }
                    is ShareLinksController.Listing.Ready -> {
                        if (l.links.isEmpty()) Text(stringResource(Res.string.links_empty), Modifier.padding(24.dp), color = MaterialTheme.colorScheme.onSurfaceVariant)
                        // with no public address nothing can be copied: ask for it here too, not only after a creation
                        if (base == null && l.links.any { it.isActive && ShareUrl.pick(it.url, it.shareBase, null, it.urlPath) == null }) Column(Modifier.padding(horizontal = 16.dp, vertical = 8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) { ShareBaseForm(env) }
                        LazyColumn(Modifier.weight(1f)) {
                            items(l.links, key = { it.id }) { link ->
                                LinkRow(link, nowSec, cfg.maxDays, ShareUrl.pick(link.url, link.shareBase, base, link.urlPath), onCopied = { copied = it },
                                    onExtend = { extend = link }, onNewPassword = { confirm = LinkConfirm.NewPassword(link) }, onRevoke = { confirm = LinkConfirm.Revoke(link) })
                                HorizontalDivider()
                            }
                        }
                    }
                }
            }
        }
    }
    if (settings) ShareSettingsScreen(env) { settings = false; reload++ }
    extend?.let { link -> ExtendDialog(link, nowSec, cfg.maxDays, { extend = null }) { d -> extend = null; apply { ctl.extend(link, d) } } }
    when (val c = confirm) {
        null -> Unit
        is LinkConfirm.Revoke -> ConfirmDialog(stringResource(Res.string.link_revoke_confirm, c.link.title), stringResource(Res.string.link_revoke), { confirm = null }) { confirm = null; apply { ctl.revoke(c.link) } }
        is LinkConfirm.NewPassword -> ConfirmDialog(stringResource(Res.string.link_regenerate_confirm), stringResource(Res.string.link_regenerate), { confirm = null }) { confirm = null; apply { ctl.regeneratePassword(c.link) } }
    }
    newPassword?.let { link ->
        val pw = link.password.orEmpty()
        AlertDialog(
            onDismissRequest = { newPassword = null },
            title = { Text(link.title) },
            text = { Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Text(stringResource(Res.string.link_password_once), style = MaterialTheme.typography.bodySmall)
                SelectionContainer { Text(pw, style = MaterialTheme.typography.titleMedium, fontFamily = FontFamily.Monospace) }
                CopyButton(stringResource(Res.string.link_copy_password), pw, secret = true) { copied = it }
            } },
            confirmButton = { TextButton({ newPassword = null }) { Text(stringResource(Res.string.close)) } },
        )
    }
}

@Composable
private fun LinkRow(link: ShareLink, nowSec: Long, maxDays: Int, url: String?, onCopied: (String) -> Unit, onExtend: () -> Unit, onNewPassword: () -> Unit, onRevoke: () -> Unit) {
    var menu by remember { mutableStateOf(false) }
    val clip = LocalClipboardManager.current
    val copiedText = stringResource(Res.string.link_copied)
    val active = link.isActive && link.expires > nowSec
    val stateText = stringResource(when { active -> Res.string.link_state_active; link.state == ShareRules.STATE_REVOKED -> Res.string.link_state_revoked; else -> Res.string.link_state_expired })
    val when_ = if (active) stringResource(Res.string.link_expires_in, days(link.daysLeft(nowSec)), FilesFormat.date(link.expires)) else stringResource(Res.string.link_ended_on, FilesFormat.date(link.expires))
    val actions = stringResource(Res.string.more_actions)
    ListItem(
        headlineContent = { Text(link.title, maxLines = 1, overflow = TextOverflow.Ellipsis) },
        supportingContent = {
            Column {
                Text("$stateText · $when_")
                Text(stringResource(Res.string.link_stats, link.downloads.toInt(), link.failedAttempts.toInt(), link.entries, FilesFormat.size(link.bytes)), style = MaterialTheme.typography.bodySmall)
                link.space?.let { Text(stringResource(Res.string.link_from_space, it), style = MaterialTheme.typography.bodySmall) }
                ScanLabel(link.unscanned)
            }
        },
        leadingContent = { Icon(Icons.Default.Link, null) },
        trailingContent = if (active) ({
            Row(verticalAlignment = Alignment.CenterVertically) {
                androidx.compose.foundation.layout.Box {
                    IconButton({ menu = true }) { Icon(Icons.Default.MoreVert, actions) }
                    DropdownMenu(menu, { menu = false }) {
                        if (url != null) DropdownMenuItem({ Text(stringResource(Res.string.link_copy_link)) }, { menu = false; clip.setText(AnnotatedString(url)); onCopied(copiedText) })
                        if (ShareLinksController.canExtend(link, nowSec, maxDays)) DropdownMenuItem({ Text(stringResource(Res.string.link_extend)) }, { menu = false; onExtend() })
                        DropdownMenuItem({ Text(stringResource(Res.string.link_regenerate)) }, { menu = false; onNewPassword() })
                        DropdownMenuItem({ Text(stringResource(Res.string.link_revoke)) }, { menu = false; onRevoke() })
                    }
                }
            }
        }) else null,
    )
}

/** Extend: the slider starts at the days the link has left plus one, so no choice can shorten it; the real new date is shown by the list after the server answers. */
@Composable
private fun ExtendDialog(link: ShareLink, nowSec: Long, maxDays: Int, onDismiss: () -> Unit, onOk: (Int) -> Unit) {
    val min = ShareLinksController.minExtendDays(link, nowSec)
    var value by remember { mutableStateOf(min.toFloat()) }
    val d = value.toInt().coerceIn(min, maxDays.coerceAtLeast(min))
    val daysText = days(d)
    val label = stringResource(Res.string.link_expiry_slider)
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(stringResource(Res.string.link_extend_title, link.title)) },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Text(stringResource(Res.string.link_extend_to, daysText, FilesFormat.date(nowSec + d * ShareRules.DAY_SEC)), style = MaterialTheme.typography.titleSmall)
                if (min < maxDays) Slider(value, { value = it }, valueRange = min.toFloat()..maxDays.toFloat(), steps = (maxDays - min - 1).coerceAtLeast(0),
                    modifier = Modifier.semantics { contentDescription = label; stateDescription = daysText })
                Text(stringResource(when (link.mine) { true -> Res.string.link_extend_note_untold; false -> Res.string.link_extend_note_told; null -> Res.string.link_extend_note }), style = MaterialTheme.typography.bodySmall)
            }
        },
        confirmButton = { TextButton({ onOk(d) }) { Text(stringResource(Res.string.link_extend)) } },
        dismissButton = { TextButton(onDismiss) { Text(stringResource(Res.string.dialog_cancel)) } },
    )
}

/**
 * The limits the server puts on THIS person, read from `GET /v1/share-links/config`: nothing is shown for what has no limit, so an
 * installation without limits adds no text. With [usage] it also says how many active links the person has.
 */
@Composable
internal fun ShareLimitsLines(cfg: ShareConfig, usage: Boolean = false, modifier: Modifier = Modifier.padding(horizontal = 16.dp, vertical = 4.dp)) {
    val lines = ArrayList<String>()
    val l = cfg.limits
    if (l.hasMaxBytes) lines += stringResource(Res.string.linkcfg_max_bytes, FilesFormat.size(l.maxBytes ?: 0))
    if (l.hasMaxActive) lines += if (usage) stringResource(Res.string.linkcfg_active_used, cfg.usage.active.toInt(), (l.maxActive ?: 0).toInt())
        else stringResource(Res.string.linkcfg_max_active, (l.maxActive ?: 0).toInt())
    if (l.hasQuota) lines += stringResource(Res.string.linkcfg_quota, FilesFormat.size(cfg.usage.bytes), FilesFormat.size(l.quotaBytes ?: 0))
    if (!cfg.scan) lines += stringResource(Res.string.linkcfg_scan_off)
    else if (cfg.blocksOverLimit) lines += stringResource(Res.string.linkcfg_over_limit_block)
    if (lines.isEmpty()) return
    Column(modifier.fillMaxWidth()) {
        Text(stringResource(Res.string.linkcfg_title), style = MaterialTheme.typography.labelLarge)
        lines.forEach { Text(it, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant) }
    }
}
