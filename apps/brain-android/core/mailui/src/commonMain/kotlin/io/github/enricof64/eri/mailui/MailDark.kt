// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mailui

/**
 * Dark rendering of an HTML message body. The body is drawn by a platform web view with scripts and network off, so the darkening is
 * pure CSS: the page is inverted and rotated back in hue (so blue stays blue), and media are inverted a second time so they keep their
 * own colours. Nothing here runs code from the message; the message is never edited, only a style block is added in front of it.
 */
internal object MailDark {
    /** The viewer shows the dark version when the theme is dark, unless the person asked for the original (the switch flips the default). */
    fun useDark(themeDark: Boolean, viewOriginal: Boolean): Boolean = themeDark && !viewOriginal

    /** The switch is only offered where there is something to switch: a dark theme (in a light one the original is already shown). */
    fun canSwitch(themeDark: Boolean): Boolean = themeDark

    private const val FLIP = "invert(1) hue-rotate(180deg)"

    private val STYLE = """<style data-eri="dark">:root{color-scheme:light}html{background:#fff;filter:$FLIP}img,video,picture,svg,canvas{filter:$FLIP}</style>"""

    /** [html] with the dark style block placed at the start of its head (or in front of everything when it has none); unchanged when [dark] is false. */
    fun apply(html: String, dark: Boolean): String {
        if (!dark || html.contains("data-eri=\"dark\"")) return html
        val head = Regex("<head[^>]*>", RegexOption.IGNORE_CASE).find(html)
        return if (head != null) html.substring(0, head.range.last + 1) + STYLE + html.substring(head.range.last + 1) else STYLE + html
    }
}
