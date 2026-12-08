package com.hawkeye.admin.domain

import com.hawkeye.admin.data.RecordingSpan
import java.time.Instant

/**
 * 지난 영상의 10분 조각. 서버가 준 녹화 구간을 '이어진 녹화'로 묶고, 벽시계 10분 눈금(…:00, :10, :20)으로 자른다.
 *
 * 틈(송출이 끊긴 시간)을 사이에 둔 구간은 한 조각에 넣지 않는다 — 그래야 '조각 시작 + 재생 위치 = 실제 시각' 이 조각 안에서 맞는다.
 * 그래서 이어진 녹화의 첫 조각과 마지막 조각은 10분보다 짧을 수 있다.
 */
object RecordingPieces {
    const val PIECE_SEC = 600L
    /** 녹화 파일이 10분마다 나뉘며 생기는 틈. 이보다 짧으면 이어진 녹화로 본다 (서버 live_status 와 같은 값). */
    const val JOIN_GAP_MS = 2_000L

    /** 이어진 녹화 하나. */
    data class Run(val start: Instant, val end: Instant)

    /** 한 번에 받아 재생하는 조각. [start, end) */
    data class Piece(val start: Instant, val end: Instant) {
        /** 서버에 요청할 길이(초, 올림). 1초보다 짧은 조각도 1초로 요청한다. */
        val seconds: Int get() = ((end.toEpochMilli() - start.toEpochMilli() + 999) / 1000).toInt().coerceIn(1, PIECE_SEC.toInt())

        fun contains(t: Instant): Boolean = !t.isBefore(start) && t.isBefore(end)
    }

    fun runs(spans: List<RecordingSpan>): List<Run> {
        val sorted = spans.mapNotNull { s ->
            val start = DayBar.parse(s.start) ?: return@mapNotNull null
            if (s.duration <= 0) null else Run(start, start.plusMillis((s.duration * 1000).toLong()))
        }.sortedBy { it.start }
        val out = mutableListOf<Run>()
        for (r in sorted) {
            val last = out.lastOrNull()
            if (last != null && r.start.toEpochMilli() - last.end.toEpochMilli() <= JOIN_GAP_MS) {
                out[out.lastIndex] = Run(last.start, maxOf(last.end, r.end))
            } else {
                out += r
            }
        }
        return out
    }

    /** 이어진 녹화 하나를 10분 눈금으로 자른다. */
    fun split(run: Run): List<Piece> {
        val out = mutableListOf<Piece>()
        var from = run.start
        while (from.isBefore(run.end)) {
            val grid = Instant.ofEpochSecond((from.epochSecond / PIECE_SEC + 1) * PIECE_SEC)
            val to = minOf(grid, run.end)
            out += Piece(from, to)
            from = to
        }
        return out
    }

    fun pieces(spans: List<RecordingSpan>): List<Piece> = runs(spans).flatMap(::split)

    /**
     * t 가 든 조각의 번호. 녹화가 없는 시각이면 그 뒤 가장 가까운 조각(그 시작부터 보게 된다), 뒤에도 없으면 마지막 조각.
     * 조각이 하나도 없으면 null.
     */
    fun indexAt(pieces: List<Piece>, t: Instant): Int? {
        if (pieces.isEmpty()) return null
        val hit = pieces.indexOfFirst { it.contains(t) }
        if (hit >= 0) return hit
        val next = pieces.indexOfFirst { !it.start.isBefore(t) }
        return if (next >= 0) next else pieces.lastIndex
    }

    /**
     * 녹화 목록을 못 받았을 때: 그 시각부터 10분을 그대로 요청하는 조각 (서버가 그 구간의 녹화를 직접 찾는다).
     * 목록이 없어 이어진 녹화 · 앞뒤 조각은 모른다.
     */
    fun direct(t: Instant): Piece = Piece(t, t.plusSeconds(PIECE_SEC))

    /** 그 조각에서 t 를 보려면 어디부터 재생하나 (ms). 조각 앞의 시각이면 처음부터. */
    fun offsetMs(piece: Piece, t: Instant): Long =
        (t.toEpochMilli() - piece.start.toEpochMilli()).coerceIn(0L, (piece.end.toEpochMilli() - piece.start.toEpochMilli()).coerceAtLeast(0L))

    /** 그 조각이 든 이어진 녹화 (타임라인의 범위). */
    fun runOf(runs: List<Run>, piece: Piece): Run? = runs.firstOrNull { !piece.start.isBefore(it.start) && !piece.end.isAfter(it.end) }

    /** 조각이 끝났을 때 이어서 볼 다음 조각 — 같은 이어진 녹화 안에서만 (틈을 건너뛰어 자동으로 넘어가지 않는다). */
    fun nextInRun(pieces: List<Piece>, index: Int): Int? =
        (index + 1).takeIf { index in pieces.indices && it <= pieces.lastIndex && pieces[it].start == pieces[index].end }
}
