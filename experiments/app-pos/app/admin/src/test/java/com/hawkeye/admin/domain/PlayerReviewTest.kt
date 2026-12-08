package com.hawkeye.admin.domain

import com.hawkeye.admin.data.CaseSummary
import com.hawkeye.admin.data.Item
import com.hawkeye.admin.data.Kind
import com.hawkeye.admin.data.RecordingSpan
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.time.Instant

class SeekTest {
    @Test fun doubleTapSideDecidesDirection() {
        assertEquals(-5_000L, Seek.doubleTapDelta(10f, 1000f))
        assertEquals(-5_000L, Seek.doubleTapDelta(499f, 1000f))
        assertEquals(5_000L, Seek.doubleTapDelta(500f, 1000f))
        assertEquals(5_000L, Seek.doubleTapDelta(990f, 1000f))
    }

    @Test fun seekStaysInsideTheVideo() {
        assertEquals(0L, Seek.by(3_000, -5_000, 60_000))
        assertEquals(60_000L, Seek.by(58_000, 5_000, 60_000))
        assertEquals(25_000L, Seek.by(20_000, 5_000, 60_000))
        // 길이를 아직 모르면(음수) 끝을 막지 않는다
        assertEquals(25_000L, Seek.by(20_000, 5_000, -1))
    }

    @Test fun barFractionAndBack() {
        assertEquals(0.25f, Seek.fraction(15_000, 60_000), 1e-6f)
        assertEquals(0f, Seek.fraction(15_000, 0), 0f)
        assertEquals(1f, Seek.fraction(90_000, 60_000), 0f)
        assertEquals(30_000L, Seek.atFraction(0.5f, 60_000))
        assertEquals(60_000L, Seek.atFraction(1.7f, 60_000))
        assertEquals(0L, Seek.atFraction(0.5f, 0))
    }

    @Test fun clockText() {
        assertEquals("0:07", Seek.clock(7_900))
        assertEquals("12:05", Seek.clock(725_000))
        assertEquals("1:02:03", Seek.clock(3_723_000))
        assertEquals("0:00", Seek.clock(-5))
    }
}

class RecordingPiecesTest {
    private fun t(s: String) = Instant.parse(s)
    private fun span(start: String, sec: Double) = RecordingSpan(start, sec)

    @Test fun filesTenMinutesApartJoinIntoOneRun() {
        // 중계기는 10분마다 파일을 나눈다. 사이 틈이 2초 이하면 한 녹화다.
        val runs = RecordingPieces.runs(listOf(
            span("2026-12-03T10:19:12.500Z", 300.0),
            span("2026-12-03T10:09:12Z", 600.0),
        ))
        assertEquals(listOf(RecordingPieces.Run(t("2026-12-03T10:09:12Z"), t("2026-12-03T10:24:12.500Z"))), runs)
    }

    @Test fun aRealGapStartsANewRun() {
        val runs = RecordingPieces.runs(listOf(span("2026-12-03T10:00:00Z", 60.0), span("2026-12-03T10:01:05Z", 60.0)))
        assertEquals(2, runs.size)
    }

    @Test fun runIsCutOnTheWallClockTenMinuteGrid() {
        val pieces = RecordingPieces.pieces(listOf(span("2026-12-03T10:09:12Z", 900.0)))   // 10:09:12 ~ 10:24:12
        assertEquals(listOf(
            RecordingPieces.Piece(t("2026-12-03T10:09:12Z"), t("2026-12-03T10:10:00Z")),
            RecordingPieces.Piece(t("2026-12-03T10:10:00Z"), t("2026-12-03T10:20:00Z")),
            RecordingPieces.Piece(t("2026-12-03T10:20:00Z"), t("2026-12-03T10:24:12Z")),
        ), pieces)
        assertEquals(listOf(48, 600, 252), pieces.map { it.seconds })
    }

    @Test fun piecesNeverSpanAGap() {
        val pieces = RecordingPieces.pieces(listOf(span("2026-12-03T10:01:00Z", 120.0), span("2026-12-03T10:05:00Z", 120.0)))
        assertEquals(listOf(
            RecordingPieces.Piece(t("2026-12-03T10:01:00Z"), t("2026-12-03T10:03:00Z")),
            RecordingPieces.Piece(t("2026-12-03T10:05:00Z"), t("2026-12-03T10:07:00Z")),
        ), pieces)
        assertNull(RecordingPieces.nextInRun(pieces, 0))      // 틈을 건너 자동으로 넘어가지 않는다
    }

    @Test fun pieceAtATime() {
        val pieces = RecordingPieces.pieces(listOf(span("2026-12-03T10:09:12Z", 900.0), span("2026-12-03T11:00:00Z", 60.0)))
        assertEquals(1, RecordingPieces.indexAt(pieces, t("2026-12-03T10:13:50Z")))
        assertEquals(230_000L, RecordingPieces.offsetMs(pieces[1], t("2026-12-03T10:13:50Z")))
        assertEquals(2, RecordingPieces.indexAt(pieces, t("2026-12-03T10:20:00Z")))      // 경계는 뒤 조각
        // 녹화가 없는 시각: 그 뒤 가장 가까운 조각의 처음부터, 뒤에도 없으면 마지막 조각
        assertEquals(3, RecordingPieces.indexAt(pieces, t("2026-12-03T10:40:00Z")))
        assertEquals(0L, RecordingPieces.offsetMs(pieces[3], t("2026-12-03T10:40:00Z")))
        assertEquals(3, RecordingPieces.indexAt(pieces, t("2026-12-03T12:00:00Z")))
        assertEquals(0, RecordingPieces.indexAt(pieces, t("2026-12-03T09:00:00Z")))
        assertNull(RecordingPieces.indexAt(emptyList(), t("2026-12-03T09:00:00Z")))
    }

