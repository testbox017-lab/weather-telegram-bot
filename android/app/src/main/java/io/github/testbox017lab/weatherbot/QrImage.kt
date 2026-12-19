package io.github.testbox017lab.weatherbot

import android.content.Context
import android.graphics.ImageDecoder
import android.net.Uri
import com.google.zxing.BarcodeFormat
import com.google.zxing.BinaryBitmap
import com.google.zxing.DecodeHintType
import com.google.zxing.MultiFormatReader
import com.google.zxing.RGBLuminanceSource
import com.google.zxing.common.HybridBinarizer
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

/**
 * QR-код со снимка экрана (кнопка «🖼 QR из фото»): когда /app add прислан на этот же телефон и камерой его
 * не отсканировать. Картинка из системного Photo Picker (без разрешений), программный bitmap (из hardware-bitmap
 * пиксели не прочитать), уменьшение до ~1600 px — снимки экранов большие, а QR на них крупный.
 */
object QrImage {
    private const val MAX_SIDE = 1600

    /** Текст QR-кода или null, если на картинке его не нашлось. */
    suspend fun decode(ctx: Context, uri: Uri): String? = withContext(Dispatchers.Default) {
        val bitmap = runCatching {
            ImageDecoder.decodeBitmap(ImageDecoder.createSource(ctx.contentResolver, uri)) { decoder, info, _ ->
                decoder.allocator = ImageDecoder.ALLOCATOR_SOFTWARE
                val side = maxOf(info.size.width, info.size.height)
                if (side > MAX_SIDE) {
                    val k = MAX_SIDE.toDouble() / side
                    decoder.setTargetSize((info.size.width * k).toInt().coerceAtLeast(1), (info.size.height * k).toInt().coerceAtLeast(1))
                }
            }
        }.getOrNull() ?: return@withContext null
        val pixels = IntArray(bitmap.width * bitmap.height)
        bitmap.getPixels(pixels, 0, bitmap.width, 0, 0, bitmap.width, bitmap.height)
        val source = RGBLuminanceSource(bitmap.width, bitmap.height, pixels)
        bitmap.recycle()
        val hints = mapOf(
            DecodeHintType.TRY_HARDER to true,
            DecodeHintType.POSSIBLE_FORMATS to listOf(BarcodeFormat.QR_CODE),
        )
        runCatching { MultiFormatReader().decode(BinaryBitmap(HybridBinarizer(source)), hints).text }.getOrNull()
    }
}
