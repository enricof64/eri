package io.github.enricof64.eri.tasks.eri

import android.content.ActivityNotFoundException
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.speech.RecognizerIntent
import androidx.core.net.toUri
import io.github.enricof64.eri.shared.nav.BrainRoute

/**
 * «Chiedi a ERI» on a task: opens ERI Chat on a NEW chat with a request about
 * the task already in the composer (`brain://chat` + `EXTRA_TEXT`, explicit
 * package). The request names the task by its ref («[a1b2c3]»), the handle
 * ERI's task tools use, so «break into subtasks» ends with task_add(parent=…)
 * and the subtasks come back here with the next sync. Nothing is sent for the
 * person: they read it and press send.
 */
object AskEri {
    fun intent(chatPackage: String, draft: String): Intent =
        Intent(Intent.ACTION_VIEW, "${BrainRoute.SCHEME}://chat".toUri())
            .setPackage(chatPackage)
            .putExtra(Intent.EXTRA_TEXT, draft)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)

    fun open(context: Context, chatPackage: String, draft: String): Boolean = try {
        context.startActivity(intent(chatPackage, draft))
        true
    } catch (_: ActivityNotFoundException) {
        false
    } catch (_: SecurityException) {
        false
    }

    /** `<server>/app/eri-chat/`, where the server publishes ERI Chat. */
    fun downloadPage(serverUrl: String): String = serverUrl.trim().trimEnd('/') + "/app/eri-chat/"
}

/**
 * Voice quick add «via the pill»: Second Brain's Assist (the pill hears the
 * request and ERI's `task_add` writes it; it shows up here with the next sync),
 * else the phone's own speech recogniser filling the quick-add line.
 */
object Voice {
    /** Second Brain's trampoline (androidApp `assist.AssistLaunchActivity`), as in ERI Chat's widget. */
    const val ACTION_START_ASSIST = "io.github.enricof64.eri.action.START_ASSIST"
    private const val SECOND_BRAIN_ASSIST = "io.github.enricof64.eri.assist.AssistLaunchActivity"

    fun pillIntent(context: Context, secondBrainPackage: String): Intent? {
        val i = Intent(ACTION_START_ASSIST).setComponent(ComponentName(secondBrainPackage, SECOND_BRAIN_ASSIST))
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        return i.takeIf {
            runCatching { context.packageManager.resolveActivity(it, PackageManager.MATCH_DEFAULT_ONLY) != null }.getOrDefault(false)
        }
    }

    fun recognizerIntent(context: Context, prompt: String): Intent? {
        val i = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH)
            .putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
            .putExtra(RecognizerIntent.EXTRA_PROMPT, prompt)
        return i.takeIf { runCatching { context.packageManager.queryIntentActivities(it, 0).isNotEmpty() }.getOrDefault(false) }
    }
}
