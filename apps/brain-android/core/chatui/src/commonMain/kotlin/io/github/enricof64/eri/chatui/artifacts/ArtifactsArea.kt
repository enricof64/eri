// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chatui.artifacts

import io.github.enricof64.eri.ui.theme.Radii
import io.github.enricof64.eri.ui.theme.assistantLabel
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.AccountTree
import androidx.compose.material.icons.rounded.BarChart
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.Code
import androidx.compose.material.icons.rounded.Dashboard
import androidx.compose.material.icons.rounded.Description
import androidx.compose.material.icons.rounded.Image
import androidx.compose.material.icons.rounded.Language
import androidx.compose.material.icons.rounded.PictureAsPdf
import androidx.compose.material.icons.rounded.AttachFile
import androidx.compose.material.icons.rounded.Slideshow
import androidx.compose.material.icons.rounded.TableChart
import androidx.compose.material.icons.rounded.Search
import androidx.compose.material.icons.rounded.Widgets
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chat.UniqueKeys
import io.github.enricof64.eri.chatui.panel.PanelArea
import io.github.enricof64.eri.chatui.panel.PanelContext
import io.github.enricof64.eri.chatui.panel.PanelPageHeader
import io.github.enricof64.eri.chatui.panel.PanelRegistry
import io.github.enricof64.eri.chatui.relativeAge
import io.github.enricof64.eri.chatui.resources.Res
import io.github.enricof64.eri.chatui.resources.artifact_card_subtitle
import io.github.enricof64.eri.chatui.resources.artifact_retry
import io.github.enricof64.eri.chatui.resources.artifact_type_chart
import io.github.enricof64.eri.chatui.resources.artifact_type_docx
import io.github.enricof64.eri.chatui.resources.artifact_type_file
import io.github.enricof64.eri.chatui.resources.artifact_type_pptx
import io.github.enricof64.eri.chatui.resources.artifact_type_xlsx
import io.github.enricof64.eri.chatui.resources.artifact_type_code
import io.github.enricof64.eri.chatui.resources.artifact_type_html
import io.github.enricof64.eri.chatui.resources.artifact_type_markdown
import io.github.enricof64.eri.chatui.resources.artifact_type_mermaid
import io.github.enricof64.eri.chatui.resources.artifact_type_other
import io.github.enricof64.eri.chatui.resources.artifact_type_pdf
import io.github.enricof64.eri.chatui.resources.artifact_type_svg
import io.github.enricof64.eri.chatui.resources.artifact_type_ui
import io.github.enricof64.eri.chatui.resources.artifacts_empty
import io.github.enricof64.eri.chatui.resources.artifacts_more
import io.github.enricof64.eri.chatui.resources.artifacts_search
import io.github.enricof64.eri.chatui.resources.artifacts_search_loaded
import io.github.enricof64.eri.chatui.resources.artifacts_search_none
import io.github.enricof64.eri.chatui.resources.artifacts_sub
import io.github.enricof64.eri.chatui.resources.chat_error_title
import io.github.enricof64.eri.chatui.resources.chat_search_clear
import io.github.enricof64.eri.chatui.resources.panel_nav_artifacts
import io.github.enricof64.eri.shared.history.ArtifactSummary
import io.github.enricof64.eri.shared.history.ArtifactType
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.components.ErrorState
import io.github.enricof64.eri.ui.components.EriOrb
import io.github.enricof64.eri.ui.components.Overline
import io.github.enricof64.eri.ui.components.OrbMode
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.StringResource
import org.jetbrains.compose.resources.stringResource

