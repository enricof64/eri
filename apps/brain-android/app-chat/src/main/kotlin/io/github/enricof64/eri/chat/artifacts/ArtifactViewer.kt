package io.github.enricof64.eri.chat.artifacts

import android.widget.Toast
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.ArrowDropDown
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.ContentCopy
import androidx.compose.material.icons.rounded.Download
import androidx.compose.material.icons.rounded.Share
import androidx.compose.material.icons.rounded.Terminal
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.SegmentedButton
import androidx.compose.material3.SegmentedButtonDefaults
import androidx.compose.material3.SingleChoiceSegmentedButtonRow
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chat.R
import io.github.enricof64.eri.chat.ui.copyToClipboard
import io.github.enricof64.eri.shared.history.ArtifactContent
import io.github.enricof64.eri.shared.history.ArtifactSummary
import io.github.enricof64.eri.shared.history.ArtifactType
import io.github.enricof64.eri.ui.theme.Space
import kotlinx.coroutines.launch
import java.text.DateFormat
import java.util.Date
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.chatui.resources.*

class ArtifactViewerActions(
    val onClose: () -> Unit,
    val onVersion: (Int) -> Unit,
    val onMode: (ArtifactViewMode) -> Unit,
    val onOpenOther: (ArtifactSummary) -> Unit,
    val onRetry: () -> Unit,
    val onPreviewCrashed: () -> Unit,
    /** The file's bytes for share/save ([ArtifactViewModel.fileBytes]): downloaded for binary artifacts. */
    val fileBytes: suspend (ArtifactContent) -> ByteArray,
    /** #354: a validated message of an OpenUI card (a tapped follow-up). */
    val onCardMessage: ((ArtifactCardChannel.Message) -> Unit)? = null,
    /** SPEC §145: «Manda a ERI Code» (a new session on the chat's project that reads it); null = not offered. */
    val onSendToCode: (() -> Unit)? = null,
)

/**
 * The artifact viewer: full screen on phones, a side pane next to the chat on
 * wide windows (SPEC §18.4). Title (switcher among the conversation's
 * artifacts), version switcher, preview/code, share, download, close.
 */
@Composable
fun ArtifactViewer(state: ArtifactViewerState, actions: ArtifactViewerActions, modifier: Modifier = Modifier) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    val savedText = stringResource(Res.string.artifact_saved)
    val saveFailed = stringResource(Res.string.artifact_save_failed)
    val shareTitle = stringResource(Res.string.artifact_share)
    val downloadFailed = stringResource(Res.string.artifact_download_failed)
    val copiedText = stringResource(Res.string.copied)
    var pendingSave by remember { mutableStateOf<ArtifactContent?>(null) }
    val save = rememberLauncherForActivityResult(CreateArtifactDocument()) { uri ->
        val c = pendingSave
        pendingSave = null
        if (uri != null && c != null) scope.launch {
            val bytes = runCatching { actions.fileBytes(c) }.getOrNull()
            val ok = bytes != null && ArtifactFiles.save(context, uri, bytes)
            Toast.makeText(context, if (ok) savedText else saveFailed, Toast.LENGTH_SHORT).show()
        }
    }

    Surface(color = MaterialTheme.colorScheme.surface, modifier = modifier.fillMaxSize()) {
        Column(Modifier.fillMaxSize()) {
            ViewerBar(
                state = state,
                actions = actions,
                onShare = {
                    state.content?.let { c ->
                        scope.launch {
                            val bytes = runCatching { actions.fileBytes(c) }.getOrNull()
                            if (bytes == null) Toast.makeText(context, downloadFailed, Toast.LENGTH_SHORT).show()
                            else runCatching { ArtifactFiles.share(context, c, bytes, shareTitle) }
                        }
                    }
                },
                onSave = { state.content?.let { c -> pendingSave = c; save.launch(c) } },
                onCopy = {
                    state.content?.let { c -> copyToClipboard(context, state.title, c.content); Toast.makeText(context, copiedText, Toast.LENGTH_SHORT).show() }
                },
            )
            HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant)
            Box(Modifier.weight(1f).fillMaxWidth()) {
                when (state.shownMode) {
                    ArtifactViewMode.PREVIEW -> Preview(state, actions)
                    ArtifactViewMode.CODE -> Code(state, actions)
                }
            }
        }
    }
}

