// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.assist.vision

import android.app.assist.AssistStructure
import android.text.InputType
import android.view.View
import io.github.enricof64.eri.shared.assist.vision.ScreenNode

/**
 * Ciò che si ricava dall'AssistStructure dell'app sotto l'Assist: il pacchetto,
 * i nodi di testo VISIBILI (password marcate, il filtro vero sta in shared:
 * `ScreenText`) e se la finestra è protetta.
 */
data class ScreenCapture(
    val packageName: String?,
    val nodes: List<ScreenNode>,
    /** Tutte le finestre arrivate vuote: è la forma di una finestra FLAG_SECURE. */
    val secure: Boolean,
    /** Dominio della pagina, se l'app è un browser (WebView/Chrome lo dichiarano). */
    val webDomain: String?,
)

object ScreenStructure {

    private const val MAX_NODES = 2_000

    fun read(structure: AssistStructure): ScreenCapture {
        val nodes = ArrayList<ScreenNode>()
        var domain: String? = null
        var blockedWindows = 0
        val windows = structure.windowNodeCount
        for (i in 0 until windows) {
            val root = structure.getWindowNodeAt(i).rootViewNode ?: continue
            // Per una finestra FLAG_SECURE il sistema consegna solo la radice,
            // senza figli né testo (ViewNode.isAssistBlocked, che non è pubblica).
            if (root.childCount == 0 && root.text.isNullOrEmpty() && root.contentDescription.isNullOrEmpty()) {
                blockedWindows++
                continue
            }
            walk(root, nodes) { d -> if (domain == null) domain = d }
        }
        return ScreenCapture(
            packageName = structure.activityComponent?.packageName,
            nodes = nodes,
            secure = windows > 0 && blockedWindows == windows,
            webDomain = domain,
        )
    }

    private fun walk(node: AssistStructure.ViewNode, out: MutableList<ScreenNode>, onDomain: (String) -> Unit) {
        if (out.size >= MAX_NODES) return
        if (node.visibility != View.VISIBLE) return
        node.webDomain?.takeIf { it.isNotBlank() }?.let(onDomain)
        val password = isPassword(node)
        val text = node.text?.toString()?.takeIf { it.isNotBlank() }
            ?: node.contentDescription?.toString()?.takeIf { it.isNotBlank() }
        if (text != null) out += ScreenNode(text, password = password)
        // Il contenuto di un campo password non si legge, nemmeno nei figli.
        if (password) return
        for (i in 0 until node.childCount) walk(node.getChildAt(i), out, onDomain)
    }

    private fun isPassword(node: AssistStructure.ViewNode): Boolean {
        val t = node.inputType
        val variation = t and InputType.TYPE_MASK_VARIATION
        val cls = t and InputType.TYPE_MASK_CLASS
        if (cls == InputType.TYPE_CLASS_TEXT && (
                variation == InputType.TYPE_TEXT_VARIATION_PASSWORD ||
                    variation == InputType.TYPE_TEXT_VARIATION_VISIBLE_PASSWORD ||
                    variation == InputType.TYPE_TEXT_VARIATION_WEB_PASSWORD
                )
        ) return true
        if (cls == InputType.TYPE_CLASS_NUMBER && variation == InputType.TYPE_NUMBER_VARIATION_PASSWORD) return true
        val hints = node.autofillHints ?: return false
        return hints.any { h ->
            val l = h.lowercase()
            l == View.AUTOFILL_HINT_PASSWORD || "password" in l || "otp" in l || "creditcard" in l || "cardnumber" in l ||
                l == View.AUTOFILL_HINT_CREDIT_CARD_SECURITY_CODE.lowercase()
        }
    }
}
