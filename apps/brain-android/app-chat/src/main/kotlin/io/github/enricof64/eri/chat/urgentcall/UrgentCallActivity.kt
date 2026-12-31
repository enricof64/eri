// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.urgentcall

import android.app.Activity
import android.graphics.Color
import android.graphics.Typeface
import android.os.Bundle
import android.view.Gravity
import android.view.ViewGroup
import android.widget.Button
import android.widget.LinearLayout
import android.widget.TextView
import io.github.enricof64.eri.chat.R

/**
 * The ringing call as a full screen, shown over the lock screen by the call notification's full-screen intent; also the target
 * of the notification's «Answer». Plain views on purpose: it must come up instantly and needs nothing from the app's UI stack.
 * It shows only what the server sent (the assistant's name and the short reason); the voice chat opens, after the unlock if the
 * phone is locked, only once the call is answered.
 */
class UrgentCallActivity : Activity() {
    private var callId = ""

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setShowWhenLocked(true)
        setTurnScreenOn(true)
        callId = intent.getStringExtra(UrgentCallManager.EXTRA_CALL_ID).orEmpty()
        if (intent.action == ACTION_ANSWER) {
            UrgentCallManager.answer(applicationContext, callId)
            finish()
            return
        }
        val call = UrgentCallManager.describe(callId)
        if (call == null) {
            finish()
            return
        }
        setContentView(content(call.first, call.second))
        UrgentCallManager.watch(callId) { runOnUiThread { finish() } }
    }

    override fun onDestroy() {
        UrgentCallManager.unwatch(callId)
        super.onDestroy()
    }

    private fun content(name: String, reason: String): LinearLayout {
        fun text(value: String, sp: Float, bold: Boolean) = TextView(this).apply {
            text = value; textSize = sp; setTextColor(Color.WHITE); gravity = Gravity.CENTER
            if (bold) setTypeface(typeface, Typeface.BOLD)
        }
        // 48 dp touch target floor, whatever the theme's default button height is
        val minHit = (48 * resources.displayMetrics.density).toInt()
        val answer = Button(this).apply {
            minHeight = minHit; minimumHeight = minHit
            text = getString(R.string.urgent_call_answer)
            setOnClickListener { UrgentCallManager.answer(applicationContext, callId); finish() }
        }
        val decline = Button(this).apply {
            minHeight = minHit; minimumHeight = minHit
            text = getString(R.string.urgent_call_decline)
            setOnClickListener { UrgentCallManager.decline(applicationContext, callId); finish() }
        }
        val buttons = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER
            val lp = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f).apply { setMargins(24, 24, 24, 24) }
            addView(decline, lp); addView(answer, lp)
        }
        return LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER
            setBackgroundColor(Color.BLACK)
            setPadding(48, 96, 48, 96)
            addView(text(name, 34f, true))
            addView(text(getString(R.string.urgent_call_text, reason), 20f, false).apply { setPadding(0, 32, 0, 96) })
            addView(buttons, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
        }
    }

    companion object {
        const val ACTION_SHOW = "io.github.enricof64.eri.chat.action.URGENT_CALL_SHOW"
        const val ACTION_ANSWER = "io.github.enricof64.eri.chat.action.URGENT_CALL_ANSWER"
    }
}
