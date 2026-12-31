// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chatui.artifacts

import io.github.enricof64.eri.ui.theme.Radii
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawing
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.ArrowDropDown
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.ContentCopy
import androidx.compose.material.icons.rounded.IosShare
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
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
import androidx.compose.ui.draw.clip
import androidx.compose.ui.platform.LocalClipboardManager
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chatui.resources.Res
import io.github.enricof64.eri.chatui.resources.artifact_close
import io.github.enricof64.eri.chatui.resources.artifact_code
import io.github.enricof64.eri.chatui.resources.artifact_copied
import io.github.enricof64.eri.chatui.resources.artifact_copy
import io.github.enricof64.eri.chatui.resources.artifact_download_failed
import io.github.enricof64.eri.chatui.resources.artifact_others
import io.github.enricof64.eri.chatui.resources.artifact_preview
import io.github.enricof64.eri.chatui.resources.artifact_preview_crashed
import io.github.enricof64.eri.chatui.resources.artifact_retry
import io.github.enricof64.eri.chatui.resources.artifact_sandbox_failed
import io.github.enricof64.eri.chatui.resources.artifact_share
import io.github.enricof64.eri.chatui.resources.artifact_version_item
import io.github.enricof64.eri.chatui.resources.artifact_version_latest
import io.github.enricof64.eri.chatui.resources.artifact_version_short
import io.github.enricof64.eri.chatui.resources.artifact_versions
import io.github.enricof64.eri.shared.history.ArtifactType
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import org.jetbrains.compose.resources.stringResource

/** The full-screen artifact viewer (SPEC §18.4), over the chat while an artifact is open; nothing when none is. */
@Composable
internal fun ArtifactViewerOverlay(host: ArtifactsHost) {
    val state by host.viewer.state.collectAsState()
    val notice by host.notice.collectAsState()
    if (!state.open) return
    val c = BrainTheme.colors
    var sandboxFailed by remember(state.ref?.id, state.version) { mutableStateOf(false) }
    var failedDownload by remember { mutableStateOf(false) }
    var copied by remember(state.ref?.id, state.version) { mutableStateOf(false) }
    val scope = rememberCoroutineScope()
    val clipboard = LocalClipboardManager.current
    LaunchedEffect(copied) { if (copied) { delay(1500); copied = false } }
    LaunchedEffect(notice) { if (notice != null) { delay(4000); host.clearNotice() } }
    Box(Modifier.fillMaxSize().background(c.bg).windowInsetsPadding(WindowInsets.safeDrawing)) {
        Column(Modifier.fillMaxSize()) {
            ViewerBar(
                state, host, copied,
                onCopy = { state.content?.let { clipboard.setText(AnnotatedString(it.content)); copied = true } },
                onShare = {
                    val cnt = state.content ?: return@ViewerBar
                    scope.launch {
                        val bytes = runCatching { host.viewer.fileBytes(cnt) }.getOrNull()
                        if (bytes == null) failedDownload = true
                        else host.platform.shareFile(ArtifactFileNames.safe(cnt.filename), cnt.mime, bytes)
                    }
                },
            )
            HorizontalDivider(color = c.line)
            Box(Modifier.weight(1f).fillMaxWidth()) {
                when (state.shownMode) {
                    ArtifactViewMode.PREVIEW -> Preview(state, host, sandboxFailed) { sandboxFailed = true }
                    ArtifactViewMode.CODE -> CodeView(state, host)
                }
            }
        }
        if (failedDownload) NoticeLine(stringResource(Res.string.artifact_download_failed)) { failedDownload = false }
        notice?.let { NoticeLine(it, host::clearNotice) }
    }
}

@Composable
private fun androidx.compose.foundation.layout.BoxScope.NoticeLine(text: String, onDismiss: () -> Unit) {
    val c = BrainTheme.colors
    Box(Modifier.align(Alignment.BottomCenter).padding(16.dp).clip(RoundedCornerShape(Radii.field)).background(c.s2).clickable(onClick = onDismiss)) {
        Text(text, Modifier.padding(16.dp), style = BrainType.bodySmall, color = c.t1)
    }
}

