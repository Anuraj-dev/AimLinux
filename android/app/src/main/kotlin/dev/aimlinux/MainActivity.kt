package dev.aimlinux

import android.Manifest
import android.app.Activity
import android.content.Intent
import android.content.IntentFilter
import android.graphics.Color
import android.graphics.Typeface
import android.os.BatteryManager
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.os.VibrationEffect
import android.os.Vibrator
import android.view.Gravity
import android.view.MotionEvent
import android.view.View
import android.view.WindowManager
import android.widget.Button
import android.widget.LinearLayout
import android.widget.TextView
import kotlin.math.abs

/**
 * Aim the top edge of the phone at the screen. Hold the big pad to press, release to click
 * (hold > 1/3 s to drag). In pad mode the phone is a trackpad instead.
 */
class MainActivity : Activity() {
    private val main = Handler(Looper.getMainLooper())
    private lateinit var link: AimLink
    private lateinit var motion: MotionAim
    private lateinit var vibrator: Vibrator

    private lateinit var statusView: TextView
    private lateinit var listBox: LinearLayout
    private lateinit var controls: LinearLayout
    private lateinit var pad: TextView
    private lateinit var pauseBtn: Button
    private lateinit var modeBtn: Button

    private var paused = false
    private var padMode = false
    private var pressing = false

    private val infoTick = object : Runnable {
        override fun run() {
            link.sendInfo(battery())
            main.postDelayed(this, 30_000)
        }
    }

    override fun onCreate(b: Bundle?) {
        super.onCreate(b)
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        vibrator = getSystemService(Vibrator::class.java)
        link = AimLink(this) { runOnUiThread { refresh() } }
        motion = MotionAim(this) { t, az, el -> main.post { link.sendAim(t, az.toFloat(), el.toFloat()) } }
        buildUi()
        requestPerms()
    }

    override fun onResume() {
        super.onResume()
        if (hasPerms()) link.start()
        main.postDelayed(infoTick, 3000)
        refresh()
    }

    override fun onPause() {
        super.onPause()
        main.removeCallbacks(infoTick)
        if (pressing) endPress()
        motion.stop()
        link.stop()
    }

    // ---- permissions ----------------------------------------------------

    private fun perms(): Array<String> =
        if (Build.VERSION.SDK_INT >= 31) arrayOf(Manifest.permission.BLUETOOTH_SCAN, Manifest.permission.BLUETOOTH_CONNECT)
        else arrayOf(Manifest.permission.ACCESS_FINE_LOCATION)

    private fun hasPerms() = perms().all { checkSelfPermission(it) == android.content.pm.PackageManager.PERMISSION_GRANTED }

    private fun requestPerms() {
        if (!hasPerms()) requestPermissions(perms(), 1)
    }

    override fun onRequestPermissionsResult(code: Int, p: Array<out String>, r: IntArray) {
        if (hasPerms()) link.start() else refresh()
    }

    // ---- UI -------------------------------------------------------------

    private fun dp(v: Int) = (v * resources.displayMetrics.density).toInt()

    private fun button(text: String, onClick: () -> Unit) = Button(this).apply {
        this.text = text
        isAllCaps = false
        setOnClickListener { onClick() }
        layoutParams = LinearLayout.LayoutParams(0, dp(52), 1f).apply { setMargins(dp(4), dp(4), dp(4), dp(4)) }
    }

    private fun buildUi() {
        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(Color.rgb(16, 18, 24))
            setPadding(dp(16), dp(32), dp(16), dp(16))
        }
        root.addView(TextView(this).apply {
            text = "AimLinux"
            textSize = 26f
            setTypeface(null, Typeface.BOLD)
            setTextColor(Color.WHITE)
        })
        statusView = TextView(this).apply {
            textSize = 15f
            setTextColor(Color.rgb(170, 178, 190))
            setPadding(0, dp(4), 0, dp(12))
        }
        root.addView(statusView)

        listBox = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        root.addView(listBox)

        controls = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        val row = LinearLayout(this)
        row.addView(button("Center") { haptic(); link.center() })
        row.addView(button("Right click") { haptic(); link.rightClick() })
        pauseBtn = button("Pause") { setPaused(!paused) }
        row.addView(pauseBtn)
        controls.addView(row)
        val row2 = LinearLayout(this)
        modeBtn = button("Mode: Aim") { setPadMode(!padMode) }
        row2.addView(modeBtn)
        row2.addView(button("Forget computer") { link.forget(); refresh() })
        controls.addView(row2)

