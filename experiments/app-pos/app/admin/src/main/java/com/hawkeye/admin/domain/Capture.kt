package com.hawkeye.admin.domain

import com.hawkeye.admin.data.PublishTargetDto
import java.net.URI
import java.net.URLDecoder
import kotlin.math.roundToInt

/**
 * 촬영 탭 송출 설정. 프로젝트에서 쓰는 값으로 고정한다 — 화면에서 바꾸지 않는다.
 * 추적 설정·구역이 가로 1920x1080 기준이고, Larix 로 보낼 때 쓰던 값과 같다 (relay/README.md).
 */
object CaptureProfile {
    const val WIDTH = 1920
    const val HEIGHT = 1080
    const val FPS = 30
    const val BITRATE_BPS = 5_000_000
    const val KEYFRAME_SEC = 1f
    const val MIME = "video/avc"

    /** 화면에 보이는 한 줄 (누를 수 없다). */
    const val LABEL = "1080p · 30fps · 5Mbps"
}

/** 영상을 보낼 곳. streamId 에 송출 계정이 들어 있어 화면·알림·로그에 찍지 않는다. */
data class PublishTarget(val cameraId: String, val host: String, val port: Int, val streamId: String?) {
    override fun toString(): String = "PublishTarget($cameraId)"

    companion object {
        /** srt://host:port?streamid=... 를 읽는다. 쓸 수 없는 주소면 null. streamid 는 없어도 된다 (계정 없는 개발용 중계). */
        fun parse(cameraId: String, url: String): PublishTarget? {
            if (cameraId.isBlank()) return null
            val uri = runCatching { URI(url.trim()) }.getOrNull() ?: return null
            if (!uri.scheme.equals("srt", ignoreCase = true)) return null
            val host = uri.host?.removeSurrounding("[", "]")?.takeIf { it.isNotBlank() } ?: return null
            if (uri.port !in 1..65535) return null
            val streamId = uri.rawQuery.orEmpty().split('&')
                .firstOrNull { it.startsWith("streamid=") }
                ?.substringAfter('=')
                ?.let { raw -> runCatching { URLDecoder.decode(raw.replace("+", "%2B"), "UTF-8") }.getOrDefault(raw) }
                ?.takeIf { it.isNotBlank() }
            return PublishTarget(cameraId, host, uri.port, streamId)
        }
    }
}

/** 서버가 준 목록에서 보낼 수 있는 것만. 읽을 수 없는 주소와 두 번 나온 카메라(뒤의 것)는 뺀다. */
fun usableTargets(dtos: List<PublishTargetDto>): List<PublishTarget> =
    dtos.mapNotNull { PublishTarget.parse(it.cameraId, it.url) }.distinctBy { it.cameraId }

sealed interface CaptureState {
    data object Idle : CaptureState
    data object Starting : CaptureState

    /** sinceMs: 서버에 붙은 시각 (폰 시계). */
    data class Live(val sinceMs: Long) : CaptureState
    /** waitSec: 다시 붙기까지 남은 초 (0 = 지금 붙는 중). reason: 끊긴 까닭 (계정을 지운 문구). */
    data class Reconnecting(val attempt: Int, val waitSec: Int, val reason: String) : CaptureState
    data class Failed(val reason: String) : CaptureState

    /** 송출 서비스가 일하는 중인가 (끊겨서 다시 붙는 중 포함). */
    val capturing: Boolean get() = this is Starting || this is Live || this is Reconnecting
}

/** 화면 방향(Surface.ROTATION_*)이 가로면 그 값, 세로면 null. 가로로 눕혔을 때만 송출한다. */
fun landscapeRotation(displayRotation: Int): Int? = displayRotation.takeIf { it == 1 || it == 3 }

/**
 * 화면에 보일 오류 문구. 라이브러리 예외 문구에 주소가 섞여 올 수 있어 송출 계정이 든 부분을 지운다:
 * streamid=…, //계정@, publish:<카메라>:<계정>:<비밀번호>.
 */
fun scrubReason(text: String?): String {
    val cleaned = text.orEmpty()
        .replace(Regex("streamid=[^\\s&]*"), "streamid=…")
        .replace(Regex("//[^/@\\s]+@"), "//")
        .replace(Regex("(publish:[^:\\s&]+):[^\\s&]*"), "$1")
        .trim()
    if (cleaned.isEmpty()) return "알 수 없는 오류"
    return if (cleaned.length > 120) cleaned.take(120) + "…" else cleaned
}

