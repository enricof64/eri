// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.assist.local.RouteInput
import io.github.enricof64.eri.shared.assist.local.RoutingHelp
import io.github.enricof64.eri.shared.assist.local.Tier
import io.github.enricof64.eri.shared.assist.local.TierRouter
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

/** La guida «Come ragiona ERI» dice solo cose vere: ogni frase ed esempio passa dal router vero. */
class RoutingHelpTest {

    private fun tier(text: String, online: Boolean = true, model: Boolean = true, thinking: Boolean = false, private: Boolean = false) =
        TierRouter.route(RouteInput(text, online = online, localModelReady = model, thinkingToggle = thinking, privateMode = private)).tier

    @Test fun everyListedPhraseRoutesToTier3() {
        val all = RoutingHelp.phrasesEverywhere + RoutingHelp.phrasesChatOnly
        assertEquals(TierRouter.thinkingPhrases.toSet(), all.toSet())
        for (p in all) {
            // da sola, in apertura e in mezzo a una domanda qualunque
            assertEquals(Tier.CLOUD_THINKING, tier(p), p)
            assertEquals(Tier.CLOUD_THINKING, tier("${p.replaceFirstChar { it.uppercase() }}: quanto fa 17 per 23?"), p)
            assertEquals(Tier.CLOUD_THINKING, tier("che tempo fa domani, $p"), p)
        }
    }

    @Test fun levelExamplesRouteAsDescribed() {
        for (level in RoutingHelp.levels) {
            assertTrue(level.examples.isNotEmpty())
            for (e in level.examples) {
                assertEquals(level.tier, tier(e, online = !level.examplesWithoutServer), "«$e» dovrebbe essere ${level.tier}")
            }
        }
    }

    @Test fun neverThinksIsTier0EvenWithThinkingToggleOrOffline() {
        for (e in RoutingHelp.neverThinks) {
            assertEquals(Tier.RULES, tier(e, thinking = true), e)
            assertEquals(Tier.RULES, tier(e, online = false, model = false), e)
        }
    }

    @Test fun level1OnlyWithoutServerOrInPrivateMode() {
        val l1 = RoutingHelp.levels.single { it.tier == Tier.LOCAL_MODEL }
        assertTrue(l1.examplesWithoutServer)
        // col server raggiungibile gli stessi esempi vanno al server (regola del 07/10)
        for (e in l1.examples) {
            assertEquals(Tier.CLOUD, tier(e), e)
            assertEquals(Tier.LOCAL_MODEL, tier(e, private = true), e)
        }
        // e gli esempi del livello 2 non li prende mai il modello locale, se il server c'è
        RoutingHelp.levels.single { it.tier == Tier.CLOUD }.examples.forEach { assertEquals(Tier.CLOUD, tier(it, model = true), it) }
    }

    @Test fun notesMatchTheRouter() {
        val q = "pensaci bene: conviene il mutuo fisso?"
        // offline: niente ragionamento
        assertEquals(Tier.LOCAL_MODEL, tier(q, online = false))
        // privata: tutto locale, ma la richiesta esplicita di ragionare va al cloud
        assertEquals(Tier.LOCAL_MODEL, tier("quanto fa 17 per 23?", private = true))
        assertEquals(Tier.CLOUD_THINKING, tier(q, private = true))
        // il tasto «Ragiona» della chat
        assertEquals(Tier.CLOUD_THINKING, tier("che tempo fa domani?", thinking = true))
        // default: cloud senza ragionamento
        assertEquals(Tier.CLOUD, tier("spiegami la differenza fra un mutuo fisso e uno variabile con un esempio concreto e i rischi"))
    }
}
