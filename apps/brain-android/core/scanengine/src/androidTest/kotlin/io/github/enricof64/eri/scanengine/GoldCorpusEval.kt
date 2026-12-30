// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.scanengine

import android.app.Activity
import android.app.Instrumentation
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Matrix
import android.media.ExifInterface
import android.os.Bundle
import android.util.Log
import org.json.JSONArray
import org.json.JSONObject
import org.opencv.android.OpenCVLoader
import java.io.File

/**
 * Instrumentation run of the PRIVATE gold corpus (real phone photos, never in git); driven by `scripts/scan-eval/run-gold.sh`:
 *
 *     adb shell am instrument -w -e corpus /data/local/tmp/eri-scan-gold \
 *         io.github.enricof64.eri.core.scanengine.test/io.github.enricof64.eri.scanengine.GoldCorpusEval
 *
 * It is itself the instrumentation (a plain `android.app.Instrumentation`), so the test APK carries no test library.
 *
 * Reads `<corpus>/manifest.json` and `<corpus>/photos/` (every photo listed in the manifest) (default folder: /data/local/tmp/eri-scan-gold), runs the same two steps the
 * scanner runs on a shot (`ScanPipeline.detectQuad`, then `CaptureRefine.refine` seeded with that quad) on a copy of the photo whose long
 * side is at most 3200 px, scores the final quad against the hand-checked corners with [QuadIou], and writes `<corpus>/results.json`
 * (the aggregate line and one entry per case: file name, IoU, ms, flag; it stays on the phone until the script pulls it into the
 * private output folder). What is logged and handed back to the shell is [GoldStats.Aggregates.line] only: no file name, no per-photo number.
 *
 * Detection rate, flag rate and latency are over every photo; the IoU statistics are over the photos that have `truth` (a photo with truth
 * and no quad returned is a miss and counts as IoU 0), so a first batch without any truth already gives the first three.
 */
class GoldCorpusEval : Instrumentation() {
    private var args: Bundle = Bundle()

    override fun onCreate(arguments: Bundle?) {
        super.onCreate(arguments)
        args = arguments ?: Bundle()
        start() // onStart runs on the instrumentation thread
    }

    override fun onStart() {
        super.onStart()
        val result = Bundle()
        try {
            result.putString("gold", run())
            finish(Activity.RESULT_OK, result)
        } catch (e: Throwable) {
            // the message names no photo: only what went wrong in general
            result.putString("gold_error", "${e.javaClass.simpleName}: ${e.message}")
            Log.e(TAG, "gold run failed", e)
            finish(Activity.RESULT_CANCELED, result)
        }
    }

    private fun run(): String {
        val root = File(args.getString("corpus") ?: "/data/local/tmp/eri-scan-gold")
        check(root.isDirectory) { "the corpus folder does not exist" }
        // The corpus must never be inside a git working tree: a real document photo committed by accident would be public.
        check(!GoldStats.isInsideRepository(root)) { "refusing: the corpus must live outside any repository" }
        check(OpenCVLoader.initLocal()) { "OpenCV could not be loaded on this phone" }

        val images: JSONArray = JSONObject(File(root, "manifest.json").readText()).getJSONArray("images")
        val cases = ArrayList<GoldStats.Case>()
        val perCase = JSONArray()
        for (i in 0 until images.length()) {
            val e = images.getJSONObject(i)
            val name = e.getString("file")
            val up = loadUpright(File(root, "photos/$name")) ?: continue
            val truth = e.optJSONArray("truth")?.let { t -> FloatArray(8) { k -> (t.getDouble(k) * up.ratio).toFloat() } }
            val t0 = System.nanoTime()
            val live = runCatching { ScanPipeline.detectQuad(up.bmp) }.getOrNull()
            val r = runCatching { CaptureRefine.refine(up.bmp, live) }.getOrNull()
            val ms = (System.nanoTime() - t0) / 1_000_000
            val quad = r?.quad
            val flagged = r?.needsCheck ?: true
            val iou = if (truth != null && quad != null) QuadIou.iou(quad, truth) else null
            cases.add(GoldStats.Case(quad != null, iou, ms, flagged, hasTruth = truth != null))
            perCase.put(JSONObject().put("file", name).put("detected", quad != null).put("iou", iou ?: JSONObject.NULL).put("ms", ms).put("flagged", flagged).put("hasTruth", truth != null))
            up.bmp.recycle()
        }
        val line = GoldStats.aggregate(cases).line()
        File(root, "results.json").writeText(JSONObject().put("aggregate", line).put("cases", perCase).toString())
        Log.i(TAG, line)
        return line
    }

    private class Upright(val bmp: Bitmap, val ratio: Double)

    /** The photo upright (EXIF applied) with its long side at most [MAX_SIDE]; [Upright.ratio] maps full-size pixels to the copy's. */
    private fun loadUpright(f: File): Upright? {
        val b = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        BitmapFactory.decodeFile(f.absolutePath, b)
        if (b.outWidth <= 0 || b.outHeight <= 0) return null
        var sample = 1
        while (maxOf(b.outWidth, b.outHeight) / (sample * 2) >= MAX_SIDE) sample *= 2
        val raw = BitmapFactory.decodeFile(f.absolutePath, BitmapFactory.Options().apply { inSampleSize = sample }) ?: return null
        val deg = when (runCatching { ExifInterface(f.absolutePath).getAttributeInt(ExifInterface.TAG_ORIENTATION, 1) }.getOrDefault(1)) {
            ExifInterface.ORIENTATION_ROTATE_90 -> 90; ExifInterface.ORIENTATION_ROTATE_180 -> 180; ExifInterface.ORIENTATION_ROTATE_270 -> 270; else -> 0
        }
        val up = if (deg == 0) raw else Bitmap.createBitmap(raw, 0, 0, raw.width, raw.height, Matrix().apply { postRotate(deg.toFloat()) }, true).also { if (it !== raw) raw.recycle() }
        val fullW = if (deg % 180 == 0) b.outWidth else b.outHeight
        // Shrink further by a plain scale so the working copy is within MAX_SIDE; the truth is scaled by the same ratio.
        val long = maxOf(up.width, up.height)
        val fit = if (long > MAX_SIDE) Bitmap.createScaledBitmap(up, (up.width * MAX_SIDE.toDouble() / long).toInt(), (up.height * MAX_SIDE.toDouble() / long).toInt(), true) else up
        if (fit !== up) up.recycle()
        return Upright(fit, fit.width.toDouble() / fullW)
    }

    private companion object { const val TAG = "GoldCorpusEval"; const val MAX_SIDE = 3200 }
}