        val area = LinearLayout(this).apply {
            layoutParams = LinearLayout.LayoutParams(-1, 0, 1f).apply { topMargin = dp(8) }
        }
        pad = TextView(this).apply {
            gravity = Gravity.CENTER
            textSize = 18f
            setTextColor(Color.WHITE)
            setBackgroundColor(Color.rgb(34, 70, 140))
            layoutParams = LinearLayout.LayoutParams(0, -1, 1f)
            setOnTouchListener { _, e -> onPad(e) }
        }
        val strip = TextView(this).apply {
            text = "scroll"
            rotation = 0f
            gravity = Gravity.CENTER
            textSize = 12f
            setTextColor(Color.rgb(170, 178, 190))
            setBackgroundColor(Color.rgb(40, 44, 54))
            layoutParams = LinearLayout.LayoutParams(dp(64), -1).apply { leftMargin = dp(8) }
            setOnTouchListener { _, e -> onStrip(e) }
        }
        area.addView(pad)
        area.addView(strip)
        controls.addView(area)
        controls.layoutParams = LinearLayout.LayoutParams(-1, 0, 1f)
        root.addView(controls)
        setContentView(root)
    }

    private fun refresh() {
        val s = link.state
        statusView.text = when (s) {
            AimLink.State.NO_BLUETOOTH -> "Bluetooth is off. Turn it on."
            AimLink.State.IDLE -> if (hasPerms()) "Idle" else "Allow Bluetooth permission to continue."
            AimLink.State.SCANNING ->
                if (link.pairedAddress != null) "Looking for your computer…" else "Looking for computers running the AimLinux receiver…"
            AimLink.State.CONNECTING -> "Connecting…"
            AimLink.State.WAITING_APPROVAL -> "Waiting for approval — answer the prompt on the computer."
            AimLink.State.READY -> "Connected to ${link.computerName}" + if (link.remotePaused) " (paused there)" else ""
            AimLink.State.DENIED -> "The computer denied this phone. Tap Forget computer and retry."
        }
        listBox.removeAllViews()
        if (s == AimLink.State.SCANNING && link.pairedAddress == null) {
            for ((addr, label) in link.found) {
                listBox.addView(Button(this).apply {
                    text = "Pair  $label"
                    isAllCaps = false
                    setOnClickListener { link.pair(addr) }
                })
            }
        }
        val ready = s == AimLink.State.READY
        controls.visibility = if (ready || link.pairedAddress != null) View.VISIBLE else View.GONE
        controls.alpha = if (ready) 1f else 0.4f
        updateMotion()
        updatePad()
    }

    private fun updatePad() {
        pad.text = if (padMode) "TRACKPAD\nslide to move, tap to click" else "AIM\nhold to press, release to click"
        modeBtn.text = if (padMode) "Mode: Trackpad" else "Mode: Aim"
        pauseBtn.text = if (paused) "Resume" else "Pause"
    }

    private fun updateMotion() {
        if (link.state == AimLink.State.READY && !paused && !padMode && !link.remotePaused) motion.start() else motion.stop()
    }

    private fun setPaused(on: Boolean) {
        paused = on
        link.setPaused(on)
        updateMotion()
        updatePad()
    }

    private fun setPadMode(on: Boolean) {
        padMode = on
        updateMotion()
        updatePad()
    }

    // ---- touch ----------------------------------------------------------

    private var lastX = 0f
    private var lastY = 0f
    private var downAt = 0L
    private var moved = 0f

    private fun onPad(e: MotionEvent): Boolean {
        if (link.state != AimLink.State.READY) return true
        if (!padMode) {
            when (e.actionMasked) {
                MotionEvent.ACTION_DOWN -> beginPress()
                MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL -> endPress()
            }
            return true
        }
        when (e.actionMasked) {
            MotionEvent.ACTION_DOWN -> {
                lastX = e.x; lastY = e.y; downAt = e.eventTime; moved = 0f
            }
            MotionEvent.ACTION_MOVE -> {
                val dx = e.x - lastX
                val dy = e.y - lastY
                lastX = e.x; lastY = e.y
                moved += abs(dx) + abs(dy)
                link.move(dx * GAIN, dy * GAIN)
            }
            MotionEvent.ACTION_UP -> if (moved < dp(10) && e.eventTime - downAt < 300) {
                haptic(); link.press(); main.postDelayed({ link.release() }, 60)
            }
        }
        return true
    }

    private fun beginPress() {
        if (pressing) return
        pressing = true
        haptic()
        link.press()
        // never stay "held" more than 15 s
        main.postDelayed({ if (pressing) endPress() }, 15_000)
    }

    private fun endPress() {
        if (!pressing) return
        pressing = false
        link.release()
    }

    private fun onStrip(e: MotionEvent): Boolean {
        if (link.state != AimLink.State.READY) return true
        when (e.actionMasked) {
            MotionEvent.ACTION_DOWN -> lastY = e.y
            MotionEvent.ACTION_MOVE -> {
                link.scroll(0f, (e.y - lastY) * 1.5f)
                lastY = e.y
            }
        }
        return true
    }

    private fun haptic() {
        if (Build.VERSION.SDK_INT >= 26) vibrator.vibrate(VibrationEffect.createOneShot(15, VibrationEffect.DEFAULT_AMPLITUDE))
    }

    private fun battery(): Int? {
        val i = registerReceiver(null, IntentFilter(Intent.ACTION_BATTERY_CHANGED)) ?: return null
        val level = i.getIntExtra(BatteryManager.EXTRA_LEVEL, -1)
        val scale = i.getIntExtra(BatteryManager.EXTRA_SCALE, -1)
        return if (level < 0 || scale <= 0) null else level * 100 / scale
    }

    companion object {
        const val GAIN = 1.8f
    }
}
