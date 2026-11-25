package io.github.enricof64.eri.chat.artifacts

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
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chat.R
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
    null -> Icons.Rounded.Widgets
}

/** "Web page", "Chart", "Code · kotlin"… */
@Composable
fun artifactTypeLabel(kind: ArtifactType?, language: String?): String {
    val base = stringResource(
        when (kind) {
            ArtifactType.HTML -> R.string.artifact_type_html
            ArtifactType.SVG -> R.string.artifact_type_svg
            ArtifactType.MERMAID -> R.string.artifact_type_mermaid
            ArtifactType.MARKDOWN -> R.string.artifact_type_markdown
            ArtifactType.CODE -> R.string.artifact_type_code
            ArtifactType.CHART -> R.string.artifact_type_chart
            ArtifactType.PDF -> R.string.artifact_type_pdf
            null -> R.string.artifact_type_other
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
        shape = androidx.compose.foundation.shape.RoundedCornerShape(20.dp),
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
