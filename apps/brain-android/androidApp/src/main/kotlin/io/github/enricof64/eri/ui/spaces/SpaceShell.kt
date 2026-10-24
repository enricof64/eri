package io.github.enricof64.eri.ui.spaces

import android.widget.Toast
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Workspaces
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.enricof64.eri.AppContainer
import io.github.enricof64.eri.R
import io.github.enricof64.eri.container
import io.github.enricof64.eri.shared.spaces.Space
import io.github.enricof64.eri.shared.spaces.SpaceRules
import io.github.enricof64.eri.shared.spaces.SpaceSnapshot
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.components.SpaceOption
import io.github.enricof64.eri.ui.components.SpaceSwitcher
import io.github.enricof64.eri.ui.sections.AppSection
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import kotlinx.coroutines.launch

/**
 * Second Brain and spaces (SPEC §56, design §7.1). In a work space the app
 * switches only the sections whose data the server keeps per space; the rest
 * is personal and says so instead of showing personal data under a work tint.
 */
object SecondBrainSpaces {
    val SPACE_AWARE: Set<AppSection> = setOf(
        AppSection.MEMORIE, AppSection.DIARIO, AppSection.DOCUMENTI, AppSection.NOTIFICHE,
        AppSection.SISTEMA, AppSection.SPAZI,
    )

    /** Whether [section] is offered: «Spazi» needs the server's spaces; in a work space only the space-aware ones. */
    fun offered(section: AppSection, snapshot: SpaceSnapshot): Boolean = when {
        section == AppSection.SPAZI -> snapshot.enabled
        SpaceRules.activeWork(snapshot) != null -> section in SPACE_AWARE
        else -> true
    }

    /** Switches [profileId] to [spaceId] (null = personal) and says so. */
    suspend fun select(app: AppContainer, context: android.content.Context, profileId: String, spaceId: String?) {
        val r = runCatching { app.spaces.select(profileId, spaceId) }
        val text = r.fold(
            { sp -> context.getString(R.string.space_switched, sp?.name ?: context.getString(R.string.space_personal)) },
            { context.getString(R.string.space_unavailable) },
        )
        Toast.makeText(context, text, Toast.LENGTH_SHORT).show()
        io.github.enricof64.eri.inbox.Inbox.refreshAsync(app)
    }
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

/** The active work space; null = personal (also with spaces off). */
@Composable
fun activeWorkSpace(): Space? = SpaceRules.activeWork(rememberSpaces())

/** «Personale ▾» / «Lavoro ▾» in the header; nothing at all with one space or spaces off. */
@Composable
fun SecondBrainSpaceSwitcher(modifier: Modifier = Modifier) {
    val ctx = LocalContext.current
    val app = ctx.container
    val snap = rememberSpaces()
    if (!SpaceRules.switcherVisible(snap)) return
    val scope = rememberCoroutineScope()
    val personal = stringResource(R.string.space_personal)
    val options = snap.spaces.map { SpaceOption(it.id, if (it.isWork) it.name else personal, it.isWork, it.color) }
    val active = SpaceRules.activeWork(snap)
    SpaceSwitcher(
        options = options,
        activeId = active?.id ?: options.firstOrNull { !it.work }?.id,
        onSelect = { o ->
            val pid = app.profiles.state.value.active?.id ?: return@SpaceSwitcher
            scope.launch { SecondBrainSpaces.select(app, ctx, pid, if (o.work) o.id else null) }
        },
        description = stringResource(R.string.space_switcher_label, active?.name ?: personal),
        modifier = modifier,
    )
}

/** What a personal section shows inside a work space: what it is, and the way back. */
@Composable
fun PersonalOnly(title: String, modifier: Modifier = Modifier) {
    val ctx = LocalContext.current
    val app = ctx.container
    val scope = rememberCoroutineScope()
    val space = activeWorkSpace()
    Column(
        modifier.fillMaxSize().padding(32.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp, Alignment.CenterVertically),
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        Icon(Icons.Rounded.Workspaces, null, tint = BrainTheme.colors.t3, modifier = Modifier.size(36.dp))
        Text(stringResource(R.string.space_personal_only_title, title), style = BrainType.cardTitle, color = BrainTheme.colors.t1, textAlign = TextAlign.Center)
        Text(stringResource(R.string.space_personal_only_body, space?.name ?: ""), style = BrainType.bodySmall,
            color = BrainTheme.colors.t2, textAlign = TextAlign.Center)
        BrainButton(stringResource(R.string.space_back_to_personal), {
            val pid = app.profiles.state.value.active?.id ?: return@BrainButton
            scope.launch { SecondBrainSpaces.select(app, ctx, pid, null) }
        })
    }
}
