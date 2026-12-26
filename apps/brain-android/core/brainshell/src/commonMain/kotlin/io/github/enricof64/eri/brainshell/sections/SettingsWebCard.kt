// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.brainshell.sections

import io.github.enricof64.eri.ui.theme.assistantLabel
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.OpenInNew
import androidx.compose.material.icons.rounded.Language
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalUriHandler
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.brainshell.resources.*
import io.github.enricof64.eri.shared.model.IntegrationsUi
import io.github.enricof64.eri.ui.components.BrainCard
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import org.jetbrains.compose.resources.stringResource

/** The pages of the web settings that the owner edits there (SPEC §408): notifications and proactive ERI, memory access, linked apps, chat and models. */
enum class WebSettingsPage(val section: String) { NOTIFICATIONS("proattivo"), MEMORY("memaccess"), LINKS("collegamenti"), CHAT("chat") }

/** Where a page of the web settings is, or null when the server's web address is not known or not https. Ids are the legacy ones the web keeps for ever. */
fun webSettingsLink(webBase: String?, page: WebSettingsPage): String? =
    IntegrationsUi.link(webBase, IntegrationsUi.settingsPath(page.section))

/**
 * «More settings on the web»: ERI Brain on iOS does not rebuild Android's settings cards (the owner's rule: settings are edited on the web),
 * it opens the page of the web settings instead.
 */
@Composable
fun SettingsWebCard(backend: SectionsBackend) {
    val c = BrainTheme.colors
    val uri = LocalUriHandler.current
    var base by remember { mutableStateOf<String?>(null) }
    var asked by remember { mutableStateOf(false) }
    LaunchedEffect(backend) { base = runCatching { backend.webBase() }.getOrNull(); asked = true }
    BrainCard {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
            Icon(Icons.Rounded.Language, null, tint = c.t2, modifier = Modifier.size(28.dp))
            Column(Modifier.weight(1f)) {
                Text(stringResource(Res.string.settings_web_title), style = BrainType.cardTitle, color = c.t1)
                Text(stringResource(Res.string.settings_web_blurb, assistantLabel()), style = BrainType.bodySmall, color = c.t2)
            }
        }
        if (asked && base == null) {
            Text(stringResource(Res.string.settings_web_unknown), style = BrainType.bodySmall, color = c.t3, modifier = Modifier.padding(top = 10.dp))
        } else {
            WebSettingsPage.entries.forEach { page ->
                HorizontalDivider(Modifier.padding(top = 10.dp), color = c.line)
                val url = webSettingsLink(base, page)
                Row(
                    Modifier.fillMaxWidth().clickable(enabled = url != null) { url?.let { runCatching { uri.openUri(it) } } }.padding(top = 10.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Text(
                        stringResource(when (page) {
                            WebSettingsPage.NOTIFICATIONS -> Res.string.settings_web_notifications
                            WebSettingsPage.MEMORY -> Res.string.settings_web_memory
                            WebSettingsPage.LINKS -> Res.string.settings_web_links
                            WebSettingsPage.CHAT -> Res.string.settings_web_chat
                        }, assistantLabel()),
                        style = BrainType.body, color = c.t1, modifier = Modifier.weight(1f),
                    )
                    Icon(Icons.AutoMirrored.Rounded.OpenInNew, null, tint = c.t3, modifier = Modifier.size(18.dp))
                }
            }
        }
    }
}
