package io.github.enricof64.eri.ui.spaces

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.selection.toggleable
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.scale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.enricof64.eri.R
import io.github.enricof64.eri.container
import io.github.enricof64.eri.shared.spaces.SpaceSnapshot
import io.github.enricof64.eri.ui.sections.AppSection
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.work.WorkLens
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.brainshell.resources.Res
import io.github.enricof64.eri.brainshell.resources.*

/**
 * Second Brain and spaces (SPEC §56, §131). There is no active space: the
 * personal shell is personal, the Lavoro shell («Modalità Lavoro») reads every
 * work space and names the space of each project, ticket or view it opens.
 */
object SecondBrainSpaces {
    /** Whether [section] is offered: «Spazi» needs the server's spaces; every other section always. */
    fun offered(section: AppSection, snapshot: SpaceSnapshot): Boolean =
        section != AppSection.SPAZI || snapshot.enabled
}

/** The active profile's spaces, refreshed from the server when the profile changes. */
@Composable
fun rememberSpaces(): SpaceSnapshot {
    val app = LocalContext.current.container
    val profiles by app.profiles.state.collectAsStateWithLifecycle()
    val all by app.spaces.state.collectAsStateWithLifecycle()
    val pid = profiles.active?.id
    LaunchedEffect(pid) { if (pid != null) runCatching { app.repository.refreshSpaces() } }
    return pid?.let { all[it] } ?: SpaceSnapshot()
}

/**
 * «Modalità Lavoro» of the active profile on this device (SPEC §131). While the
 * device has no choice of its own, the person's `work_mode` (chat prefs, set on
 * the web) is the default.
 */
@Composable
fun rememberWorkLens(snap: SpaceSnapshot): Boolean {
    val app = LocalContext.current.container
    val profiles by app.profiles.state.collectAsStateWithLifecycle()
    val all by app.workLens.state.collectAsStateWithLifecycle()
    val pid = profiles.active?.id
    val available = WorkLens.available(snap)
    LaunchedEffect(pid, available) {
        if (pid != null && available && !app.workLens.hasChoice(pid)) {
            runCatching { app.repository.history().chatPrefs() }.getOrNull()?.let { app.workLens.setDefault(pid, it.workMode) }
        }
    }
    return pid != null && all[pid] == true
}

/** The «Modalità Lavoro» switch, where the space switcher was: shown only with at least one work space. */
@Composable
fun WorkLensToggle(modifier: Modifier = Modifier) {
    val app = LocalContext.current.container
    val snap = rememberSpaces()
    if (!WorkLens.available(snap)) return
    val profiles by app.profiles.state.collectAsStateWithLifecycle()
    val all by app.workLens.state.collectAsStateWithLifecycle()
    val pid = profiles.active?.id ?: return
    val on = all[pid] == true
    val cd = stringResource(Res.string.work_lens)
    Row(
        modifier.heightIn(min = 44.dp).clip(CircleShape)
            .toggleable(value = on, role = Role.Switch) { app.workLens.set(pid, it) }
            .semantics { contentDescription = cd }
            .padding(start = 10.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(2.dp),
    ) {
        Text(stringResource(Res.string.work_lens_short), style = BrainType.label, color = BrainTheme.colors.t1)
        Switch(checked = on, onCheckedChange = null, modifier = Modifier.scale(0.75f))
    }
}
