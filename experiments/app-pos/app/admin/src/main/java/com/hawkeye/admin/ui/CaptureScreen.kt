package com.hawkeye.admin.ui

import android.Manifest
import android.app.Activity
import android.content.Context
import android.content.ContextWrapper
import android.content.Intent
import android.content.pm.ActivityInfo
import android.net.Uri
import android.os.SystemClock
import android.provider.Settings
import android.view.Surface
import android.view.View
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.animation.core.Animatable
import androidx.compose.animation.core.tween
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxScope
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.displayCutout
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.ErrorOutline
import androidx.compose.material.icons.rounded.Info
import androidx.compose.material.icons.rounded.PhotoCamera
import androidx.compose.material.icons.rounded.ScreenRotation
import androidx.compose.material.icons.rounded.VideocamOff
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.input.pointer.PointerEventPass
import androidx.compose.ui.input.pointer.PointerInputScope
import androidx.compose.ui.input.pointer.changedToUpIgnoreConsumed
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalView
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.core.app.ActivityCompat
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import androidx.lifecycle.repeatOnLifecycle
import com.hawkeye.admin.AppGraph
import com.hawkeye.admin.data.ApiException
import com.hawkeye.admin.domain.CaptureProfile
import com.hawkeye.admin.domain.CaptureRules
import com.hawkeye.admin.domain.CaptureState
import com.hawkeye.admin.domain.CaptureText
import com.hawkeye.admin.domain.CaptureZoom
import com.hawkeye.admin.domain.PublishTarget
import com.hawkeye.admin.domain.ServerReceive
import com.hawkeye.admin.domain.landscapeRotation
import com.hawkeye.admin.domain.publishLoadError
import com.hawkeye.admin.domain.serverReceive
import com.hawkeye.admin.ui.components.ButtonKind
import com.hawkeye.admin.ui.components.HawkButton
import com.hawkeye.admin.ui.components.Note
import com.hawkeye.admin.ui.components.ScreenTitle
import com.hawkeye.admin.ui.components.Segmented
import com.hawkeye.admin.ui.components.Veil
import com.hawkeye.admin.ui.components.VideoTag
import com.hawkeye.admin.ui.theme.Hawk
import com.hawkeye.admin.ui.theme.HawkType
import io.github.thibaultbee.streampack.core.streamers.single.VideoOnlySingleStreamer
import io.github.thibaultbee.streampack.ui.views.PreviewView
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.delay

/** 서버가 그 카메라를 받고 있는지 다시 묻는 간격. */
private const val SERVER_POLL_MS = 5_000L

/**
 * 촬영 탭: 폰 뒤쪽 카메라 영상을 서버로 보낸다 (docs/design.md §12).
 *
 * 설정은 프로젝트 값으로 고정이라 고를 것은 카메라(전체·선반)뿐이다. 송출 주소는 서버가 알려 주고 화면에 보이지 않는다.
 * 송출은 [com.hawkeye.admin.capture.CaptureController] 와 서비스가 하고, 이 화면은 미리보기·시작/중지·상태만 맡는다 —
 * 다른 탭으로 가거나 앱을 뒤로 보내도 송출은 이어진다.
 */
