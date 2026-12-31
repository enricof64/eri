// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.artifacts

import io.github.enricof64.eri.ui.theme.Radii
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.AccountTree
import androidx.compose.material.icons.rounded.BarChart
import androidx.compose.material.icons.rounded.Code
import androidx.compose.material.icons.rounded.Description
import androidx.compose.material.icons.rounded.Image
import androidx.compose.material.icons.rounded.Language
import androidx.compose.material.icons.rounded.PictureAsPdf
import androidx.compose.material.icons.rounded.AttachFile
import androidx.compose.material.icons.rounded.Slideshow
import androidx.compose.material.icons.rounded.TableChart
import androidx.compose.material.icons.rounded.Widgets
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.shared.history.ArtifactRef
import io.github.enricof64.eri.shared.history.ArtifactType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.chatui.resources.*

fun artifactIcon(kind: ArtifactType?): ImageVector = when (kind) {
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
fun artifactTypeLabel(kind: ArtifactType?, language: String?): String {
    val base = stringResource(
        when (kind) {
            ArtifactType.HTML -> Res.string.artifact_type_html
            ArtifactType.SVG -> Res.string.artifact_type_svg
            ArtifactType.MERMAID -> Res.string.artifact_type_mermaid
            ArtifactType.MARKDOWN -> Res.string.artifact_type_markdown
            ArtifactType.CODE -> Res.string.artifact_type_code
            ArtifactType.CHART -> Res.string.artifact_type_chart
            ArtifactType.PDF -> Res.string.artifact_type_pdf
            ArtifactType.DOCX -> Res.string.artifact_type_docx
            ArtifactType.XLSX -> Res.string.artifact_type_xlsx
            ArtifactType.PPTX -> Res.string.artifact_type_pptx
            ArtifactType.FILE -> Res.string.artifact_type_file
            null -> Res.string.artifact_type_other
        },
    )
    return if (kind == ArtifactType.CODE && !language.isNullOrBlank()) "$base · $language" else base
}

/** The card under an assistant message: icon by type, title, version, "Open". */
@Composable
fun ArtifactCard(ref: ArtifactRef, selected: Boolean, onOpen: (ArtifactRef) -> Unit, modifier: Modifier = Modifier) {
    val scheme = MaterialTheme.colorScheme
    Surface(
        onClick = { onOpen(ref) },
        shape = androidx.compose.foundation.shape.RoundedCornerShape(Radii.tile),
        color = io.github.enricof64.eri.ui.theme.BrainTheme.colors.s1,
        border = BorderStroke(1.dp, if (selected) io.github.enricof64.eri.ui.theme.BrainTheme.colors.t1 else io.github.enricof64.eri.ui.theme.BrainTheme.colors.line),
        modifier = modifier.widthIn(max = 420.dp).fillMaxWidth(),
    ) {
        Row(Modifier.padding(start = Space.md, end = Space.xs, top = Space.sm, bottom = Space.sm), verticalAlignment = Alignment.CenterVertically) {
            Icon(artifactIcon(ref.kind), null, Modifier.size(22.dp), tint = io.github.enricof64.eri.ui.theme.BrainTheme.colors.t2)
            Spacer(Modifier.width(Space.md))
            Column(Modifier.weight(1f)) {
                Text(ref.title.ifBlank { artifactTypeLabel(ref.kind, ref.language) }, style = MaterialTheme.typography.titleSmall,
                    maxLines = 1, overflow = TextOverflow.Ellipsis)
                Text(stringResource(Res.string.artifact_card_subtitle, artifactTypeLabel(ref.kind, ref.language), ref.version),
                    style = MaterialTheme.typography.labelSmall, color = scheme.onSurfaceVariant, maxLines = 1, overflow = TextOverflow.Ellipsis)
            }
            TextButton(onClick = { onOpen(ref) }) { Text(stringResource(Res.string.artifact_open)) }
        }
    }
}