/** 송출이 끊긴 까닭. 자주 보는 SRT 문구는 한국어로, 나머지는 계정을 지운 원문으로. */
fun dropReason(message: String?): String {
    val m = message.orEmpty()
    return when {
        m.isBlank() || m.contains("Connection was broken", ignoreCase = true) -> "서버와 연결이 끊겼어요"
        m.contains("rejected", ignoreCase = true) -> "서버가 연결을 거절했어요"
        m.contains("Connection setup failure", ignoreCase = true) || m.contains("timed out", ignoreCase = true) -> "서버에 연결하지 못했어요"
        else -> scrubReason(m)
    }
}

/** 송출 주소를 받지 못했을 때의 안내. code = HTTP 상태 (연결 자체가 안 됐으면 null), reason = 서버 detail 앞의 코드. */
fun publishLoadError(code: Int?, reason: String?): String = when {
    code == null -> "서버에 연결하지 못했어요."
    code == 404 -> "서버가 촬영 송출을 지원하지 않아요. 서버를 최신으로 올려 주세요."
    code == 401 -> "API 키가 맞지 않아요. 설정에서 확인해 주세요."
    code == 503 && reason == "publish_unavailable" -> "서버에 API 키가 있어야 송출 주소를 받을 수 있어요."
    else -> "서버 오류로 송출 주소를 받지 못했어요 (HTTP $code)."
}

/**
 * 재접속 대기 시간. 송출이 stableMs 넘게 이어진 뒤 끊겼을 때만 처음(1초)으로 되돌린다 —
 * 붙자마자 끊기는 경우(계정 틀림, 다른 폰이 송출 중)에 1초 간격으로 계속 두드리지 않게.
 */
class CaptureBackoff(private val backoff: Backoff = Backoff(), private val stableMs: Long = 10_000) {
    /** liveForMs: 방금 끊긴 송출이 이어진 시간 (한 번도 못 붙었으면 0). */
    fun nextDelayMs(liveForMs: Long): Long {
        if (liveForMs >= stableMs) backoff.reset()
        return backoff.next()
    }
}

/**
 * 같은 카메라에 두 폰이 보낼 때의 규칙: 먼저 송출한 폰이 이긴다 (MediaMTX overridePublisher: no 가 뒤에 온 쪽을 거절).
 * serverSaysStreaming = 서버 /api/config 의 live.streaming. 녹화가 꺼진 서버나 못 물어봤을 때는 null.
 */
object CaptureRules {
    /** 서버의 '송출 중' 은 마지막 녹화가 몇 초 안이면 true 라, 내가 방금 멈춘 송출도 잠깐 그렇게 보인다. */
    const val OWN_STOP_GRACE_MS = 15_000L

    /** 다시 붙지 못한 채 이만큼 지났는데 서버가 계속 받고 있으면 다른 폰이 자리를 차지한 것이다. */
    const val DISPLACED_AFTER_MS = 60_000L

    /** ownStopAgoMs: 이 폰이 그 카메라 송출을 멈춘 지 얼마나 됐나 (멈춘 적 없으면 null). */
    fun canStart(serverSaysStreaming: Boolean?, ownStopAgoMs: Long?): Boolean =
        serverSaysStreaming != true || (ownStopAgoMs != null && ownStopAgoMs < OWN_STOP_GRACE_MS)

    fun displaced(notLiveForMs: Long, serverSaysStreaming: Boolean?): Boolean =
        notLiveForMs > DISPLACED_AFTER_MS && serverSaysStreaming == true
}

/**
 * '그 카메라를 받고 있는가' 를 어느 서버에 물을지 정한다 (T = 그 서버에 묻는 클라이언트).
 *
 * 송출 주소를 준 서버에 물어야 한다. 송출 중에 설정에서 서버 주소를 바꿔도 송출은 그대로 가므로,
 * 수신 확인과 자리 빼앗김 판단도 그 송출이 끝날 때까지는 주소를 준 서버에 묻는다. 바꾼 설정은 주소를 다시 받을 때부터 쓴다.
 */
class CaptureServer<T>(private val current: () -> T) {
    private var loaded: T? = null
    private var session: T? = null

    /** 화면에 보이는 송출 주소를 [server] 에서 받았다. */
    fun onLoaded(server: T) {
        loaded = server
    }

