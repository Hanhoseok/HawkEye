package com.hawkeye.admin.ui

import android.app.Activity
import android.content.Context
import android.content.ContextWrapper
import android.content.pm.ActivityInfo
import androidx.annotation.OptIn
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.detectHorizontalDragGestures
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxScope
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Fullscreen
import androidx.compose.material.icons.rounded.FullscreenExit
import androidx.compose.material.icons.rounded.Pause
import androidx.compose.material.icons.rounded.PlayArrow
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalView
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import androidx.compose.ui.window.DialogWindowProvider
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.WindowInsetsControllerCompat
import androidx.media3.common.Player
import androidx.media3.common.util.UnstableApi
import androidx.media3.ui.PlayerView
import com.hawkeye.admin.domain.Seek
import com.hawkeye.admin.ui.theme.HawkType
import kotlinx.coroutines.delay

/**
 * 영상 한 칸과 그 위 조작부. 라이브·사건 클립·지난 영상·보관함이 같이 쓴다.
 *
 * - 한 번 누르면 조작부가 나오고 3초 뒤 사라진다.
 * - 전체 화면 버튼: 가로로 돌려 화면 가득. 같은 재생기를 그대로 쓰므로 보던 곳에서 이어진다.
 * - seekable(녹화 영상): 가운데 재생/멈춤, 아래 재생바(동그란 손잡이를 끌어 옮김), 화면 왼쪽/오른쪽을 두 번 누르면 -5초/+5초.
 * - overlay: 영상 위에 덧그릴 것 (라이브의 가림막 · 이름표). 전체 화면에서도 같이 나온다.
 */
@Composable
fun PlayerSurface(
    player: Player,
    modifier: Modifier = Modifier,
    seekable: Boolean = true,
    overlay: @Composable BoxScope.() -> Unit = {},
) {
    var fullscreen by remember { mutableStateOf(false) }
    Box(modifier.background(Color.Black)) {
        // 재생기 화면(PlayerView)은 한 번에 한 곳에만 둔다 — 전체 화면일 때 이 자리는 비워 둔다.
        if (!fullscreen) PlayerLayer(player, seekable, fullscreen = false, onFullscreen = { fullscreen = true }, overlay = overlay)
    }
    if (fullscreen) {
        Dialog(
            onDismissRequest = { fullscreen = false },
            properties = DialogProperties(usePlatformDefaultWidth = false, decorFitsSystemWindows = false),
        ) {
            FullscreenWindow()
            Box(Modifier.fillMaxSize().background(Color.Black)) {
                PlayerLayer(player, seekable, fullscreen = true, onFullscreen = { fullscreen = false }, overlay = overlay)
            }
        }
    }
}

/** 전체 화면 동안: 가로 고정, 상태 표시줄 · 내비게이션 숨김. 닫으면 원래대로. */
@Composable
private fun FullscreenWindow() {
    val activity = LocalContext.current.findActivity()
    val window = (LocalView.current.parent as? DialogWindowProvider)?.window
    val view = LocalView.current
    DisposableEffect(activity, window) {
        val before = activity?.requestedOrientation ?: ActivityInfo.SCREEN_ORIENTATION_UNSPECIFIED
        activity?.requestedOrientation = ActivityInfo.SCREEN_ORIENTATION_SENSOR_LANDSCAPE
        val bars = window?.let { WindowCompat.getInsetsController(it, view) }
        bars?.systemBarsBehavior = WindowInsetsControllerCompat.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
        bars?.hide(WindowInsetsCompat.Type.systemBars())
        onDispose {
            bars?.show(WindowInsetsCompat.Type.systemBars())
            activity?.requestedOrientation = before
        }
    }
}

private tailrec fun Context.findActivity(): Activity? = when (this) {
    is Activity -> this
    is ContextWrapper -> baseContext.findActivity()
    else -> null
}

