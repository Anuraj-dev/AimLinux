package dev.aimlinux

import android.annotation.SuppressLint
import android.bluetooth.BluetoothAdapter
import android.bluetooth.BluetoothDevice
import android.bluetooth.BluetoothGatt
import android.bluetooth.BluetoothGattCallback
import android.bluetooth.BluetoothGattCharacteristic
import android.bluetooth.BluetoothGattDescriptor
import android.bluetooth.BluetoothManager
import android.bluetooth.BluetoothProfile
import android.bluetooth.le.ScanCallback
import android.bluetooth.le.ScanFilter
import android.bluetooth.le.ScanResult
import android.bluetooth.le.ScanSettings
import android.content.Context
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.os.ParcelUuid
import android.os.SystemClock
import java.util.UUID

/**
 * Bluetooth LE client: finds the AimLinux receiver, connects, says hello and streams input.
 * All state changes and callbacks are delivered on the main thread.
 */
@SuppressLint("MissingPermission")
class AimLink(private val ctx: Context, private val onChange: () -> Unit) {
    enum class State { NO_BLUETOOTH, IDLE, SCANNING, CONNECTING, WAITING_APPROVAL, READY, DENIED }

    var state = State.IDLE
        private set
    var computerName = ""
        private set
    var remotePaused = false
        private set

    /** address -> label of receivers seen while scanning */
    val found = LinkedHashMap<String, String>()

    private val main = Handler(Looper.getMainLooper())
    private val prefs = ctx.getSharedPreferences("aimlinux", Context.MODE_PRIVATE)
    private val adapter: BluetoothAdapter? = ctx.getSystemService(BluetoothManager::class.java)?.adapter

    private var gatt: BluetoothGatt? = null
    private var input: BluetoothGattCharacteristic? = null
    private var status: BluetoothGattCharacteristic? = null
    private var scanning = false
    private var wantConnected = false

    private val queue = ArrayDeque<ByteArray>()
    private var latestAim: ByteArray? = null
    private var busy = false

    val pairedAddress: String? get() = prefs.getString("paired", null)

    private val deviceId: UUID by lazy {
        prefs.getString("deviceId", null)?.let(UUID::fromString)
            ?: UUID.randomUUID().also { prefs.edit().putString("deviceId", it.toString()).apply() }
    }

    private fun set(s: State) {
        if (state != s) {
            state = s
            onChange()
        }
    }

    // ---- lifecycle ------------------------------------------------------

    /** Start looking for the receiver; connects by itself to the one paired before. */
    fun start() {
        wantConnected = true
        if (adapter == null || !adapter.isEnabled) return set(State.NO_BLUETOOTH)
        if (state == State.READY || state == State.CONNECTING || state == State.WAITING_APPROVAL) return
        scan()
    }

    fun stop() {
        wantConnected = false
        stopScan()
        gatt?.close()
        gatt = null
        queue.clear()
        latestAim = null
        busy = false
        set(State.IDLE)
    }

    fun forget() {
        prefs.edit().remove("paired").apply()
        stop()
    }

    fun pair(address: String) {
        prefs.edit().putString("paired", address).apply()
        connect(address)
    }

    private fun scan() {
        val scanner = adapter?.bluetoothLeScanner ?: return set(State.NO_BLUETOOTH)
        if (scanning) return
        val filter = ScanFilter.Builder().setServiceUuid(ParcelUuid(Proto.SERVICE)).build()
        val settings = ScanSettings.Builder().setScanMode(ScanSettings.SCAN_MODE_LOW_LATENCY).build()
        scanning = true
        scanner.startScan(listOf(filter), settings, scanCb)
        set(State.SCANNING)
    }

    private fun stopScan() {
        if (!scanning) return
        scanning = false
        adapter?.bluetoothLeScanner?.stopScan(scanCb)
    }

    private val scanCb = object : ScanCallback() {
        override fun onScanResult(type: Int, r: ScanResult) {
            val addr = r.device.address
            val label = r.scanRecord?.deviceName ?: r.device.name ?: "Computer"
            found[addr] = "$label  ($addr)"
            if (addr == pairedAddress) connect(addr) else onChange()
        }
    }

    private fun connect(address: String) {
        stopScan()
        gatt?.close()
        set(State.CONNECTING)
        val dev: BluetoothDevice = adapter!!.getRemoteDevice(address)
        gatt = dev.connectGatt(ctx, false, gattCb, BluetoothDevice.TRANSPORT_LE)
    }

    // ---- GATT -----------------------------------------------------------

