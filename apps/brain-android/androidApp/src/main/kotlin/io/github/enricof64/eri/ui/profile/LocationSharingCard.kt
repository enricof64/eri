// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.ui.profile

import androidx.compose.foundation.layout.Column
import io.github.enricof64.eri.R
import androidx.compose.ui.res.stringResource
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.LocationOff
import androidx.compose.material.icons.rounded.LocationOn
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.Icon
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.container
import io.github.enricof64.eri.shared.profile.assistantSentenceName
import io.github.enricof64.eri.shared.model.LocationSharing
import io.github.enricof64.eri.shared.model.LocationSharingUpdate
import io.github.enricof64.eri.ui.theme.BrainColors
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.Space
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.launch

/**
 * «Condividi la mia posizione con la famiglia»: il consenso che ERI controlla
 * prima di dire a un altro dove sei (strumento `location`, 2026-10-07).
 * Sta sul SERVER (`/v1/app/location/sharing`), per il profilo attivo: lo cambia
 * solo la persona stessa. Seconda opzione: essere avvisati quando ERI mostra la
 * posizione a qualcuno.
 */
@Composable
fun LocationSharingCard(activeProfileId: String?) {
    val ctx = LocalContext.current
    val assistant = remember { runCatching { ctx.container.profiles.assistantSentenceName() }.getOrDefault("ERI") }
    val repo = ctx.container.sections
    val scope = rememberCoroutineScope()
    var data by remember(activeProfileId) { mutableStateOf<LocationSharing?>(null) }
    var error by remember(activeProfileId) { mutableStateOf<String?>(null) }
    var busy by remember { mutableStateOf(false) }

    LaunchedEffect(activeProfileId) {
        if (activeProfileId == null) return@LaunchedEffect
        try {
            data = repo.api().locationSharing(); error = null
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            // Un profilo di gruppo non ha una posizione propria (403): la scheda si nasconde.
            error = e.message ?: "errore"
        }
    }

    fun update(body: LocationSharingUpdate) {
        busy = true
        scope.launch {
            try {
                data = repo.api().setLocationSharing(body); error = null
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                error = e.message ?: "errore"
            } finally {
                busy = false
            }
        }
    }

    val d = data ?: return
    val on = d.sharesWithFamily
    Surface(
        color = MaterialTheme.colorScheme.surfaceContainer, shape = MaterialTheme.shapes.large,
        modifier = Modifier.fillMaxWidth().padding(horizontal = Space.lg),
    ) {
        Column(Modifier.padding(Space.lg)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Icon(
                    if (on) Icons.Rounded.LocationOn else Icons.Rounded.LocationOff, null,
                    tint = if (on) BrainTheme.colors.aqua else BrainTheme.colors.amber, modifier = Modifier.size(28.dp),
                )
                Spacer(Modifier.width(Space.lg))
                Column(Modifier.weight(1f)) {
                    Text(stringResource(R.string.locshare_title), style = MaterialTheme.typography.titleSmall)
                    Text(
                        when {
                            d.dawarichConnected == false -> stringResource(R.string.locshare_no_dawarich)
                            on -> stringResource(R.string.locshare_on, assistant)
                            else -> stringResource(R.string.locshare_off, assistant)
                        },
                        style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
                Spacer(Modifier.width(Space.md))
                Switch(
                    checked = on, enabled = !busy,
                    onCheckedChange = { update(LocationSharingUpdate(shareWith = if (it) listOf("family") else emptyList())) },
                )
            }
            if (on) {
                Spacer(Modifier.height(Space.sm))
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(
                        stringResource(R.string.locshare_notify, assistant),
                        style = MaterialTheme.typography.bodyMedium, modifier = Modifier.weight(1f),
                    )
                    Switch(
                        checked = d.notifyOnLookup, enabled = !busy,
                        onCheckedChange = { update(LocationSharingUpdate(notifyOnLookup = it)) },
                    )
                }
            }
            val shown = d.recentLookups.filter { it.outcome == "shown" }
            if (shown.isNotEmpty()) {
                val who = shown.mapNotNull { it.requesterName?.takeIf { n -> n.isNotBlank() } ?: it.requester }.distinct()
                Text(
                    stringResource(R.string.locshare_recent, shown.size, who.joinToString(", ")),
                    style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                    modifier = Modifier.padding(top = Space.sm),
                )
            }
            error?.let {
                Text(it, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.error,
                    modifier = Modifier.padding(top = Space.sm))
            }
        }
    }
}
