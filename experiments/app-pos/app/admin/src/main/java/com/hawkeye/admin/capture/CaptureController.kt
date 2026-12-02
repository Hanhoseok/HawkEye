package com.hawkeye.admin.capture

import android.Manifest
import android.annotation.SuppressLint
import android.content.Context
import android.content.pm.PackageManager
import android.graphics.SurfaceTexture
import android.hardware.camera2.CameraAccessException
import android.hardware.camera2.CameraCharacteristics
import android.hardware.camera2.CameraManager
import android.hardware.camera2.CaptureRequest
import android.hardware.camera2.params.MeteringRectangle
import android.media.MediaCodecList
import android.os.SystemClock
import android.util.Size
import androidx.core.content.ContextCompat
import com.hawkeye.admin.data.ApiClient
import com.hawkeye.admin.domain.CaptureBackoff
import com.hawkeye.admin.domain.CaptureProfile
import com.hawkeye.admin.domain.CaptureRules
import com.hawkeye.admin.domain.CaptureServer
import com.hawkeye.admin.domain.CaptureState
import com.hawkeye.admin.domain.CaptureZoom
import com.hawkeye.admin.domain.PublishTarget
import com.hawkeye.admin.domain.dropReason
import com.hawkeye.admin.domain.scrubReason
import com.hawkeye.admin.domain.usableTargets
import io.github.thibaultbee.streampack.core.elements.sources.video.camera.CameraException
import io.github.thibaultbee.streampack.core.elements.sources.video.camera.CameraSettings
import io.github.thibaultbee.streampack.core.elements.sources.video.camera.ICameraSource
import io.github.thibaultbee.streampack.core.streamers.single.VideoConfig
import io.github.thibaultbee.streampack.core.streamers.single.VideoOnlySingleStreamer
import io.github.thibaultbee.streampack.core.streamers.single.cameraVideoOnlySingleStreamer
import io.github.thibaultbee.streampack.ext.srt.configuration.mediadescriptor.SrtMediaDescriptor
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.filter
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.flow.merge
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull
import kotlin.math.abs

/**
 * 촬영 탭의 송출을 맡는다 (앱에 하나, AppGraph.capture). 카메라 → H.264 → MPEG-TS → SRT 는 StreamPack 이 한다.
 *
 * - 화면([state], [streamer])과 서비스([run])가 같은 객체를 본다. 화면이 사라져도 송출은 서비스가 잇는다.
 * - StreamPack 은 끊기면 스스로 다시 붙지 않는다. [run] 이 간격을 늘려 가며 다시 붙는다.
 * - 송출 주소(계정 포함)는 여기 메모리에만 있다. 상태 문구에 넣기 전에 [scrubReason] 으로 지운다.
 */
