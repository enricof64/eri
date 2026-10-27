package io.github.enricof64.eri.chat.ui

import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import io.github.enricof64.eri.chat.R
import io.github.enricof64.eri.chat.data.HistorySource
import io.github.enricof64.eri.shared.history.ChatPrefs
import io.github.enricof64.eri.ui.components.BrainSwitch
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.Space
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.launch

/**
 * «Tono ironico» in ERI Chat's account page (SPEC §37.3): a person's chat
 * preference, stored on the server. Hidden while not loaded, and with an older
 * server that does not know it (`ironic_tone` absent).
 */
@Composable
fun ChatToneSection(source: HistorySource, modifier: Modifier = Modifier) {
    var prefs by remember { mutableStateOf<ChatPrefs?>(null) }
    var error by remember { mutableStateOf<String?>(null) }
    val scope = rememberCoroutineScope()
    LaunchedEffect(source) {
        prefs = try {
            source.chatPrefs()
        } catch (e: CancellationException) {
            throw e
        } catch (_: Exception) {
            null
        }
    }
    val current = prefs ?: return
    val on = current.ironicTone ?: return
    Surface(shape = MaterialTheme.shapes.large, color = BrainTheme.colors.s2, modifier = modifier.fillMaxWidth()) {
        Column(Modifier.padding(Space.md)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Column(Modifier.weight(1f)) {
                    Text(stringResource(R.string.ironic_tone_title), style = MaterialTheme.typography.titleSmall)
                    Text(stringResource(R.string.ironic_tone_body), style = MaterialTheme.typography.bodySmall, color = BrainTheme.colors.t2)
                }
                BrainSwitch(checked = on, onCheckedChange = { want ->
                    prefs = current.copy(ironicTone = want)          // optimistic
                    error = null
                    scope.launch {
                        try {
                            // only this field: null fields are not encoded, the server keeps the others
                            val saved = source.setChatPrefs(ChatPrefs(showThinking = current.showThinking, ironicTone = want))
                            prefs = saved.copy(ironicTone = saved.ironicTone ?: want)
                        } catch (e: CancellationException) {
                            throw e
                        } catch (e: Exception) {
                            prefs = current
                            error = e.message ?: e::class.simpleName ?: ""
                        }
                    }
                })
            }
            error?.let {
                Text(stringResource(R.string.ironic_tone_error, it), style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.error, modifier = Modifier.padding(top = Space.xs))
            }
        }
    }
}
