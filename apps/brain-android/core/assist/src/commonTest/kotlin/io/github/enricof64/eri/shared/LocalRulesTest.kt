// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.assist.local.Durations
import io.github.enricof64.eri.shared.assist.local.LocalRules
import io.github.enricof64.eri.shared.assist.local.LocalText
import io.github.enricof64.eri.shared.assist.local.NumberWords
import io.github.enricof64.eri.shared.device.bool
import io.github.enricof64.eri.shared.device.int
import io.github.enricof64.eri.shared.device.string
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue
import kotlin.time.TimeSource

/**
 * Livello 0 (SPEC §4.B): le frasi che il telefono esegue senza modello, e
 * soprattutto quelle che NON deve prendere. Ogni riga è una frase come la
 * scrive lo STT o la tastiera.
 */
class LocalRulesTest {

    private fun timer(text: String, seconds: Int, label: String? = null) {
        val m = assertNotNull(LocalRules.match(text), "nessuna regola per «$text»")
        assertEquals("set_timer", m.tool, text)
        assertEquals(seconds, m.args.int("seconds"), text)
        if (label != null) assertEquals(label, m.args.string("label"), text)
    }

    private fun alarm(text: String, hour: Int, minutes: Int) {
        val m = assertNotNull(LocalRules.match(text), "nessuna regola per «$text»")
        assertEquals("set_alarm", m.tool, text)
        assertEquals(hour, m.args.int("hour"), text)
        assertEquals(minutes, m.args.int("minutes"), text)
    }

    private fun tool(text: String, tool: String, check: (io.github.enricof64.eri.shared.assist.local.LocalRuleMatch) -> Unit = {}) {
        val m = assertNotNull(LocalRules.match(text), "nessuna regola per «$text»")
        assertEquals(tool, m.tool, text)
        check(m)
    }

    private fun none(text: String) {
        val m = LocalRules.match(text)
        assertNull(m, "«$text» NON doveva essere di livello 0, invece → ${m?.tool} ${m?.args}")
    }

    // ── Timer ───────────────────────────────────────────────────────────────

    @Test fun timersInItalian() {
        timer("timer di 3 minuti", 180)
        timer("Timer di tre minuti", 180)
        timer("metti un timer da un'ora e un quarto", 4500)
        timer("Metti un timer di venti minuti.", 1200)
        timer("imposta un timer di mezz'ora", 1800)
        timer("timer un quarto d'ora", 900)
        timer("timer tre quarti d'ora", 2700)
        timer("puoi mettere un timer di 45 secondi?", 45)
        timer("avvia un timer di un minuto e mezzo", 90)
        timer("timer di due ore e venti", 8400)
        timer("timer di un minuto e trenta secondi", 90)
        timer("timer di 1,5 ore", 5400)
        timer("timer di trentacinque minuti", 2100)
        timer("timer di ventuno minuti", 1260)
        timer("timer di 10 minuti per la pasta", 600, label = "pasta")
        timer("conto alla rovescia di 5 minuti", 300)
        timer("avvisami tra 10 minuti", 600)
        timer("ehi Eri, mi metti un timer di 7 minuti per favore", 420)
        timer("timer di un'ora", 3600)
    }

    @Test fun timersInFrenchAndEnglish() {
        timer("mets un minuteur de 5 minutes", 300)
        timer("minuteur de vingt-cinq minutes", 1500)
        timer("minuteur d'une demi-heure", 1800)
        timer("set a timer for 10 minutes", 600)
        timer("timer for an hour and a half", 5400)
        timer("start a timer for half an hour", 1800)
        assertEquals("fr", LocalRules.match("mets un minuteur de 5 minutes")!!.lang)
        assertEquals("en", LocalRules.match("set a timer for 10 minutes")!!.lang)
    }