/** The icon of an artifact type (the `ui` card counts as a widget). */
fun artifactIcon(type: String?): ImageVector = when (ArtifactType.fromWire(type)) {
    ArtifactType.HTML -> Icons.Rounded.Language
    ArtifactType.SVG -> Icons.Rounded.Image
    ArtifactType.MERMAID -> Icons.Rounded.AccountTree
    ArtifactType.MARKDOWN -> Icons.Rounded.Description
    ArtifactType.CODE -> Icons.Rounded.Code
    ArtifactType.CHART -> Icons.Rounded.BarChart
    ArtifactType.PDF -> Icons.Rounded.PictureAsPdf
    ArtifactType.DOCX -> Icons.Rounded.Description
    ArtifactType.XLSX -> Icons.Rounded.TableChart
    ArtifactType.PPTX -> Icons.Rounded.Slideshow
    ArtifactType.FILE -> Icons.Rounded.AttachFile
    null -> Icons.Rounded.Widgets
}

/** "Web page", "Chart", "Code · kotlin"… */
@Composable
fun artifactTypeLabel(type: String?, language: String?): String {
    val kind = ArtifactType.fromWire(type)
    val res: StringResource = when {
        type == InlineCards.TYPE -> Res.string.artifact_type_ui
        kind == ArtifactType.HTML -> Res.string.artifact_type_html
        kind == ArtifactType.SVG -> Res.string.artifact_type_svg
        kind == ArtifactType.MERMAID -> Res.string.artifact_type_mermaid
        kind == ArtifactType.MARKDOWN -> Res.string.artifact_type_markdown
        kind == ArtifactType.CODE -> Res.string.artifact_type_code
        kind == ArtifactType.CHART -> Res.string.artifact_type_chart
        kind == ArtifactType.PDF -> Res.string.artifact_type_pdf
        kind == ArtifactType.DOCX -> Res.string.artifact_type_docx
        kind == ArtifactType.XLSX -> Res.string.artifact_type_xlsx
        kind == ArtifactType.PPTX -> Res.string.artifact_type_pptx
        kind == ArtifactType.FILE -> Res.string.artifact_type_file
        else -> Res.string.artifact_type_other
    }
    val base = stringResource(res)
    return if (kind == ArtifactType.CODE && !language.isNullOrBlank()) "$base · $language" else base
}

/**
 * «Artifacts» of the side panel: everything the assistant made, across conversations (`GET /v1/artifacts`), newest
 * first, with a search over what is loaded and «Load more». A tap opens the viewer over the chat.
 */
class ArtifactsArea(private val host: ArtifactsHost) : PanelArea {
    override val id: String get() = PanelRegistry.ARTIFACTS
    override val icon: ImageVector get() = Icons.Rounded.Dashboard

    @Composable
    override fun label(): String = stringResource(Res.string.panel_nav_artifacts)

