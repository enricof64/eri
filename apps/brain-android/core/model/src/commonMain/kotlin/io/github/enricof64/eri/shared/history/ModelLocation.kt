package io.github.enricof64.eri.shared.history

/**
 * Where a model answers from — the single tag every picker shows next to a
 * model's name (ERI Chat, ERI Code, web): [SERVER] (the owner's own server,
 * registry models that are not cloud/paid), [LOCAL] (on this device — a
 * generic word, not "phone": a future desktop app has its own local models
 * too), or [API] (a paid, bring-your-own-key cloud provider).
 */
enum class ModelLocation { SERVER, LOCAL, API }

/**
 * The registry row's location: any cloud or paid model is [ModelLocation.API],
 * everything else runs on the owner's own server. The on-device ("local")
 * entry is not a registry row at all — callers use [ModelLocation.LOCAL]
 * directly for it.
 */
fun CodeModelInfo.location(): ModelLocation = if (cloud || paid) ModelLocation.API else ModelLocation.SERVER
