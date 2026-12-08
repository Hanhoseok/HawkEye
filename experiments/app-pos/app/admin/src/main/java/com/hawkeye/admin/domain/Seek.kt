package com.hawkeye.admin.domain

/** 영상 조작부 계산: 두 번 눌러 5초 이동, 재생바 위치 ↔ 시각, 시간 표시. 화면과 떨어져 있어 시험한다. */
object Seek {
    const val STEP_MS = 5_000L

    /** 지금 위치에서 delta 만큼 옮긴 위치. 0 아래로 가지 않고, 길이를 알면 끝을 넘지 않는다 (길이를 모르면 0 이하). */
    fun by(positionMs: Long, deltaMs: Long, durationMs: Long): Long {
        val t = (positionMs + deltaMs).coerceAtLeast(0L)
        return if (durationMs > 0) t.coerceAtMost(durationMs) else t
    }

    /** 화면 왼쪽 절반을 두 번 누르면 -5초, 오른쪽 절반이면 +5초. */
    fun doubleTapDelta(x: Float, width: Float): Long = if (x < width / 2f) -STEP_MS else STEP_MS

    /** 재생바에서 손잡이가 놓일 자리 (0~1). 길이를 모르면 0. */
    fun fraction(positionMs: Long, durationMs: Long): Float =
        if (durationMs <= 0) 0f else (positionMs.toFloat() / durationMs).coerceIn(0f, 1f)

    /** 재생바의 그 자리(0~1)가 가리키는 위치. */
    fun atFraction(fraction: Float, durationMs: Long): Long =
        if (durationMs <= 0) 0L else (fraction.coerceIn(0f, 1f).toDouble() * durationMs).toLong()

    /** "0:07", "12:05", "1:02:03". */
    fun clock(ms: Long): String {
        val total = (ms.coerceAtLeast(0L)) / 1000
        val h = total / 3600
        val m = (total % 3600) / 60
        val s = total % 60
        return if (h > 0) "%d:%02d:%02d".format(h, m, s) else "%d:%02d".format(m, s)
    }
}
