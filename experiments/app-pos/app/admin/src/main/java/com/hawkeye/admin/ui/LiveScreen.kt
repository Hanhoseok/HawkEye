package com.hawkeye.admin.ui

import androidx.annotation.OptIn
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.GppBad
import androidx.compose.material.icons.rounded.Videocam
import androidx.compose.material.icons.rounded.VideocamOff
import androidx.compose.material.icons.rounded.VisibilityOff
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.Stable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.media3.common.MediaItem
import androidx.media3.common.PlaybackException
import androidx.media3.common.Player
import androidx.media3.common.util.UnstableApi
import androidx.media3.exoplayer.ExoPlayer
import androidx.media3.exoplayer.rtsp.RtspMediaSource
import androidx.media3.ui.PlayerView
import com.hawkeye.admin.AppGraph
import com.hawkeye.admin.data.Stream
import com.hawkeye.admin.domain.Backoff
import com.hawkeye.admin.domain.CaseFilter
import com.hawkeye.admin.domain.LiveChoice
import com.hawkeye.admin.ui.components.EmptyState
import com.hawkeye.admin.ui.components.Note
import com.hawkeye.admin.ui.components.ScreenTitle
import com.hawkeye.admin.ui.components.Segmented
import com.hawkeye.admin.ui.components.SwitchRow
import com.hawkeye.admin.ui.components.Veil
import com.hawkeye.admin.ui.components.VideoTag
import com.hawkeye.admin.ui.theme.Hawk
import com.hawkeye.admin.ui.theme.HawkType
import kotlinx.coroutines.delay

/**
 * 라이브 (MediaMTX RTSP). 주소는 서버의 /api/config 에서 받는다.
 * - 카메라 전환(cam1 전체 · cam2 선반)과 두 카메라를 위아래로 같이 보는 '함께' (카메라가 2대 이상일 때)
 * - 'AI 탐지 화면' 스위치와 '함께'는 마지막 선택을 기억한다
 * - 끊기면 버튼 없이 다시 연결 (1초부터 2배씩, 최대 30초) — 화면마다 따로. 화면을 나가면 멈춘다.
 * - 주소에는 보기 계정이 들어 있어 화면에 표시하지 않는다 (시연 화면 녹화에 찍히지 않게).
 */