@Composable
private fun ViewerBar(state: ArtifactViewerState, actions: ArtifactViewerActions, onShare: () -> Unit, onSave: () -> Unit, onCopy: () -> Unit) {
    val scheme = MaterialTheme.colorScheme
    Column(Modifier.fillMaxWidth().padding(horizontal = Space.xs, vertical = Space.xs)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            IconButton(onClick = actions.onClose) { Icon(Icons.Rounded.Close, stringResource(Res.string.artifact_close)) }
            Icon(artifactIcon(state.kind), null, Modifier.size(20.dp), tint = scheme.secondary)
            Spacer(Modifier.width(Space.sm))
            TitleSwitcher(state, actions, Modifier.weight(1f))
            IconButton(onClick = onCopy, enabled = state.canExport) { Icon(Icons.Rounded.ContentCopy, stringResource(Res.string.artifact_copy)) }
            IconButton(onClick = onShare, enabled = state.canExport) { Icon(Icons.Rounded.Share, stringResource(Res.string.artifact_share)) }
            IconButton(onClick = onSave, enabled = state.canExport) { Icon(Icons.Rounded.Download, stringResource(Res.string.artifact_save)) }
            actions.onSendToCode?.let { send ->
                IconButton(onClick = send, enabled = state.ref != null) { Icon(Icons.Rounded.Terminal, stringResource(Res.string.artifact_to_code)) }
            }
        }
        Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.padding(start = Space.sm, end = Space.sm, bottom = Space.xs)) {
            VersionSwitcher(state, actions.onVersion)
            Spacer(Modifier.weight(1f))
            // binary (PDF): no source to show, the preview card is the only view
            if (!state.binary) SingleChoiceSegmentedButtonRow {
                val modes = listOf(ArtifactViewMode.PREVIEW to R.string.artifact_preview, ArtifactViewMode.CODE to R.string.artifact_code)
                modes.forEachIndexed { i, (mode, label) ->
                    SegmentedButton(
                        selected = state.mode == mode,
                        onClick = { actions.onMode(mode) },
                        shape = SegmentedButtonDefaults.itemShape(i, modes.size),
                        icon = {},
                    ) { Text(stringResource(label), style = MaterialTheme.typography.labelMedium) }
                }
            }
        }
    }
}

/** The title; with more artifacts in the conversation, a menu to switch among them. */
@Composable
private fun TitleSwitcher(state: ArtifactViewerState, actions: ArtifactViewerActions, modifier: Modifier) {
    var menu by remember { mutableStateOf(false) }
    val others = state.others
    Box(modifier) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Column(Modifier.weight(1f, fill = false)) {
                Text(state.title.ifBlank { artifactTypeLabel(state.kind, state.ref?.language) }, style = MaterialTheme.typography.titleMedium,
                    maxLines = 1, overflow = TextOverflow.Ellipsis)
                Text(artifactTypeLabel(state.kind, state.content?.language ?: state.ref?.language), style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 1)
            }
            if (others.size > 1) {
                IconButton(onClick = { menu = true }, modifier = Modifier.size(36.dp)) {
                    Icon(Icons.Rounded.ArrowDropDown, stringResource(Res.string.artifact_others))
                }
            }
        }
        DropdownMenu(expanded = menu, onDismissRequest = { menu = false }) {
            others.forEach { a ->
                DropdownMenuItem(
                    text = { Text(a.title, maxLines = 1, overflow = TextOverflow.Ellipsis) },
                    leadingIcon = { Icon(artifactIcon(ArtifactType.fromWire(a.type)), null) },
                    trailingIcon = { Text(stringResource(Res.string.artifact_version_short, a.latestVersion), style = MaterialTheme.typography.labelSmall) },
                    enabled = a.id != state.ref?.id,
                    onClick = { menu = false; actions.onOpenOther(a) },
                )
            }
        }
    }
}