@OptIn(UnstableApi::class)
@Composable
private fun BoxScope.PlayerLayer(
    player: Player,
    seekable: Boolean,
    fullscreen: Boolean,
    onFullscreen: () -> Unit,
    overlay: @Composable BoxScope.() -> Unit,
) {
    var controls by remember { mutableStateOf(seekable) }
    var touched by remember { mutableIntStateOf(0) }          // 조작할 때마다 숨김 시간을 다시 잰다
    var position by remember { mutableLongStateOf(0L) }
    var duration by remember { mutableLongStateOf(0L) }
    var playing by remember { mutableStateOf(false) }
    var ended by remember { mutableStateOf(false) }
    var drag by remember { mutableStateOf<Float?>(null) }       // 손잡이를 끄는 동안의 자리 (0~1)
    var hop by remember { mutableStateOf<Hop?>(null) }           // 방금 두 번 눌러 옮긴 표시

    LaunchedEffect(player) {
        while (true) {
            position = player.currentPosition.coerceAtLeast(0L)
            duration = player.duration.takeIf { it > 0 } ?: 0L     // 길이를 모르면 C.TIME_UNSET(음수)
            playing = player.isPlaying
            ended = player.playbackState == Player.STATE_ENDED
            delay(200)
        }
    }
    LaunchedEffect(controls, touched, playing, drag) {
        if (controls && drag == null && (playing || !seekable)) {
            delay(3000)
            controls = false
        }
    }
    LaunchedEffect(hop) {
        if (hop != null) {
            delay(600)
            hop = null
        }
    }

    AndroidView(
        factory = { PlayerView(it).apply { useController = false; this.player = player } },
        update = { it.player = player },
        onRelease = { it.player = null },
        modifier = Modifier.fillMaxSize(),
    )
    // 누르기: 한 번 = 조작부, 두 번 = 5초 이동 (녹화 영상만)
    Box(Modifier.fillMaxSize().pointerInput(seekable, player) {
        detectTapGestures(
            onTap = { controls = !controls; touched++ },
            onDoubleTap = if (!seekable) null else fun(at: Offset) {
                val delta = Seek.doubleTapDelta(at.x, size.width.toFloat())
                player.seekTo(Seek.by(player.currentPosition, delta, player.duration))
                hop = Hop(back = delta < 0, nonce = touched)
                touched++
            },
        )
    })
    overlay()

    hop?.let { h ->
        Text(
            if (h.back) "−5초" else "+5초", style = HawkType.label, color = Color.White,
            modifier = Modifier.align(if (h.back) Alignment.CenterStart else Alignment.CenterEnd).padding(horizontal = 28.dp)
                .clip(CircleShape).background(Color.Black.copy(alpha = 0.45f)).padding(horizontal = 12.dp, vertical = 6.dp),
        )
    }

    AnimatedVisibility(controls, enter = fadeIn(), exit = fadeOut(), modifier = Modifier.fillMaxSize()) {
        Box(Modifier.fillMaxSize()) {
            if (seekable) {
                // 가운데: 재생 / 멈춤
                Box(
                    Modifier.align(Alignment.Center).size(52.dp).clip(CircleShape).background(Color.Black.copy(alpha = 0.4f))
                        .clickable {
                            when {
                                ended -> { player.seekTo(0); player.play() }
                                playing -> player.pause()
                                else -> player.play()
                            }
                            touched++
                        },
                    contentAlignment = Alignment.Center,
                ) {
                    Icon(if (playing) Icons.Rounded.Pause else Icons.Rounded.PlayArrow, if (playing) "멈춤" else "재생",
                        tint = Color.White, modifier = Modifier.size(30.dp))
                }
                // 아래: 시간 · 재생바 · 전체 화면
                Row(
                    Modifier.align(Alignment.BottomCenter).fillMaxWidth()
                        .background(Brush.verticalGradient(listOf(Color.Transparent, Color.Black.copy(alpha = 0.55f))))
                        .padding(start = 12.dp, end = 4.dp, top = 14.dp, bottom = if (fullscreen) 10.dp else 0.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    val shown = drag?.let { Seek.atFraction(it, duration) } ?: position
                    Text(Seek.clock(shown), style = HawkType.tiny, color = Color.White)
                    Spacer(Modifier.width(8.dp))
                    SeekBar(
                        fraction = drag ?: Seek.fraction(position, duration),
                        enabled = duration > 0,
                        onDrag = { drag = it; touched++ },
                        onRelease = { f ->
                            player.seekTo(Seek.atFraction(f, duration))
                            position = Seek.atFraction(f, duration)
                            drag = null
                            touched++
                        },
                        onCancel = { drag = null },
                        modifier = Modifier.weight(1f),
                    )
                    Spacer(Modifier.width(8.dp))
                    Text(Seek.clock(duration), style = HawkType.tiny, color = Color.White.copy(alpha = 0.8f))
                    FullscreenButton(fullscreen, onFullscreen)
                }
            } else {
                // 라이브: 옮길 곳이 없으니 전체 화면 버튼만 (아래 모서리에는 '실시간'·'AI' 이름표가 있다)
                Box(Modifier.align(Alignment.TopEnd).padding(6.dp).clip(CircleShape).background(Color.Black.copy(alpha = 0.4f))) {
                    FullscreenButton(fullscreen, onFullscreen)
                }
            }
        }
    }
}

private data class Hop(val back: Boolean, val nonce: Int)

@Composable
private fun FullscreenButton(fullscreen: Boolean, onClick: () -> Unit) {
    Box(Modifier.size(40.dp).clip(CircleShape).clickable(onClick = onClick), contentAlignment = Alignment.Center) {
        Icon(if (fullscreen) Icons.Rounded.FullscreenExit else Icons.Rounded.Fullscreen,
            if (fullscreen) "전체 화면 닫기" else "전체 화면", tint = Color.White, modifier = Modifier.size(22.dp))
    }
}

/** 재생바: 가는 줄 위에 동그란 손잡이. 누르거나 끌어서 옮기고, 손을 떼면 그 자리로 간다. 누르는 자리는 줄보다 넉넉하다(32dp). */
@Composable
private fun SeekBar(
    fraction: Float,
    enabled: Boolean,
    onDrag: (Float) -> Unit,
    onRelease: (Float) -> Unit,
    onCancel: () -> Unit,
    modifier: Modifier = Modifier,
) {
    var held by remember { mutableStateOf(false) }
    var last by remember { mutableStateOf(0f) }
    BoxWithConstraints(
        modifier.height(32.dp)
            .pointerInput(enabled) {
                if (!enabled) return@pointerInput
                detectTapGestures { at -> onRelease((at.x / size.width).coerceIn(0f, 1f)) }
            }
            .pointerInput(enabled) {
                if (!enabled) return@pointerInput
                detectHorizontalDragGestures(
                    onDragStart = { at -> held = true; last = (at.x / size.width).coerceIn(0f, 1f); onDrag(last) },
                    onHorizontalDrag = { change, _ -> last = (change.position.x / size.width).coerceIn(0f, 1f); onDrag(last) },
                    onDragEnd = { held = false; onRelease(last) },
                    onDragCancel = { held = false; onCancel() },
                )
            },
        contentAlignment = Alignment.CenterStart,
    ) {
        val thumb = if (held) 18.dp else 14.dp
        val f = fraction.coerceIn(0f, 1f)
        Box(Modifier.fillMaxWidth().height(3.dp).clip(RoundedCornerShape(2.dp)).background(Color.White.copy(alpha = 0.35f)))
        Box(Modifier.width(maxWidth * f).height(3.dp).clip(RoundedCornerShape(2.dp)).background(Color.White))
        if (enabled) Box(Modifier.offset(x = (maxWidth - thumb) * f).size(thumb).background(Color.White, CircleShape))
    }
}
