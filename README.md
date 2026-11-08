# AimLinux

Use your Android phone as a laser pointer and trackpad for your Linux desktop. Aim the top edge of the phone at the screen and the cursor follows; hold the pad to press, release to click, hold longer to drag. Bluetooth LE only: no Wi-Fi, no server, no account.

A Linux + Android port of [AimMac](https://github.com/Coolerwave/AimMac). It speaks the same wire protocol ([PROTOCOL.md](PROTOCOL.md)).

## Parts

| Path | What |
|---|---|
| `receiver/aimlinux.py` | Linux receiver. Python 3 + PyGObject, no pip. BlueZ GATT peripheral; cursor, clicks and scroll through a `/dev/uinput` absolute mouse. |
| `android/` | Kotlin app, no AndroidX/Compose, minSdk 26. |
| `plugin/raja.aimlinux/` | [Omarchy](https://omarchy.org) shell plugin: bar icon to turn the receiver on/off, with settings. |

## Receiver

Needs BlueZ with LE peripheral support, `python-gobject`, membership of the `input` group (for `/dev/uinput`), and Bluetooth powered on.

```bash
python3 receiver/aimlinux.py
```

Options: `--range N` (degrees of turn to reach the screen edge; lower is faster), `--smooth low|medium|high`, `--monitor NAME`, `--size WxH` (non-Hyprland), `--invert-x`, `--invert-y`, `--notify-approve` (approve new phones from a desktop notification), `--approve-all` (insecure), `--forget`.

The first connection from a phone asks for approval (terminal prompt, or notification with `--notify-approve`). Approved devices are stored in `~/.config/aimlinux/trusted.json`. Monitors are auto-detected on Hyprland; aim past the edge to reach others. Only one receiver runs at a time (lock file).

## Android app

```bash
cd android
./gradlew assembleDebug     # needs the Android SDK; set sdk.dir in local.properties
adb install -r app/build/outputs/apk/debug/app-debug.apk
```

Open the app, allow Bluetooth, tap **Pair** next to your computer, approve on the computer. **Center** re-aims the middle of the screen, **Mode: Trackpad** turns the phone into a trackpad, the right strip scrolls.

## Omarchy plugin

```bash
./install-plugin.sh
```

Copies the plugin to `~/.config/omarchy/plugins/`, points it at this checkout, enables it, adds it to the bar and restarts the shell. Then:

- **Left-click** the pointer icon: start/stop the receiver. Hover for status (off, starting, waiting for phone, approval, connected).
- **CLI:** `omarchy-shell raja.aimlinux start|stop|toggle|status`.
- **Settings** (widget settings; changing one restarts the receiver): start with the shell, range, smoothing, monitor, invert X/Y, skip approval, receiver path.
- New phones are approved from an Allow/Deny desktop notification.

After editing plugin files run `omarchy restart shell`; saving alone does not reliably reload them.

## Status

Tested on Arch/Hyprland 0.56 with a real Android phone: pairing, aiming, tap, right-click, scroll, trackpad mode, and the plugin toggle. Not yet tested on other compositors or distros.

## Ideas / next

- Smoother aiming (connection priority, 2M PHY, game rotation vector, receiver-side smoothing)
- Show connected phone/battery in the plugin tooltip
- Virtual device currently registers as a joystick (`js0`)
- Release build and signing for the APK
