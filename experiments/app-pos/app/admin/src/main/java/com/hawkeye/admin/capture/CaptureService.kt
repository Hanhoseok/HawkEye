package com.hawkeye.admin.capture

import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.net.wifi.WifiManager
import android.os.Build
import android.os.PowerManager
import androidx.core.app.ServiceCompat
import androidx.lifecycle.LifecycleService
import androidx.lifecycle.lifecycleScope
import com.hawkeye.admin.AppGraph
import com.hawkeye.admin.alerts.Notifications
import com.hawkeye.admin.domain.CaptureState
import com.hawkeye.admin.domain.CaptureText
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.launch

/**
 * 앱이 뒤로 가거나 화면이 꺼져도 카메라 송출을 잇는 포그라운드 서비스 (유형 camera).
 * 송출 자체는 [CaptureController] 가 하고, 여기서는 포그라운드 알림과 CPU·와이파이 잠금만 맡는다.
 *
 * START_NOT_STICKY: 시스템이 죽인 뒤 뒤에서 다시 켜지면 카메라 서비스를 시작할 수 없다 (안드로이드 14). 다시 켜지 않는다.
 */
class CaptureService : LifecycleService() {
    private var job: Job? = null
    private var wakeLock: PowerManager.WakeLock? = null
    private var wifiLock: WifiManager.WifiLock? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        super.onStartCommand(intent, flags, startId)
        AppGraph.init(this)
        val controller = AppGraph.capture
        if (intent?.action == ACTION_STOP) {
            controller.stop()
            if (job?.isActive != true) stopSelf()
            return START_NOT_STICKY
        }
        if (job?.isActive == true) return START_NOT_STICKY
        val cameraId = controller.target.value?.cameraId
        if (intent?.action != ACTION_START || cameraId == null || controller.state.value != CaptureState.Starting) {
            stopSelf()      // 화면에서 시작한 것이 아님 (되살아난 서비스 등)
            return START_NOT_STICKY
        }
        Notifications.createChannels(this)
        val title = CaptureText.notificationTitle(cameraId)
        try {
            ServiceCompat.startForeground(
                this, Notifications.CAPTURE_SERVICE_ID, notification(title, "연결하는 중"),
                if (Build.VERSION.SDK_INT >= 30) ServiceInfo.FOREGROUND_SERVICE_TYPE_CAMERA else 0,
            )
        } catch (e: Exception) {   // SecurityException · ForegroundServiceStartNotAllowedException: 앱이 보이지 않거나 카메라 권한이 없음
            controller.failStart("앱을 연 상태에서 시작해 주세요")
            stopSelf()
            return START_NOT_STICKY
        }
        acquireLocks()
        job = lifecycleScope.launch {
            val texts = launch {
                controller.state.map(::notificationText).distinctUntilChanged().collect { text ->
                    runCatching {
                        getSystemService(NotificationManager::class.java)
                            ?.notify(Notifications.CAPTURE_SERVICE_ID, notification(title, text))
                    }
                }
            }
            try {
                controller.run()
            } finally {
                texts.cancel()
                releaseLocks()
                ServiceCompat.stopForeground(this@CaptureService, ServiceCompat.STOP_FOREGROUND_REMOVE)
                stopSelf()
            }
        }
        return START_NOT_STICKY
    }

    override fun onDestroy() {
        job?.cancel()
        releaseLocks()
        super.onDestroy()
    }

    /** 초 단위로 바뀌는 숫자는 넣지 않는다 (알림을 매초 고치지 않게). */
    private fun notificationText(state: CaptureState): String = when (state) {
        is CaptureState.Live -> "서버로 영상을 보내고 있어요"
        is CaptureState.Reconnecting -> "끊겼어요 · 다시 연결하는 중"
        else -> "연결하는 중"
    }

    private fun notification(title: String, text: String) = Notifications.capture(
        this, title, text,
        stop = PendingIntent.getService(
            this, 0, Intent(this, CaptureService::class.java).setAction(ACTION_STOP),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        ),
    )

    /** 화면이 꺼져도 인코딩·전송이 멈추지 않게. 서비스가 끝나면 반드시 놓는다. */
    @Suppress("DEPRECATION")   // WIFI_MODE_FULL_HIGH_PERF: 화면이 꺼진 동안에도 듣는 것은 이 모드뿐이다
    private fun acquireLocks() {
        runCatching {
            wakeLock = getSystemService(PowerManager::class.java)
                ?.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "hawkeye:capture")
                ?.apply { setReferenceCounted(false); acquire() }
        }
        runCatching {
            wifiLock = applicationContext.getSystemService(WifiManager::class.java)
                ?.createWifiLock(WifiManager.WIFI_MODE_FULL_HIGH_PERF, "hawkeye:capture")
                ?.apply { setReferenceCounted(false); acquire() }
        }
    }

    private fun releaseLocks() {
        runCatching { wakeLock?.takeIf { it.isHeld }?.release() }
        runCatching { wifiLock?.takeIf { it.isHeld }?.release() }
        wakeLock = null
        wifiLock = null
    }

    companion object {
        private const val ACTION_START = "com.hawkeye.admin.capture.START"
        private const val ACTION_STOP = "com.hawkeye.admin.capture.STOP"

        /**
         * 앱이 보이는 상태에서만 부른다. startForegroundService 가 아니라 startService 를 쓴다 —
         * 보이는 앱은 서비스를 바로 시작할 수 있고, '몇 초 안에 startForeground 를 부르지 않으면 죽음' 조건이 붙지 않는다.
         * 뒤에서 부르면 IllegalStateException.
         */
        fun start(context: Context) {
            context.startService(Intent(context, CaptureService::class.java).setAction(ACTION_START))
        }
    }
}