    @Test fun timerConfirmationIsTemplated() {
        assertEquals("Timer di 3 minuti avviato", LocalRules.match("timer di 3 minuti")!!.say)
        assertEquals("Timer di 1 ora e 15 minuti avviato", LocalRules.match("metti un timer da un'ora e un quarto")!!.say)
        assertEquals("Minuteur de 5 minutes lancé", LocalRules.match("mets un minuteur de 5 minutes")!!.say)
        assertEquals("Timer set for 1 hour and 30 minutes", LocalRules.match("timer for an hour and a half")!!.say)
        assertEquals("1 ora, 1 minuto e 1 secondo", Durations.speak(3661, "it"))
    }

    // ── Sveglia ─────────────────────────────────────────────────────────────

    @Test fun alarms() {
        alarm("sveglia alle 7 e mezza", 7, 30)
        alarm("metti la sveglia alle sette e un quarto", 7, 15)
        alarm("svegliami domani alle 6:45", 6, 45)
        alarm("sveglia alle 7 meno un quarto", 6, 45)
        alarm("puoi mettere la sveglia alle sette di sera", 19, 0)
        alarm("sveglia alle 18", 18, 0)
        alarm("imposta una sveglia per le 8", 8, 0)
        alarm("sveglia a mezzanotte", 0, 0)
        alarm("svegliami alle sei e venti", 6, 20)
        alarm("réveille-moi à 7h30", 7, 30)
        alarm("mets un réveil à six heures et demie", 6, 30)
        alarm("set an alarm for 7 pm", 19, 0)
        alarm("wake me up at 6:15", 6, 15)
        assertEquals("Sveglia alle 7:30", LocalRules.match("sveglia alle 7 e mezza")!!.say)
    }

    // ── Torcia, volume, musica, app, navigazione, DND ───────────────────────

    @Test fun lumosAndNoxSpells() {
        val on = listOf(
            "Lumos", "lumos!", "LUMOS.", "Lumus", "lumo s", "Lumòs", "Lumos Maxima", "lumos maximus", "lumos massima",
            "Ehi ERI, lumos!", "ok eri lumos", "Eri lumos", "lumos per favore", "Hey Eri, Lumos Maxima!",
        )
        for (t in on) tool(t, "flashlight") {
            assertEquals(true, it.args.bool("on"), t)
            assertEquals("flashlight_spell", it.rule, t)
            assertEquals("Lumos.", it.say, t)
        }
        val off = listOf("Nox", "nox!", "NOX.", "Noks", "Knox", "ehi eri, nox", "nox grazie")
        for (t in off) tool(t, "flashlight") {
            assertEquals(false, it.args.bool("on"), t)
            assertEquals("Nox.", it.say, t)
        }
        val notSpells = listOf(
            "cos'è lumos in Harry Potter?", "lumos in Harry Potter", "che incantesimo è lumos", "dimmi lumos",
            "lumos e nox", "nox è un incantesimo", "lumos maxima è un incantesimo?", "come si dice lumos",
            "lumo", "luminoso", "noce", "nos", "lumos lumos lumos lumos", "what does lumos mean",
        )
        for (t in notSpells) assertNull(LocalRules.match(t), t)
    }

    @Test fun spellOfIsWholeUtteranceOnly() {
        assertEquals(true, LocalRules.spellOf(listOf("lumos")))
        assertEquals(true, LocalRules.spellOf(listOf("lumos", "maxima")))
        assertEquals(false, LocalRules.spellOf(listOf("nox")))
        assertNull(LocalRules.spellOf(emptyList()))
        assertNull(LocalRules.spellOf(listOf("accendi", "lumos")))
        assertNull(LocalRules.spellOf(listOf("lumos", "harry", "potter")))
    }

    @Test fun flashlight() {
        tool("accendi la torcia", "flashlight") { assertEquals(true, it.args.bool("on")) }
        tool("spegni la torcia", "flashlight") { assertEquals(false, it.args.bool("on")) }
        tool("Accendi il flash", "flashlight") { assertEquals(true, it.args.bool("on")) }
        tool("allume la lampe torche", "flashlight") { assertEquals(true, it.args.bool("on")) }
        tool("turn off the flashlight", "flashlight") { assertEquals(false, it.args.bool("on")) }
        assertEquals("Torcia accesa", LocalRules.match("accendi la torcia")!!.say)
    }