    private val gattCb = object : BluetoothGattCallback() {
        override fun onConnectionStateChange(g: BluetoothGatt, st: Int, newState: Int) {
            main.post {
                if (g !== gatt) return@post
                if (newState == BluetoothProfile.STATE_CONNECTED) {
                    if (!g.requestMtu(185)) g.discoverServices()
                } else {
                    g.close()
                    gatt = null
                    input = null
                    status = null
                    queue.clear()
                    latestAim = null
                    busy = false
                    remotePaused = false
                    if (wantConnected) {
                        set(State.SCANNING)
                        main.postDelayed({ if (wantConnected && gatt == null) scan() }, 800)
                    } else set(State.IDLE)
                }
            }
        }

        override fun onMtuChanged(g: BluetoothGatt, mtu: Int, st: Int) {
            main.post { if (g === gatt) g.discoverServices() }
        }

        override fun onServicesDiscovered(g: BluetoothGatt, st: Int) {
            main.post {
                if (g !== gatt) return@post
                val svc = g.getService(Proto.SERVICE)
                input = svc?.getCharacteristic(Proto.INPUT)
                status = svc?.getCharacteristic(Proto.STATUS)
                val s = status
                if (input == null || s == null) return@post stop()
                g.setCharacteristicNotification(s, true)
                val d = s.getDescriptor(Proto.CCCD)
                if (Build.VERSION.SDK_INT >= 33) {
                    g.writeDescriptor(d, BluetoothGattDescriptor.ENABLE_NOTIFICATION_VALUE)
                } else {
                    @Suppress("DEPRECATION")
                    d.value = BluetoothGattDescriptor.ENABLE_NOTIFICATION_VALUE
                    @Suppress("DEPRECATION")
                    g.writeDescriptor(d)
                }
            }
        }

        override fun onDescriptorWrite(g: BluetoothGatt, d: BluetoothGattDescriptor, st: Int) {
            main.post {
                if (g !== gatt) return@post
                set(State.WAITING_APPROVAL)
                send(Proto.hello(deviceId, Build.MODEL ?: "Android"), force = true)
            }
        }

        override fun onCharacteristicWrite(g: BluetoothGatt, c: BluetoothGattCharacteristic, st: Int) {
            main.post {
                busy = false
                pump()
            }
        }

        @Deprecated("API < 33")
        override fun onCharacteristicChanged(g: BluetoothGatt, c: BluetoothGattCharacteristic) {
            @Suppress("DEPRECATION")
            val v = c.value ?: return
            main.post { onStatus(v) }
        }

        override fun onCharacteristicChanged(g: BluetoothGatt, c: BluetoothGattCharacteristic, v: ByteArray) {
            main.post { onStatus(v) }
        }
    }

    private fun onStatus(v: ByteArray) {
        if (v.size < 2) return
        remotePaused = v[1].toInt() != 0
        computerName = String(v, 2, v.size - 2)
        set(
            when (v[0].toInt()) {
                1 -> State.READY
                2 -> State.DENIED
                else -> State.WAITING_APPROVAL
            }
        )
        onChange()
    }

    // ---- sending --------------------------------------------------------

    /** Seconds on the same clock as sensor timestamps. */
    fun now(): Double = SystemClock.elapsedRealtimeNanos() / 1e9

    fun send(data: ByteArray, force: Boolean = false) {
        if (!force && state != State.READY) return
        queue.addLast(data)
        pump()
    }

    /** Aim samples are only worth sending fresh: the newest replaces any waiting one. */
    fun sendAim(t: Double, az: Float, el: Float) {
        if (state != State.READY || remotePaused) return
        latestAim = Proto.aim(t, az, el)
        pump()
    }

    private fun pump() {
        if (busy) return
        val g = gatt ?: return
        val c = input ?: return
        val data = queue.removeFirstOrNull() ?: latestAim?.also { latestAim = null } ?: return
        c.writeType = BluetoothGattCharacteristic.WRITE_TYPE_NO_RESPONSE
        val ok = if (Build.VERSION.SDK_INT >= 33) {
            g.writeCharacteristic(c, data, BluetoothGattCharacteristic.WRITE_TYPE_NO_RESPONSE) == 0
        } else {
            @Suppress("DEPRECATION")
            c.value = data
            @Suppress("DEPRECATION")
            g.writeCharacteristic(c)
        }
        if (ok) busy = true else main.postDelayed({ pump() }, 5)
    }

    fun press() = send(Proto.press(now()))
    fun release() = send(Proto.release(now()))
    fun rightClick() = send(Proto.right(now()))
    fun center() = send(Proto.center())
    fun scroll(dx: Float, dy: Float) = send(Proto.scroll(dx, dy))
    fun move(dx: Float, dy: Float) = send(Proto.move(dx, dy))
    fun setPaused(on: Boolean) = send(Proto.pause(on))
    fun sendInfo(battery: Int?) = send(Proto.info(battery, Build.MODEL ?: "Android"))
}
