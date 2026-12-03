package com.hawkeye.admin.domain

import java.net.URI

/**
 * 매장 세팅 화면의 주소. 세팅 화면은 앱이 아니라 서버의 세팅 서버가 주는 웹 화면이다
 * (`experiments/tracking/scripts/live_setup_serve.py`). 경보 서버와 같은 기기에서 돌고 포트만 다르다.
 * 세팅 서버는 http 만 받는다 — 경보 서버 주소가 https 여도 http 로 연다.
 */
object SetupLink {
    /** 세팅 서버의 기본 포트 (`live_setup_serve.py --port` 의 기본값). */
    const val PORT = 8780

    /** 경보 서버 주소 → 세팅 화면 주소. 주소에서 기기를 못 읽으면 null. */
    fun url(baseUrl: String, port: Int = PORT): String? {
        val host = site(baseUrl)?.first ?: return null
        return "http://$host:$port/"
    }

    /** 이 주소가 세팅 화면과 같은 기기 · 같은 포트인가. 세팅 화면 안에서 다른 곳으로 넘어가는 것을 막는 데 쓴다. */
    fun sameSite(url: String, setupUrl: String): Boolean {
        val a = site(url) ?: return false
        val b = site(setupUrl) ?: return false
        return a == b
    }

    /** (기기, 포트). http · https 주소만 읽는다. 포트가 없으면 80 · 443. */
    private fun site(url: String): Pair<String, Int>? {
        val uri = runCatching { URI(url.trim()) }.getOrNull() ?: return null
        val scheme = uri.scheme?.lowercase() ?: return null
        if (scheme != "http" && scheme != "https") return null
        val host = uri.host?.lowercase()?.takeIf { it.isNotBlank() } ?: return null
        val port = if (uri.port != -1) uri.port else if (scheme == "https") 443 else 80
        return host to port
    }
}
