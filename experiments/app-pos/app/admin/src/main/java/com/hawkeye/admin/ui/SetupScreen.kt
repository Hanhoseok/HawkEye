package com.hawkeye.admin.ui

import android.annotation.SuppressLint
import android.graphics.Bitmap
import android.webkit.WebChromeClient
import android.webkit.WebResourceError
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebView
import android.webkit.WebViewClient
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.systemBarsPadding
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material.icons.rounded.WifiOff
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import com.hawkeye.admin.AppGraph
import com.hawkeye.admin.domain.SetupLink
import com.hawkeye.admin.ui.components.AppBar
import com.hawkeye.admin.ui.components.ButtonKind
import com.hawkeye.admin.ui.components.HawkButton
import com.hawkeye.admin.ui.components.Note
import com.hawkeye.admin.ui.theme.Hawk
import com.hawkeye.admin.ui.theme.HawkType

/**
 * 매장 세팅: 바닥에 놓은 4개를 짚고 구역을 그려 그날의 기준을 잡은 뒤 탐지를 시작한다.
 * 화면 자체는 서버의 세팅 서버가 주는 웹 화면이고 (`tracking/scripts/live_setup_serve.py`, 포트 8780),
 * 앱은 그 화면을 그대로 연다 — 주소는 경보 서버 주소에서 만든다 (`SetupLink`).
 * 세팅 서버가 꺼져 있으면 안내와 '다시 시도'를 보여 준다.
 */
@SuppressLint("SetJavaScriptEnabled")
@Composable
fun SetupScreen(onBack: () -> Unit) {
    val c = Hawk.colors
    val server by AppGraph.settings.settings.collectAsState()
    val url = remember(server.baseUrl) { SetupLink.url(server.baseUrl) }
    var failure by remember(url) { mutableStateOf<String?>(null) }   // 못 연 까닭 (null = 열림 · 여는 중)
    var loading by remember(url) { mutableStateOf(url != null) }
    var web by remember { mutableStateOf<WebView?>(null) }

    fun reload() {
        val target = url ?: return
        failure = null
        loading = true
        web?.loadUrl(target)
    }

    Column(Modifier.fillMaxSize().background(c.bg).systemBarsPadding().imePadding()) {
        AppBar("매장 세팅", onBack) {
            if (url != null) IconButton(onClick = { reload() }) {
                Icon(Icons.Rounded.Refresh, contentDescription = "다시 불러오기", tint = c.text)
            }
        }
        if (url == null) {
            Note(Icons.Rounded.WifiOff, c.danger, c.dangerTint, title = "서버 주소를 읽지 못했어요",
                text = "설정의 서버 주소가 http://로 시작하는지 확인해 주세요.", modifier = Modifier.padding(16.dp))
        } else Box(Modifier.fillMaxSize()) {
            AndroidView(
                modifier = Modifier.fillMaxSize(),
                factory = { context ->
                    WebView(context).apply {
                        settings.javaScriptEnabled = true      // 세팅 화면은 스크립트로 그린다
                        settings.domStorageEnabled = true      // 짚던 점 · 그리던 구역을 화면이 기억한다
                        settings.allowFileAccess = false
                        settings.allowContentAccess = false
                        webChromeClient = WebChromeClient()
                        webViewClient = object : WebViewClient() {
                            // 세팅 화면 밖(다른 기기 · 다른 포트)으로는 넘어가지 않는다
                            override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean =
                                !SetupLink.sameSite(request.url.toString(), url)

                            override fun onPageStarted(view: WebView, pageUrl: String?, favicon: Bitmap?) { loading = true }
                            override fun onPageFinished(view: WebView, pageUrl: String?) { loading = false }

                            override fun onReceivedError(view: WebView, request: WebResourceRequest, error: WebResourceError) {
                                if (request.isForMainFrame) failure = "${error.description} (${error.errorCode})"
                            }

                            override fun onReceivedHttpError(view: WebView, request: WebResourceRequest, response: WebResourceResponse) {
                                if (request.isForMainFrame) failure = "HTTP ${response.statusCode}"
                            }
                        }
                        loadUrl(url)
                        web = this
                    }
                },
                onRelease = {
                    web = null
                    it.stopLoading()
                    it.destroy()
                },
            )
            val reason = failure
            if (reason != null) {
                Column(Modifier.fillMaxSize().background(c.bg).padding(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                    Note(Icons.Rounded.WifiOff, c.danger, c.dangerTint, title = "세팅 화면에 닿지 않아요",
                        text = "서버에서 세팅 서버가 켜져 있는지, 폰에서 Tailscale이 켜져 있는지 확인해 주세요.")
                    Text("세팅 서버는 서버의 tracking 폴더에서 scripts/live_setup_serve.py 로 켜요 (포트 ${SetupLink.PORT}).",
                        style = HawkType.caption, color = c.faint, modifier = Modifier.padding(horizontal = 4.dp))
                    Text("주소 $url · 까닭 $reason", style = HawkType.caption, color = c.faint, modifier = Modifier.padding(horizontal = 4.dp))
                    HawkButton("다시 시도", onClick = { reload() }, kind = ButtonKind.WHITE)
                }
            } else if (loading) {
                Text("불러오는 중…", style = HawkType.caption, color = c.faint,
                    modifier = Modifier.background(c.bg).padding(horizontal = 16.dp, vertical = 8.dp))
            }
        }
    }
}
