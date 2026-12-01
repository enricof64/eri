// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.assist.car

import io.github.enricof64.eri.shared.assist.voice.Pcm
import io.github.enricof64.eri.shared.device.NameText
import io.github.enricof64.eri.shared.device.Navigation

/**
 * P6: la navigazione in auto deve aprirsi sullo SCHERMO DELL'AUTO, non sul
 * telefono. L'unico modo consentito a un'app della Car App Library è
 * `CarContext.startCarApp(Intent(CarContext.ACTION_NAVIGATE, geo:0,0?q=…))`:
 * l'host (Android Auto) apre l'app di navigazione predefinita dell'auto.
 *
 * Waze solo se l'utente l'ha chiesto («con Waze», argomento `app = waze`) ed è
 * installato: allora l'intent porta anche il pacchetto `com.waze`. Se l'host
 * rifiuta un intent con pacchetto, l'app riprova senza (vedi CarDeviceTools).
 */
data class CarNavIntent(
    /** Sempre `androidx.car.app.action.NAVIGATE` (= CarContext.ACTION_NAVIGATE). */
    val action: String,
    val data: String,
    /** `com.waze` o null = app di navigazione predefinita dell'auto. */
    val packageName: String?,
)

object CarNavigation {
    const val ACTION_NAVIGATE = "androidx.car.app.action.NAVIGATE"
    const val WAZE = "com.waze"

    private val WAZE_SUFFIX = Regex("""\s*[,(]?\s*(con|with|avec)\s+waze\s*\)?\s*$""", RegexOption.IGNORE_CASE)

    /** L'utente ha chiesto Waze: argomento `app` oppure «… con Waze» dentro la destinazione. */
    fun wantsWaze(destination: String, app: String?): Boolean =
        NameText.normalize(app ?: "") == "waze" || WAZE_SUFFIX.containsMatchIn(destination)

    /** La destinazione senza il «con Waze» finale (che non è un indirizzo). */
    fun cleanDestination(destination: String): String = destination.replace(WAZE_SUFFIX, "").trim()

    fun intentFor(query: String, wantsWaze: Boolean, wazeInstalled: Boolean): CarNavIntent =
        CarNavIntent(ACTION_NAVIGATE, Navigation.geoUri(query), if (wantsWaze && wazeInstalled) WAZE else null)
}

/**
 * Il microfono dell'auto (CarAudioRecord) consegna byte PCM16 a blocchi della
 * sua misura; la sessione voce vuole frame da [frameSamples] campioni (32 ms a
 * 16 kHz, quelli su cui gira Silero). Questo li ricompone, tenendo il byte
 * dispari e il resto per il blocco successivo.
 */
class PcmFramer(private val frameSamples: Int = 512) {
    private val buf = ByteArray(frameSamples * 2)
    private var fill = 0

    fun push(bytes: ByteArray, length: Int = bytes.size): List<ShortArray> {
        val out = mutableListOf<ShortArray>()
        var i = 0
        while (i < length) {
            val n = minOf(buf.size - fill, length - i)
            bytes.copyInto(buf, fill, i, i + n)
            fill += n
            i += n
            if (fill == buf.size) {
                out += Pcm.toShorts(buf)
                fill = 0
            }
        }
        return out
    }
}
