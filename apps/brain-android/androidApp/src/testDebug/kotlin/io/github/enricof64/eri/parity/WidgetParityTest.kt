// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.parity

import android.content.Context
import android.view.View
import android.widget.FrameLayout
import androidx.glance.appwidget.ExperimentalGlanceRemoteViewsApi
import androidx.glance.appwidget.GlanceRemoteViews
import androidx.test.core.app.ApplicationProvider
import com.github.takahirom.roborazzi.RoborazziOptions
import com.github.takahirom.roborazzi.captureRoboImage
import io.github.enricof64.eri.brainshell.briefing.BriefingSnapshot
import io.github.enricof64.eri.brainshell.briefing.WidgetView
import io.github.enricof64.eri.news.BrainContent
import io.github.enricof64.eri.news.NewsWidget
import io.github.enricof64.eri.shared.agenda.AgendaWidgetBirthday
import io.github.enricof64.eri.shared.agenda.AgendaWidgetDay
import io.github.enricof64.eri.shared.agenda.AgendaWidgetEvent
import io.github.enricof64.eri.shared.agenda.AgendaWidgetReminder
import io.github.enricof64.eri.shared.agenda.AgendaWidgetTask
import kotlinx.coroutines.runBlocking
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.ParameterizedRobolectricTestRunner
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode

/**
 * SPEC 627: the «Briefing» of the «ERI Brain» widget, now drawn from the shared rules of `:core:brainshell`. The widget is Glance, so it
 * is not a compose screen: the 2×2 widget in Briefing view is composed to RemoteViews, inflated and drawn like a launcher would.
 * (The medium and large widgets keep the Briefing in a list, which a launcher fills through a service: no still image of it here.)
 * The greeting follows the clock (it is the hour of the run); the events are tomorrow's, so none of them is «over».
 */
@OptIn(ExperimentalGlanceRemoteViewsApi::class)
@RunWith(ParameterizedRobolectricTestRunner::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(sdk = [34], application = ParityBrainApplication::class, qualifiers = "w402dp-h874dp-xxhdpi")
class WidgetParityTest(private val lang: String, private val dark: Boolean) {
    companion object {
        @JvmStatic @ParameterizedRobolectricTestRunner.Parameters(name = "{0}-dark={1}")
        fun params() = Parity.variants
    }

    @get:Rule val env = Parity.env(lang, dark)

    private fun day(state: String): AgendaWidgetDay {
        val t = System.currentTimeMillis() / 1000 + 86_400
        return when (state) {
            "briefing-free" -> AgendaWidgetDay(date = "2026-11-26", tasks = listOf(AgendaWidgetTask("t1", "Send the invoice", true, null)), reminders = listOf(AgendaWidgetReminder("r1", "Call Mom")))
            else -> AgendaWidgetDay(
                date = "2026-11-26", fp = "f",
                events = listOf(AgendaWidgetEvent("e1", "Team sync", null, false, "10:00", "11:00", t, t + 3600), AgendaWidgetEvent("e2", "Dentist", "Main Street", false, "16:30", "17:15", t + 9000, t + 12000)),
                tasks = listOf(AgendaWidgetTask("t1", "Send the invoice", true, null), AgendaWidgetTask("t2", "Water the plants", false, "18:00")),
                birthdays = listOf(AgendaWidgetBirthday("b1", "Sam", 41)), reminders = listOf(AgendaWidgetReminder("r1", "Call Mom")),
            )
        }
    }

    private fun shoot(state: String) = runBlocking {
        val ctx = ApplicationProvider.getApplicationContext<Context>()
        val st = NewsWidget.WidgetState(
            version = 0, snap = null, filter = null, page = null, hero = null, thumbs = emptyMap(),
            brief = BriefingSnapshot(profileId = "sample", day = day(state), updatedAt = System.currentTimeMillis()), view = WidgetView.BRIEFING,
        )
        val rv = GlanceRemoteViews().compose(ctx, NewsWidget.SMALL) { BrainContent(st) }.remoteViews
        val density = ctx.resources.displayMetrics.density
        val w = (NewsWidget.SMALL.width.value * density).toInt()
        val h = (NewsWidget.SMALL.height.value * density).toInt()
        // the roborazzi capture wants a view that is in an activity
        val activity = org.robolectric.Robolectric.buildActivity(androidx.activity.ComponentActivity::class.java).setup().get()
        val view = rv.apply(activity, FrameLayout(activity))
        activity.setContentView(view, android.view.ViewGroup.LayoutParams(w, h))
        view.measure(View.MeasureSpec.makeMeasureSpec(w, View.MeasureSpec.EXACTLY), View.MeasureSpec.makeMeasureSpec(h, View.MeasureSpec.EXACTLY))
        view.layout(0, 0, w, h)
        view.captureRoboImage(
            "${Parity.dir()}/brain/widget-$state-${if (dark) "dark" else "light"}-$lang${Parity.fsSuffix()}.png",
            roborazziOptions = RoborazziOptions(recordOptions = RoborazziOptions.RecordOptions(resizeScale = 0.5)),
        )
    }

    @Test fun briefing() = shoot("briefing")
    @Test fun briefingFree() = shoot("briefing-free")
}
