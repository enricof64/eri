// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.ui.theme

import androidx.compose.runtime.Composable
import androidx.compose.runtime.ReadOnlyComposable
import androidx.compose.runtime.compositionLocalOf
import io.github.enricof64.eri.shared.model.AssistantNames

/**
 * The name of the person's assistant (resolved by the server, `/v1/me`). Each app provides it at its root; the default
 * is empty (= not provided: [assistantLabel] then reads «ERI», exactly as before, and a module can use its own generic fallback).
 * ERI stays the name of the product and of its modules; this is only the speaker's voice.
 */
val LocalAssistantName = compositionLocalOf { "" }

/** The name ready to be placed in a sentence: isolated against bidi reordering (the server strips bidi controls). */
@Composable
@ReadOnlyComposable
fun assistantLabel(): String = AssistantNames.isolate(LocalAssistantName.current.ifBlank { "ERI" })
