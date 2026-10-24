package io.github.enricof64.eri.ui.profile

import android.content.Context
import android.content.Intent
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Code
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.core.net.toUri
import androidx.lifecycle.compose.LifecycleResumeEffect
import io.github.enricof64.eri.container
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.net.GithubApi
import io.github.enricof64.eri.shared.net.GithubStatus
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.Space
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.launch

/**
 * Profili → «GitHub» (SPEC brain-assist §89): «Connetti GitHub» for the active
 * profile. The sign-in is GitHub's page in the browser; GitHub sends it back to
 * the dashboard, which finishes it with the person's web session (a phone
 * token cannot finish it, by design). Back in the app the card re-reads the
 * state on resume. «Gestisci repo» opens GitHub's installation page.
 * Hidden when the server does not offer it (409/404) or for a shared account.
 */
@Composable
fun GithubCard(activeProfileId: String?) {
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    var st by remember(activeProfileId) { mutableStateOf<GithubStatus?>(null) }
    var hidden by remember(activeProfileId) { mutableStateOf(false) }
    var error by remember(activeProfileId) { mutableStateOf<String?>(null) }
    var busy by remember { mutableStateOf(false) }
    var reload by remember { mutableIntStateOf(0) }
    var confirm by remember { mutableStateOf(false) }

    suspend fun api(): GithubApi? {
        val s = ctx.container.profiles.state.value
        val p = s.profiles.firstOrNull { it.id == activeProfileId } ?: return null
        val token = ctx.container.profiles.token(p.id) ?: return null
        return GithubApi(p.serverUrl, token, ctx.container.http)
    }

    // back from the browser: GitHub → dashboard → here
    LifecycleResumeEffect(activeProfileId) { reload++; onPauseOrDispose { } }
    LaunchedEffect(activeProfileId, reload) {
        if (activeProfileId == null) return@LaunchedEffect
        try {
            val s = api()?.status() ?: return@LaunchedEffect
            st = s; hidden = !s.available; error = null
        } catch (e: CancellationException) {
            throw e
        } catch (e: BrainApiException) {
            if (e.status == 404 || e.status == 403 || e.status == 409) hidden = true else error = e.message
        } catch (e: Exception) {
            error = e.message ?: "errore"
        }
    }

    fun act(block: suspend (GithubApi) -> Unit) {
        busy = true
        scope.launch {
            try {
                api()?.let { block(it) }
                error = null
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                error = e.message ?: "errore"
            } finally {
                busy = false
            }
        }
    }

    val s = st
    if (hidden || activeProfileId == null || s == null) return
    Surface(
        color = MaterialTheme.colorScheme.surfaceContainer, shape = MaterialTheme.shapes.large,
        modifier = Modifier.fillMaxWidth().padding(horizontal = Space.lg),
    ) {
        Column(Modifier.padding(Space.lg)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Icon(Icons.Rounded.Code, null, tint = BrainTheme.colors.t2, modifier = Modifier.size(28.dp))
                Spacer(Modifier.width(Space.lg))
                Column(Modifier.weight(1f)) {
                    Text("GitHub", style = MaterialTheme.typography.titleSmall)
                    Text(
                        when {
                            s.broken != null -> "Collegamento scaduto: ricollega."
                            !s.connected -> "Collegalo una volta: lo usano Chat, Lavoro ed ERI Code."
                            s.installations.isEmpty() -> "Collegato come @${s.login} · nessun repo condiviso"
                            else -> "Collegato come @${s.login}"
                        },
                        style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
            }
            s.installations.forEach { i ->
                Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.fillMaxWidth()) {
                    Text(
                        "${i.account ?: "?"} · ${if (i.allRepos) "tutti i repo" else "repo scelti"}",
                        style = MaterialTheme.typography.bodyMedium, maxLines = 1, overflow = TextOverflow.Ellipsis,
                        modifier = Modifier.weight(1f),
                    )
                    i.manageUrl?.let { u -> TextButton(onClick = { ctx.openInBrowser(u) }) { Text("Gestisci repo") } }
                }
            }
            error?.let {
                Text(it, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.error)
            }
            Spacer(Modifier.height(Space.sm))
            Row(horizontalArrangement = Arrangement.spacedBy(Space.sm)) {
                if (!s.connected) {
                    Button(enabled = !busy, onClick = {
                        act { a -> ctx.openInBrowser(a.connect().url) }
                    }) { Text(if (s.broken != null) "Ricollega" else "Connetti GitHub") }
                } else {
                    s.installUrl?.let { u ->
                        TextButton(enabled = !busy, onClick = { ctx.openInBrowser(u) }) {
                            Text(if (s.installations.isEmpty()) "Scegli i repo" else "Aggiungi account")
                        }
                    }
                    TextButton(enabled = !busy, onClick = { confirm = true }) { Text("Disconnetti") }
                }
            }
            if (!s.connected) {
                Text(
                    "Si apre GitHub nel browser; al ritorno nella dashboard il collegamento si completa.",
                    style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
        }
    }

    if (confirm) {
        AlertDialog(
            onDismissRequest = { confirm = false },
            title = { Text("Disconnettere GitHub?") },
            text = { Text("ERI non vedrà più i tuoi repo. Le installazioni restano su GitHub.") },
            confirmButton = {
                TextButton(onClick = {
                    confirm = false
                    act { a -> a.disconnect(); st = a.status() }
                }) { Text("Disconnetti") }
            },
            dismissButton = { TextButton(onClick = { confirm = false }) { Text("Annulla") } },
        )
    }
}

/** A GitHub page in the browser (never a WebView: GitHub's sign-in stays GitHub's). */
private fun Context.openInBrowser(url: String) {
    if (!url.startsWith("https://")) return
    runCatching {
        startActivity(Intent(Intent.ACTION_VIEW, url.toUri()).addCategory(Intent.CATEGORY_BROWSABLE)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
    }
}
