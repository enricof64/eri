// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.download

// I redirect dei file grandi, seguiti a mano e provati con finti:
// huggingface.co/…/resolve/<rev>/file → 302 → us.aws.cdn.hf.co/xet-bridge-us/…
// (o cas-bridge.xethub.hf.co), github.com/…/releases/download/… → 302 →
// release-assets.githubusercontent.com/…. Ogni salto ripete lo STESSO `Range`
// (la ripresa deve arrivare al CDN, non fermarsi al primo host) e nessun
// header di autenticazione (non ne mandiamo; i CDN usano URL firmati).

/** Esito di UNA richiesta: o un redirect da seguire o la risposta finale. */
sealed class Hop {
    data class Redirect(val code: Int, val location: String?) : Hop()
    data class Final(val body: HttpBody) : Hop()
}

class TooManyRedirects(msg: String) : Exception(msg)

object Redirects {
    const val MAX_HOPS = 10

    /** Segue i redirect chiamando [hop] (una richiesta senza redirect automatici) con lo stesso `from`. */
    suspend fun follow(url: String, from: Long, maxHops: Int = MAX_HOPS, hop: suspend (url: String, from: Long) -> Hop): HttpBody {
        var current = url
        repeat(maxHops + 1) {
            when (val r = hop(current, from)) {
                is Hop.Final -> return r.body
                is Hop.Redirect -> {
                    val loc = r.location ?: throw TooManyRedirects("HTTP ${r.code} senza Location da ${hostOf(current)}")
                    current = resolve(current, loc)
                }
            }
        }
        throw TooManyRedirects("più di $maxHops redirect a partire da ${hostOf(url)}")
    }

    /** `Location` assoluta, senza schema (`//host/…`), assoluta sull'host (`/…`) o relativa. */
    fun resolve(base: String, location: String): String {
        val loc = location.trim()
        if (loc.contains("://")) return loc
        val scheme = base.substringBefore("://")
        val rest = base.substringAfter("://")
        val authority = rest.substringBefore('/').substringBefore('?')
        return when {
            loc.startsWith("//") -> "$scheme:$loc"
            loc.startsWith("/") -> "$scheme://$authority$loc"
            else -> {
                val path = rest.removePrefix(authority).substringBefore('?')
                val dir = path.substringBeforeLast('/', "")
                "$scheme://$authority$dir/$loc"
            }
        }
    }
}
