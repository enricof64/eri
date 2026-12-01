// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.assist.voice.offline

import io.github.enricof64.eri.BuildConfig
import io.github.enricof64.eri.shared.assist.voice.offline.VoicePacks
import io.github.enricof64.eri.shared.assist.voice.offline.WakeWordSpec

/**
 * La parola di attivazione in uso: quella scelta nelle impostazioni
 * ([VoicePacks.WAKE_WORDS], predefinita «Ehi ERI»), a meno che la build ne
 * imponga una con `brain.wakeWord.keywords` in androidApp/build.gradle.kts (o
 * BRAIN_WAKE_WORD_KEYWORDS): allora le impostazioni non offrono scelta.
 * La UI mostra sempre [WakeWordSpec.label]: e' la frase che l'utente deve dire.
 */
object WakeWordConfig {
    /** La build impone la sua parola: niente scelta nelle impostazioni. */
    val fixedByBuild: Boolean by lazy { VoicePacks.buildWakeWord(BuildConfig.WAKE_WORD_LABEL, BuildConfig.WAKE_WORD_KEYWORDS) != null }

    fun spec(chosenId: String?): WakeWordSpec =
        VoicePacks.wakeWord(BuildConfig.WAKE_WORD_LABEL, BuildConfig.WAKE_WORD_KEYWORDS, chosenId)
}
