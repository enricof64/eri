package io.github.enricof64.eri.assist.voice.offline

import io.github.enricof64.eri.BuildConfig
import io.github.enricof64.eri.shared.assist.voice.offline.VoicePacks
import io.github.enricof64.eri.shared.assist.voice.offline.WakeWordSpec

/**
 * La parola di attivazione di questa build: `brain.wakeWord.label` e
 * `brain.wakeWord.keywords` in androidApp/build.gradle.kts (o le variabili
 * BRAIN_WAKE_WORD_LABEL / BRAIN_WAKE_WORD_KEYWORDS); vuote = [VoicePacks.WAKE_WORD].
 * La UI mostra sempre [label]: e' la parola che l'utente deve dire.
 */
object WakeWordConfig {
    val spec: WakeWordSpec by lazy { VoicePacks.wakeWord(BuildConfig.WAKE_WORD_LABEL, BuildConfig.WAKE_WORD_KEYWORDS) }
    val label: String get() = spec.label
}