@Composable
@Suppress("DEPRECATION")   // LocalLifecycleOwner: 설정 화면과 같은 것을 쓴다
fun CaptureScreen() {
    val context = LocalContext.current
    val activity = remember(context) { context.findActivity() }
    val view = LocalView.current
    val owner = androidx.compose.ui.platform.LocalLifecycleOwner.current
    val configuration = LocalConfiguration.current
    val controller = AppGraph.capture

    val state by controller.state.collectAsState()
    val streamer by controller.streamer.collectAsState()
    val cameraProblem by controller.cameraProblem.collectAsState()
    val active by controller.target.collectAsState()
    val capturing = state.capturing
    // 화면이 돌면 액티비티가 다시 만들어져 이 값도 새로 읽힌다
    val lying = remember(configuration) { landscapeRotation(displayRotation(activity, view)) != null }

    // --- 카메라 권한 ---
    var granted by remember { mutableStateOf(controller.hasCameraPermission()) }
    var blocked by rememberSaveable { mutableStateOf(false) }      // '다시 묻지 않음': 안드로이드 설정에서만 켤 수 있다
    val askPermission = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { ok ->
        granted = ok
        blocked = !ok && activity != null &&
            !ActivityCompat.shouldShowRequestPermissionRationale(activity, Manifest.permission.CAMERA)
    }

    // --- 카메라: 화면이 보이는 동안만 연다. 송출 중이면 가려져도 컨트롤러가 그대로 둔다 ---
    var loadTry by remember { mutableIntStateOf(0) }
    DisposableEffect(owner, granted) {
        var seen = false
        val observer = LifecycleEventObserver { _, event ->
            when (event) {
                Lifecycle.Event.ON_START -> {
                    if (granted) controller.openCamera()
                    // 앱으로 돌아왔을 때: 그사이 서버의 송출 주소가 바뀌었을 수 있다
                    if (seen && !controller.state.value.capturing) loadTry++
                    seen = true
                }
                Lifecycle.Event.ON_RESUME -> granted = controller.hasCameraPermission()     // 설정에서 켜고 돌아왔을 때
                Lifecycle.Event.ON_STOP -> controller.closeCameraIfIdle()
                else -> Unit
            }
        }
        owner.lifecycle.addObserver(observer)       // 이미 보이는 중이면 ON_START 가 바로 온다
        onDispose {
            owner.lifecycle.removeObserver(observer)
            controller.closeCameraIfIdle()
        }
    }

    // --- 송출 주소 (계정이 들어 있어 메모리에만 둔다) ---
    var targets by remember { mutableStateOf<List<PublishTarget>?>(null) }
    var loadError by remember { mutableStateOf<String?>(null) }
    LaunchedEffect(loadTry) {
        loadError = null
        try {
            val list = controller.loadTargets()
            targets = list
            if (list.isEmpty()) loadError = "서버에 송출 주소가 없어요 (HAWKEYE_PUBLISH_STREAMS)"
        } catch (e: CancellationException) {
            throw e
        } catch (e: ApiException) {
            loadError = publishLoadError(e.code, e.reason)
        } catch (e: Exception) {
            loadError = publishLoadError(null, null)
        }
    }

    var picked by rememberSaveable { mutableStateOf("") }
    val loaded = targets.orEmpty()
    // 송출 중에는 송출하는 카메라를 보인다 (화면이 다시 만들어져 목록을 아직 못 받았어도)
    val options = if (capturing && loaded.none { it.cameraId == active?.cameraId }) listOfNotNull(active) + loaded else loaded
    val selected = if (capturing) active else loaded.firstOrNull { it.cameraId == picked } ?: loaded.firstOrNull()
    val selectedId = selected?.cameraId

    // --- 서버가 그 카메라를 받고 있는가 (시작 전: 다른 폰이 쓰는 중인지, 송출 중: 서버 수신 확인) ---
    var serverStreaming by remember { mutableStateOf<Boolean?>(null) }
    LaunchedEffect(owner, selectedId) {
        serverStreaming = null
        if (selectedId == null) return@LaunchedEffect
        owner.repeatOnLifecycle(Lifecycle.State.STARTED) {
            while (true) {
                serverStreaming = controller.serverSaysStreaming(selectedId)
                delay(SERVER_POLL_MS)
            }
        }
    }
    var now by remember { mutableLongStateOf(SystemClock.elapsedRealtime()) }
    LaunchedEffect(owner) {
        owner.repeatOnLifecycle(Lifecycle.State.STARTED) {
            while (true) {
                now = SystemClock.elapsedRealtime()
                delay(1000)
            }
        }
    }

    // --- 화면 방향: 눕히면 가로로 (자동 회전이 꺼져 있어도). 송출 중에는 시작한 가로 방향으로 묶는다 ---
    DisposableEffect(activity) {
        // 떠날 때는 앱 기본값으로. (바꾸기 전 값을 읽어 되돌리면 안 된다 — 화면이 돌아 다시 만들어진 액티비티는 이 탭이 건 값을 돌려준다)
        onDispose { activity?.requestedOrientation = ActivityInfo.SCREEN_ORIENTATION_UNSPECIFIED }
    }
    LaunchedEffect(activity, capturing) {
        activity?.requestedOrientation = when {
            !capturing -> ActivityInfo.SCREEN_ORIENTATION_SENSOR
            controller.rotation == Surface.ROTATION_270 -> ActivityInfo.SCREEN_ORIENTATION_REVERSE_LANDSCAPE
            else -> ActivityInfo.SCREEN_ORIENTATION_LANDSCAPE
        }
    }
    DisposableEffect(view, capturing) {
        view.keepScreenOn = capturing       // 거치해 둔 폰의 화면이 꺼지지 않게 (꺼져도 송출은 이어진다)
        onDispose { view.keepScreenOn = false }
    }

    // 내가 방금 멈춘 송출은 서버에 잠깐 '송출 중' 으로 남는다. 그 시간이 지났는지 매초 다시 본다
    val ownStopAgoMs = remember(selectedId, now) { selectedId?.let(controller::ownStopAgoMs) }
    val takenByOther = !capturing && selectedId != null && !CaptureRules.canStart(serverStreaming, ownStopAgoMs)
    val canStart = granted && !capturing && selected != null && lying && cameraProblem == null && !takenByOther

    val preview: @Composable (Modifier) -> Unit = { modifier ->
        VideoFrame(modifier) { PreviewContent(granted, blocked, streamer, cameraProblem, state, now) }
    }
    val selector: @Composable () -> Unit = {
        if (options.size > 1) {
            Segmented(
                options = options.map { cameraLabel(it.cameraId) },
                selected = options.indexOfFirst { it.cameraId == selectedId }.coerceAtLeast(0),
                onSelect = { i -> if (!capturing) picked = options[i].cameraId },
                enabled = !capturing,
            )
        }
    }
    val controls: @Composable () -> Unit = {
        val c = Hawk.colors
        val fixed = if (options.size == 1 && selectedId != null) "${cameraLabel(selectedId)} · ${CaptureProfile.LABEL}" else CaptureProfile.LABEL
        Text(fixed, style = HawkType.caption, color = c.faint, modifier = Modifier.padding(horizontal = 4.dp))
        when {
            !granted -> {
                HawkButton(if (blocked) "설정에서 허용하기" else "카메라 권한 허용", modifier = Modifier.fillMaxWidth(), onClick = {
                    if (blocked) openAppSettings(context) else askPermission.launch(Manifest.permission.CAMERA)
                })
            }
            capturing -> {
                StatusLines(state, serverReceive(state, serverStreaming, now), now)
                HawkButton("송출 중지", onClick = controller::stop, modifier = Modifier.fillMaxWidth(), kind = ButtonKind.SOFT)
            }
            else -> {
                (state as? CaptureState.Failed)?.let {
                    Note(Icons.Rounded.ErrorOutline, c.danger, c.dangerTint, title = "송출이 멈췄어요", text = it.reason,
                        actionLabel = "닫기", onAction = controller::clearFailure)
                }
                when {
                    cameraProblem != null -> Note(Icons.Rounded.VideocamOff, c.danger, c.dangerTint, text = cameraProblem.orEmpty(),
                        actionLabel = "다시 시도", onAction = controller::openCamera)
                    loadError != null -> Note(Icons.Rounded.Info, c.warn, c.warnTint, text = loadError.orEmpty(),
                        actionLabel = "다시 시도", onAction = { loadTry++ })
                    targets == null -> Text("서버에서 송출 주소를 받는 중이에요.", style = HawkType.caption, color = c.faint,
                        modifier = Modifier.padding(horizontal = 4.dp))
                    takenByOther -> Note(Icons.Rounded.Info, c.warn, c.warnTint, title = "이미 다른 폰이 송출 중이에요",
                        text = "그 폰에서 먼저 중지해 주세요.")
                    !lying -> Note(Icons.Rounded.ScreenRotation, c.brand, c.brandTint, text = "폰을 가로로 눕혀 주세요. 영상은 가로로만 보내요.")
                }
                HawkButton("송출 시작", modifier = Modifier.fillMaxWidth(), enabled = canStart, onClick = {
                    val target = selected ?: return@HawkButton
                    // 누르는 순간의 방향 (가로 ↔ 반대 가로는 화면이 다시 만들어지지 않아 여기서 새로 읽는다)
                    val rotation = landscapeRotation(displayRotation(activity, view)) ?: return@HawkButton
                    controller.start(target, rotation)
                })
            }
        }
    }

    if (lying) {
        // 가로: 왼쪽에 미리보기를 높이에 맞춰 크게, 오른쪽에 고르기·상태·단추
        Row(
            Modifier.fillMaxSize().windowInsetsPadding(WindowInsets.displayCutout).padding(horizontal = 16.dp, vertical = 10.dp),
            horizontalArrangement = Arrangement.spacedBy(16.dp),
        ) {
            Box(Modifier.weight(1f).fillMaxHeight(), contentAlignment = Alignment.Center) {
                preview(Modifier.aspectRatio(16f / 9f, matchHeightConstraintsFirst = true))
            }
            Column(
                Modifier.width(264.dp).fillMaxHeight().verticalScroll(rememberScrollState()),
                verticalArrangement = Arrangement.spacedBy(10.dp),
            ) {
                Text("촬영", style = HawkType.appBar, color = Hawk.colors.text, modifier = Modifier.padding(horizontal = 4.dp))
                selector()
                controls()
            }
        }
    } else {
        Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState())) {
            ScreenTitle("촬영")
            Column(Modifier.padding(horizontal = 16.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
                selector()
                preview(Modifier)
                controls()
                Spacer(Modifier.height(8.dp))
            }
        }
    }
}