@Composable
fun LiveScreen(cameraId: String, request: Int = 0, onOpenCase: (Int) -> Unit) {
    val settings = AppGraph.settings
    val ai by settings.aiOverlay.collectAsState()
    val both by settings.liveBoth.collectAsState()
    val cases by remember { AppGraph.alerts.cases(CaseFilter.ACTIVE) }.collectAsState(initial = emptyList())
    var streams by remember { mutableStateOf<List<Stream>>(emptyList()) }
    var loadError by remember { mutableStateOf<String?>(null) }
    var selected by remember { mutableStateOf(cameraId) }

    LaunchedEffect(Unit) {
        runCatching { AppGraph.alerts.config() }
            .onSuccess { cfg ->
                streams = cfg.rtspStreams()
                if (streams.none { it.cameraId == selected }) selected = streams.firstOrNull()?.cameraId.orEmpty()
                loadError = if (streams.isEmpty()) "서버에 등록된 카메라가 없어요 (HAWKEYE_STREAMS)" else null
            }
            .onFailure { loadError = "서버에 연결하지 못했어요: ${it.message}" }
    }
    // 알림의 '라이브'(또는 경보 화면)에서 카메라를 요청할 때마다 그 카메라로 — 화면에서 손으로 바꾼 뒤 같은 카메라를 다시 요청해도.
    // 요청한 카메라가 서버 설정에 없으면 보던 카메라(또는 첫 카메라)를 그대로 보여 준다.
    // '함께'로 보는 중이면 그대로 둔다 (요청한 카메라가 이미 화면에 있다). 한 카메라 보기로 돌아가면 요청한 카메라가 나온다.
    LaunchedEffect(cameraId, request, streams) {
        selected = LiveChoice.pick(cameraId, selected, streams.map { it.cameraId })
    }
    val showBoth = LiveChoice.showBoth(both, streams.size)
    val shown = LiveChoice.shown(streams, selected, both)
    // 카메라마다 상태 · 재생기를 따로 둔다 (key). cam1 을 보다가 '함께'로 가면 cam1 은 끊기지 않고 cam2 만 새로 붙는다.
    val feeds = shown.map { s -> key(s.cameraId) { remember { FeedState() } } }
    // AI 스위치를 바꾸면 주소가 바뀌는 화면만 처음부터 다시 건다. AI 주소가 없는 카메라는 주소가 그대로라
    // 다시 걸리지 않으므로, 실패 횟수를 지우면 다시 연결 대기만 취소되고 멈춘 채 남는다 — 건드리지 않는다.
    fun setAi(on: Boolean) {
        settings.setAiOverlay(on)
        shown.forEachIndexed { i, s -> if (LiveChoice.aiChangesUrl(s)) feeds[i].reset() }
    }

    val c = Hawk.colors
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState())) {
        ScreenTitle("라이브")
        Column(Modifier.padding(horizontal = 16.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
            if (LiveChoice.canBoth(streams.size)) {
                Segmented(
                    options = streams.map { cameraLabel(it.cameraId) } + "함께",
                    selected = if (showBoth) streams.size else streams.indexOfFirst { it.cameraId == selected }.coerceAtLeast(0),
                    onSelect = { i ->
                        if (i == streams.size) settings.setLiveBoth(true)
                        else { settings.setLiveBoth(false); selected = streams[i].cameraId }
                    },
                    dots = streams.map { if (it.live?.streaming == true) c.ok else c.fill2 } + null,
                )
            }
            if (shown.isEmpty()) {
                EmptyState(Icons.Rounded.VideocamOff, "볼 수 있는 카메라가 없어요", loadError ?: "서버에서 카메라 목록을 받는 중이에요.")
                return@Column
            }
            shown.forEachIndexed { i, s -> key(s.cameraId) { LiveFeed(s, ai, feeds[i], label = showBoth) } }
            if (shown.any { LiveChoice.hasAi(it) }) {
                SwitchRow(
                    "AI 탐지 화면",
                    if (ai) "사람마다 상자와 번호를 그려서 보여 줘요" else "끄면 카메라 원본을 그대로 보여 줘요",
                    checked = ai,
                    onChange = { setAi(it) },
                )
            }
            val aiFailed = shown.indices.any { feeds[it].failed && LiveChoice.showingAi(shown[it], ai) }
            when {
                aiFailed -> Note(Icons.Rounded.Videocam, c.brand, c.brandTint, text = "원본은 볼 수 있어요",
                    actionLabel = "원본으로 보기", onAction = { setAi(false) })
                feeds.any { it.failed } -> Text("촬영 폰의 송출과 와이파이를 확인해 주세요. 다시 송출하면 저절로 이어져요.",
                    style = HawkType.caption, color = c.faint, modifier = Modifier.padding(horizontal = 4.dp))
                shown.any { LiveChoice.showingAi(it, ai) } -> Text("AI 화면은 원본보다 조금 늦어요.", style = HawkType.caption, color = c.faint, modifier = Modifier.padding(horizontal = 4.dp))
            }
            cases.filter { it.level == "HIGH_RISK" }.maxByOrNull { it.updatedAt }?.let { risk ->
                Note(Icons.Rounded.GppBad, c.danger, c.dangerTint, text = "손님 ${risk.personId} 위험 경보 미처리",
                    actionLabel = "보기", onAction = { onOpenCase(risk.id) })
            }
        }
    }
}

