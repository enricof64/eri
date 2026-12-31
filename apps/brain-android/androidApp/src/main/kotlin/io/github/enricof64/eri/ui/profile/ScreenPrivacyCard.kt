// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.ui.profile

import androidx.compose.foundation.layout.Column
import io.github.enricof64.eri.R
import androidx.compose.ui.res.stringResource
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Add
import androidx.compose.material.icons.rounded.DeleteOutline
import androidx.compose.material.icons.rounded.VisibilityOff
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.enricof64.eri.container
import io.github.enricof64.eri.shared.profile.assistantSentenceName
import io.github.enricof64.eri.shared.assist.vision.ExcludedAppsStore
import io.github.enricof64.eri.ui.theme.BrainColors
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.Space

/**
 * P3 «Occhi»: scheda nel foglio dei profili con l'elenco delle app per cui
 * l'Assist non manda MAI né testo dello schermo né screenshot. L'elenco è della
 * persona: sta sul server e si modifica anche sul web (Impostazioni → Telefono e
 * app, SPEC brain-assist §182); qui la copia del telefono, valida offline. Le
 * finestre FLAG_SECURE sono escluse sempre, senza elenco.
 */
@Composable
fun ScreenPrivacyCard(modifier: Modifier = Modifier) {
    val ctx = LocalContext.current
    val store = ctx.container.excludedApps
    val assistant = remember { runCatching { ctx.container.profiles.assistantSentenceName() }.getOrDefault("ERI") }
    val patterns by store.patterns.collectAsStateWithLifecycle()
    var editing by remember { mutableStateOf(false) }
    Surface(
        color = MaterialTheme.colorScheme.surfaceContainer, shape = MaterialTheme.shapes.large,
        modifier = modifier.fillMaxWidth().padding(horizontal = Space.lg),
    ) {
        Row(Modifier.padding(Space.lg), verticalAlignment = Alignment.CenterVertically) {
            Icon(Icons.Rounded.VisibilityOff, null, tint = BrainTheme.colors.t2, modifier = Modifier.size(28.dp))
            Spacer(Modifier.width(Space.lg))
            Column(Modifier.weight(1f)) {
                Text(stringResource(R.string.spriv_title), style = MaterialTheme.typography.titleSmall)
                Text(
                    stringResource(R.string.spriv_sub, assistant, patterns.size),
                    style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
            Spacer(Modifier.width(Space.md))
            OutlinedButton(onClick = { editing = true }) { Text(stringResource(R.string.spriv_edit)) }
        }
    }
    if (editing) ExcludedAppsDialog(store, patterns) { editing = false }
}

@Composable
private fun ExcludedAppsDialog(store: ExcludedAppsStore, patterns: List<String>, onDismiss: () -> Unit) {
    var input by remember { mutableStateOf("") }
    var invalid by remember { mutableStateOf(false) }
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(stringResource(R.string.spriv_dialog_title)) },
        text = {
            Column {
                Text(
                    stringResource(R.string.spriv_dialog_body),
                    style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
                Spacer(Modifier.size(Space.md))
                Row(verticalAlignment = Alignment.CenterVertically) {
                    OutlinedTextField(
                        value = input, onValueChange = { input = it.take(120); invalid = false },
                        singleLine = true, label = { Text(stringResource(R.string.spriv_package)) },
                        isError = invalid,
                        supportingText = if (invalid) ({ Text(stringResource(R.string.spriv_invalid)) }) else null,
                        modifier = Modifier.weight(1f),
                    )
                    IconButton(onClick = {
                        if (store.add(input)) input = "" else invalid = true
                    }, enabled = input.isNotBlank()) { Icon(Icons.Rounded.Add, stringResource(R.string.spriv_add)) }
                }
                LazyColumn(Modifier.heightIn(max = 320.dp)) {
                    items(patterns, key = { it }) { p ->
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Text(p, style = MaterialTheme.typography.bodyMedium, modifier = Modifier.weight(1f))
                            IconButton(onClick = { store.remove(p) }) { Icon(Icons.Rounded.DeleteOutline, stringResource(R.string.spriv_remove, p)) }
                        }
                    }
                }
            }
        },
        confirmButton = { TextButton(onClick = onDismiss) { Text("Fatto") } },
        dismissButton = { TextButton(onClick = { store.resetDefaults() }) { Text("Ripristina") } },
    )
}