/** 미리보기 자리: 카메라 화면과 그 위의 가림막·송출 표시. */
@Composable
private fun BoxScope.PreviewContent(granted: Boolean, blocked: Boolean, streamer: VideoOnlySingleStreamer?, cameraProblem: String?,
                                    state: CaptureState, now: Long) {
    if (granted && streamer != null) {
        CameraPreview(streamer)
        ZoomTag(Modifier.align(Alignment.BottomEnd))
    }
    when {
        !granted -> Veil(Icons.Rounded.PhotoCamera, "카메라 권한이 필요해요",
            if (blocked) "안드로이드 설정의 권한에서 카메라를 허용해 주세요" else "미리보기와 송출에 뒤쪽 카메라를 써요. 소리는 보내지 않아요")
        streamer != null -> Unit
        cameraProblem != null -> Veil(Icons.Rounded.VideocamOff, "미리보기를 볼 수 없어요", null)
        else -> Veil(Icons.Rounded.PhotoCamera, "카메라를 여는 중", null)
    }
    val tag = Modifier.align(Alignment.BottomStart).padding(10.dp)
    when (state) {
        is CaptureState.Live -> VideoTag("송출 중 ${CaptureText.elapsed(now - state.sinceMs)}", tag, live = true)
        CaptureState.Starting -> VideoTag("연결하는 중", tag)
        is CaptureState.Reconnecting -> VideoTag("다시 연결하는 중", tag)
        else -> Unit
    }
}

