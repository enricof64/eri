// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.artifacts

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Link
import androidx.compose.material3.Button
import androidx.compose.material3.Checkbox
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Slider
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
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chat.ui.currentCodeHost
import io.github.enricof64.eri.chatui.artifacts.ArtifactShareModel
import io.github.enricof64.eri.chatui.artifacts.ArtifactShareRules
import io.github.enricof64.eri.chatui.artifacts.ArtifactViewerState
import io.github.enricof64.eri.chatui.artifacts.ShareError
import io.github.enricof64.eri.chatui.resources.*
import io.github.enricof64.eri.shared.history.ArtifactShareLink
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.pluralStringResource
import org.jetbrains.compose.resources.stringResource

/**
 * The «Share with a link» button of the artifact viewer's bar and its sheet. Hidden unless the server says so (public links on,
 * the person allowed, the artifact shareable).
 */
@Composable
fun ArtifactShareAction(model: ArtifactShareModel, viewer: ArtifactViewerState) {
    val st by model.state.collectAsState()
    LaunchedEffect(Unit) { model.loadConfig() }
    val offered = ArtifactShareRules.offered(st.config, viewer.type)
    // hidden unless the server says links are on and this person may make them (the reason is for a settings page)
    if (!offered) return
    IconButton(onClick = { viewer.ref?.let { model.open(it.id) } }, enabled = viewer.canExport) {
        Icon(Icons.Rounded.Link, stringResource(Res.string.artifact_share_link), tint = MaterialTheme.colorScheme.onSurface)
    }
    if (st.open) ArtifactShareSheet(model, viewer)
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun ArtifactShareSheet(model: ArtifactShareModel, viewer: ArtifactViewerState) {
    val st by model.state.collectAsState()
    val host = currentCodeHost()
    val cfg = st.config
    val top = minOf(90, cfg?.maxDays ?: 90)
    var days by remember { mutableStateOf((cfg?.defaultDays ?: 7).coerceIn(1, top)) }
    var own by remember { mutableStateOf(false) }
    var password by remember { mutableStateOf("") }
    var limit by remember { mutableStateOf("") }
    val now = kotlin.time.Clock.System.now().epochSeconds.toDouble()
    ModalBottomSheet(onDismissRequest = model::close) {
        Column(Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).padding(horizontal = Space.lg, vertical = Space.sm),
            verticalArrangement = Arrangement.spacedBy(Space.sm)) {
            Text(stringResource(Res.string.artifact_share_title), style = MaterialTheme.typography.titleLarge)
            Text(
                viewer.title + " · " + stringResource(Res.string.artifact_share_version, viewer.version ?: 0),
                style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            val made = st.made
            if (made == null) {
                Text(stringResource(Res.string.artifact_share_expires, pluralStringResource(Res.plurals.artifact_share_days, days, days)))
                Slider(value = days.toFloat(), onValueChange = { days = it.toInt().coerceIn(1, top) }, valueRange = 1f..top.toFloat())
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Checkbox(own, { own = it })
                    Text(stringResource(Res.string.artifact_share_password_own))
                }
                if (own) {
                    OutlinedTextField(password, { password = it }, singleLine = true, modifier = Modifier.fillMaxWidth(),
                        label = { Text(stringResource(Res.string.artifact_share_password_label, cfg?.passwordMin ?: 12)) })
                } else {
                    Text(stringResource(Res.string.artifact_share_password_generated), style = MaterialTheme.typography.bodySmall)
                }
                OutlinedTextField(limit, { limit = it.filter(Char::isDigit).take(6) }, singleLine = true, modifier = Modifier.fillMaxWidth(),
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number),
                    label = { Text(stringResource(Res.string.artifact_share_limit)) })
                if (!cfg?.folder.isNullOrBlank()) {
                    Text(stringResource(Res.string.artifact_share_saved_in, cfg?.folder.orEmpty()), style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant)
                }
                Button(
                    onClick = { model.create(viewer.version, days, own, password, limit.toIntOrNull()?.takeIf { it > 0 }) },
                    enabled = !st.busy, modifier = Modifier.fillMaxWidth(),
                ) { Text(stringResource(Res.string.artifact_share_create)) }
            } else {
                Text(stringResource(Res.string.artifact_share_ready), style = MaterialTheme.typography.titleMedium)
                Text(made.share.url, fontFamily = FontFamily.Monospace, style = MaterialTheme.typography.bodySmall)
                TextButton({ host.copyText(viewer.title, made.share.url) }) { Text(stringResource(Res.string.artifact_share_copy_link)) }
                Text(stringResource(Res.string.artifact_share_password_once), style = MaterialTheme.typography.bodySmall)
                Text(made.password, fontFamily = FontFamily.Monospace, style = MaterialTheme.typography.bodyMedium)
                TextButton({ host.copySecret(viewer.title, made.password) }) { Text(stringResource(Res.string.artifact_share_copy_password)) }
                made.saved.firstOrNull()?.let { Text(stringResource(Res.string.artifact_share_saved_as, it.path), style = MaterialTheme.typography.bodySmall) }
                if ("pdf_unavailable" in made.extras) Text(stringResource(Res.string.artifact_share_no_pdf), style = MaterialTheme.typography.bodySmall)
            }
            st.error?.let { Text(shareErrorText(it), color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodyMedium) }
            if (st.links.isNotEmpty()) {
                HorizontalDivider()
                Text(stringResource(Res.string.artifact_share_existing), style = MaterialTheme.typography.titleSmall)
                st.links.forEach { l -> LinkRow(l, now, onCopy = { host.copyText(viewer.title, l.url) }, onRevoke = { model.revoke(l.id) }) }
            }
            TextButton(model::close, Modifier.align(Alignment.End)) { Text(stringResource(Res.string.artifact_share_close)) }
        }
    }
}

