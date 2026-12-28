// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone.carcall

import android.app.Activity
import android.graphics.Color
import android.graphics.Typeface
import android.os.Bundle
import android.view.Gravity
import android.view.ViewGroup
import android.widget.Button
import android.widget.LinearLayout
import android.widget.TextView
import io.github.enricof64.eri.phone.R
import io.github.enricof64.eri.shared.model.AssistantNames

/**
 * The assistant's ringing call as a full screen over the lock screen (the call notification's full-screen intent), and the target of the
 * notification's Answer and Decline. Plain views on purpose: it must come up instantly. It shows only the assistant's name and the short
 * reason the server sent; the microphone opens only once the call is answered.
 */
class AssistantRingActivity : Activity() {
    private var callId = ""

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setShowWhenLocked(true)
        setTurnScreenOn(true)
        callId = intent.getStringExtra(AssistantCarCall.EXTRA_CALL_ID).orEmpty()
        when (intent.action) {
            AssistantRingNotifier.ACTION_ANSWER -> { AssistantIncoming.answer(applicationContext, callId); finish(); return }
            AssistantRingNotifier.ACTION_DECLINE -> { AssistantIncoming.decline(applicationContext, callId); finish(); return }
        }
        val call = AssistantIncoming.describe(callId)
        if (call == null) { finish(); return }
        setContentView(content(call.first, call.second))
        AssistantIncoming.watch(callId) { runOnUiThread { finish() } }
    }

    override fun onDestroy() {
        AssistantIncoming.unwatch(callId)
        super.onDestroy()
    }

    private fun content(name: String, reason: String): LinearLayout {
        fun text(value: String, sp: Float, bold: Boolean) = TextView(this).apply {
            text = value; textSize = sp; setTextColor(Color.WHITE); gravity = Gravity.CENTER
            if (bold) setTypeface(typeface, Typeface.BOLD)
        }
        val answer = Button(this).apply {
            text = getString(R.string.assistant_ring_answer)
            setOnClickListener { AssistantIncoming.answer(applicationContext, callId); finish() }
        }
        val decline = Button(this).apply {
            text = getString(R.string.assistant_ring_decline)
            setOnClickListener { AssistantIncoming.decline(applicationContext, callId); finish() }
        }
        val buttons = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER
            val lp = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f).apply { setMargins(24, 24, 24, 24) }
            addView(decline, lp); addView(answer, lp)
        }
        return LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL; gravity = Gravity.CENTER
            setBackgroundColor(Color.BLACK); setPadding(48, 96, 48, 96)
            addView(text(AssistantNames.isolate(name), 34f, true))
            addView(text(if (reason.isBlank()) getString(R.string.assistant_ring_calling) else getString(R.string.assistant_ring_reason, reason), 20f, false).apply { setPadding(0, 32, 0, 96) })
            addView(buttons, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
        }
    }
}