    @Composable
    override fun Page(ctx: PanelContext) {
        val c = BrainTheme.colors
        val state by host.library.state.collectAsState()
        LaunchedEffect(Unit) { host.library.refresh() }
        Column(Modifier.fillMaxSize().background(c.bg)) {
            PanelPageHeader(stringResource(Res.string.panel_nav_artifacts), ctx.close, subtitle = stringResource(Res.string.artifacts_sub, assistantLabel()))
            when {
                state.loading && state.items.isEmpty() ->
                    Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) { EriOrb(size = 72.dp, mode = OrbMode.THINKING) }
                state.error != null && state.items.isEmpty() -> ErrorState(
                    title = stringResource(Res.string.chat_error_title), message = state.error.orEmpty(),
                    actionLabel = stringResource(Res.string.artifact_retry), onAction = host.library::refresh, modifier = Modifier.padding(top = 32.dp),
                )
                state.items.isEmpty() -> Text(stringResource(Res.string.artifacts_empty), style = BrainType.body, color = c.t3, modifier = Modifier.padding(Space.xl))
                else -> {
                    ArtifactSearchField(state.query, host.library::setQuery)
                    val rows = state.visible
                    if (state.query.isNotBlank() && state.nextBefore != null) {
                        Text(stringResource(Res.string.artifacts_search_loaded), style = BrainType.meta, color = c.t3,
                            modifier = Modifier.padding(horizontal = Space.gutter, vertical = 2.dp))
                    }
                    if (rows.isEmpty()) Text(stringResource(Res.string.artifacts_search_none), style = BrainType.body, color = c.t3, modifier = Modifier.padding(Space.xl))
                    else LazyColumn(contentPadding = PaddingValues(start = 16.dp, end = 16.dp, top = 6.dp, bottom = 28.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                        items(UniqueKeys.unique(rows, "artifacts.page") { it.id }, key = { it.id }) { a ->
                            ArtifactRow(a) {
                                // as Android: back to the chat, open the artifact's own conversation, then the viewer over it
                                ctx.close()
                                a.conversationId?.let(ctx.controller::open)
                                host.open(ArtifactLibraryModel.refOf(a))
                            }
                        }
                        if (state.nextBefore != null) item("more") {
                            Box(Modifier.fillMaxWidth(), contentAlignment = Alignment.Center) {
                                BrainButton(stringResource(Res.string.artifacts_more), onClick = host.library::loadMore, enabled = !state.loadingMore, filled = false)
                            }
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun ArtifactRow(a: ArtifactSummary, onClick: () -> Unit) {
    val c = BrainTheme.colors
    val shape = RoundedCornerShape(Radii.tile)
    Column(Modifier.fillMaxWidth().clip(shape).background(c.s1).border(BorderStroke(1.dp, c.line), shape).clickable(onClick = onClick)) {
        // the strip: the artifact's kind (a live render of every row would need one web view each)
        Box(Modifier.fillMaxWidth().height(84.dp).background(c.s2).padding(horizontal = 16.dp, vertical = 12.dp)) {
            Icon(artifactIcon(a.type), null, Modifier.size(32.dp).align(Alignment.Center), tint = c.t3)
            Overline(artifactTypeLabel(a.type, a.language), Modifier.align(Alignment.BottomStart))
            if (a.latestVersion > 1) Text("v${a.latestVersion}", style = BrainType.mono, color = c.t3, modifier = Modifier.align(Alignment.BottomEnd))
        }
        Row(Modifier.padding(start = 16.dp, end = 16.dp, top = 12.dp, bottom = 14.dp), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
            Icon(artifactIcon(a.type), null, Modifier.size(20.dp), tint = c.t2)
            Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(3.dp)) {
                Text(a.title.ifBlank { a.type }, style = BrainType.cardTitle, color = c.t1, maxLines = 2, overflow = TextOverflow.Ellipsis)
                val sub = listOfNotNull(a.conversationTitle?.takeIf { it.isNotBlank() }, relativeAge(a.updatedAt))
                if (sub.isNotEmpty()) Text(sub.joinToString(" · "), style = BrainType.meta, color = c.t3, maxLines = 1, overflow = TextOverflow.Ellipsis)
            }
        }
    }
}

@Composable
private fun ArtifactSearchField(query: String, onQuery: (String) -> Unit) {
    val c = BrainTheme.colors
    Row(
        Modifier.fillMaxWidth().padding(horizontal = Space.gutter, vertical = Space.xs)
            .clip(RoundedCornerShape(Radii.row)).background(c.s2).padding(horizontal = Space.md, vertical = Space.sm),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Icon(Icons.Rounded.Search, null, Modifier.size(18.dp), tint = c.t3)
        Spacer(Modifier.size(Space.sm))
        Box(Modifier.weight(1f)) {
            if (query.isEmpty()) Text(stringResource(Res.string.artifacts_search), style = BrainType.body, color = c.t3)
            BasicTextField(
                value = query, onValueChange = onQuery, singleLine = true,
                textStyle = BrainType.body.copy(color = c.t1), cursorBrush = SolidColor(c.t1),
                keyboardOptions = KeyboardOptions(imeAction = ImeAction.Search), modifier = Modifier.fillMaxWidth(),
            )
        }
        if (query.isNotEmpty()) IconButton(onClick = { onQuery("") }, Modifier.size(24.dp)) {
            Icon(Icons.Rounded.Close, stringResource(Res.string.chat_search_clear), Modifier.size(16.dp), tint = c.t3)
        }
    }
}
