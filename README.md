<h1 align="center">AimLinux</h1>

<p align="center">
  Your Android phone as a laser pointer and trackpad for Linux, over Bluetooth LE.<br />
  Aim the top edge of the phone at the screen and the cursor follows.
</p>

<p align="center">
  <a href="#receiver">Receiver</a>
  ·
  <a href="#android-app">Android app</a>
  ·
  <a href="#omarchy-plugin">Omarchy plugin</a>
  ·
  <a href="PROTOCOL.md">Protocol</a>
</p>

AimLinux gives your Linux desktop a cursor controlled by your phone. In aim mode, hold the big pad to press and release it to click. Hold it for more than a third of a second to drag. Switch the phone to trackpad mode and it slides like a touchpad. It is a Linux and Android port of [AimMac](https://github.com/Coolerwave/AimMac) and speaks the same wire protocol.

The receiver is a Python 3 script that runs on your desktop. It talks to BlueZ over the system D-Bus and creates a virtual mouse through `/dev/uinput`. It needs BlueZ with LE peripheral support, PyGObject, Bluetooth switched on, and your user in the `input` group. The phone side is a Kotlin app for Android 8.0 or newer. Nothing goes over Wi-Fi, and the project has no server or account.

## What you get

- **Cursor from a virtual mouse.** The receiver creates a uinput device called `AimLinux pointer` with absolute axes that span the whole desktop. The compositor receives real pointer motion, so hover and drag work like a normal mouse.
- **Aim from the phone's motion.** Gravity sets up and down, so the vertical aim never drifts. The gyroscope adds left and right turns, so the aim works however you roll the phone.
- **Tunable response.** `--range` sets how many degrees of turn reach the screen edge, 28 by default. `--smooth`, `--invert-x` and `--invert-y` adjust the response.
- **Trackpad mode.** The phone sends relative moves in pixels, so you slide to move and tap to click.
- **Approval before control.** A new phone waits until you approve it. You answer a `y/N` prompt in the terminal, or an Allow or Deny desktop notification with `--notify-approve`. Approved phones are saved in `~/.config/aimlinux/trusted.json`.
- **Bar icon on Omarchy.** A shell plugin puts a pointer icon on the bar. Click it to start or stop the receiver. Hover to see whether it is off, starting, waiting for a phone, asking for approval, or connected.
- **Bluetooth LE only.** The receiver is a BlueZ GATT peripheral, and the Android app declares no INTERNET permission.

## Installation

| Part | Needs | Install |
| --- | --- | --- |
| **Receiver** | Python 3, PyGObject, BlueZ with LE peripheral support, Bluetooth on | `python3 receiver/aimlinux.py` |
| **Android app** | Android 8.0 or newer with Bluetooth LE and a gyroscope, and the Android SDK to build | Build from `android/` |
| **Omarchy plugin** | Omarchy with its `omarchy` command, and the receiver | `./install-plugin.sh` |

### Receiver

Turn Bluetooth on, then run the receiver from a terminal:

```sh
python3 receiver/aimlinux.py
```

It runs in the foreground and stops on Ctrl+C. It holds a lock file in `$XDG_RUNTIME_DIR`, so only one receiver runs at a time.

If it cannot open `/dev/uinput`, add your user to the `input` group, or grant access with:

```sh
sudo setfacl -m u:$USER:rw /dev/uinput
```

On Hyprland the receiver finds your monitors by itself. On other desktops, pass the screen size with `--size WxH`. The cursor then covers that one screen.

### Android app

Build the app with the Android SDK. Set `sdk.dir` in `android/local.properties`, which git ignores.

```sh
cd android
./gradlew assembleDebug
adb install -r app/build/outputs/apk/debug/app-debug.apk
```

Open the app and allow Bluetooth. Tap `Pair` next to your computer, then approve the phone on the computer.

- `Center` re-aims the middle of the screen.
- `Mode: Trackpad` turns the phone into a trackpad. `Mode: Aim` switches back.
- The strip on the right scrolls.

### Omarchy plugin

Run the install script from this checkout:

```sh
./install-plugin.sh
```

It copies the plugin to `~/.config/omarchy/plugins/raja.aimlinux`, points it at this checkout's receiver, enables it, places it on the bar after the audio icon, and restarts the shell.

- Left-click the pointer icon to start or stop the receiver. Hover to see its state.
- `omarchy-shell raja.aimlinux start|stop|toggle|status` does the same from a terminal.
- Settings include starting with the shell, range, smoothing, monitor, inverting X and Y, skipping approval, and the receiver script path. Changing a setting restarts the receiver.
- New phones are approved from an Allow or Deny desktop notification.

After you edit the plugin files, run `omarchy restart shell`. Saving them alone does not reliably reload the plugin.

## Receiver options

| Option | Default | What it does |
| --- | --- | --- |
| `--range N` | `28` | Degrees of turn to reach the screen edge. `18` is fast, `40` is precise. |
| `--smooth` | `medium` | Smoothing level: `low`, `medium` or `high`. |
| `--monitor NAME` | Focused monitor | Monitor to aim at. Turn further to reach the others. |
| `--size WxH` | Not needed on Hyprland | Screen size for desktops other than Hyprland. |
| `--invert-x`, `--invert-y` | Off | Flip the horizontal or vertical direction. |
| `--notify-approve` | Off | Ask for approval with a desktop notification instead of the terminal. |
| `--approve-all` | Off | Skip the approval prompt. This is insecure. |
| `--forget` | Not applicable | Forget all approved phones and exit. |

## Documentation

- [Wire protocol](PROTOCOL.md): the BLE service, its characteristics, and the packet layout. It is identical to AimMac's.

## License

MIT. See [LICENSE](LICENSE).