@Composable
private fun LinkRow(l: ArtifactShareLink, now: Double, onCopy: () -> Unit, onRevoke: () -> Unit) {
    val left = ArtifactShareRules.daysLeft(l.expires, now)
    Column(Modifier.fillMaxWidth()) {
        Text(l.url, fontFamily = FontFamily.Monospace, style = MaterialTheme.typography.bodySmall)
        Text(
            pluralStringResource(Res.plurals.artifact_share_days_left, left, left) +
                (l.maxDownloads?.takeIf { it > 0 }?.let { " · " + stringResource(Res.string.artifact_share_downloads, l.downloads ?: 0, it) } ?: ""),
            style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
        Row {
            TextButton(onCopy) { Text(stringResource(Res.string.artifact_share_copy_link)) }
            TextButton(onRevoke) { Text(stringResource(Res.string.artifact_share_revoke)) }
        }
    }
}

@Composable
private fun shareErrorText(e: ShareError): String = stringResource(when (e) {
    ShareError.SCAN_UNAVAILABLE -> Res.string.artifact_share_err_scan_unavailable
    ShareError.UNSCANNED -> Res.string.artifact_share_err_unscanned
    ShareError.BLOCKED -> Res.string.artifact_share_err_blocked
    ShareError.QUOTA -> Res.string.artifact_share_err_quota
    ShareError.TOO_LARGE -> Res.string.artifact_share_err_too_large
    ShareError.DISABLED -> Res.string.artifact_share_err_disabled
    ShareError.NOT_ALLOWED -> Res.string.artifact_share_err_not_allowed
    ShareError.NOT_CONFIGURED -> Res.string.artifact_share_err_not_configured
    ShareError.DAYS -> Res.string.artifact_share_err_days
    ShareError.PASSWORD -> Res.string.artifact_share_err_password
    ShareError.EPHEMERAL -> Res.string.artifact_share_err_ephemeral
    ShareError.NOT_SHAREABLE -> Res.string.artifact_share_err_not_shareable
    ShareError.NO_SPACE -> Res.string.artifact_share_err_no_space
    ShareError.NO_PERSONAL_SPACE -> Res.string.artifact_share_err_no_personal_space
    ShareError.NAME_TAKEN -> Res.string.artifact_share_err_name_taken
    ShareError.UNREACHABLE -> Res.string.artifact_share_err_unreachable
    ShareError.EMPTY -> Res.string.artifact_share_err_empty
    ShareError.DOWNLOADS -> Res.string.artifact_share_err_downloads
    ShareError.GENERIC -> Res.string.artifact_share_err_generic
})
