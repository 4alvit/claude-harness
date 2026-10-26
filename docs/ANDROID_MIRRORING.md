# Optional Android mirroring with scrcpy

`scrcpy` provides a visible Android display on the computer. It complements
[ARTEMIS](ARTEMIS.md): ARTEMIS supplies scoped automation and evidence, while
scrcpy is an explicit operator window. It is not an additional worker tool or
an alternative acceptance receipt. Installing the harness does not install or
start it automatically.

## Install and verify

From the stable harness installation directory:

```bash
python3 bin/android-mirror install
python3 bin/android-mirror check
```

The helper pins the official **scrcpy 5.0.1** static archive for native macOS
arm64, macOS x86_64 or Linux x86_64. It uses direct HTTPS, verifies the archive
size and SHA-256 before extraction, rejects links and unsafe archive paths,
checks both executable architectures, and records every installed file hash.
An already verified installation is reused. Other platforms fail explicitly;
the helper does not choose an unreviewed package or install global dependencies.

The runtime resides in `.vendor/scrcpy-5.0.1/`, including its matched ADB and
server. Nothing in that directory belongs in a source commit. To reuse an
already downloaded **official archive**, add
`install --archive /absolute/path/to/scrcpy-macos-aarch64-v5.0.1.tar.gz`.
The same hash and architecture checks apply. `--root /absolute/harness/path`
before the subcommand selects the installation directory explicitly.

`check` only examines local files. It does not start ADB, scan USB devices,
contact Android, or demonstrate that a particular device supports mirroring.
The runtime's own `scrcpy --version` and `scrcpy --help` likewise do not qualify
a live screen. See the [official macOS installation guide](https://github.com/Genymobile/scrcpy/blob/v5.0.1/doc/macos.md)
and [release assets](https://github.com/Genymobile/scrcpy/releases/tag/v5.0.1).

## View or control one selected device

First obtain the intended device's exact serial from your existing authorized
ADB connection. Replace the placeholders below. A TCP-connected device's ADB
serial may be `address:port`; that is still a device identifier, not permission
to connect to a new target.

```bash
# View only; disables input, audio, clipboard synchronization and power-on.
python3 bin/android-mirror view --serial EXACT_SERIAL --seconds 300

# Explicit interactive input; audio and clipboard synchronization stay disabled.
python3 bin/android-mirror control --serial EXACT_SERIAL --seconds 300
```

Both modes require an explicit serial. They select the existing local ADB
server at `127.0.0.1:5037`. If your ARTEMIS connection uses another loopback port,
pass that same value with `--adb-port PORT`; the helper never reads helper
credentials, silently chooses a device, enables wireless debugging, or pairs a
new device. Inherited `ANDROID_SERIAL`, ADB endpoint overrides, provider keys
and scrcpy server paths are not passed through.

The default viewing limit is five minutes; `--seconds` accepts 1 through 3,600.
The window stays in the foreground. Close it or press Ctrl-C to finish. A host
watchdog also bounds startup and cleanup: the process gets the viewing limit
plus 15 seconds, with the existing bounded mobile process-group cleanup after
timeout or interruption. Launching requires the project's supported process
controls: Python 3.13+ on macOS or Python 3.11+ on Linux.

For manual `control`, stop other input workers targeting the same device first.
This operator helper does not acquire ARTEMIS's Android-identity lease and
cannot verify application scope from a serial alone. Prefer ARTEMIS for agent
execution that needs its target identity, package boundaries and action
receipts. Even view-only mode transfers and executes scrcpy's temporary server
on the selected authorized device; it does not install a persistent APK, but
it is not a zero-effect device query.

## Troubleshooting

- **Not installed:** run the explicit installer. `check` never downloads files.
- **Hash or receipt mismatch:** preserve the existing runtime for inspection;
  the helper refuses to overwrite an unknown installation.
- **Unsupported architecture:** use the native terminal/Python architecture.
  The macOS arm64 package must report arm64 for both `scrcpy` and `adb`.
- **Unauthorized or missing device:** verify USB debugging and the existing
  ADB authorization with the device owner. Select the exact serial and local
  ADB port. Do not enable TCP debugging as an automatic repair.
- **Black or unavailable screen:** unlock the device manually if required;
  protected content, Android version and device firmware can limit capture.
- **Input works in neither mode:** `view` intentionally cannot send input.
  Use `control` only for the intended interactive operation. Some device builds
  require additional input permissions; the helper does not grant them.

The [official connection guide](https://github.com/Genymobile/scrcpy/blob/v5.0.1/doc/connection.md)
describes serial selection and USB/TCP differences. The offline regression
suite covers archive integrity, extraction, inherited environment overrides,
exact target selection and view/control flags; these are not live device tests.
