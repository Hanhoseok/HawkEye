package com.hawkeye.admin.domain

import com.hawkeye.admin.data.CaseSummary
import com.hawkeye.admin.data.ClipInfo
import com.hawkeye.admin.data.Kind
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.time.ZoneId

class TheftRecordsTest {
    private fun case(id: Int, state: String = "resolved", resolution: String? = "theft_recorded", updated: String = "2026-12-04T10:00:0$id+00:00",
                     kinds: List<Kind>? = null, unpaid: Int = 1) =
        CaseSummary(id = id, runId = "r", cameraId = "cam1", personId = id, level = "HIGH_RISK", state = state,
            taken = unpaid, unpaid = unpaid, kinds = kinds, resolution = resolution, updatedAt = updated)

    @Test fun onlyRecordedTheftsAreRecords() {
        assertTrue(TheftRecords.isTheft(case(1)))
        assertFalse(TheftRecords.isTheft(case(1, resolution = "paid_confirmed")))
        assertFalse(TheftRecords.isTheft(case(1, resolution = "false_alarm")))
        assertFalse(TheftRecords.isTheft(case(1, state = "active", resolution = null)))
        // 더 높은 경보가 와서 다시 열린 사건은 기록이 아니다 (서버가 resolution 을 지운다 — 남아 있어도 미처리로 본다)
        assertFalse(TheftRecords.isTheft(case(1, state = "active")))
    }

    @Test fun recordsAndAlertsSplitTheList() {
        val all = listOf(case(1), case(2, state = "active", resolution = null), case(3), case(4, resolution = "paid_confirmed"))
        assertEquals(listOf(3, 1), TheftRecords.records(all).map { it.id })          // 최신순
        assertEquals(listOf(2, 4), TheftRecords.alerts(all).map { it.id })           // 절도 기록은 경보 목록에 두 번 나오지 않는다
    }

    @Test fun lineTellsWhatWasTaken() {
        assertEquals("미결제 1 · 칸타타 1개", TheftRecords.line(case(1, kinds = listOf(Kind("cantata", 1)))))
        assertEquals("미결제 2", TheftRecords.line(case(1, unpaid = 2)))
    }

    @Test fun onlyClipsWithRecordingAreDownloaded() {
        val clips = listOf(ClipInfo("cam1", "/a", status = "cached"), ClipInfo("cam2", "/b", status = "no_recording"),
            ClipInfo("cam3", "/c", status = "unavailable"), ClipInfo("cam4", "/d", status = "recorded"))
        assertEquals(listOf("cam1", "cam4"), TheftRecords.downloadable(clips).map { it.cameraId })
    }

    @Test fun fileNameIsPlainAndCarriesTheAlertTime() {
        val seoul = ZoneId.of("Asia/Seoul")
        assertEquals("HawkEye_case12_cam1_20261204-193005.mp4", TheftRecords.fileName(12, "cam1", "2026-12-04T10:30:05.250+00:00", seoul))
        assertEquals("HawkEye_case3_____cam_2.mp4", TheftRecords.fileName(3, "../ cam/2", null, seoul))
        assertEquals("HawkEye_case3___.mp4", TheftRecords.fileName(3, "매장", "언제", seoul))
    }

    @Test fun resultMessages() {
        assertEquals("영상 2개를 저장했어요 (갤러리 > HawkEye)", TheftRecords.resultMessage(2, 0, "갤러리 > HawkEye"))
        assertEquals("저장하지 못했어요 (녹화가 남아 있지 않아요)", TheftRecords.resultMessage(0, 2, "갤러리", "녹화가 남아 있지 않아요"))
        assertEquals("1개 저장, 1개는 받지 못했어요 (서버 오류) (갤러리)", TheftRecords.resultMessage(1, 1, "갤러리", "서버 오류"))
        assertEquals("받을 영상이 없어요", TheftRecords.resultMessage(0, 0, "갤러리"))
    }

    @Test fun staleRecordsAreRecheckedOnlyWhenTheServerListIsComplete() {
        val local = listOf(case(1), case(2), case(3, state = "active", resolution = null))
        assertEquals(listOf(2), TheftRecords.stale(local, listOf(case(1)), complete = true))
        assertEquals(emptyList<Int>(), TheftRecords.stale(local, listOf(case(1)), complete = false))
    }
}
