package com.hawkeye.admin.domain

import com.hawkeye.admin.data.CaseSummary
import com.hawkeye.admin.data.Kind

/** 경보에 실려 오는 물품 종류(상품 모델의 영문 이름)를 화면에 보일 이름으로. */
object Products {
    const val UNKNOWN = "?"
    private val names = mapOf("cantata" to "칸타타", "donggwaru" to "동과루", "applecider" to "애플사이다")

    /** 모르는 이름은 받은 그대로, 종류를 못 알아본 물건("?")은 '종류 모름'. */
    fun label(name: String): String = if (name == UNKNOWN || name.isBlank()) "종류 모름" else names[name] ?: name

    /** 개수가 있는 것만, 종류를 아는 것 먼저. */
    fun shown(kinds: List<Kind>?): List<Kind> =
        kinds.orEmpty().filter { it.count > 0 }.sortedBy { it.name == UNKNOWN || it.name.isBlank() }

    /** "칸타타 1개, 동과루 2개". 없으면 null. */
    fun line(kinds: List<Kind>?): String? =
        shown(kinds).takeIf { it.isNotEmpty() }?.joinToString(", ") { "${label(it.name)} ${it.count}개" }

    fun total(kinds: List<Kind>?): Int = shown(kinds).sumOf { it.count }

    /** 가진 물건이 전부 미결제인가 — 그럴 때만 '결제하지 않은 물품'이라고 말할 수 있다 (결제는 종류별로 모른다). */
    fun allUnpaid(c: CaseSummary): Boolean = total(c.kinds).let { it > 0 && c.unpaid >= it }

    /** 사건 상세 물품 칸의 제목. */
    fun title(c: CaseSummary): String = when {
        allUnpaid(c) -> "결제하지 않은 물품"
        c.unpaid > 0 -> "가져간 물품 · 이 중 ${c.unpaid}개 미결제"
        else -> "가져간 물품"
    }
}

/** 사건 클립이 경보 앞뒤 몇 초인지 — 서버가 준 구간에서 계산한다 (서버 설정이 바뀌어도 맞게). */
object ClipLabel {
    fun window(startIso: String, endIso: String, anchorIso: String): String {
        val start = DayBar.parse(startIso)
        val end = DayBar.parse(endIso)
        val anchor = DayBar.parse(anchorIso)
        if (start == null || end == null || anchor == null) return "경보 앞뒤"
        val before = Math.round((anchor.toEpochMilli() - start.toEpochMilli()) / 1000.0)
        val after = Math.round((end.toEpochMilli() - anchor.toEpochMilli()) / 1000.0)
        return when {
            before > 0 && after > 0 -> "경보 ${before}초 전부터 ${after}초 뒤까지"
            before > 0 -> "경보 ${before}초 전부터"
            after > 0 -> "경보부터 ${after}초 뒤까지"
            else -> "경보 앞뒤"
        }
    }
}