@Composable
private fun ViewerBar(state: ArtifactViewerState, host: ArtifactsHost, copied: Boolean, onCopy: () -> Unit, onShare: () -> Unit) {
    val c = BrainTheme.colors
    Column(Modifier.fillMaxWidth().padding(horizontal = Space.xs, vertical = Space.xs)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            IconButton(onClick = host.viewer::close) { Icon(Icons.Rounded.Close, stringResource(Res.string.artifact_close), tint = c.t1) }
            Icon(artifactIcon(state.type), null, Modifier.size(20.dp), tint = c.t2)
            Spacer(Modifier.width(Space.sm))
            TitleSwitcher(state, host, Modifier.weight(1f))
            IconButton(onClick = onCopy, enabled = state.canExport && !state.binary) {
                Icon(Icons.Rounded.ContentCopy, stringResource(if (copied) Res.string.artifact_copied else Res.string.artifact_copy), tint = if (copied) c.t1 else c.t2)
            }
            IconButton(onClick = onShare, enabled = state.canExport) { Icon(Icons.Rounded.IosShare, stringResource(Res.string.artifact_share), tint = c.t2) }
        }
        Row(Modifier.padding(start = Space.sm, end = Space.sm, bottom = Space.xs), verticalAlignment = Alignment.CenterVertically) {
            VersionSwitcher(state, host.viewer::selectVersion)
            Spacer(Modifier.weight(1f))
            // binary (PDF): no source to show, the preview card is the only view
            if (!state.binary) ModeToggle(state.mode, host.viewer::setMode)
        }
    }
}

@Composable
private fun ModeToggle(mode: ArtifactViewMode, onMode: (ArtifactViewMode) -> Unit) {
    val c = BrainTheme.colors
    val shape = RoundedCornerShape(Radii.chip)
    Row(Modifier.clip(shape).background(c.s2).padding(2.dp)) {
        listOf(ArtifactViewMode.PREVIEW to Res.string.artifact_preview, ArtifactViewMode.CODE to Res.string.artifact_code).forEach { (m, label) ->
            val on = m == mode
            Text(
                stringResource(label), style = BrainType.meta, color = if (on) c.t1 else c.t3,
                modifier = Modifier.clip(RoundedCornerShape(Radii.thumb)).background(if (on) c.s1 else c.s2).clickable { onMode(m) }.padding(horizontal = 12.dp, vertical = 6.dp),
            )
        }
    }
}

/** The title; with more artifacts in the conversation, a menu to switch among them. */
@Composable
private fun TitleSwitcher(state: ArtifactViewerState, host: ArtifactsHost, modifier: Modifier) {
    val c = BrainTheme.colors
    var menu by remember { mutableStateOf(false) }
    val others = state.others
    Box(modifier) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Column(Modifier.weight(1f, fill = false)) {
                Text(state.title.ifBlank { artifactTypeLabel(state.type, state.ref?.language) }, style = BrainType.cardTitle, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis)
                Text(artifactTypeLabel(state.type, state.content?.language ?: state.ref?.language), style = BrainType.meta, color = c.t3, maxLines = 1)
            }
            if (others.size > 1) IconButton(onClick = { menu = true }, Modifier.size(36.dp)) {
                Icon(Icons.Rounded.ArrowDropDown, stringResource(Res.string.artifact_others), tint = c.t2)
            }
        }
        DropdownMenu(expanded = menu, onDismissRequest = { menu = false }) {
            others.forEach { a ->
                DropdownMenuItem(
                    text = { Text(a.title.ifBlank { a.type }, maxLines = 1, overflow = TextOverflow.Ellipsis) },
                    leadingIcon = { Icon(artifactIcon(a.type), null) },
                    trailingIcon = { Text(stringResource(Res.string.artifact_version_short, a.latestVersion), style = BrainType.meta) },
                    enabled = a.id != state.ref?.id,
                    onClick = { menu = false; host.viewer.openOther(a) },
                )
            }
        }
    }
}