    @Test fun volume() {
        tool("alza il volume", "set_volume") { assertEquals(15, it.args.int("delta")) }
        tool("abbassa il volume", "set_volume") { assertEquals(-15, it.args.int("delta")) }
        tool("volume al massimo", "set_volume") { assertEquals(100, it.args.int("level")) }
        tool("metti il volume a 30", "set_volume") { assertEquals(30, it.args.int("level")) }
        tool("volume al 50%", "set_volume") { assertEquals(50, it.args.int("level")) }
        tool("alza il volume di 20", "set_volume") { assertEquals(20, it.args.int("delta")) }
        tool("abbassa il volume della suoneria", "set_volume") {
            assertEquals(-15, it.args.int("delta")); assertEquals("ring", it.args.string("stream"))
        }
        tool("volume della sveglia al massimo", "set_volume") { assertEquals("alarm", it.args.string("stream")) }
        tool("baisse le son", "set_volume") { assertEquals(-15, it.args.int("delta")) }
        tool("turn the volume up", "set_volume") { assertEquals(15, it.args.int("delta")) }
        tool("volume to 40 percent", "set_volume") { assertEquals(40, it.args.int("level")) }
        tool("più forte", "set_volume") { assertEquals(15, it.args.int("delta")) }
        tool("Ehi ERI, più piano!", "set_volume") { assertEquals(-15, it.args.int("delta")) }
        tool("ancora un po' più forte", "set_volume") { assertEquals(15, it.args.int("delta")) }
        tool("volume più forte", "set_volume") { assertEquals(15, it.args.int("delta")) }
        tool("louder please", "set_volume") { assertEquals(15, it.args.int("delta")) }
        tool("a bit quieter", "set_volume") { assertEquals(-15, it.args.int("delta")) }
        for (t in listOf(
            "lumos maxima è più forte di lumos?", "chi è più forte tra X e Y?", "lumos maxima è più forte di lumos",
            "il caffè più forte", "parla più piano con Mario", "il motore è più forte adesso", "play it louder than the radio",
        )) assertNull(LocalRules.match(t), t)
    }

    @Test fun media() {
        fun action(text: String, a: String) = tool(text, "media_control") { assertEquals(a, it.args.string("action"), text) }
        action("metti in pausa", "pause")
        action("pausa", "pause")
        action("ferma la musica", "pause")
        action("riprendi la musica", "play")
        action("prossima canzone", "next")
        action("salta", "next")
        action("canzone precedente", "previous")
        action("chanson suivante", "next")
        action("next song", "next")
        action("pause the music", "pause")
    }

    @Test fun openApp() {
        tool("apri Spotify", "open_app") { assertEquals("spotify", it.args.string("app")); assertEquals("Apro Spotify", it.say) }
        tool("apri l'app di WhatsApp", "open_app") { assertEquals("whatsapp", it.args.string("app")) }
        tool("avvia google maps", "open_app") { assertEquals("google maps", it.args.string("app")) }
        tool("ouvre l'application Waze", "open_app") { assertEquals("waze", it.args.string("app")) }
        tool("open YouTube", "open_app") { assertEquals("youtube", it.args.string("app")) }
    }

    @Test fun navigateHomeAndWork() {
        fun nav(text: String, dest: String) = tool(text, "navigate") { assertEquals(dest, it.args.string("destination"), text) }
        nav("portami a casa", "casa")
        nav("naviga verso casa", "casa")
        nav("portami al lavoro", "lavoro")
        nav("avvia la navigazione verso l'ufficio", "lavoro")
        nav("ramène-moi à la maison", "casa")
        nav("emmène-moi au travail", "lavoro")
        nav("take me home", "casa")
        nav("navigate to work", "lavoro")
    }

