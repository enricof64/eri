package io.github.enricof64.eri.chat.ui

import android.content.Context
import android.content.Intent
import androidx.core.net.toUri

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

/** Opens an https link in the browser; anything else is ignored. */
fun Context.openHttps(url: String) {
    if (!url.startsWith("https://")) return
    runCatching {
        startActivity(Intent(Intent.ACTION_VIEW, url.toUri()).addCategory(Intent.CATEGORY_BROWSABLE).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
    }
}
