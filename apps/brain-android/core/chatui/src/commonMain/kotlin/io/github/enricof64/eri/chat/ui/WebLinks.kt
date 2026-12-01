// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.ui

/**
 * «Configurato in … ›»: settings are edited on the web (one home per concept,
 * plan «Studio, collegamenti e impostazioni»). [webBase] is `web_base` of
 * `GET /v1/integrations` (the server's WEB_PUBLIC_URL); only https links open.
 */
object WebLinks {
    fun of(webBase: String?, path: String?): String? {
        if (webBase == null || !webBase.startsWith("https://") || path == null || !path.startsWith("/")) return null
        return webBase.trimEnd('/') + path
    }
}
