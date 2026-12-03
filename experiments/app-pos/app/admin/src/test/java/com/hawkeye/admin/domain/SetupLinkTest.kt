package com.hawkeye.admin.domain

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class SetupLinkTest {
    /** 경보 서버와 같은 기기, 포트만 8780 */
    @Test fun sameHostOtherPort() {
        assertEquals("http://100.118.214.101:8780/", SetupLink.url("http://100.118.214.101:8000"))
        assertEquals("http://10.0.2.2:8780/", SetupLink.url("http://10.0.2.2:8000/"))
        assertEquals("http://192.168.0.10:8780/", SetupLink.url(" http://192.168.0.10:8000/api "))
    }

    /** 포트가 없는 주소 · https 주소도 기기만 읽어 http 로 */
    @Test fun noPortAndHttps() {
        assertEquals("http://server.local:8780/", SetupLink.url("http://server.local"))
        assertEquals("http://server.local:8780/", SetupLink.url("https://Server.Local:8443"))
        assertEquals("http://server.local:9000/", SetupLink.url("http://server.local:8000", port = 9000))
    }

    /** 처음 설정 화면의 "http://" 처럼 기기가 없는 주소는 null (화면이 안내를 띄운다) */
    @Test fun unreadableAddress() {
        assertNull(SetupLink.url(""))
        assertNull(SetupLink.url("http://"))
        assertNull(SetupLink.url("100.118.214.101:8000"))
        assertNull(SetupLink.url("rtsp://100.118.214.101:8554/cam1"))
        assertNull(SetupLink.url("http://exa mple:8000"))
    }

    /** 세팅 화면 안에서는 같은 기기 · 같은 포트로만 간다 */
    @Test fun staysOnSetupSite() {
        val setup = "http://100.118.214.101:8780/"
        assertTrue(SetupLink.sameSite("http://100.118.214.101:8780/frame/empty/angle1.jpg", setup))
        assertTrue(SetupLink.sameSite("http://100.118.214.101:8780", setup))
        assertFalse(SetupLink.sameSite("http://100.118.214.101:8000/", setup))      // 경보 서버 (다른 포트)
        assertFalse(SetupLink.sameSite("http://example.com:8780/", setup))
        assertFalse(SetupLink.sameSite("intent://scan", setup))
        assertFalse(SetupLink.sameSite("", setup))
    }
}
