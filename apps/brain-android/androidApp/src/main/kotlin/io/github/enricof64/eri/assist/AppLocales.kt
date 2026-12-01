// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.assist

import android.app.LocaleManager
import android.content.Context
import android.content.ContextWrapper
import android.content.res.Configuration
import android.content.res.Resources
import android.os.Build
import android.os.LocaleList

/**
 * The app's own language (Android 13+ per-app language, `LocaleManager`) for
 * windows the system creates with ITS configuration: the Assist pill lives in a
 * VoiceInteractionSession, whose context follows the system language, so with
 * the phone in English and the app in Italian the pill spoke English.
 */
object AppLocales {
    /** Language tags to apply over [configTags], or null when there is nothing to change. */
    fun override(appTags: String?, configTags: String?): String? =
        appTags?.trim()?.takeIf { it.isNotEmpty() && !it.equals(configTags?.trim(), ignoreCase = true) }

    /** [base] with resources in the app's language (same context otherwise), or [base] itself. */
    fun wrap(base: Context): Context {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU) return base
        val appTags = runCatching { base.getSystemService(LocaleManager::class.java)?.applicationLocales?.toLanguageTags() }.getOrNull()
        val current = base.resources.configuration
        val tags = override(appTags, current.locales.toLanguageTags()) ?: return base
        val cfg = Configuration(current).apply { setLocales(LocaleList.forLanguageTags(tags)) }
        return Localized(base, base.createConfigurationContext(cfg).resources)
    }

    /** Only the resources change: activities, services and permissions stay those of [base]. */
    private class Localized(base: Context, private val res: Resources) : ContextWrapper(base) {
        override fun getResources(): Resources = res
    }
}
