// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.history

/**
 * Where a model answers from — the single tag every picker shows next to a
 * model's name (ERI Chat, ERI Code, web): [SERVER] (the owner's own server,
 * registry models that are not cloud/paid), [LOCAL] (on this device — a
 * generic word, not "phone": a future desktop app has its own local models
 * too), or [API] (a paid, bring-your-own-key cloud provider).
 */
enum class ModelLocation { SERVER, LOCAL, API }

private val NAMED_WITH_LOCATION = Regex("""\s[-\u2013\u00b7]\s*(locale|local|api|telefono|phone|server)$""", RegexOption.IGNORE_CASE)

/** The name already says where the model runs («Qwen 3.8 27B - locale», «Claude Opus 5.5 - API»). */
fun modelNameHasLocation(name: String): Boolean = NAMED_WITH_LOCATION.containsMatchIn(name)

/**
 * The picker's one line of a model, the same on the web and in every app: the server names
 * a model with where it runs; [tag] (the location's word) completes a name that came without
 * it (an older server).
 */
fun pickerText(label: String, tag: String): String =
    if (tag.isBlank() || modelNameHasLocation(label)) label else "$label - $tag"

/**
 * The registry row's location: any cloud or paid model is [ModelLocation.API],
 * everything else runs on the owner's own server. The on-device ("local")
 * entry is not a registry row at all — callers use [ModelLocation.LOCAL]
 * directly for it.
 */
fun CodeModelInfo.location(): ModelLocation = if (cloud || paid) ModelLocation.API else ModelLocation.SERVER