@Composable
private fun VersionSwitcher(state: ArtifactViewerState, onVersion: (Int) -> Unit) {
    var menu by remember { mutableStateOf(false) }
    val version = state.version ?: return
    val versions = state.versions
    Box {
        TextButton(onClick = { menu = true }, enabled = versions.size > 1) {
            Text(stringResource(Res.string.artifact_version_short, version), style = MaterialTheme.typography.labelLarge)
            if (versions.size > 1) Icon(Icons.Rounded.ArrowDropDown, stringResource(Res.string.artifact_versions))
        }
        DropdownMenu(expanded = menu, onDismissRequest = { menu = false }) {
            val fmt = remember { DateFormat.getDateTimeInstance(DateFormat.SHORT, DateFormat.SHORT) }
            versions.sortedByDescending { it.version }.forEach { v ->
                val latest = v.version == state.latestVersion
                DropdownMenuItem(
                    text = {
                        Column {
                            Text(
                                if (latest) stringResource(Res.string.artifact_version_latest, v.version) else stringResource(Res.string.artifact_version_item, v.version),
                                style = MaterialTheme.typography.bodyMedium,
                            )
                            val sub = listOfNotNull(v.title.takeIf { it.isNotBlank() }, v.createdAt.takeIf { it > 0 }?.let { fmt.format(Date((it * 1000).toLong())) })
                            if (sub.isNotEmpty()) Text(sub.joinToString(" · "), style = MaterialTheme.typography.labelSmall,
                                color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 1, overflow = TextOverflow.Ellipsis)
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
private fun Preview(state: ArtifactViewerState, actions: ArtifactViewerActions) {
    val html = state.html
    val bg = MaterialTheme.colorScheme.surface
    when {
        html != null -> ArtifactWebView(
            html = html,
            // a new WebView for every document (artifact, version, theme, type)
            documentKey = listOf(state.ref?.id, state.version, System.identityHashCode(html), state.type),
            background = bg,
            onRendererGone = actions.onPreviewCrashed,
            modifier = Modifier.fillMaxSize(),
            onCardMessage = actions.onCardMessage,
            artifactType = state.type,
            serverBaseUrl = state.serverBaseUrl,
        )
        state.error != null -> ViewerError(state.error, actions.onRetry)
        else -> Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) { CircularProgressIndicator() }
    }
}

@Composable
private fun Code(state: ArtifactViewerState, actions: ArtifactViewerActions) {
    val c = state.content?.takeIf { it.version == state.version }
    when {
        c != null -> SelectionContainer {
            Text(
                c.content,
                fontFamily = FontFamily.Monospace,
                style = MaterialTheme.typography.bodySmall,
                modifier = Modifier.fillMaxSize()
                    .background(MaterialTheme.colorScheme.surfaceContainerLowest)
                    .verticalScroll(rememberScrollState())
                    .horizontalScroll(rememberScrollState())
                    .padding(Space.md),
            )
        }
        state.error != null -> ViewerError(state.error, actions.onRetry)
        else -> Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) { CircularProgressIndicator() }
    }
}

@Composable
private fun ViewerError(error: String, onRetry: () -> Unit) {
    Column(Modifier.fillMaxSize().padding(Space.xl), horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.Center) {
        Text(error, style = MaterialTheme.typography.bodyMedium, textAlign = TextAlign.Center)
        Spacer(Modifier.padding(Space.sm))
        Button(onClick = onRetry) { Text(stringResource(Res.string.retry)) }
    }
}