/**
 * StreamPack 미리보기. 스트리머가 바뀌면 뷰도 새로 만든다 — 놓은 스트리머를 붙든 뷰를 다시 쓰지 않는다.
 * 뷰를 스트리머에서 떼는 일은 컨트롤러에 맡긴다 (카메라를 놓기 직전에만 뗀다. 까닭은 CaptureController.setPreviewDetacher).
 * 뷰가 가려지면(다른 탭·앱이 뒤로) 미리보기는 뷰가 스스로 멈춘다.
 *
 * 일반 카메라 앱처럼 두 손가락으로 벌려 확대하고, 눌러서 그 자리에 초점·밝기를 맞춘다. 둘 다 뷰가 직접 처리한다.
 * 이 화면은 누른 자리에 고리를 그리고, 5초 뒤 평소 초점으로 되돌리라고 컨트롤러에 알린다 (뷰는 스스로 되돌리지 않는다 —
 * 까닭은 CaptureController.focusTouched). 송출 중에도 되고 보내는 영상에 그대로 반영된다.
 */
@Composable
private fun BoxScope.CameraPreview(streamer: VideoOnlySingleStreamer) {
    val context = LocalContext.current
    val controller = AppGraph.capture
    var focus by remember { mutableStateOf<FocusMark?>(null) }
    key(streamer) {
        val preview = remember {
            PreviewView(context).apply {
                enableZoomOnPinch = true
                enableTapToFocus = true
                onTapToFocusTimeoutMs = 0       // 뷰의 자동 해제는 돌지 않는다 (제 작업을 스스로 취소한다). 컨트롤러가 되돌린다
                scaleMode = PreviewView.ScaleMode.FIT
                listener = object : PreviewView.PreviewListener {
                    // 새로 연 카메라는 기본 화각이다. 미리보기가 돌기 시작하면 기억해 둔 배율로 되돌린다
                    override fun onPreviewStarted() = controller.restoreZoom()
                }
            }
        }
        DisposableEffect(preview) {
            val detach: suspend () -> Unit = { preview.setVideoSourceProvider(null) }
            controller.setPreviewDetacher(detach)
            onDispose { controller.clearPreviewDetacher(detach) }
        }
        LaunchedEffect(preview) {
            try {
                preview.setVideoSourceProvider(streamer)
            } catch (e: CancellationException) {
                throw e
            } catch (_: Exception) {
                // 미리보기만 못 붙인 것 — 송출은 따로 간다
            }
        }
        Box(
            Modifier.matchParentSize().pointerInput(preview) {
                watchTaps { at, oneFinger ->
                    if (oneFinger) focus = FocusMark(at)
                    controller.focusTouched()
                }
            },
        ) {
            AndroidView(factory = { preview }, modifier = Modifier.fillMaxSize())
        }
    }
    FocusRing(focus)
}

