// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.debug

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.util.Log
import io.github.enricof64.eri.container
import io.github.enricof64.eri.shared.assist.voice.offline.VoicePacks
import io.github.enricof64.eri.shared.download.FileDownload
import java.io.File

/**
 * SOLO debug: prova lo scaricatore unico (servizio in primo piano, ripresa,
 * redirect, «solo Wi-Fi») con un file PICCOLO qualsiasi, senza 2,6 GB:
 *
 *   adb shell am broadcast -n io.github.enricof64.eri.debug/io.github.enricof64.eri.debug.DownloadTestReceiver \
 *       --es url https://… --es sha256 <hex> --el size <byte> [--ez wifi true] [--ez cancel true]
 *   adb shell am broadcast -n … --es voicepack stt-parakeet-v3   (pacchetto vero della voce offline)
 *   adb logcat -s BrainDownload
 *
 * Il file va in `Android/data/io.github.enricof64.eri.debug/files/download-test/`.
 * Aprire prima l'app: da Android 12 un servizio in primo piano non parte dal background.
 */
class DownloadTestReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val app = context.container
        // Percorso VERO della voce offline (scarica + scompatta + installa) per un pacchetto del catalogo.
        intent.getStringExtra("voicepack")?.let { id ->
            val p = VoicePacks.ALL.firstOrNull { it.id == id } ?: run { Log.w(TAG, "PROVA pacchetto sconosciuto $id"); return }
            if (intent.getBooleanExtra("cancel", false)) app.offlineVoice.cancel(p) else app.offlineVoice.download(p)
            return
        }
        val url = intent.getStringExtra("url") ?: return
        val id = "test:" + url.substringAfterLast('/').substringBefore('?')
        if (intent.getBooleanExtra("cancel", false)) { app.downloads.cancel(id); return }
        val sha = intent.getStringExtra("sha256") ?: return
        val size = intent.getLongExtra("size", -1)
        val wifi = intent.getBooleanExtra("wifi", false)
        val dir = File(context.getExternalFilesDir(null), "download-test").apply { mkdirs() }
        val spec = FileDownload(url, sha, size, File(dir, url.substringAfterLast('/').substringBefore('?')).path)
        val ok = app.downloads.run(id, "Prova download", spec) { report ->
            app.downloads.download(spec, wifiOnly = { wifi }).collect { st ->
                report(st, null)
                Log.i(TAG, "PROVA $id $st")
            }
        }
        Log.i(TAG, "PROVA $id avviata=$ok")
    }

    companion object {
        const val TAG = "BrainDownload"
    }
}
