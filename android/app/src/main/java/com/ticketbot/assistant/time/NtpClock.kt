package com.ticketbot.assistant.time

import android.os.SystemClock
import java.net.DatagramPacket
import java.net.DatagramSocket
import java.net.InetAddress

data class NtpResult(
    val server: String,
    val offsetMs: Long,
    val rttMs: Long,
)

class NtpClock(
    private val wallNow: () -> Long = { System.currentTimeMillis() },
    private val monoNow: () -> Long = { SystemClock.elapsedRealtime() },
) {
    @Volatile
    var offsetMs: Long = 0L
        private set

    @Volatile
    var synced: Boolean = false
        private set

    @Volatile
    private var anchorWall: Long = wallNow()

    @Volatile
    private var anchorMono: Long = monoNow()

    fun syncedNowMillis(): Long {
        val elapsed = monoNow() - anchorMono
        return anchorWall + elapsed + offsetMs
    }

    fun sync(
        servers: List<String> = listOf("ntp.aliyun.com", "ntp.tencent.com"),
        samples: Int = 3,
        timeoutMs: Int = 2000,
    ): NtpResult? {
        for (server in servers) {
            var bestOffset: Long? = null
            var bestRtt = Long.MAX_VALUE
            for (i in 0 until samples) {
                val res = queryOnce(server, timeoutMs)
                if (res != null && res.rttMs < bestRtt) {
                    bestRtt = res.rttMs
                    bestOffset = res.offsetMs
                }
            }
            if (bestOffset != null) {
                offsetMs = bestOffset
                anchorWall = wallNow()
                anchorMono = monoNow()
                synced = true
                return NtpResult(server = server, offsetMs = bestOffset, rttMs = bestRtt)
            }
        }
        return null
    }

    private fun queryOnce(host: String, timeoutMs: Int): NtpResult? {
        return try {
            DatagramSocket().use { socket ->
                socket.soTimeout = timeoutMs
                val address = InetAddress.getByName(host)
                val buffer = ByteArray(48)
                buffer[0] = 0x1B // LI=0, VN=3, Mode=3 (client)

                val t1 = wallNow()
                val t1Mono = monoNow()
                writeTimestamp(buffer, 40, t1)

                val request = DatagramPacket(buffer, buffer.size, address, 123)
                socket.send(request)

                val response = DatagramPacket(buffer, buffer.size)
                socket.receive(response)
                val t4Mono = monoNow()
                val rtt = (t4Mono - t1Mono).coerceAtLeast(0L)
                val t4 = t1 + rtt

                val t2 = readTimestamp(buffer, 32)
                val t3 = readTimestamp(buffer, 40)
                val offset = ((t2 - t1) + (t3 - t4)) / 2L
                NtpResult(server = host, offsetMs = offset, rttMs = rtt)
            }
        } catch (_: Exception) {
            null
        }
    }

    companion object {
        private const val OFFSET_1900_TO_1970 = 2208988800L

        private fun writeTimestamp(buf: ByteArray, offset: Int, timeMs: Long) {
            val seconds = timeMs / 1000L + OFFSET_1900_TO_1970
            val fraction = ((timeMs % 1000L) * 0x100000000L) / 1000L
            buf[offset] = (seconds shr 24).toByte()
            buf[offset + 1] = (seconds shr 16).toByte()
            buf[offset + 2] = (seconds shr 8).toByte()
            buf[offset + 3] = seconds.toByte()
            buf[offset + 4] = (fraction shr 24).toByte()
            buf[offset + 5] = (fraction shr 16).toByte()
            buf[offset + 6] = (fraction shr 8).toByte()
            buf[offset + 7] = fraction.toByte()
        }

        private fun readTimestamp(buf: ByteArray, offset: Int): Long {
            val seconds = ((buf[offset].toLong() and 0xFFL) shl 24) or
                ((buf[offset + 1].toLong() and 0xFFL) shl 16) or
                ((buf[offset + 2].toLong() and 0xFFL) shl 8) or
                (buf[offset + 3].toLong() and 0xFFL)
            val fraction = ((buf[offset + 4].toLong() and 0xFFL) shl 24) or
                ((buf[offset + 5].toLong() and 0xFFL) shl 16) or
                ((buf[offset + 6].toLong() and 0xFFL) shl 8) or
                (buf[offset + 7].toLong() and 0xFFL)
            return (seconds - OFFSET_1900_TO_1970) * 1000L + (fraction * 1000L) / 0x100000000L
        }
    }
}