/** 초점을 맞추려고 누른 자리. 같은 자리를 다시 눌러도 고리가 새로 뜨게 누를 때마다 새로 만든다. */
private class FocusMark(val at: Offset)

/**
 * 미리보기 뷰가 초점을 맞추는 손짓(길게 누르기 전에 손을 뗌)을 알린다: 마지막으로 뗀 자리와, 한 손가락만 썼는지.
 * 이벤트를 쓰지 않고 지켜보기만 한다. 뷰는 두 손가락으로 빠르게 벌렸다 뗀 것도 누른 것으로 쳐서, 그때도 알린다 (고리는 한 손가락일 때만 그린다).
 */
private suspend fun PointerInputScope.watchTaps(onTap: (at: Offset, oneFinger: Boolean) -> Unit) = awaitEachGesture {
    val down = awaitFirstDown(requireUnconsumed = false, pass = PointerEventPass.Initial)
    var oneFinger = true
    while (true) {
        val event = awaitPointerEvent(PointerEventPass.Initial)
        if (event.changes.size > 1) oneFinger = false       // 확대하는 중
        if (event.changes.none { it.pressed }) {
            val up = event.changes.firstOrNull { it.changedToUpIgnoreConsumed() }
            if (up != null && up.uptimeMillis - down.uptimeMillis < viewConfiguration.longPressTimeoutMillis) onTap(up.position, oneFinger)
            break
        }
    }
}

