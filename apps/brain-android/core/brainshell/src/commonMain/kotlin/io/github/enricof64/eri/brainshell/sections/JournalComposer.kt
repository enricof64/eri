package io.github.enricof64.eri.brainshell.sections

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.brainshell.resources.*
import io.github.enricof64.eri.today.errorMessage
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.components.BrainCard
import io.github.enricof64.eri.ui.platform.rememberToaster
import org.jetbrains.compose.resources.stringResource

/** «Write an entry» at the top of Diario: a field and Save; the text is cleared when the server has it, kept when it does not. */
@Composable
internal fun JournalComposer(writer: JournalWriter) {
    val ui by writer.state.collectAsState()
    var text by remember { mutableStateOf("") }
    val toast = rememberToaster()
    val saved = stringResource(Res.string.journal_saved)
    val failed = (ui.notice as? JournalNotice.Failed)?.let { errorMessage(it.kind) }
    LaunchedEffect(ui.notice) {
        when (ui.notice) {
            JournalNotice.Saved -> toast(saved)
            is JournalNotice.Failed -> toast(failed.orEmpty())
            null -> return@LaunchedEffect
        }
        writer.noticeShown()
    }
    LaunchedEffect(ui.savedCount) { if (ui.savedCount > 0) text = "" }
    BrainCard {
        OutlinedTextField(
            text, { text = it }, Modifier.fillMaxWidth().heightIn(min = 96.dp),
            label = { Text(stringResource(Res.string.journal_hint)) },
        )
        Row(Modifier.fillMaxWidth().padding(top = 10.dp), horizontalArrangement = Arrangement.End, verticalAlignment = Alignment.CenterVertically) {
            BrainButton(stringResource(Res.string.journal_save), { writer.add(text) }, enabled = text.isNotBlank() && !ui.saving)
        }
    }
}