class CaptureController(
    private val context: Context,
    private val api: () -> ApiClient,
    private val clock: () -> Long = SystemClock::elapsedRealtime,
    savedZoom: () -> Float = { 1f },
    private val saveZoom: (Float) -> Unit = {},
) {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)

    /** 스트리머 호출(만들기·설정·시작·중지·해제)의 순서를 지킨다. */
    private val mutex = Mutex()

    private val _state = MutableStateFlow<CaptureState>(CaptureState.Idle)
    val state: StateFlow<CaptureState> = _state.asStateFlow()

    private val _streamer = MutableStateFlow<VideoOnlySingleStreamer?>(null)

    /** 미리보기가 붙을 스트리머. 카메라를 열지 않았으면 null. */
    val streamer: StateFlow<VideoOnlySingleStreamer?> = _streamer.asStateFlow()

    private val _cameraProblem = MutableStateFlow<String?>(null)

    /** 미리보기용 카메라를 열지 못한 까닭 (권한 없음·1080p 미지원 등). 열렸으면 null. 송출 실패([state])와는 따로 둔다. */
    val cameraProblem: StateFlow<String?> = _cameraProblem.asStateFlow()

    private val _zoom = MutableStateFlow(1f)

    /** 지금 확대 배율 (1 = 기본 화각). 미리보기를 두 손가락으로 벌리거나 [toggleZoom] 으로 바뀐다. 보내는 영상도 같이 바뀐다. */
    val zoom: StateFlow<Float> = _zoom.asStateFlow()

    private val _zoomRange = MutableStateFlow(1f..1f)

    /** 이 카메라가 낼 수 있는 배율 범위. 카메라를 열기 전이거나 확대를 못 하는 기기는 1..1. */
    val zoomRange: StateFlow<ClosedFloatingPointRange<Float>> = _zoomRange.asStateFlow()

    /** 쓰려는 배율 = 마지막으로 맞춘 값 (폰에 기억한다). 새로 연 카메라는 기본 화각이라, 카메라가 돈 뒤에 이 값으로 되돌린다 ([restoreZoom]). */
    private var wantedZoom = savedZoom()
    private var zoomSaveJob: Job? = null
    private val zoomListener = object : CameraSettings.Zoom.OnZoomChangedListener {
        override fun onZoomChanged(zoomRatio: Float) {      // 카메라 쪽 스레드에서 온다
            _zoom.value = zoomRatio
            scope.launch {
                wantedZoom = zoomRatio
                zoomSaveJob?.cancel()
                zoomSaveJob = launch {       // 손가락을 벌리는 도중의 값은 적지 않는다
                    delay(ZOOM_SAVE_MS)
                    saveZoom(zoomRatio)
                }
            }
        }
    }

    private var focusResetJob: Job? = null

    private val _target = MutableStateFlow<PublishTarget?>(null)

    /** 지금 송출 중이거나 마지막으로 송출한 곳 (화면·알림에는 cameraId 만 쓴다). */
    val target: StateFlow<PublishTarget?> = _target.asStateFlow()

    /** 송출을 시작한 화면 방향 (Surface.ROTATION_90 또는 270). 송출 중에는 화면도 이 방향으로 둔다. */
    var rotation = 0
        private set
    private var runJob: Job? = null

    /** 촬영 탭이 보이는가. 보이지 않을 때 송출이 끝나면 카메라를 놓는다. */
    private var previewWanted = false

    /** 미리보기 뷰를 스트리머에서 떼는 일. 화면이 뷰를 만들 때 맡긴다 ([setPreviewDetacher]). */
    private var previewDetacher: (suspend () -> Unit)? = null
    private val lastStopAt = mutableMapOf<String, Long>()

    /** 수신 확인·자리 빼앗김을 물을 서버. 송출 중에는 설정을 바꿔도 송출 주소를 준 서버에 묻는다. */
    private val server = CaptureServer(api)

    /** 이 폰의 그 카메라 송출이 끝난 지 얼마나 됐나 (서버에 닿은 적이 없으면 null). */
    fun ownStopAgoMs(cameraId: String): Long? = lastStopAt[cameraId]?.let { clock() - it }

    fun hasCameraPermission(): Boolean =
        ContextCompat.checkSelfPermission(context, Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED

    /** 서버가 알려 주는 송출 주소 (계정 포함 — 화면은 메모리에만 둔다). 실패하면 ApiException 등을 던진다. */
    suspend fun loadTargets(): List<PublishTarget> {
        val from = api()
        return usableTargets(from.publishTargets()).also { server.onLoaded(from) }
    }

    /** 촬영 탭이 보일 때 부른다: 카메라를 열고 고정 설정을 적용한다. 미리보기는 화면이 [streamer] 에 붙인다. */
    fun openCamera() {
        previewWanted = true
        scope.launch {
            mutex.withLock { if (previewWanted) _cameraProblem.value = ensureStreamer() }
        }
    }

    /**
     * 촬영 탭이 가려질 때(다른 탭·앱이 뒤로) 부른다: 송출 중이 아니면 카메라를 놓는다.
     * 송출 중이면 그대로 둔다 — 미리보기는 뷰가 창에서 가려지며 스스로 멈추고, 카메라는 송출이 계속 쓴다.
     */
    fun closeCameraIfIdle() {
        previewWanted = false
        scope.launch {
            mutex.withLock {
                if (_state.value.capturing || previewWanted) return@withLock
                releaseStreamer()
            }
        }
    }

    /**
     * 미리보기 뷰를 스트리머에서 떼는 일을 맡긴다 (뷰가 사라지면 [clearPreviewDetacher]). 카메라를 놓기 직전에만 부른다.
     *
     * 송출을 이어 가는 동안에는 뷰를 떼지 않는다: PreviewView.setVideoSourceProvider(null) 은 그 카메라에 '해제 예약'을 걸어,
     * 다음에 미리보기를 붙이는 순간 송출 중인 카메라가 닫힌다 (StreamPack 3.2.1 AbstractPreviewableSource.requestRelease).
     * 반대로 놓은 스트리머를 뷰가 붙든 채 남으면, 앱이 다시 보일 때 뷰가 그 카메라를 다시 열려 든다.
     *
     * 그래서 송출 중에 촬영 탭을 떠난 뷰는 떼지 못한 채 남는다 (스트리머의 소스 흐름을 구독한 채). 카메라를 놓으면 함께 사라진다.
     * 뷰 하나를 앱 컨텍스트로 만들어 탭에 다시 넣어 쓰는 방식은 에뮬레이터에서 송출이 멎어 쓰지 않는다 (docs/design.md §12).
     */
    fun setPreviewDetacher(detach: suspend () -> Unit) {
        previewDetacher = detach
    }

    fun clearPreviewDetacher(detach: suspend () -> Unit) {
        if (previewDetacher === detach) previewDetacher = null
    }

    /** 송출 실패 안내를 닫는다. */
    fun clearFailure() {
        if (_state.value is CaptureState.Failed) _state.value = CaptureState.Idle
    }

    /** 배율 표시를 눌렀을 때: 바꿔 둔 배율이면 기본 화각으로, 기본 화각이면 2배로. */
    fun toggleZoom() {
        val range = _zoomRange.value
        applyZoom(CaptureZoom.onTap(_zoom.value, range.start, range.endInclusive))
    }

    /**
     * 기억해 둔 배율로 되돌린다. 카메라가 돌기 시작한 뒤(미리보기 시작, 송출 시작)에 부른다 —
     * 새로 연 카메라는 기본 화각이고, 카메라 세션이 돌기 전에는 배율을 넣을 수 없다. 아무 스레드에서나 불러도 된다.
     */
    fun restoreZoom() {
        scope.launch {
            val range = _zoomRange.value
            val want = wantedZoom.coerceIn(range.start, range.endInclusive)
            if (abs(want - _zoom.value) >= 0.01f) applyZoom(want)
        }
    }

    @SuppressLint("MissingPermission")   // 스트리머가 있다 = 권한을 확인하고 카메라를 열었다
    private fun applyZoom(ratio: Float) {
        val zoom = cameraZoom(_streamer.value) ?: return
        scope.launch {
            // 한도를 둔다: 안드로이드 10 이하의 구현은 카메라의 답을 기다리는데, 세션이 돌지 않으면 답이 오지 않는다
            runCatching { withTimeoutOrNull(ZOOM_WAIT_MS) { zoom.setZoomRatio(ratio) } }
        }
    }

    private fun cameraZoom(s: VideoOnlySingleStreamer?): CameraSettings.Zoom? = cameraSettings(s)?.zoom

    private fun cameraSettings(s: VideoOnlySingleStreamer?): CameraSettings? =
        (s?.videoInput?.sourceFlow?.value as? ICameraSource)?.settings

    /**
     * 미리보기를 눌러 초점을 맞췄을 때 부른다 (맞추는 일은 미리보기 뷰가 한다): 잠시 뒤 평소 상태로 되돌린다.
     *
     * StreamPack 3.2.1 은 눌러 맞춘 뒤 스스로 돌아오지 않는다. 초점을 '한 번 맞추고 고정' 으로, 초점 · 밝기 기준을 누른 자리로 바꾼 채 둔다
     * (자동 해제는 제 작업을 스스로 취소해 돌지 않고, 돌아도 모드와 기준 자리는 그대로다). 그대로 두면 거치해 둔 폰을 한 번 스친 것만으로
     * 초점과 밝기가 그 자리에 묶인 채 송출된다. 그래서 여기서 연속 자동 초점과 화면 전체 기준으로 되돌린다.
     */
    fun focusTouched() {
        val s = _streamer.value ?: return
        focusResetJob?.cancel()
        focusResetJob = scope.launch {
            delay(FOCUS_HOLD_MS)
            if (_streamer.value === s) resetFocus(s)
        }
    }

    @SuppressLint("MissingPermission")   // 스트리머가 있다 = 권한을 확인하고 카메라를 열었다
    private suspend fun resetFocus(s: VideoOnlySingleStreamer) {
        val settings = cameraSettings(s) ?: return
        val whole = listOf(MeteringRectangle(0, 0, 0, 0, 0))      // 무게 0 = 기준 자리 없음 (카메라 기본값)
        runCatching {
            withTimeoutOrNull(FOCUS_RESET_WAIT_MS) {
                settings.focusMetering.cancelFocusAndMetering()
                if (settings.focus.maxNumOfMeteringRegions > 0) settings.focus.setMeteringRegions(whole)
                if (settings.exposure.maxNumOfMeteringRegions > 0) settings.exposure.setMeteringRegions(whole)
                if (settings.whiteBalance.maxNumOfMeteringRegions > 0) settings.whiteBalance.setMeteringRegions(whole)
                // StreamPack 이 카메라를 열 때 넣는 초점 모드와 같다 (CameraSource: 되는 기기면 연속 자동 초점)
                if (CaptureRequest.CONTROL_AF_MODE_CONTINUOUS_VIDEO in settings.focus.availableAutoModes) {
                    settings.focus.setAutoMode(CaptureRequest.CONTROL_AF_MODE_CONTINUOUS_VIDEO)
                }
            }
        }
    }

    /**
     * 송출 시작. 앱이 보이는 상태(버튼을 누른 때)에서만 부른다 — 안드로이드 14 는 카메라 서비스를 뒤에서 시작할 수 없다.
     * landscapeRotation = 지금 화면의 가로 방향 (Surface.ROTATION_90 또는 270). 송출 중에는 이 방향으로 고정한다.
     */
    fun start(target: PublishTarget, landscapeRotation: Int) {
        if (_state.value.capturing) return
        server.onStart()
        _target.value = target
        rotation = landscapeRotation
        _state.value = CaptureState.Starting
        try {
            CaptureService.start(context)
        } catch (e: Exception) {   // 뒤에서 시작하려 함 (IllegalStateException) 등
            _state.value = CaptureState.Failed("앱을 연 상태에서 시작해 주세요")
        }
    }

    /** 송출 중지 (화면의 버튼, 알림의 '중지'). */
    fun stop() {
        val job = runJob
        if (job != null) job.cancel() else if (_state.value.capturing) _state.value = CaptureState.Idle
    }

    /** 서비스가 포그라운드로 올라가지 못했을 때. */
    internal fun failStart(reason: String) {
        if (runJob == null) _state.value = CaptureState.Failed(reason)
    }

    /**
     * 송출하고, 끊기면 다시 붙는다. [CaptureService] 가 부르고, 끝나면(중지·실패) 돌아온다.
     * 서비스가 죽어 이 코루틴이 취소돼도 연결을 닫고 상태를 되돌린다.
     */
    internal suspend fun run() {
        val target = _target.value ?: return
        if (runJob != null) return
        runJob = currentCoroutineContext()[Job]
        val backoff = CaptureBackoff()
        var attempt = 0
        var notLiveSince = clock()
        var liveEndedAt: Long? = null      // 이 폰의 송출이 서버에서 끝난 때 (한 번도 '송출 중' 이 아니었으면 null)
        var failure: String? = null
        try {
            while (failure == null) {
                val openProblem = mutex.withLock { ensureStreamer() }
                val s = _streamer.value
                if (openProblem != null || s == null) {
                    failure = openProblem ?: "카메라를 열지 못했어요"
                    break
                }
                var liveForMs = 0L
                val cause: Throwable? = try {
                    val before = s.throwableFlow.value
                    mutex.withLock {
                        s.setTargetRotation(rotation)
                        s.startStream(SrtMediaDescriptor(host = target.host, port = target.port, streamId = target.streamId))
                    }
                    val connectedAt = clock()
                    // 서버가 계정·겹침으로 거절하면 붙은 직후에 끊는다. 잠깐 지켜본 뒤에야 '송출 중' 으로 알린다.
                    val running = withTimeoutOrNull(START_WAIT_MS) { s.isStreamingFlow.first { it } } != null
                    var dropped = if (!running) Drop(s.throwableFlow.value.takeIf { it !== before })
                    else withTimeoutOrNull(CONFIRM_MS) { awaitDrop(s, before) }
                    if (dropped == null) {
                        _state.value = CaptureState.Live(sinceMs = connectedAt)
                        restoreZoom()       // 촬영 탭이 가려진 채 카메라를 새로 열었을 때 (보이는 동안은 미리보기가 돌 때 이미 되돌렸다)
                        attempt = 0
                        dropped = awaitDrop(s, before)
                        liveForMs = clock() - connectedAt
                        notLiveSince = clock()
                        liveEndedAt = notLiveSince
                    }
                    dropped.cause
                } catch (e: CancellationException) {
                    throw e
                } catch (t: Throwable) {
                    t
                }
                mutex.withLock { closeStream(s) }
                if (cause != null && isCameraFailure(cause)) {
                    mutex.withLock { releaseStreamer() }     // 망가진 카메라 연결을 다시 쓰지 않는다. 다음에 새로 연다
                    failure = "카메라를 쓸 수 없어요: ${scrubReason(cause.message)}"
                    break
                }
                attempt++
                val reason = dropReason(cause?.message)
                val waitSec = (backoff.nextDelayMs(liveForMs) / 1000).toInt().coerceAtLeast(1)
                for (left in waitSec downTo 1) {
                    _state.value = CaptureState.Reconnecting(attempt, left, reason)
                    delay(1000)
                }
                // 다시 붙지 못한 채 오래됐는데 서버는 그 카메라를 받고 있다 = 다른 폰이 자리를 차지했다. 빼앗으려 들지 않는다.
                if (CaptureRules.displaced(clock() - notLiveSince, serverSaysStreaming(target.cameraId))) {
                    failure = "다른 폰이 이 카메라로 송출 중이라 멈췄어요"
                    break
                }
                _state.value = CaptureState.Reconnecting(attempt, 0, reason)
            }
        } finally {
            if (_state.value is CaptureState.Live) liveEndedAt = clock()       // 송출 중에 멈춤
            withContext(NonCancellable) {
                mutex.withLock {
                    _streamer.value?.let { closeStream(it) }
                    if (!previewWanted) releaseStreamer()      // 촬영 탭이 보이지 않으면 카메라도 놓는다
                }
                // 내 송출이 서버에 남긴 '송출 중' 만 봐준다. 붙지 못하고 끝났으면(계정 틀림·다른 폰이 차지) 봐줄 것이 없다
                liveEndedAt?.let { lastStopAt[target.cameraId] = it }
                runJob = null
                _state.value = failure?.let { CaptureState.Failed(it) } ?: CaptureState.Idle
            }
        }
    }

    /** 서버가 그 카메라를 받고 있는가. 녹화가 꺼진 서버나 물어보지 못했을 때는 null. */
    suspend fun serverSaysStreaming(cameraId: String): Boolean? = runCatching {
        server.toAsk(_state.value.capturing).config().streams.firstOrNull { it.cameraId == cameraId }?.live?.streaming
    }.getOrNull()

    // --- 내부 (mutex 를 잡고 부른다) ---

    /** 스트리머가 없으면 만든다. 못 만들면 사유를 돌려준다. */
    @SuppressLint("MissingPermission")   // hasCameraPermission 으로 확인한다
    private suspend fun ensureStreamer(): String? {
        if (_streamer.value != null) return null
        if (!hasCameraPermission()) return "카메라 권한이 필요해요"
        return try {
            val cameraId = backCameraId() ?: return "뒤쪽 카메라를 찾지 못했어요"
            unsupportedReason(cameraId)?.let { return it }
            val s = cameraVideoOnlySingleStreamer(context, cameraId = cameraId)
            try {
                // 프로파일은 정하지 않는다 (기기가 지원하는 것). 비트레이트 자동 조절기도 넣지 않는다 — 5Mbps 그대로.
                s.setVideoConfig(
                    VideoConfig(
                        mimeType = CaptureProfile.MIME,
                        startBitrate = CaptureProfile.BITRATE_BPS,
                        resolution = Size(CaptureProfile.WIDTH, CaptureProfile.HEIGHT),
                        fps = CaptureProfile.FPS,
                        gopDurationInS = CaptureProfile.KEYFRAME_SEC,
                    ),
                )
            } catch (t: Throwable) {
                runCatching { s.release() }
                throw t
            }
            _streamer.value = s
            val zoom = cameraZoom(s)
            _zoomRange.value = runCatching { zoom?.availableRatioRange?.let { it.lower..it.upper } }.getOrNull() ?: 1f..1f
            _zoom.value = 1f        // 새로 연 카메라는 기본 화각이다
            zoom?.addListener(zoomListener)
            null
        } catch (e: CancellationException) {
            throw e
        } catch (t: Throwable) {
            "카메라를 열지 못했어요: ${scrubReason(t.message)}"
        }
    }

    private suspend fun releaseStreamer() {
        val s = _streamer.value ?: return
        runCatching { previewDetacher?.invoke() }      // 놓은 스트리머를 뷰가 붙든 채 남지 않게, 먼저 뗀다
        cameraZoom(s)?.removeListener(zoomListener)
        focusResetJob?.cancel()
        _streamer.value = null
        _zoomRange.value = 1f..1f
        _zoom.value = 1f
        runCatching { s.release() }
    }

    private suspend fun closeStream(s: VideoOnlySingleStreamer) {
        runCatching { s.stopStream() }
        runCatching { s.close() }
    }

    private class Drop(val cause: Throwable?)

    /** 송출이 끊길 때까지 기다린다: 새 오류가 오거나, 송출·연결 상태가 꺼지면 끊긴 것이다. */
    private suspend fun awaitDrop(s: VideoOnlySingleStreamer, before: Throwable?): Drop = merge(
        s.throwableFlow.filter { it != null && it !== before }.map { Drop(it) },
        s.isStreamingFlow.filter { !it }.map { Drop(s.throwableFlow.value.takeIf { t -> t !== before }) },
        s.isOpenFlow.filter { !it }.map { Drop(s.throwableFlow.value.takeIf { t -> t !== before }) },
    ).first()

    private fun isCameraFailure(t: Throwable): Boolean =
        t is CameraException || t is CameraAccessException || t is SecurityException

    private fun backCameraId(): String? {
        val manager = context.getSystemService(CameraManager::class.java) ?: return null
        return manager.cameraIdList.firstOrNull {
            manager.getCameraCharacteristics(it).get(CameraCharacteristics.LENS_FACING) == CameraCharacteristics.LENS_FACING_BACK
        }
    }

    /** 1080p 30fps H.264 를 못 하는 기기면 사유. 낮춰서 보내지 않는다 (추적 설정이 1920x1080 기준이다). */
    private fun unsupportedReason(cameraId: String): String? {
        val no = "이 폰은 1080p 30fps 송출을 지원하지 않아요"
        val manager = context.getSystemService(CameraManager::class.java) ?: return no
        val ch = manager.getCameraCharacteristics(cameraId)
        val sizes = ch.get(CameraCharacteristics.SCALER_STREAM_CONFIGURATION_MAP)
            ?.getOutputSizes(SurfaceTexture::class.java).orEmpty()
        if (sizes.none { it.width == CaptureProfile.WIDTH && it.height == CaptureProfile.HEIGHT }) return no
        val fps = ch.get(CameraCharacteristics.CONTROL_AE_AVAILABLE_TARGET_FPS_RANGES).orEmpty()
        if (fps.none { it.upper >= CaptureProfile.FPS }) return no
        val encoder = MediaCodecList(MediaCodecList.REGULAR_CODECS).codecInfos.any { info ->
            info.isEncoder && info.supportedTypes.any { it.equals(CaptureProfile.MIME, ignoreCase = true) } &&
                runCatching {
                    info.getCapabilitiesForType(CaptureProfile.MIME).videoCapabilities
                        ?.areSizeAndRateSupported(CaptureProfile.WIDTH, CaptureProfile.HEIGHT, CaptureProfile.FPS.toDouble())
                }.getOrNull() == true
        }
        return if (encoder) null else no
    }

    private companion object {
        /** 붙은 뒤 이만큼 버텨야 '송출 중' 으로 본다. */
        const val CONFIRM_MS = 1_500L

        /** startStream 이 돌아온 뒤 송출 상태가 켜지기를 기다리는 한도. */
        const val START_WAIT_MS = 3_000L

        /** 배율을 넣고 카메라의 답을 기다리는 한도. */
        const val ZOOM_WAIT_MS = 2_000L

        /** 배율이 이만큼 그대로면 폰에 적는다. */
        const val ZOOM_SAVE_MS = 500L

        /** 눌러 맞춘 초점 · 밝기를 이만큼 둔 뒤 평소 상태로 되돌린다. */
        const val FOCUS_HOLD_MS = 5_000L

        /** 되돌리는 요청들의 답을 기다리는 한도. */
        const val FOCUS_RESET_WAIT_MS = 3_000L
    }
}