/** 누른 자리에 잠깐 떴다 사라지는 얇은 고리. */
@Composable
private fun BoxScope.FocusRing(mark: FocusMark?) {
    if (mark == null) return
    val progress = remember(mark) { Animatable(0f) }
    LaunchedEffect(mark) { progress.animateTo(1f, tween(900)) }
    val p = progress.value
    if (p >= 1f) return
    Canvas(Modifier.matchParentSize()) {
        val radius = 26.dp.toPx() * (1.25f - 0.25f * (p * 4f).coerceAtMost(1f))      // 처음에 살짝 조여 든다
        val alpha = (1f - (p - 0.6f) / 0.4f).coerceIn(0f, 1f)                         // 끝에서 흐려진다
        drawCircle(Color.White, radius, mark.at, alpha, Stroke(1.5.dp.toPx()))
    }
}

/** 확대 배율 표시. 누르면 기본 화각 ↔ 2배. 배율을 바꿀 수 없는 기기에서는 보이지 않는다. */
@Composable
private fun ZoomTag(modifier: Modifier = Modifier) {
    val controller = AppGraph.capture
    val zoom by controller.zoom.collectAsState()
    val range by controller.zoomRange.collectAsState()
    if (!CaptureZoom.available(range.start, range.endInclusive)) return
    Box(
        modifier
            .clickable(
                interactionSource = remember { MutableInteractionSource() }, indication = null,
                onClickLabel = if (CaptureZoom.changed(zoom)) "기본 화각으로" else "2배로 확대",
                onClick = controller::toggleZoom,
            )
            .padding(10.dp),       // 표시보다 넉넉한 누름 영역
    ) { VideoTag(CaptureZoom.label(zoom)) }
}

/** 송출 중 상태: 한 줄 상태, 끊긴 까닭, 서버 수신 확인. */
@Composable
private fun StatusLines(state: CaptureState, receive: ServerReceive, now: Long) {
    val c = Hawk.colors
    Column(Modifier.fillMaxWidth().padding(horizontal = 4.dp), verticalArrangement = Arrangement.spacedBy(2.dp)) {
        Text(CaptureText.status(state, now), style = HawkType.listTitle, color = c.text)
        if (state is CaptureState.Reconnecting) Text(state.reason, style = HawkType.caption, color = c.faint)
        if (CaptureText.keepsFailing(state)) Text(CaptureText.KEEPS_FAILING_HINT, style = HawkType.caption, color = c.warnInk)
        when (receive) {
            ServerReceive.Confirmed -> Text("서버 수신 확인됨", style = HawkType.caption, color = c.okInk)
            ServerReceive.NotYet -> Text("서버가 아직 영상을 받지 못했어요", style = HawkType.caption, color = c.warnInk)
            ServerReceive.Hidden -> Unit
        }
    }
}

private tailrec fun Context.findActivity(): Activity? = when (this) {
    is Activity -> this
    is ContextWrapper -> baseContext.findActivity()
    else -> null
}

/** 지금 화면 방향 (Surface.ROTATION_*). */
@Suppress("DEPRECATION")   // minSdk 26: Context.getDisplay 는 30 부터라 defaultDisplay 를 쓴다
private fun displayRotation(activity: Activity?, view: View): Int =
    view.display?.rotation ?: activity?.windowManager?.defaultDisplay?.rotation ?: Surface.ROTATION_0

private fun openAppSettings(context: Context) {
    val intent = Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.fromParts("package", context.packageName, null))
        .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
    runCatching { context.startActivity(intent) }
}
