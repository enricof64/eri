// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.messaggi.ui

import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.drawable.Drawable
import android.net.Uri
import androidx.core.content.edit

/** Which links count as «map links» (the in-app app chooser applies to them only). Hosts are match rules, not app package names. */
internal object MapsLinks {
    fun isMapsLink(url: String): Boolean {
        val uri = runCatching { Uri.parse(url.trim()) }.getOrNull() ?: return false
        val scheme = uri.scheme?.lowercase() ?: return false
        if (scheme == "geo" || scheme == "google.navigation") return true
        if (scheme != "http" && scheme != "https") return false
        val host = uri.host?.lowercase() ?: return false
        val path = uri.path.orEmpty().lowercase()
        return when {
            host == "maps.app.goo.gl" || host == "maps.google.com" || host == "maps.apple.com" || host == "wego.here.com" ||
                host == "share.here.com" || host == "maps.here.com" || host == "osm.org" || host.endsWith("openstreetmap.org") ||
                host == "ul.waze.com" -> true
            host == "goo.gl" -> path.startsWith("/maps")
            host == "waze.com" || host == "www.waze.com" -> path.startsWith("/ul") || path.startsWith("/live-map")
            host == "www.bing.com" || host == "bing.com" -> path.startsWith("/maps")
            host == "yandex.com" -> path.startsWith("/maps")
            host.startsWith("www.google.") || host.startsWith("google.") -> path == "/maps" || path.startsWith("/maps/") || path.startsWith("/maps?")
            else -> false
        }
    }
}

private fun isWebUri(uri: Uri) = uri.scheme.equals("http", true) || uri.scheme.equals("https", true)

/** An app that can open a link, as the chooser shows it. */
internal class MapsCandidate(val packageName: String, val label: String, val icon: Drawable?)

/** Every other app that can open [url] (browser included), one entry per package, own package left out. */
internal fun mapsCandidates(context: Context, url: String): List<MapsCandidate> {
    val pm = context.packageManager
    val uri = runCatching { Uri.parse(url.trim()) }.getOrNull() ?: return emptyList()
    val intent = Intent(Intent.ACTION_VIEW, uri)
    if (isWebUri(uri)) intent.addCategory(Intent.CATEGORY_BROWSABLE)
    val found = runCatching { pm.queryIntentActivities(intent, PackageManager.MATCH_ALL) }.getOrDefault(emptyList())
    return found.mapNotNull { it.activityInfo }
        .filter { it.packageName != context.packageName && it.exported }
        .distinctBy { it.packageName }
        .map { ai -> MapsCandidate(ai.packageName, runCatching { ai.loadLabel(pm).toString() }.getOrDefault(ai.packageName), runCatching { ai.loadIcon(pm) }.getOrNull()) }
        .sortedBy { it.label.lowercase() }
}

/** Candidates for the Settings picker: whatever opens a `geo:` link or a Google Maps short link (both are sample, invented URLs). */
internal fun mapsSettingsCandidates(context: Context): List<MapsCandidate> =
    (mapsCandidates(context, "geo:0,0?q=example") + mapsCandidates(context, "https://maps.app.goo.gl/example")).distinctBy { it.packageName }.sortedBy { it.label.lowercase() }

/** What to do with a tapped map link, given the saved choice and the packages that can open it. */
internal sealed interface MapsDecision {
    data class Open(val packageName: String) : MapsDecision
    /** Ask; [forgetSaved] when the saved app is no longer installed -> drop the stale choice. */
    data class Ask(val forgetSaved: Boolean) : MapsDecision
    data object NoApp : MapsDecision
}

internal fun decideMapsOpen(saved: String?, savedInstalled: Boolean, candidatePackages: List<String>): MapsDecision = when {
    saved != null && savedInstalled && saved in candidatePackages -> MapsDecision.Open(saved)
    candidatePackages.isEmpty() -> MapsDecision.NoApp
    else -> MapsDecision.Ask(forgetSaved = saved != null && !savedInstalled)
}

internal fun isPackageInstalled(context: Context, packageName: String): Boolean =
    runCatching { context.packageManager.getPackageInfo(packageName, 0) }.isSuccess

/** Opens [url] in exactly [packageName]; `false` when that app cannot take it. */
internal fun openLinkInPackage(context: Context, url: String, packageName: String): Boolean = try {
    val uri = Uri.parse(url.trim())
    val intent = Intent(Intent.ACTION_VIEW, uri).setPackage(packageName).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
    if (isWebUri(uri)) intent.addCategory(Intent.CATEGORY_BROWSABLE)
    context.startActivity(intent)
    true
} catch (_: Exception) {
    false
}

/** The remembered map app (a package name the person picked); `null` = ask every time. Local only. */
internal class MapsAppPrefs(context: Context) {
    private val prefs = context.applicationContext.getSharedPreferences("messaggi_maps_app", Context.MODE_PRIVATE)
    var chosenPackage: String?
        get() = prefs.getString(KEY, null)
        set(value) = prefs.edit { if (value == null) remove(KEY) else putString(KEY, value) }

    private companion object { const val KEY = "package" }
}