    @Test fun doNotDisturb() {
        tool("attiva il non disturbare", "dnd") { assertEquals(true, it.args.bool("on")) }
        tool("disattiva non disturbare", "dnd") { assertEquals(false, it.args.bool("on")) }
        tool("modalità non disturbare", "dnd") { assertEquals(true, it.args.bool("on")) }
        tool("active ne pas déranger", "dnd") { assertEquals(true, it.args.bool("on")) }
        tool("turn on do not disturb", "dnd") { assertEquals(true, it.args.bool("on")) }
    }

    // ── Quello che il livello 0 NON deve prendere ───────────────────────────

    @Test fun negatives() {
        listOf(
            // annullare/chiedere invece di impostare
            "cancella il timer", "quanto manca al timer?", "ferma il timer", "a che ora suona la sveglia?",
            "disattiva la sveglia delle 7", "sposta la sveglia alle 8", "come si imposta un timer?",
            // negazioni e richieste composte
            "non mettere il timer", "metti un timer di 5 minuti e poi chiama Bob", "non accendere la torcia",
            // senza durata o senza orario
            "timer", "metti un timer", "sveglia", "timer di 3",
            // casa domotica: cloud, non il telefono
            "accendi la luce", "apri la porta", "apri il garage", "spegni le luci in salotto",
            // rischiose: MAI livello 0
            "manda a Bob che arrivo", "chiama la mamma", "scrivi un sms a Marco",
            // domande e conversazione
            "che tempo fa domani?", "chi è Marco?", "cosa ho fatto ieri?", "torcia", "musica",
            "metti la musica di Vasco Rossi", "apri il documento del mutuo", "portami in via Roma 3",
            "non disturbare fino alle 7", "accendi il flash della fotocamera", "pensaci bene: quanto fa 3 per 4",
            "apri la mail di Bob e dimmi cosa dice",
        ).forEach(::none)
    }

    @Test fun neverProducesRiskyTools() {
        val risky = setOf("send_sms", "call", "read_notifications", "calendar_create")
        listOf(
            "chiama Bob", "manda un sms a Marco che arrivo", "telefona a casa", "leggi le notifiche",
            "metti in calendario la cena", "call mom", "envoie un message à Bob",
        ).forEach { assertTrue(LocalRules.match(it)?.tool !in risky, it) }
    }

    @Test fun numberWordsAndNormalization() {
        assertEquals("mezz ora un ora", LocalText.normalize("Mezz'ora, un’ora!"))
        assertEquals("6:30 1.5", LocalText.normalize("6:30 1,5"))
        assertEquals(23, NumberWords.word("ventitre"))
        assertEquals(38, NumberWords.word("trentotto"))
        assertEquals(45, NumberWords.word("quarantacinque"))
        assertEquals(25, NumberWords.read(listOf("vingt", "cinq"), 0)?.first)
        assertEquals(21, NumberWords.read(listOf("vingt", "et", "un"), 0)?.first)
        assertEquals(20, NumberWords.read(listOf("venti", "e", "cinque"), 0)?.first) // «alle venti e cinque» = 20:05
    }

    @Test fun isFast() {
        val phrases = listOf("metti un timer da un'ora e un quarto", "sveglia alle 7 e mezza", "che tempo fa domani?", "apri Spotify")
        repeat(50) { phrases.forEach { LocalRules.match(it) } } // riscaldamento (JIT)
        val mark = TimeSource.Monotonic.markNow()
        repeat(100) { phrases.forEach { LocalRules.match(it) } }
        val perPhraseMs = mark.elapsedNow().inWholeMicroseconds / 400.0 / 1000.0
        assertTrue(perPhraseMs < 10.0, "livello 0 deve stare sotto i 100 ms (obiettivo); misurato $perPhraseMs ms per frase")
    }
}
