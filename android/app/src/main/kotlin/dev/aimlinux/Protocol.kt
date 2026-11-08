package dev.aimlinux

import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.util.UUID

/** Same wire format as AimMac (see PROTOCOL.md). Little endian, first byte = kind. */
object Proto {
    val SERVICE: UUID = UUID.fromString("7E1A0001-3C2B-4F7D-9B61-2A9E5D0C4F10")
    val INPUT: UUID = UUID.fromString("7E1A0002-3C2B-4F7D-9B61-2A9E5D0C4F10")
    val STATUS: UUID = UUID.fromString("7E1A0003-3C2B-4F7D-9B61-2A9E5D0C4F10")
    val CCCD: UUID = UUID.fromString("00002902-0000-1000-8000-00805f9b34fb")

    const val HELLO = 1
    const val AIM = 2
    const val PRESS = 3
    const val RELEASE = 4
    const val RIGHT = 5
    const val SCROLL = 6
    const val CENTER = 7
    const val PAUSE = 8
    const val INFO = 9
    const val MOVE = 10

    private fun buf(kind: Int, size: Int) =
        ByteBuffer.allocate(size).order(ByteOrder.LITTLE_ENDIAN).put(kind.toByte())

    /** UUID goes out in RFC 4122 (big endian) byte order, like Foundation's UUID; kind 1 = phone. */
    fun hello(id: UUID, name: String): ByteArray {
        val n = name.toByteArray().take(40).toByteArray()
        val b = ByteBuffer.allocate(18 + n.size).order(ByteOrder.BIG_ENDIAN)
        b.put(HELLO.toByte()).putLong(id.mostSignificantBits).putLong(id.leastSignificantBits)
        b.put(1).put(n)
        return b.array()
    }

    fun aim(t: Double, az: Float, el: Float): ByteArray =
        buf(AIM, 17).putDouble(t).putFloat(az).putFloat(el).array()

    fun press(t: Double): ByteArray = buf(PRESS, 9).putDouble(t).array()
    fun release(t: Double): ByteArray = buf(RELEASE, 9).putDouble(t).array()
    fun right(t: Double): ByteArray = buf(RIGHT, 9).putDouble(t).array()
    fun scroll(dx: Float, dy: Float): ByteArray = buf(SCROLL, 9).putFloat(dx).putFloat(dy).array()
    fun move(dx: Float, dy: Float): ByteArray = buf(MOVE, 9).putFloat(dx).putFloat(dy).array()
    fun center(): ByteArray = byteArrayOf(CENTER.toByte())
    fun pause(on: Boolean): ByteArray = byteArrayOf(PAUSE.toByte(), if (on) 1 else 0)

    fun info(battery: Int?, model: String): ByteArray {
        val m = model.toByteArray().take(40).toByteArray()
        return byteArrayOf(INFO.toByte(), (battery ?: 255).toByte()) + m
    }
}
