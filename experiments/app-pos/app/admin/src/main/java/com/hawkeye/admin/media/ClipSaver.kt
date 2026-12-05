package com.hawkeye.admin.media

import android.content.ContentValues
import android.content.Context
import android.os.Build
import android.os.Environment
import android.provider.MediaStore
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.withContext
import java.io.File
import java.io.IOException
import java.io.OutputStream

/**
 * 영상을 폰에 저장한다 (사건 클립 내려받기).
 * 안드로이드 10 이상: 갤러리의 Movies/HawkEye 에 넣는다 (권한이 필요 없다). 다 받기 전에는 다른 앱에 보이지 않고,
 * 받다가 실패 · 취소되면 그 항목을 지운다 — 반쪽 파일을 남기지 않는다.
 * 그보다 옛 기기: 권한 없이 쓸 수 있는 앱 폴더(Android/data/…/files/Movies/HawkEye)에 둔다.
 */
object ClipSaver {
    const val FOLDER = "HawkEye"

    /** 저장한 곳을 사람에게 알려 줄 말. */
    val where: String
        get() = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) "갤러리 > $FOLDER" else "앱 폴더 Movies/$FOLDER"

    /** [write] 가 준 스트림에 다 쓰면 저장이 끝난다. write 가 던지면 (취소 포함) 아무것도 남기지 않고 그대로 던진다. */
    suspend fun save(context: Context, fileName: String, write: suspend (OutputStream) -> Unit) = withContext(Dispatchers.IO) {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) saveToGallery(context, fileName, write) else saveToAppFolder(context, fileName, write)
    }

    // 아래 둘은 IO 스레드에서 돈다. 항목 · 파일을 만든 바로 다음 줄부터 try 안이라, 그 사이에 취소가 끼어 정리를 건너뛰는 일이 없다
    // (만들기 · 열기는 중단점이 없는 보통 호출이다 — 취소는 write 안에서만 일어난다).

    private suspend fun saveToGallery(context: Context, fileName: String, write: suspend (OutputStream) -> Unit) {
        val resolver = context.contentResolver
        val values = ContentValues().apply {
            put(MediaStore.Video.Media.DISPLAY_NAME, fileName)
            put(MediaStore.Video.Media.MIME_TYPE, "video/mp4")
            put(MediaStore.Video.Media.RELATIVE_PATH, "${Environment.DIRECTORY_MOVIES}/$FOLDER")
            put(MediaStore.Video.Media.IS_PENDING, 1)
        }
        val uri = resolver.insert(MediaStore.Video.Media.getContentUri(MediaStore.VOLUME_EXTERNAL_PRIMARY), values)
            ?: throw IOException("폰 저장소에 자리를 만들지 못했어요")
        try {
            (resolver.openOutputStream(uri) ?: throw IOException("폰 저장소를 열지 못했어요")).use { write(it) }
            resolver.update(uri, ContentValues().apply { put(MediaStore.Video.Media.IS_PENDING, 0) }, null, null)
        } catch (e: Throwable) {
            withContext(NonCancellable) { runCatching { resolver.delete(uri, null, null) } }
            throw e
        }
    }

    private suspend fun saveToAppFolder(context: Context, fileName: String, write: suspend (OutputStream) -> Unit) {
        val dir = File(context.getExternalFilesDir(Environment.DIRECTORY_MOVIES) ?: throw IOException("폰 저장소를 쓸 수 없어요"), FOLDER)
        val part = File(dir, "$fileName.part")
        try {
            dir.mkdirs()
            part.outputStream().use { write(it) }
            var target = File(dir, fileName)
            var n = 1
            while (target.exists()) target = File(dir, fileName.removeSuffix(".mp4") + " (${n++}).mp4")   // 덮어쓰지 않는다
            if (!part.renameTo(target)) throw IOException("파일 이름을 바꾸지 못했어요")
        } catch (e: Throwable) {
            withContext(NonCancellable) { part.delete() }
            throw e
        }
    }
}
