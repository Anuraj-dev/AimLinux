import QtQuick
import Quickshell
import Quickshell.Io
import qs.Commons

// Owns the AimLinux receiver process. One instance per shell (keepLoaded), so the
// receiver survives bar/plugin hot-reloads; the bar widget is only a view onto it.
//
// Lifecycle invariants:
// - Exactly one receiver per service: start() is a no-op while one is running, and the
//   receiver itself holds a flock so a stray second copy exits at once.
// - stop() sends SIGTERM (SIGINT is inherited as ignored from the shell, so it is useless),
//   then SIGKILL after a grace period.
// - The receiver sets PR_SET_PDEATHSIG, so a shell crash/restart never orphans it.
Item {
  id: root
  property var shell: null
  property var manifest: null
  // Pushed by the bar widget (its shell.json entry). Use applySettings(), not assignment.
  property var settings: ({})

  readonly property string defaultReceiver: "/home/raja/Projects/AimLinux/receiver/aimlinux.py"

  // phase: off | starting | ready | approval | connected
  property string phase: "off"
  property string device: ""
  property string lastError: ""
  property bool wanted: false
  readonly property bool running: proc.running

  property bool _restartPending: false
  property bool _autoStartHandled: false
  property string _launchedArgv: ""

  function setting(k, d) {
    var v = settings ? settings[k] : undefined
    return (v === undefined || v === null || v === "") ? d : v
  }

  function argv() {
    var range = Math.round(Number(setting("range", 28)))
    if (!isFinite(range)) range = 28
    range = Math.max(10, Math.min(60, range))
    var smooth = String(setting("smoothing", "medium"))
    if (["low", "medium", "high"].indexOf(smooth) === -1) smooth = "medium"
    var a = ["python3", "-u", String(setting("receiverPath", defaultReceiver)), "--notify-approve",
             "--range", String(range), "--smooth", smooth]
    var m = String(setting("monitor", "")).trim()
    if (m !== "") a.push("--monitor", m)
    if (setting("invertX", false) === true) a.push("--invert-x")
    if (setting("invertY", false) === true) a.push("--invert-y")
    if (setting("approveAll", false) === true) a.push("--approve-all")
    return a
  }

  function _launch() {
    var a = argv()
    _launchedArgv = JSON.stringify(a)
    lastError = ""
    device = ""
    phase = "starting"
    proc.command = a
    proc.running = true
  }

  function start() {
    wanted = true
    if (proc.running) return
    _launch()
  }

  function stop() {
    wanted = false
    _restartPending = false
    if (proc.running) {
      proc.signal(15)
      killTimer.restart()
    } else {
      phase = "off"
      device = ""
    }
  }

  function toggle() {
    if (wanted || proc.running) stop()
    else start()
  }

  function statusText() {
    return phase + (device !== "" ? " " + device : "") + (lastError !== "" && phase === "off" ? " (" + lastError + ")" : "")
  }

  // Called by the widget whenever its settings change (every monitor's instance pushes the
  // same object, so only a real argv change restarts the receiver).
  function applySettings(s) {
    settings = s || ({})
    // The widget may push an empty object before its shell.json entry arrives, so honor
    // autoStart the first time it is seen true rather than only on the first push.
    if (!_autoStartHandled && setting("autoStart", false) === true) {
      _autoStartHandled = true
      if (!wanted) start()
      return
    }
    if (proc.running && wanted && JSON.stringify(argv()) !== _launchedArgv) {
      _restartPending = true
      proc.signal(15)
      killTimer.restart()
    }
  }

  // Receiver output (device names come from the phone) shown on one line, bounded.
  function _clean(text, limit) {
    return String(text).replace(/[\u0000-\u001f\u007f]/g, " ").trim().substring(0, limit || 64)
  }

  function handle(line) {
    if (line.indexOf("AimLinux ready") === 0) { phase = "ready"; return }
    if (line.indexOf("Approval needed: ") === 0) { device = _clean(line.substring(17)); phase = "approval"; return }
    if (line.indexOf("Connected: ") === 0) { device = _clean(line.substring(11)); phase = "connected"; return }
    if (line.indexOf("Allowed: ") === 0) { device = _clean(line.substring(9)); phase = "connected"; return }
    if (line.indexOf("Denied: ") === 0 || line.indexOf("Disconnected: ") === 0) { device = ""; phase = "ready"; return }
  }

  Timer {
    id: killTimer
    interval: 3000
    onTriggered: if (proc.running) proc.signal(9)
  }

  Process {
    id: proc
    stdout: SplitParser { onRead: function(l) { root.handle(l) } }
    stderr: SplitParser {
      onRead: function(l) {
        var t = l.trim()
        // Python warnings and tracebacks are noise for the tooltip; keep the last real message.
        if (t !== "" && t.indexOf("Warning") === -1 && t.indexOf("  ") !== 0) root.lastError = root._clean(t, 200)
      }
    }
    onExited: function(code, status) {
      killTimer.stop()
      root.device = ""
      if (root._restartPending && root.wanted) {
        root._restartPending = false
        Qt.callLater(root._launch)
        return
      }
      root._restartPending = false
      // An exit we asked for is not an error; an unexpected one keeps the receiver's message.
      if (!root.wanted) root.lastError = ""
      else if (root.lastError === "") root.lastError = "receiver exited (" + code + ")"
      root.wanted = false
      root.phase = "off"
    }
  }

  Component.onDestruction: if (proc.running) proc.signal(15)

  ShellIpc {
    target: "raja.aimlinux"
    function start(): void { root.start() }
    function stop(): void { root.stop() }
    function toggle(): void { root.toggle() }
    function status(): string { return root.statusText() }
  }
}
