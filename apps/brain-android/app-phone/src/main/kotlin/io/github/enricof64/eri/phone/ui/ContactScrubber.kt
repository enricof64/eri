// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone.ui

import android.view.HapticFeedbackConstants
import androidx.compose.foundation.background
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.gestures.detectVerticalDragGestures
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.LocalView
import androidx.compose.ui.semantics.CustomAccessibilityAction
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.customActions
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.phone.resources.Res
import io.github.enricof64.eri.phone.resources.contacts_scrubber
import org.jetbrains.compose.resources.stringResource

/** Pure rules of the contacts A-Z scrubber, kept apart from the composable so they are unit-tested. */
object ContactScrub {
    /** Below this many letter groups a scrubber adds nothing: the list is short enough to scroll. */
    const val MIN_GROUPS = 8

    fun worthShowing(groups: Int): Boolean = groups >= MIN_GROUPS

    /** The letter slot under a touch at [y] (px) on a strip [height] px tall holding [count] letters; always a valid index. */
    fun indexAt(y: Float, height: Float, count: Int): Int {
        if (count <= 0 || height <= 0f) return 0
        return ((y / height) * count).toInt().coerceIn(0, count - 1)
    }
}

/**
 * The fast scroller on the right edge of the contact list: drag (or tap) along the letters, one `tick` haptic per
 * letter and a large letter bubble while a finger is down. No animation, so «Remove animations» needs no special case.
 * TalkBack gets every letter as a custom action.
 */
@Composable
fun ContactScrubber(letters: List<String>, onLetter: (Int) -> Unit, modifier: Modifier = Modifier) {
    if (letters.isEmpty()) return
    val c = BrainTheme.colors
    val view = LocalView.current
    var active by remember { mutableIntStateOf(-1) }
    val label = stringResource(Res.string.contacts_scrubber)
    fun pick(y: Float, h: Float) {
        val i = ContactScrub.indexAt(y, h, letters.size)
        if (i != active) {
            active = i
            view.performHapticFeedback(HapticFeedbackConstants.CLOCK_TICK)
            onLetter(i)
        }
    }
    Box(modifier, contentAlignment = Alignment.CenterEnd) {
        Column(
            Modifier.width(28.dp).fillMaxHeight()
                .semantics {
                    contentDescription = label
                    customActions = letters.mapIndexed { i, l -> CustomAccessibilityAction(l) { onLetter(i); true } }
                }
                .pointerInput(letters) {
                    detectTapGestures(onTap = { o -> pick(o.y, size.height.toFloat()); active = -1 })
                }
                .pointerInput(letters) {
                    detectVerticalDragGestures(
                        onDragStart = { o -> pick(o.y, size.height.toFloat()) },
                        onDragEnd = { active = -1 }, onDragCancel = { active = -1 },
                    ) { change, _ -> change.consume(); pick(change.position.y, size.height.toFloat()) }
                },
            verticalArrangement = Arrangement.SpaceEvenly, horizontalAlignment = Alignment.CenterHorizontally,
        ) {
            letters.forEachIndexed { i, l ->
                Text(l, style = BrainType.caption, color = if (i == active) c.t1 else c.t3, textAlign = TextAlign.Center, maxLines = 1)
            }
        }
        if (active in letters.indices) {
            Box(
                Modifier.padding(end = 40.dp).size(64.dp).clip(CircleShape).background(c.s3),
                contentAlignment = Alignment.Center,
            ) { Text(letters[active], style = BrainType.display, color = c.t1) }
        }
    }
}
