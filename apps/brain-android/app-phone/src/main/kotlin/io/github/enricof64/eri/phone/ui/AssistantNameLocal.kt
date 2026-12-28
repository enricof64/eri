// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone.ui

import androidx.compose.runtime.Composable
import androidx.compose.runtime.staticCompositionLocalOf
import io.github.enricof64.eri.phone.domain.AssistantFavourite
import io.github.enricof64.eri.shared.model.AssistantNames

/**
 * The assistant's name (cached `/v1/me` `assistant_name`) for every screen of this app, so no label hard-codes «ERI» where it
 * means the assistant. Provided once per window (main screen, in-call screen); «ERI» only until a name is known.
 */
val LocalAssistantName = staticCompositionLocalOf { AssistantFavourite.DEFAULT_NAME }

/** The name ready to drop into a sentence: bidi-isolated, never blank. */
@Composable
fun assistantLabel(): String = AssistantNames.isolate(LocalAssistantName.current).ifEmpty { AssistantFavourite.DEFAULT_NAME }
