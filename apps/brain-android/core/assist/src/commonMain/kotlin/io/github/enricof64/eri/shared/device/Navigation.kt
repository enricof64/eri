// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.device

/**
 * Navigazione (strumento `navigate`): luoghi con nome («casa», «lavoro»)
 * dall'elenco modificabile nelle impostazioni, e i link per Waze o per una
 * qualunque app di mappe (`geo:`). Google Maps non è richiesto.
 */
object Navigation {
    /** Chiavi canoniche dei luoghi con nome e i modi di dirli (IT/FR/EN). */
    val PLACE_ALIASES: Map<String, Set<String>> = mapOf(
        "casa" to setOf("casa", "a casa", "verso casa", "home", "maison", "a la maison", "chez moi"),
        "lavoro" to setOf("lavoro", "al lavoro", "ufficio", "in ufficio", "work", "bureau", "travail", "au bureau", "au travail"),
    )

    /** I luoghi predefiniti mostrati nelle impostazioni (indirizzo vuoto = da compilare). */
    val DEFAULT_PLACES: List<String> = listOf("casa", "lavoro")

    /**
     * La chiave del luogo con nome a cui si riferisce [destination], cercando
     * prima tra quelli salvati dall'utente ([saved], chiave → indirizzo) e poi
     * tra gli alias noti. null = è un indirizzo qualunque.
     */
    fun placeKey(destination: String, saved: Map<String, String> = emptyMap()): String? {
        val d = NameText.normalize(destination)
        if (d.isEmpty()) return null
        saved.keys.firstOrNull { NameText.normalize(it) == d }?.let { return it }
        return PLACE_ALIASES.entries.firstOrNull { (_, aliases) -> aliases.any { NameText.normalize(it) == d } }?.key
    }

    sealed class Target {
        data class Address(val query: String, val placeName: String? = null) : Target()
        /** Un luogo con nome che l'utente non ha ancora compilato. */
        data class MissingPlace(val key: String) : Target()
    }

    fun resolve(destination: String, saved: Map<String, String>): Target {
        val key = placeKey(destination, saved) ?: return Target.Address(destination.trim())
        val address = saved.entries.firstOrNull { NameText.normalize(it.key) == NameText.normalize(key) }?.value?.trim()
        return if (address.isNullOrEmpty()) Target.MissingPlace(key) else Target.Address(address, key)
    }

    fun wazeUrl(query: String): String = "https://waze.com/ul?q=${percentEncode(query.trim())}&navigate=yes"

    fun geoUri(query: String): String = "geo:0,0?q=${percentEncode(query.trim())}"

    /** SPEC §40 «portami lì»: a place with coordinates (nearby_places), for any maps app. */
    fun geoUri(lat: Double, lon: Double, label: String): String =
        "geo:$lat,$lon?q=$lat,$lon(${percentEncode(label.trim().ifEmpty { "destinazione" })})"

    fun wazeUrl(lat: Double, lon: Double): String = "https://waze.com/ul?ll=$lat,$lon&navigate=yes"

    /** Valid coordinates, or null (0,0 and out-of-range values are not a place). */
    fun coords(lat: Double?, lon: Double?): Pair<Double, Double>? {
        if (lat == null || lon == null || !lat.isFinite() || !lon.isFinite()) return null
        if (lat !in -90.0..90.0 || lon !in -180.0..180.0 || (lat == 0.0 && lon == 0.0)) return null
        return lat to lon
    }

    /** Percent-encoding UTF-8 (RFC 3986): restano solo i caratteri non riservati. */
    fun percentEncode(s: String): String {
        val sb = StringBuilder()
        for (b in s.encodeToByteArray()) {
            val c = b.toInt() and 0xFF
            val ch = c.toChar()
            if (ch in 'A'..'Z' || ch in 'a'..'z' || ch in '0'..'9' || ch == '-' || ch == '.' || ch == '_' || ch == '~') {
                sb.append(ch)
            } else {
                sb.append('%').append(HEX[c shr 4]).append(HEX[c and 0x0F])
            }
        }
        return sb.toString()
    }

    private const val HEX = "0123456789ABCDEF"
}
