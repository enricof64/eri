// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.ui.profile

import android.content.Context
import io.github.enricof64.eri.R
import androidx.compose.ui.res.stringResource
import android.content.Intent
import android.net.Uri
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.ChevronRight
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.container
import io.github.enricof64.eri.shared.model.Integrations
import io.github.enricof64.eri.shared.model.IntegrationsUi
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import kotlinx.coroutines.CancellationException

/**
 * Connections card on the profile sheet: shows integrations summary (connected/to-do)
 * and linked rows to Skill editor, GitHub settings, and the web Settings › Connections page.
 */
@Composable
fun LinksCard(activeProfileId: String?) {
    val ctx = LocalContext.current
    val app = ctx.container
    var ints by remember(activeProfileId) { mutableStateOf<Integrations?>(null) }

    LaunchedEffect(activeProfileId) {
        try {
            ints = app.sections.api().integrations()
        } catch (e: CancellationException) {
            throw e
        } catch (_: Exception) {
            ints = null
        }
    }

    val c = BrainTheme.colors
    Surface(
        color = MaterialTheme.colorScheme.surfaceContainer,
        shape = MaterialTheme.shapes.large,
        modifier = Modifier.fillMaxWidth().padding(horizontal = Space.lg),
    ) {
        Column(Modifier.padding(Space.lg)) {
            Text(stringResource(R.string.links_title), style = MaterialTheme.typography.titleSmall, color = c.t1)
            val (connected, needsAction) = IntegrationsUi.summary(ints?.items.orEmpty())
            val subtitle = if (ints != null) {
                stringResource(R.string.links_summary, connected, needsAction)
            } else {
                stringResource(R.string.links_on_web)
            }
            Text(subtitle, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            Spacer(Modifier.height(Space.md))

            // Row 1: Skills
            LinkRow(
                title = stringResource(R.string.links_skills),
                subtitle = stringResource(R.string.links_skills_sub),
                enabled = ints?.webBase != null,
                onClick = {
                    val url = IntegrationsUi.link(ints?.webBase, IntegrationsUi.studioPath("skills"))
                    url?.let { ctx.openWeb(it) }
                },
            )

            // Row 2: GitHub
            val githubItem = ints?.items?.firstOrNull { it.id == "github_connect" || it.id == "github_app" }
            val githubSubtitle = if (githubItem != null) {
                stringResource(R.string.links_github_sub, IntegrationsUi.stateLabel(githubItem.state), IntegrationsUi.placeLabel(githubItem.route) ?: stringResource(R.string.links_web))
            } else {
                stringResource(R.string.links_github_connect)
            }
            val githubPath = githubItem?.webPath ?: IntegrationsUi.settingsPath("collegamenti")
            LinkRow(
                title = "GitHub",
                subtitle = githubSubtitle,
                enabled = IntegrationsUi.link(ints?.webBase, githubPath) != null,
                onClick = {
                    val url = IntegrationsUi.link(ints?.webBase, githubPath)
                    url?.let { ctx.openWeb(it) }
                },
            )

            // Row 3: All connections
            LinkRow(
                title = stringResource(R.string.links_all),
                subtitle = stringResource(R.string.links_all_sub),
                enabled = ints?.webBase != null,
                onClick = {
                    val url = IntegrationsUi.link(ints?.webBase, IntegrationsUi.settingsPath("collegamenti"))
                    url?.let { ctx.openWeb(it) }
                },
            )
        }
    }
}

@Composable
private fun LinkRow(
    title: String,
    subtitle: String,
    enabled: Boolean,
    onClick: () -> Unit,
) {
    val c = BrainTheme.colors
    Row(
        Modifier
            .fillMaxWidth()
            .clickable(enabled = enabled) { onClick() }
            .padding(vertical = Space.md),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Column(Modifier.weight(1f)) {
            Text(title, style = BrainType.body, color = c.t1)
            Text(subtitle, style = BrainType.meta, color = c.t3)
        }
        Icon(Icons.Rounded.ChevronRight, null, tint = c.t3, modifier = Modifier.size(20.dp))
    }
}

/** Opens an https link in the browser; anything else is ignored. */
internal fun Context.openWeb(url: String) {
    if (!url.startsWith("https://")) return
    runCatching { startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(url)).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)) }
}
