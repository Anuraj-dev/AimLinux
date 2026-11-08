package dev.aimlinux

import android.content.Context
import android.hardware.Sensor
import android.hardware.SensorEvent
import android.hardware.SensorEventListener
import android.hardware.SensorManager
import kotlin.math.asin
import kotlin.math.sqrt

/**
 * Turns phone motion into a pointing direction, like AimMac's MotionAim.
 * The pointing edge is the top of the phone (device +Y).
 *  el comes straight from gravity, so up/down never drifts.
 *  az adds up gyroscope turns around the true vertical, so it works however the phone is rolled.
 *
 * Android's gravity vector points UP (the reaction force), the opposite of iOS.
 */
class MotionAim(ctx: Context, private val onSample: (t: Double, az: Double, el: Double) -> Unit) :
    SensorEventListener {
    private val sm = ctx.getSystemService(SensorManager::class.java)
    private val gravity = sm.getDefaultSensor(Sensor.TYPE_GRAVITY)
    private val accel = sm.getDefaultSensor(Sensor.TYPE_ACCELEROMETER)
    private val gyro = sm.getDefaultSensor(Sensor.TYPE_GYROSCOPE)

    private var gx = 0.0
    private var gy = 0.0
    private var gz = 0.0
    private var haveG = false
    private var az = 0.0
    private var lastT = -1.0
    private var running = false

    val available get() = gyro != null && (gravity != null || accel != null)

    fun start() {
        if (running || !available) return
        running = true
        lastT = -1.0
        val period = 10_000 // 100 Hz
        sm.registerListener(this, gyro, period)
        if (gravity != null) sm.registerListener(this, gravity, period)
        else sm.registerListener(this, accel, period)
    }

    fun stop() {
        if (!running) return
        running = false
        sm.unregisterListener(this)
        haveG = false
    }

    override fun onAccuracyChanged(s: Sensor?, a: Int) {}

    override fun onSensorChanged(e: SensorEvent) {
        when (e.sensor.type) {
            Sensor.TYPE_GRAVITY -> setG(e.values[0].toDouble(), e.values[1].toDouble(), e.values[2].toDouble())
            Sensor.TYPE_ACCELEROMETER -> {
                // no gravity sensor: low-pass the accelerometer
                val k = 0.1
                if (!haveG) setG(e.values[0].toDouble(), e.values[1].toDouble(), e.values[2].toDouble())
                else setG(gx + k * (e.values[0] - gx), gy + k * (e.values[1] - gy), gz + k * (e.values[2] - gz))
            }
            Sensor.TYPE_GYROSCOPE -> if (haveG) gyroStep(e)
        }
    }

    private fun setG(x: Double, y: Double, z: Double) {
        gx = x; gy = y; gz = z; haveG = true
    }

    private fun gyroStep(e: SensorEvent) {
        val n = sqrt(gx * gx + gy * gy + gz * gz)
        if (n < 1.0) return
        val ux = gx / n
        val uy = gy / n
        val uz = gz / n
        val el = Math.toDegrees(asin(uy.coerceIn(-1.0, 1.0)))
        // spin around "up"; positive = turning left
        val wUp = e.values[0] * ux + e.values[1] * uy + e.values[2] * uz
        val t = e.timestamp / 1e9
        if (lastT >= 0) {
            val dt = (t - lastT).coerceIn(0.0, 0.05)
            az += Math.toDegrees(wUp * dt)
            if (az > 360 || az < -360) az %= 360.0
        }
        lastT = t
        onSample(t, az, el)
    }
}