    /** 송출을 시작한다: 지금 화면의 주소를 준 서버를 이 송출의 서버로 붙잡는다. */
    fun onStart() {
        session = loaded ?: current()
    }

    /** capturing = 지금 송출 중인가 (연결·재접속 포함). 아니면 화면의 주소를 준 서버, 아직 받은 적이 없으면 지금 설정의 서버. */
    fun toAsk(capturing: Boolean): T = (if (capturing) session else null) ?: loaded ?: current()
}

/** 확대 배율 (1 = 기본 화각). 미리보기를 두 손가락으로 벌리거나 배율 표시를 눌러 바꾼다. 보내는 영상도 같이 바뀐다. */
object CaptureZoom {
    /** 배율 표시를 눌렀을 때 기본 화각에서 가는 배율. */
    const val STEP = 2f

    /** 1.0 → "1x", 1.44 → "1.4x", 0.6 → "0.6x". */
    fun label(ratio: Float): String {
        val tenths = (ratio * 10).roundToInt()
        return if (tenths % 10 == 0) "${tenths / 10}x" else "${tenths / 10}.${tenths % 10}x"
    }

    /** 기본 화각이 아닌가 (표시가 "1x" 가 아닌가). */
    fun changed(ratio: Float): Boolean = (ratio * 10).roundToInt() != 10

    /** 배율 표시를 눌렀을 때 갈 배율: 바꿔 둔 배율이면 기본 화각으로, 기본 화각이면 2배로 (기기 범위 안에서). */
    fun onTap(ratio: Float, min: Float, max: Float): Float = (if (changed(ratio)) 1f else STEP).coerceIn(min, max)

    /** 이 기기에서 배율을 바꿀 수 있는가. */
    fun available(min: Float, max: Float): Boolean = max - min >= 0.1f
}

/** 서버가 영상을 받고 있는지 (표시만 한다. 이걸로 송출을 끊거나 다시 붙지 않는다). */
enum class ServerReceive { Hidden, Confirmed, NotYet }

fun serverReceive(state: CaptureState, serverSaysStreaming: Boolean?, nowMs: Long, graceMs: Long = 15_000): ServerReceive = when {
    state !is CaptureState.Live || serverSaysStreaming == null -> ServerReceive.Hidden
    serverSaysStreaming -> ServerReceive.Confirmed
    nowMs - state.sinceMs > graceMs -> ServerReceive.NotYet
    else -> ServerReceive.Hidden
}

object CaptureText {
    /** 754000 → "12:34", 한 시간이 넘으면 "1:02:03". */
    fun elapsed(ms: Long): String {
        val total = (ms / 1000).coerceAtLeast(0)
        val h = total / 3600
        val m = total % 3600 / 60
        val s = total % 60
        return if (h > 0) "%d:%02d:%02d".format(h, m, s) else "%d:%02d".format(m, s)
    }

    fun status(state: CaptureState, nowMs: Long): String = when (state) {
        CaptureState.Idle -> ""
        CaptureState.Starting -> "연결하는 중"
        is CaptureState.Live -> "송출 중 · ${elapsed(nowMs - state.sinceMs)}"
        is CaptureState.Reconnecting ->
            if (state.waitSec > 0) "끊겼어요 · ${state.waitSec}초 뒤 다시 연결해요" else "다시 연결하는 중"
        is CaptureState.Failed -> state.reason
    }

    /**
     * 잇달아 이만큼 붙지 못했다 = 기다려서 될 일이 아닐 수 있다.
     * 계정이 틀렸거나 다른 폰이 그 카메라로 송출 중이면 서버가 붙자마자 끊는데, 폰에서는 일반 끊김과 구분되지 않는다.
     */
    const val KEEPS_FAILING_AFTER = 3
    const val KEEPS_FAILING_HINT = "계속 연결되지 않아요. 와이파이와 서버의 송출 계정, 다른 폰이 이 카메라로 송출 중인지 확인해 주세요."

    fun keepsFailing(state: CaptureState): Boolean = state is CaptureState.Reconnecting && state.attempt >= KEEPS_FAILING_AFTER

    /** 송출 알림 제목. 주소·계정은 넣지 않는다. */
    fun notificationTitle(cameraId: String): String = "${CameraNames.label(cameraId)} 송출 중"
}
