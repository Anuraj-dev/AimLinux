import QtQuick
import Quickshell
import qs.Commons
import qs.Ui

// View onto the AimLinux service. The service owns the receiver process and the
// `omarchy-shell raja.aimlinux start|stop|toggle|status` IPC target; a widget exists per
// monitor and is recreated on every hot-reload, so it must not own either.
BarWidget {
  id: root
  moduleName: "raja.aimlinux"

  readonly property var svc: bar && bar.shell ? bar.shell.serviceFor("raja.aimlinux") : null
  readonly property string phase: svc ? svc.phase : "off"
  readonly property string tip: {
    if (!svc) return "AimLinux: service not loaded"
    if (phase === "connected") return "AimLinux: connected to " + svc.device + " (click to stop)"
    if (phase === "approval") return "AimLinux: allow " + svc.device + "? Answer the notification"
    if (phase === "ready") return "AimLinux: waiting for phone (click to stop)"
    if (phase === "starting") return "AimLinux: starting…"
    return svc.lastError !== "" ? "AimLinux: off. " + svc.lastError : "AimLinux: off (click to start)"
  }

  function pushSettings() {
    if (svc && typeof svc.applySettings === "function") svc.applySettings(root.settings)
  }

  // The bar tooltip is a snapshot taken on hover; refresh it when state changes under the pointer.
  // `bar` is the plugin facade, so re-show through its public API rather than host internals.
  function refreshTooltip() {
    if (root.bar && btn.tooltipHovered) root.bar.showTooltip(btn, root.tip)
  }

  onSettingsChanged: pushSettings()
  onSvcChanged: pushSettings()
  onTipChanged: refreshTooltip()
  Component.onCompleted: pushSettings()

  implicitWidth: btn.implicitWidth
  implicitHeight: btn.implicitHeight

  BarIconButton {
    id: btn
    anchors.fill: parent
    bar: root.bar
    text: ""
    tooltipText: root.tip
    dimmed: root.phase === "off"
    active: root.phase === "connected" || root.phase === "approval"
    useActiveColor: true
    onPressed: function(button) {
      if (button === Qt.LeftButton && root.svc) root.svc.toggle()
    }
  }
}
