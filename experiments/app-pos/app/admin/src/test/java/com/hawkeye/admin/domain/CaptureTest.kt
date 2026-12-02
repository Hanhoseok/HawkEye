package com.hawkeye.admin.domain

import com.hawkeye.admin.data.PublishTargetDto
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class CaptureTest {
    private val url = "srt://100.64.0.1:8890?streamid=publish:cam1:pubuser:PubSecret123"

    // --- 고정 설정 ---

    @Test fun profileIsTheProjectSetting() {
        assertEquals(1920, CaptureProfile.WIDTH)
        assertEquals(1080, CaptureProfile.HEIGHT)
        assertEquals(30, CaptureProfile.FPS)
        assertEquals(5_000_000, CaptureProfile.BITRATE_BPS)
        assertEquals(1f, CaptureProfile.KEYFRAME_SEC)
        assertEquals("video/avc", CaptureProfile.MIME)
        assertEquals("1080p · 30fps · 5Mbps", CaptureProfile.LABEL)
    }

    // --- 송출 주소 ---

    @Test fun parsesTheAddressLarixUsed() {
        assertEquals(
            PublishTarget("cam1", "100.64.0.1", 8890, "publish:cam1:pubuser:PubSecret123"),
            PublishTarget.parse("cam1", url),
        )
    }

    @Test fun streamIdIsOptionalAndOtherQueryPartsAreIgnored() {
        assertEquals(PublishTarget("cam1", "10.0.2.2", 8890, null), PublishTarget.parse("cam1", "srt://10.0.2.2:8890"))
        assertEquals(
            PublishTarget("cam1", "10.0.2.2", 8890, "publish:cam1"),
            PublishTarget.parse("cam1", " srt://10.0.2.2:8890?pkt_size=1316&streamid=publish:cam1 "),
        )
        assertEquals("publish:cam1:u:p w", PublishTarget.parse("cam1", "srt://h:1?streamid=publish:cam1:u:p%20w")!!.streamId)
    }

    @Test fun rejectsAddressesItCannotUse() {
        for (bad in listOf("", "srt://100.64.0.1", "srt://:8890", "rtsp://100.64.0.1:8554/cam1", "100.64.0.1:8890",
            "srt://100.64.0.1:0", "srt://100.64.0.1:99999", "srt://bad host:8890", "not a url")) {
            assertNull(bad, PublishTarget.parse("cam1", bad))
        }
        assertNull(PublishTarget.parse("", url))
    }

    @Test fun targetNeverPrintsTheAccount() {
        val text = PublishTarget.parse("cam1", url).toString()
        assertFalse(text, text.contains("PubSecret123") || text.contains("pubuser") || text.contains("100.64"))
        assertFalse(PublishTargetDto("cam1", url).toString().contains("PubSecret123"))
    }

    @Test fun usableTargetsDropBrokenAndRepeatedCameras() {
        val got = usableTargets(listOf(
            PublishTargetDto("cam1", url), PublishTargetDto("cam2", "rtsp://x"), PublishTargetDto("cam1", "srt://other:1"),
            PublishTargetDto("cam3", "srt://100.64.0.1:8890?streamid=publish:cam3:u:p"),
        ))
        assertEquals(listOf("cam1", "cam3"), got.map { it.cameraId })
        assertEquals("100.64.0.1", got[0].host)
    }

    // --- 상태 ---

    @Test fun capturingMeansTheServiceIsBusy() {
        assertFalse(CaptureState.Idle.capturing)
        assertFalse(CaptureState.Failed("x").capturing)
        assertTrue(CaptureState.Starting.capturing)
        assertTrue(CaptureState.Live(0).capturing)
        assertTrue(CaptureState.Reconnecting(1, 2, "끊김").capturing)
    }

    @Test fun onlyLandscapeIsStreamed() {
        assertEquals(1, landscapeRotation(1))     // Surface.ROTATION_90
        assertEquals(3, landscapeRotation(3))     // Surface.ROTATION_270
        assertNull(landscapeRotation(0))
        assertNull(landscapeRotation(2))
    }

    // --- 오류 문구 ---

    @Test fun scrubRemovesAccountFromLibraryMessages() {
        val s = scrubReason("connect srt://pubuser:PubSecret123@100.64.0.1:8890?streamid=publish:cam1:pubuser:PubSecret123&x=1 failed")
        for (word in listOf("PubSecret123", "pubuser")) assertFalse(s, s.contains(word))
        assertTrue(s, s.contains("failed"))
        val bare = scrubReason("stream publish:cam1:pubuser:PubSecret123 rejected")
        assertFalse(bare, bare.contains("PubSecret123") || bare.contains("pubuser"))
        assertTrue(bare, bare.contains("rejected"))
    }

    @Test fun scrubKeepsMessagesShortAndNeverEmpty() {
        assertEquals("알 수 없는 오류", scrubReason(null))
        assertEquals("알 수 없는 오류", scrubReason("  "))
        assertTrue(scrubReason("x".repeat(500)).length <= 121)
        assertEquals("Connection refused", scrubReason("Connection refused"))
    }

    @Test fun dropReasonIsKoreanForKnownSrtMessages() {
        assertEquals("서버와 연결이 끊겼어요", dropReason(null))
        assertEquals("서버와 연결이 끊겼어요", dropReason("Connection was broken"))
        assertEquals("서버에 연결하지 못했어요", dropReason("Connection setup failure: connection timed out"))
        assertEquals("서버가 연결을 거절했어요", dropReason("Connection setup failure: connection rejected"))
    }

    @Test fun dropReasonKeepsUnknownMessagesWithoutAccount() {
        val s = dropReason("write failed for srt://host:8890?streamid=publish:cam1:pubuser:PubSecret123")
        assertFalse(s, s.contains("PubSecret123") || s.contains("pubuser"))
        assertTrue(s, s.contains("write failed"))
    }

    @Test fun keepsFailingOnlyAfterRepeatedFailuresInARow() {
        assertFalse(CaptureText.keepsFailing(CaptureState.Reconnecting(attempt = 2, waitSec = 3, reason = "x")))
        assertTrue(CaptureText.keepsFailing(CaptureState.Reconnecting(attempt = 3, waitSec = 0, reason = "x")))
        assertFalse(CaptureText.keepsFailing(CaptureState.Live(sinceMs = 0)))
        assertFalse(CaptureText.keepsFailing(CaptureState.Starting))
    }

    @Test fun loadErrorsSayWhatToFix() {
        assertEquals("서버가 촬영 송출을 지원하지 않아요. 서버를 최신으로 올려 주세요.", publishLoadError(404, null))
        assertEquals("서버에 API 키가 있어야 송출 주소를 받을 수 있어요.", publishLoadError(503, "publish_unavailable"))
        assertEquals("API 키가 맞지 않아요. 설정에서 확인해 주세요.", publishLoadError(401, null))
        assertEquals("서버 오류로 송출 주소를 받지 못했어요 (HTTP 500).", publishLoadError(500, null))
        assertEquals("서버에 연결하지 못했어요.", publishLoadError(null, null))
    }

    // --- 재접속 ---

    @Test fun backoffGrowsWhileTheStreamKeepsDroppingRightAway() {
        val b = CaptureBackoff()
        assertEquals(listOf(1_000L, 2_000L, 4_000L, 8_000L, 16_000L, 30_000L, 30_000L), List(7) { b.nextDelayMs(liveForMs = 0) })
        assertEquals(30_000L, b.nextDelayMs(liveForMs = 9_999))      // 붙자마자 끊김: 되돌리지 않는다
    }

    @Test fun backoffStartsOverAfterAStableStream() {
        val b = CaptureBackoff()
        repeat(4) { b.nextDelayMs(0) }
        assertEquals(1_000L, b.nextDelayMs(liveForMs = 10_000))
        assertEquals(2_000L, b.nextDelayMs(liveForMs = 0))
    }

    // --- 같은 카메라 겹침 ---

    @Test fun startIsBlockedWhileAnotherPhoneStreamsThatCamera() {
        assertFalse(CaptureRules.canStart(serverSaysStreaming = true, ownStopAgoMs = null))
        assertTrue(CaptureRules.canStart(serverSaysStreaming = false, ownStopAgoMs = null))
        assertTrue(CaptureRules.canStart(serverSaysStreaming = null, ownStopAgoMs = null))   // 모르면 막지 않는다 (서버가 거절한다)
    }

    @Test fun myOwnJustStoppedStreamDoesNotBlockRestart() {
        // 서버의 '송출 중' 은 마지막 녹화가 몇 초 안이면 true — 방금 멈춘 내 송출 때문일 수 있다
        assertTrue(CaptureRules.canStart(serverSaysStreaming = true, ownStopAgoMs = 14_999))
        assertFalse(CaptureRules.canStart(serverSaysStreaming = true, ownStopAgoMs = 15_000))
    }

    @Test fun displacedOnlyWhenOutForOverAMinuteAndServerStillReceives() {
        assertFalse(CaptureRules.displaced(notLiveForMs = 59_000, serverSaysStreaming = true))
        assertTrue(CaptureRules.displaced(notLiveForMs = 61_000, serverSaysStreaming = true))
        assertFalse(CaptureRules.displaced(notLiveForMs = 61_000, serverSaysStreaming = null))
        assertFalse(CaptureRules.displaced(notLiveForMs = 61_000, serverSaysStreaming = false))
    }

    // --- 어느 서버에 묻는가 ---

    @Test fun whileCapturingAsksTheServerThatGaveTheAddressEvenAfterSettingsChange() {
        var settings = "A"
        val server = CaptureServer { settings }
        server.onLoaded("A")
        server.onStart()
        settings = "B"                                  // 송출 중에 설정에서 서버 주소를 바꿈
        assertEquals("A", server.toAsk(capturing = true))
        server.onLoaded("B")                            // 화면이 다시 만들어져 새 서버에서 주소를 받음
        assertEquals("A", server.toAsk(capturing = true))
        assertEquals("B", server.toAsk(capturing = false))   // 송출이 끝나면 화면의 주소를 준 서버
        server.onStart()
        assertEquals("B", server.toAsk(capturing = true))    // 다음 시작부터 새 서버
    }

    @Test fun beforeAnyAddressIsLoadedAsksTheServerInSettings() {
        var settings = "A"
        val server = CaptureServer { settings }
        assertEquals("A", server.toAsk(capturing = false))
        settings = "B"
        assertEquals("B", server.toAsk(capturing = false))
        server.onStart()                                // 주소를 받은 적 없이 시작하면 그때의 설정
        settings = "C"
        assertEquals("B", server.toAsk(capturing = true))
    }

    // --- 확대 ---

    @Test fun zoomLabelReadsLikeACameraApp() {
        assertEquals("1x", CaptureZoom.label(1f))
        assertEquals("1x", CaptureZoom.label(1.04f))
        assertEquals("1.4x", CaptureZoom.label(1.44f))
        assertEquals("2x", CaptureZoom.label(1.96f))
        assertEquals("0.6x", CaptureZoom.label(0.6f))
        assertEquals("10x", CaptureZoom.label(10f))
    }

    @Test fun tappingTheZoomLabelGoesToTwiceOrBackToNormal() {
        assertEquals(2f, CaptureZoom.onTap(1f, min = 1f, max = 8f))
        assertEquals(1f, CaptureZoom.onTap(2f, min = 1f, max = 8f))
        assertEquals(1f, CaptureZoom.onTap(3.7f, min = 1f, max = 8f))
        assertEquals(1f, CaptureZoom.onTap(0.6f, min = 0.6f, max = 8f))     // 넓게 잡아 둔 것도 기본 화각으로
        assertEquals(1.5f, CaptureZoom.onTap(1f, min = 1f, max = 1.5f))     // 기기 한도까지만
    }

    @Test fun zoomIsOfferedOnlyWhenTheCameraCanZoom() {
        assertFalse(CaptureZoom.available(1f, 1f))
        assertTrue(CaptureZoom.available(1f, 4f))
        assertTrue(CaptureZoom.available(0.6f, 1f))
    }

    // --- 서버 수신 확인 ---

    @Test fun serverReceiveIsShownOnlyWhileLiveAndKnown() {
        assertEquals(ServerReceive.Hidden, serverReceive(CaptureState.Idle, true, nowMs = 100_000))
        assertEquals(ServerReceive.Hidden, serverReceive(CaptureState.Reconnecting(1, 1, "x"), true, 100_000))
        assertEquals(ServerReceive.Hidden, serverReceive(CaptureState.Live(0), null, 100_000))      // 녹화 꺼진 서버
        assertEquals(ServerReceive.Confirmed, serverReceive(CaptureState.Live(0), true, 100_000))
        assertEquals(ServerReceive.Hidden, serverReceive(CaptureState.Live(90_000), false, 100_000)) // 아직 15초 전
        assertEquals(ServerReceive.NotYet, serverReceive(CaptureState.Live(84_000), false, 100_000))
    }

    // --- 화면 문구 ---

    @Test fun elapsedReadsLikeAClock() {
        assertEquals("0:00", CaptureText.elapsed(0))
        assertEquals("0:59", CaptureText.elapsed(59_999))
        assertEquals("12:34", CaptureText.elapsed(754_000))
        assertEquals("1:02:03", CaptureText.elapsed(3_723_000))
        assertEquals("0:00", CaptureText.elapsed(-5))
    }

    @Test fun statusLineForEachState() {
        assertEquals("", CaptureText.status(CaptureState.Idle, nowMs = 0))
        assertEquals("연결하는 중", CaptureText.status(CaptureState.Starting, 0))
        assertEquals("송출 중 · 12:34", CaptureText.status(CaptureState.Live(1_000), 755_000))
        assertEquals("끊겼어요 · 4초 뒤 다시 연결해요", CaptureText.status(CaptureState.Reconnecting(2, 4, "Connection refused"), 0))
        assertEquals("다시 연결하는 중", CaptureText.status(CaptureState.Reconnecting(2, 0, "Connection refused"), 0))
        assertEquals("다른 폰이 이 카메라로 송출 중이라 멈췄어요", CaptureText.status(CaptureState.Failed("다른 폰이 이 카메라로 송출 중이라 멈췄어요"), 0))
    }

    @Test fun notificationTitleNamesTheCameraWithoutTheAddress() {
        assertEquals("cam1 전체 송출 중", CaptureText.notificationTitle("cam1"))
        assertEquals("cam3 송출 중", CaptureText.notificationTitle("cam3"))
    }
}