/** 한 카메라 재생의 상태. 영상 위 가림막(LiveFeed)과 아래 안내 문구(LiveScreen)가 같이 본다. */
@Stable
private class FeedState {
    var playing by mutableStateOf(false)
    var failures by mutableIntStateOf(0)
    var waitSec by mutableIntStateOf(0)
    var attempt by mutableIntStateOf(0)
    val backoff = Backoff()

    /** 끊긴 채 다시 연결을 기다리는 중. */
    val failed: Boolean get() = failures > 0 && !playing

    /** 재생 주소가 바뀔 때 (AI 스위치): 재시도 간격을 처음으로. 주소가 그대로면 부르지 않는다. */
    fun reset() {
        backoff.reset()
        failures = 0
    }
}

/**
 * 카메라 하나의 라이브 화면 (16:9). 재생기를 하나 갖고, 끊기면 기다렸다가 다시 연결한다.
 * label = 영상 위에 카메라 이름표를 붙인다 (두 화면을 함께 볼 때).
 */
@OptIn(UnstableApi::class)
@Composable
private fun LiveFeed(stream: Stream, ai: Boolean, state: FeedState, label: Boolean) {
    val context = LocalContext.current
    val showingAi = LiveChoice.showingAi(stream, ai)
    val player = remember { ExoPlayer.Builder(context).build() }
    DisposableEffect(player, state) {
        val listener = object : Player.Listener {
            override fun onPlaybackStateChanged(playbackState: Int) {
                when (playbackState) {
                    Player.STATE_BUFFERING -> state.playing = false
                    Player.STATE_READY -> { state.playing = true; state.backoff.reset() }
                    Player.STATE_ENDED -> { state.playing = false; state.failures++ }
                }
            }

            override fun onPlayerError(error: PlaybackException) {
                state.playing = false
                state.failures++
            }
        }
        player.addListener(listener)
        onDispose {
            player.removeListener(listener)
            player.release()
        }
    }

    // 끊기면 기다렸다가 다시 연결. 화면을 나가면 이 효과가 취소돼 재시도도 멈춘다. 남은 초를 1초마다 보여 준다.
    LaunchedEffect(state.failures) {
        if (state.failures == 0) return@LaunchedEffect
        var left = state.backoff.next()
        while (left > 0) {
            state.waitSec = ((left + 999) / 1000).toInt()
            val step = minOf(1000L, left)
            delay(step)
            left -= step
        }
        state.waitSec = 0
        state.attempt++
    }

    LaunchedEffect(stream.cameraId, showingAi, state.attempt) {
        val url = LiveChoice.url(stream, ai)
        // 와이파이·LTE 에서 UDP 가 막히는 경우가 많아 TCP 로 받는다.
        val source = RtspMediaSource.Factory().setForceUseRtpTcp(true).createMediaSource(MediaItem.fromUri(url))
        player.setMediaSource(source)
        player.prepare()
        player.playWhenReady = true
    }

    VideoFrame {
        AndroidView(
            factory = { PlayerView(it).apply { this.player = player; useController = false } },
            modifier = Modifier.fillMaxSize(),
        )
        when {
            state.failed && showingAi -> Veil(Icons.Rounded.VisibilityOff, "AI 화면을 받을 수 없어요", "탐지 프로그램이 돌 때만 나와요")
            state.failed -> Veil(Icons.Rounded.VideocamOff, "${cameraLabel(stream.cameraId)} 송출이 멈췄어요",
                if (state.waitSec > 0) "${state.waitSec}초 뒤 다시 연결해요" else "다시 연결하는 중")
            !state.playing -> Veil(Icons.Rounded.Videocam, "연결하는 중", null)
        }
        if (label) VideoTag(cameraLabel(stream.cameraId), Modifier.align(Alignment.TopStart).padding(10.dp))
        if (state.playing) {
            VideoTag("실시간", Modifier.align(Alignment.BottomStart).padding(10.dp), live = true)
            if (showingAi) VideoTag("AI", Modifier.align(Alignment.BottomEnd).padding(10.dp), light = true)
        }
    }
}