@Composable
private fun VersionSwitcher(state: ArtifactViewerState, onVersion: (Int) -> Unit) {
    val c = BrainTheme.colors
    var menu by remember { mutableStateOf(false) }
    val version = state.version ?: return
    val versions = state.versions
    Box {
        TextButton(onClick = { menu = true }, enabled = versions.size > 1) {
            Text(stringResource(Res.string.artifact_version_short, version), style = BrainType.bodySmall, color = c.t1)
            if (versions.size > 1) Icon(Icons.Rounded.ArrowDropDown, stringResource(Res.string.artifact_versions), tint = c.t2)
        }
        DropdownMenu(expanded = menu, onDismissRequest = { menu = false }) {
            versions.sortedByDescending { it.version }.forEach { v ->
                val latest = v.version == state.latestVersion
                DropdownMenuItem(
                    text = {
                        Column {
                            Text(if (latest) stringResource(Res.string.artifact_version_latest, v.version) else stringResource(Res.string.artifact_version_item, v.version), style = BrainType.body)
                            if (v.title.isNotBlank()) Text(v.title, style = BrainType.meta, color = c.t3, maxLines = 1, overflow = TextOverflow.Ellipsis)
                        }
                    },
                    enabled = v.version != version,
                    onClick = { menu = false; onVersion(v.version) },
                )
            }
        }
    }
}

@Composable
private fun Preview(state: ArtifactViewerState, host: ArtifactsHost, sandboxFailed: Boolean, onSandboxFailed: () -> Unit) {
    val c = BrainTheme.colors
    val html = state.html
    when {
        sandboxFailed -> ViewerMessage(stringResource(Res.string.artifact_sandbox_failed), null) {}
        html != null -> host.platform.Surface(
            ArtifactSurfaceSpec(
                html = html,
                // a new web view for every document (artifact, version, theme, type)
                documentKey = listOf(state.ref?.id, state.version, html.hashCode(), state.type),
                artifactType = state.type, background = c.bg,
                onRendererGone = { host.viewer.previewCrashed("") },
                onSandboxFailed = onSandboxFailed,
                onCardMessage = if (state.type == InlineCards.TYPE) ({ m -> state.ref?.let { host.onCardMessage(it, m) } }) else null,
            ),
            Modifier.fillMaxSize(),
        )
        state.error != null -> ViewerMessage(state.error, stringResource(Res.string.artifact_retry), host.viewer::retry)
        else -> Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) { CircularProgressIndicator(color = c.t3) }
    }
}

@Composable
private fun CodeView(state: ArtifactViewerState, host: ArtifactsHost) {
    val c = BrainTheme.colors
    val cnt = state.content?.takeIf { it.version == state.version }
    when {
        cnt != null -> SelectionContainer {
            Text(
                cnt.content, style = BrainType.mono, color = c.t1,
                modifier = Modifier.fillMaxSize().background(c.s1).verticalScroll(rememberScrollState()).horizontalScroll(rememberScrollState()).padding(Space.md),
            )
        }
        state.error != null -> ViewerMessage(state.error, stringResource(Res.string.artifact_retry), host.viewer::retry)
        else -> Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) { CircularProgressIndicator(color = c.t3) }
    }
}

@Composable
private fun ViewerMessage(text: String, action: String?, onAction: () -> Unit) {
    val c = BrainTheme.colors
    Column(Modifier.fillMaxSize().padding(Space.xl), horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.Center) {
        Text(text.ifBlank { stringResource(Res.string.artifact_preview_crashed) }, style = BrainType.body, color = c.t2, textAlign = TextAlign.Center)
        if (action != null) TextButton(onClick = onAction) { Text(action, color = c.t1) }
    }
}
