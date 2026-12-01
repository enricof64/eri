// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.ui

import androidx.compose.runtime.Composable
import androidx.compose.ui.platform.LocalContext
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.enricof64.eri.chat.chatContainer

/**
 * Studio → Skills (SPEC brain-assist §42): the screen is shared Compose now (`:core:chatui`, [StudioSkillsPanel], SPEC 502, so
 * iOS has it too); this only hands it the active profile's repository.
 */
@Composable
fun StudioSkills() {
    val app = LocalContext.current.chatContainer
    val active = app.profiles.state.collectAsStateWithLifecycle().value.active
    StudioSkillsPanel(app.repository, active?.id)
}
