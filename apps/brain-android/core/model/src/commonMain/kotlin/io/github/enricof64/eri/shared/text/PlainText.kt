// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared.text

/**
 * Markdown to one line of plain text, for previews (the assistant pill's collapsed bar, notification
 * text): bold/italic/strike marks, headings, list and quote markers, links (the label stays), images
 * (the description stays), inline code and fences lose their marks; line breaks become spaces.
 * Not a parser: it never fails and never drops words.
 */
object PlainText {
    private val FENCE = Regex("```[^\\n]*\\n?")
    private val LINK = Regex("!?\\[([^\\]]*)]\\([^)\\s]*\\)")
    private val HEADING = Regex("(?m)^\\s{0,3}#{1,6}\\s+")
    private val QUOTE = Regex("(?m)^\\s{0,3}>+\\s?")
    private val BULLET = Regex("(?m)^\\s*[-*+]\\s+")
    private val NUMBERED = Regex("(?m)^\\s*\\d{1,3}[.)]\\s+")
    private val RULE = Regex("(?m)^\\s*([-*_]\\s*){3,}$")
    private val EMPH = Regex("(\\*\\*|__|~~|\\*|`)")
    private val SPACES = Regex("\\s+")

    fun fromMarkdown(md: String): String {
        if (md.isEmpty()) return md
        var t = FENCE.replace(md, " ")
        t = LINK.replace(t) { it.groupValues[1] }
        t = RULE.replace(t, "")
        t = HEADING.replace(t, "")
        t = QUOTE.replace(t, "")
        t = BULLET.replace(t, "")
        t = NUMBERED.replace(t, "")
        t = EMPH.replace(t, "")
        return SPACES.replace(t, " ").trim()
    }
}
