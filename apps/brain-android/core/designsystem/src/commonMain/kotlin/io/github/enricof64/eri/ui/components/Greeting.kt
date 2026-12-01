// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.ui.components

import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.withStyle
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.TimeOfDay

/**
 * The time-of-day greeting of the redesign (Oggi header, ERI Chat's empty state):
 * «Buonasera,» then the user's first name painted with the [TimeOfDay] gradient
 * on its own line. No name = the greeting alone, without the comma.
 */
object Greeting {
    /** The first word of [displayName]; null when there is none (the greeting then stands alone). */
    fun firstName(displayName: String?): String? =
        displayName?.trim()?.substringBefore(' ')?.takeIf { it.isNotBlank() }

    /** «[greeting],\n[firstName]» with the name in [nameBrush]; just [greeting] without a name. */
    fun text(greeting: String, firstName: String?, nameBrush: Brush): AnnotatedString = buildAnnotatedString {
        append(greeting)
        if (firstName != null) {
            append(",\n")
            withStyle(SpanStyle(brush = nameBrush)) { append(firstName) }
        }
    }
}

/**
 * [Greeting] as text: display style, t1, the name in [tod]'s two colours.
 * [greeting] defaults to [TimeOfDay.greeting] (Italian); apps with their own
 * translations pass theirs.
 */
@Composable
fun TimeOfDayGreeting(
    tod: TimeOfDay,
    displayName: String?,
    modifier: Modifier = Modifier,
    greeting: String = tod.greeting,
    style: TextStyle = BrainType.display,
    textAlign: TextAlign? = null,
) {
    val c = BrainTheme.colors
    val (g1, g2) = tod.colors(c)
    Text(
        Greeting.text(greeting, Greeting.firstName(displayName), Brush.linearGradient(listOf(g1, g2))),
        modifier = modifier,
        style = style,
        color = c.t1,
        textAlign = textAlign,
    )
}