    @Test fun nextPieceContinuesInsideTheRun() {
        val pieces = RecordingPieces.pieces(listOf(span("2026-12-03T10:09:12Z", 900.0)))
        assertEquals(1, RecordingPieces.nextInRun(pieces, 0))
        assertEquals(2, RecordingPieces.nextInRun(pieces, 1))
        assertNull(RecordingPieces.nextInRun(pieces, 2))
        assertNull(RecordingPieces.nextInRun(pieces, -1))
        val runs = RecordingPieces.runs(listOf(span("2026-12-03T10:09:12Z", 900.0)))
        assertEquals(runs[0], RecordingPieces.runOf(runs, pieces[1]))
    }

    @Test fun withoutTheListAskForTenMinutesFromThatTime() {
        // 녹화 목록 조회가 실패해도 사건 상세에서 넘어온 시각의 영상은 요청한다
        val p = RecordingPieces.direct(t("2026-12-03T10:13:32Z"))
        assert(p.start == t("2026-12-03T10:13:32Z") && p.seconds == 600)
        assertEquals(60_000L, RecordingPieces.offsetMs(p, t("2026-12-03T10:14:32Z")))
        assertNull(RecordingPieces.nextInRun(emptyList(), -1))
    }

    @Test fun brokenSpansAreSkipped() {
        assertTrue(RecordingPieces.pieces(listOf(span("어제", 60.0), span("2026-12-03T10:00:00Z", 0.0))).isEmpty())
    }
}

class ProductsTest {
    private fun case(taken: Int, paid: Int, kinds: List<Kind>?, items: List<Item>? = null) = CaseSummary(
        id = 1, runId = "r", cameraId = "cam1", personId = 1, level = "HIGH_RISK", state = "active",
        taken = taken, paid = paid, unpaid = taken - paid, items = items, kinds = kinds,
        updatedAt = "2026-12-03T10:14:00Z", createdAt = "2026-12-03T10:14:00Z",
    )

    @Test fun namesAreShownInKorean() {
        assertEquals("칸타타", Products.label("cantata"))
        assertEquals("종류 모름", Products.label("?"))
        assertEquals("newdrink", Products.label("newdrink"))       // 표에 없는 이름은 받은 그대로
    }

    @Test fun lineListsKnownKindsFirstAndDropsZero() {
        val kinds = listOf(Kind("?", 1), Kind("cantata", 2), Kind("applecider", 0))
        assertEquals("칸타타 2개, 종류 모름 1개", Products.line(kinds))
        assertEquals(3, Products.total(kinds))
        assertNull(Products.line(null))
        assertNull(Products.line(listOf(Kind("cantata", 0))))
    }

    @Test fun titleSaysUnpaidOnlyWhenEverythingIsUnpaid() {
        assertEquals("결제하지 않은 물품", Products.title(case(2, 0, listOf(Kind("cantata", 2)))))
        assertEquals("가져간 물품 · 이 중 1개 미결제", Products.title(case(2, 1, listOf(Kind("cantata", 2)))))
        assertEquals("가져간 물품", Products.title(case(2, 2, listOf(Kind("cantata", 2)))))
    }

    @Test fun unpaidPhraseUsesKindsWhenAllUnpaid() {
        assertEquals("칸타타 1개를 결제하지 않았어요.", StatusSummaries.unpaidPhrase(case(1, 0, listOf(Kind("cantata", 1)))))
        // 일부만 미결제면 어느 종류가 미결제인지 모른다
        assertEquals("미결제 1개예요.", StatusSummaries.unpaidPhrase(case(2, 1, listOf(Kind("cantata", 2)))))
        assertEquals("미결제 2개예요.", StatusSummaries.unpaidPhrase(case(2, 0, null)))
        // 품목별 결제가 있으면 그쪽이 먼저
        assertEquals("과자 1을 결제하지 않았어요.",
            StatusSummaries.unpaidPhrase(case(1, 0, listOf(Kind("cantata", 1)), items = listOf(Item("과자", 1, 0)))))
        assertFalse(Products.allUnpaid(case(0, 0, null)))
    }
}

class ClipLabelTest {
    @Test fun windowComesFromTheServerTimes() {
        assertEquals("경보 30초 전부터 5초 뒤까지",
            ClipLabel.window("2026-12-03T10:13:30Z", "2026-12-03T10:14:05Z", "2026-12-03T10:14:00Z"))
        assertEquals("경보 20초 전부터 10초 뒤까지",
            ClipLabel.window("2026-12-03T10:13:40Z", "2026-12-03T10:14:10Z", "2026-12-03T10:14:00Z"))
        assertEquals("경보 앞뒤", ClipLabel.window("x", "y", "z"))
    }
}
