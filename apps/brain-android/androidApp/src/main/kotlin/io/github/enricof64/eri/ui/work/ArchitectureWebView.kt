// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.ui.work

import android.webkit.CookieManager
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebView
import android.webkit.WebViewClient
import android.annotation.SuppressLint
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.viewinterop.AndroidView
import java.io.ByteArrayInputStream

/**
 * A locked-down WebView for displaying server-rendered Mermaid architecture diagrams.
 * Allows data: and blob: schemes only; blocks network requests; disables cookies, storage, geolocation.
 */
@SuppressLint("SetJavaScriptEnabled")
@Suppress("DEPRECATION")
@Composable
fun ArchitectureWebView(html: String, key: Any, modifier: Modifier = Modifier) {
    androidx.compose.runtime.key(key) {
        AndroidView(
            factory = { context ->
                WebView(context).apply {
                    settings.apply {
                        javaScriptEnabled = true
                        allowFileAccess = false
                        allowContentAccess = false
                        domStorageEnabled = false
                        databaseEnabled = false
                        blockNetworkLoads = true
                        cacheMode = android.webkit.WebSettings.LOAD_NO_CACHE
                        allowFileAccessFromFileURLs = false
                        allowUniversalAccessFromFileURLs = false
                        setGeolocationEnabled(false)
                        setSupportMultipleWindows(false)
                        javaScriptCanOpenWindowsAutomatically = false
                    }
                    isVerticalScrollBarEnabled = true
                    isHorizontalScrollBarEnabled = true
                    webViewClient = object : WebViewClient() {
                        override fun shouldInterceptRequest(
                            view: WebView,
                            request: WebResourceRequest,
                        ): WebResourceResponse? {
                            val scheme = request.url.scheme ?: ""
                            return if (scheme in listOf("data", "blob")) {
                                null
                            } else {
                                WebResourceResponse(
                                    "text/plain",
                                    "utf-8",
                                    403,
                                    "Forbidden",
                                    emptyMap(),
                                    ByteArrayInputStream(ByteArray(0)),
                                )
                            }
                        }

                        override fun shouldOverrideUrlLoading(
                            view: WebView,
                            request: WebResourceRequest,
                        ): Boolean {
                            val scheme = request.url.scheme ?: ""
                            return scheme !in listOf("data", "blob")
                        }

                        override fun onRenderProcessGone(
                            view: WebView,
                            detail: android.webkit.RenderProcessGoneDetail,
                        ): Boolean = true
                    }
                    CookieManager.getInstance().setAcceptCookie(false)
                    loadDataWithBaseURL(
                        "https://artifact.invalid/",
                        html,
                        "text/html",
                        "utf-8",
                        null,
                    )
                }
            },
            onRelease = { webView ->
                webView.stopLoading()
                webView.destroy()
            },
            modifier = modifier,
        )
    }
}
