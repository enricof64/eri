// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.messaggi.ui

import android.content.ActivityNotFoundException
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.widget.Toast
import androidx.compose.foundation.Image
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.selection.toggleable
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Checkbox
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.unit.dp
import androidx.core.graphics.drawable.toBitmap
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.LinkAnnotation
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.style.TextDecoration
import io.github.enricof64.eri.messaggi.domain.previewUrlRanges
import io.github.enricof64.eri.messaggi.resources.*
import org.jetbrains.compose.resources.stringResource

/**
 * The ONE place Messaggi opens a link a person tapped (bubble text, link cards, the media gallery).
 *
 * Why not a plain `ACTION_VIEW`: with a web URL the system may hand it to the default browser even when an installed
 * app is the verified owner of that domain (Maps for `maps.app.goo.gl`, YouTube, ...). On Android 11+ we first ask for
 * a NON-browser handler (`FLAG_ACTIVITY_REQUIRE_NON_BROWSER`): a native app wins; with none, the system throws
 * [ActivityNotFoundException] and we fall back to the ordinary intent (the browser). No package name is hard-wired.
 * `startActivity` itself needs no `<queries>` entry; the map-app chooser does (`queryIntentActivities`), see the manifest.
 * Only web, `geo:` and `google.navigation:` links are launched; anything else is refused. Map links get the app
 * chooser instead (see [rememberLinkOpener]).
 *
 * Returns `false` when nothing could open it, so the caller can tell the person instead of failing silently.
 */
internal fun openLink(context: Context, url: String): Boolean = openLinkWith(url, sdkInt = Build.VERSION.SDK_INT) { context.startActivity(it) }

internal fun openLinkWith(url: String, sdkInt: Int, start: (Intent) -> Unit): Boolean {
    val uri = runCatching { Uri.parse(url.trim()) }.getOrNull() ?: return false
    val scheme = uri.scheme?.lowercase() ?: return false
    val isWeb = scheme == "http" || scheme == "https"
    if (!isWeb && scheme != "geo" && scheme != "google.navigation") return false
    fun attempt(nonBrowserOnly: Boolean): Boolean {
        val intent = Intent(Intent.ACTION_VIEW, uri).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        if (isWeb) intent.addCategory(Intent.CATEGORY_BROWSABLE)
        if (nonBrowserOnly) intent.addFlags(Intent.FLAG_ACTIVITY_REQUIRE_NON_BROWSER)
        return try {
            start(intent); true
        } catch (_: ActivityNotFoundException) {
            false
        } catch (_: SecurityException) {
            false
        }
    }
    if (isWeb && sdkInt >= Build.VERSION_CODES.R && attempt(nonBrowserOnly = true)) return true
    return attempt(nonBrowserOnly = false)
}

/** What [rememberLinkOpener] returns: `opener(url)`, or `opener(url, webFallback)` where [webFallback] is opened when no installed app can take a map link. */
internal class LinkOpener(private val open: (String, String?) -> Unit) {
    operator fun invoke(url: String, webFallback: String? = null) = open(url, webFallback)
}

/**
 * A [LinkOpener] that opens a tapped link. Map links go through the person's choice: the saved map app if there is one
 * and it is still installed, otherwise an in-app chooser (apps with name + icon, browser included, «Remember my choice»).
 * Every other link goes through [openLink]. A toast (en/it) says so when nothing can open it. Emits the chooser dialog
 * itself, so call it from the composition that owns the tappable thing.
 */
@Composable
internal fun rememberLinkOpener(): LinkOpener {
    val context = LocalContext.current
    val failed = stringResource(Res.string.open_link_failed)
    val prefs = remember(context) { MapsAppPrefs(context) }
    var pending by remember { mutableStateOf<Pair<String, List<MapsCandidate>>?>(null) }
    fun plain(url: String) { if (!openLink(context, url)) Toast.makeText(context, failed, Toast.LENGTH_SHORT).show() }
    val open = remember(context, failed, prefs) {
        LinkOpener { url, fallback ->
            if (!MapsLinks.isMapsLink(url)) plain(url) else {
                val candidates = mapsCandidates(context, url)
                val saved = prefs.chosenPackage
                when (val d = decideMapsOpen(saved, saved != null && isPackageInstalled(context, saved), candidates.map { it.packageName })) {
                    is MapsDecision.Open -> if (!openLinkInPackage(context, url, d.packageName)) { prefs.chosenPackage = null; pending = url to candidates }
                    is MapsDecision.Ask -> { if (d.forgetSaved) prefs.chosenPackage = null; pending = url to candidates }
                    MapsDecision.NoApp -> if (fallback != null) plain(fallback) else plain(url)
                }
            }
        }
    }
    pending?.let { (url, candidates) ->
        MapsAppChooserDialog(
            candidates = candidates,
            onPick = { pkg, rememberChoice ->
                pending = null
                if (openLinkInPackage(context, url, pkg)) { if (rememberChoice) prefs.chosenPackage = pkg } else plain(url)
            },
            onDismiss = { pending = null },
        )
    }
    return open
}

@Composable
private fun MapsAppChooserDialog(candidates: List<MapsCandidate>, onPick: (String, Boolean) -> Unit, onDismiss: () -> Unit) {
    var rememberChoice by remember { mutableStateOf(false) }
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(stringResource(Res.string.maps_chooser_title)) },
        text = {
            Column {
                for (c in candidates) {
                    Row(
                        Modifier.fillMaxWidth().clickable { onPick(c.packageName, rememberChoice) }.padding(vertical = 10.dp),
                        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp),
                    ) {
                        MapsAppIcon(c)
                        Text(c.label, modifier = Modifier.weight(1f))
                    }
                }
                Row(
                    Modifier.fillMaxWidth().toggleable(rememberChoice, role = Role.Checkbox, onValueChange = { rememberChoice = it }).padding(top = 8.dp),
                    verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    Checkbox(checked = rememberChoice, onCheckedChange = null)
                    Text(stringResource(Res.string.maps_chooser_remember))
                }
            }
        },
        confirmButton = {},
        dismissButton = { TextButton(onDismiss) { Text(stringResource(Res.string.cancel)) } },
    )
}

@Composable
internal fun MapsAppIcon(c: MapsCandidate) {
    val bmp = remember(c.packageName) { c.icon?.let { runCatching { it.toBitmap(96, 96).asImageBitmap() }.getOrNull() } }
    if (bmp != null) Image(bmp, contentDescription = null, modifier = Modifier.size(36.dp)) else Spacer(Modifier.size(36.dp))
}

/** [text] with every bare `http(s)` URL made tappable (underlined, opens through [onOpen]); other spans are kept. */
internal fun withClickableLinks(text: AnnotatedString, onOpen: LinkOpener): AnnotatedString {
    val urls = previewUrlRanges(text.text)
    if (urls.isEmpty()) return text
    return buildAnnotatedString {
        append(text)
        for ((range, url) in urls) {
            addLink(
                LinkAnnotation.Clickable(
                    tag = url,
                    styles = androidx.compose.ui.text.TextLinkStyles(SpanStyle(textDecoration = TextDecoration.Underline)),
                ) { onOpen(url) },
                range.first, range.last + 1,
            )
        }
    }
}
