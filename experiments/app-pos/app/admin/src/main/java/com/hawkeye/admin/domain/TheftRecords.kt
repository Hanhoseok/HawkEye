package com.hawkeye.admin.domain

import com.hawkeye.admin.data.CaseSummary
import com.hawkeye.admin.data.ClipInfo
import java.time.OffsetDateTime
import java.time.ZoneId
import java.time.format.DateTimeFormatter

/**
 * 절도 기록 — 사건을 '확인 및 기록'으로 처리한 것 (서버 resolution = theft_recorded, 상태는 resolved).
 * 경보 화면 아래에 따로 모아 보여 주고, 거기서 클립을 폰에 내려받는다.
 */
object TheftRecords {
    const val RESOLUTION = "theft_recorded"

    fun isTheft(c: CaseSummary): Boolean = c.state == "resolved" && c.resolution == RESOLUTION

    /** 절도 기록만, 최신순. */
    fun records(all: List<CaseSummary>): List<CaseSummary> = all.filter(::isTheft).sortedByDescending { it.updatedAt }

    /** 경보 목록에 보일 것 — 절도 기록은 아래 목록에 따로 있으니 뺀다 (같은 화면에 두 번 나오지 않게). */
    fun alerts(all: List<CaseSummary>): List<CaseSummary> = all.filterNot(::isTheft)

    /** 목록 한 줄의 설명: "미결제 1 · 칸타타 1개" / "미결제 2". 개수가 먼저 — 좁은 화면에서 뒤가 잘려도 남게. */
    fun line(c: CaseSummary): String =
        listOfNotNull("미결제 ${c.unpaid}", Products.line(c.kinds)).joinToString(" · ")

    /** 받을 수 있는 클립 (그 시간에 녹화가 없거나 녹화 서버에 닿지 않는 카메라는 뺀다). */
    fun downloadable(clips: List<ClipInfo>): List<ClipInfo> =
        clips.filter { it.status != "no_recording" && it.status != "unavailable" }

    private val stamp = DateTimeFormatter.ofPattern("yyyyMMdd-HHmmss")

    /**
     * 폰에 저장할 파일 이름: HawkEye_case12_cam1_20261204-193005.mp4 (경보 시각, 폰 시간대).
     * 영문 · 숫자만 쓴다 (다른 기기로 옮겨도 깨지지 않게). 시각을 못 읽으면 시각 없이.
     */
    fun fileName(caseId: Int, cameraId: String, anchorIso: String?, zone: ZoneId = ZoneId.systemDefault()): String {
        val cam = cameraId.map { if (it.isLetterOrDigit() && it.code < 128 || it == '-') it else '_' }.joinToString("").ifEmpty { "cam" }
        val at = anchorIso?.let { runCatching { OffsetDateTime.parse(it).atZoneSameInstant(zone).format(stamp) }.getOrNull() }
        return listOfNotNull("HawkEye", "case$caseId", cam, at).joinToString("_") + ".mp4"
    }

    /** 내려받기 결과 한 줄. where = 저장한 곳 (예: "갤러리 > HawkEye"), reason = 실패한 까닭 (있으면 하나만). */
    fun resultMessage(saved: Int, failed: Int, where: String, reason: String? = null): String {
        val why = reason?.let { " ($it)" } ?: ""
        return when {
            saved == 0 && failed == 0 -> "받을 영상이 없어요"
            failed == 0 -> "영상 ${saved}개를 저장했어요 ($where)"
            saved == 0 -> "저장하지 못했어요$why"
            else -> "${saved}개 저장, ${failed}개는 받지 못했어요$why ($where)"
        }
    }

    /**
     * 다시 확인할 절도 기록: 로컬에는 절도 기록인데 서버 절도 목록에 없는 것 (다른 폰에서 정상 결제로 바꿨을 수 있다).
     * 서버 목록을 끝까지 못 받았으면(complete = false) 없다고 단정하지 않는다.
     */
    fun stale(local: List<CaseSummary>, server: List<CaseSummary>, complete: Boolean): List<Int> {
        if (!complete) return emptyList()
        val ids = server.mapTo(HashSet()) { it.id }
        return local.filter { isTheft(it) && it.id !in ids }.map { it.id }
    }
}
