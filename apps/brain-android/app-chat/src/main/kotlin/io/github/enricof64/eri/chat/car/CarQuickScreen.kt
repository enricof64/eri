// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.car

import androidx.car.app.CarContext
import androidx.car.app.CarToast
import androidx.car.app.Screen
import androidx.car.app.model.Action
import androidx.car.app.model.ItemList
import androidx.car.app.model.ListTemplate
import androidx.car.app.model.Row
import androidx.car.app.model.Template
import io.github.enricof64.eri.chat.R
import io.github.enricof64.eri.shared.assist.car.CarDisplay
import io.github.enricof64.eri.shared.device.PhoneTools
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put

/**
 * SPEC §183: the quick actions of the car screen. [tool] non-null = run on the
 * phone right away with fixed [args], without the model (no network, no wait);
 * null = asked to ERI in the call ([ChatCarCall.ask]).
 */
enum class CarQuick(val tool: String?, val args: JsonObject) {
    HOME(PhoneTools.NAVIGATE.name, buildJsonObject { put("destination", "casa") }),
    MUSIC(PhoneTools.MEDIA_CONTROL.name, buildJsonObject { put("action", "toggle") }),
    MESSAGES(null, JsonObject(emptyMap())),
}

/**
 * SPEC §183: «Scorciatoie», pushed from the call screen's action strip. The
 * call's [androidx.car.app.model.PaneTemplate] cannot hold clickable rows
 * (and at most two actions, both taken by «Parla con ERI» / «Fine»), so the
 * three quick rows live in a [ListTemplate] one step away: rows with a click
 * listener exist since car API 1. A tap runs the action and goes back to the
 * call, which stays the main screen.
 */
class CarQuickScreen(carContext: CarContext, private val call: ChatCarCall) : Screen(carContext) {
    override fun onGetTemplate(): Template {
        val c = carContext
        val items = ItemList.Builder()
            .addItem(Row.Builder().setTitle(c.getString(R.string.car_quick_home)).setOnClickListener { run(CarQuick.HOME) }.build())
            .addItem(
                Row.Builder().setTitle(c.getString(R.string.car_quick_music)).addText(c.getString(R.string.car_quick_music_text))
                    .setOnClickListener { run(CarQuick.MUSIC) }.build(),
            )
            .addItem(Row.Builder().setTitle(c.getString(R.string.car_quick_messages)).setOnClickListener { run(CarQuick.MESSAGES) }.build())
            .build()
        return ListTemplate.Builder()
            .setTitle(c.getString(R.string.car_quick_title))
            .setHeaderAction(Action.BACK)
            .setSingleList(items)
            .build()
    }

    private fun run(q: CarQuick) {
        val tool = q.tool
        if (tool == null) {
            call.ask(carContext.getString(R.string.car_quick_messages_ask))
        } else {
            val failText = if (q == CarQuick.HOME) R.string.car_quick_home_failed else R.string.car_quick_music_failed
            call.runLocal(tool, q.args) { ok, err ->
                if (!ok) {
                    CarToast.makeText(carContext, CarDisplay.shorten(err ?: carContext.getString(failText), 80), CarToast.LENGTH_LONG).show()
                }
            }
        }
        screenManager.pop()
    }
}
