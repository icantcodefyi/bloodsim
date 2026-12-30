# bloodsim

An Android simulator for Apple silicon Macs, written in [Blood](https://github.com/anomalyco/blood).

It boots the same Android 15 system image as the stock emulator, on Apple's Hypervisor.framework, with its own virtual hardware. Close the window and it saves; open it again and Android is where you left it, usually in under half a second.

![Android's home screen and Settings running in bloodsim](docs/window.png)

## Results

Medians, on an M4 Pro (12 cores, 24 GB, macOS 27.4) against Android Emulator 37.3.10. Both ran headless with the same system image, four cores, 4 GiB of RAM and the host GPU.

<!-- results -->
<!-- /results -->

The raw samples are in [`bench/`](bench). To repeat them, see [Benchmarks](#benchmarks).

Read these fairly:

- **The stock emulator does more.** It emulates a modem, Bluetooth, audio, cameras and hardware video decoding. bloodsim has none of those, and some of its speed comes from leaving them out.
- **Files were already in the Mac's page cache** on both sides, as they are when you restart something you have just used. The first start after a reboot is slower.
- **Both skip disk flushes.** The stock emulator opens its disks with `cache=unsafe`; bloodsim ignores flush requests. If the Mac loses power, the guest's disk can be damaged either way.
- One machine, one system image, no phone-class workloads. Your numbers will differ.

## Try it

You need an Apple silicon Mac, Xcode's command line tools, [Blood](https://github.com/anomalyco/blood) 0.0.28 and the Android SDK.

```sh
sdkmanager "system-images;android-35;default;arm64-v8a" emulator platform-tools

vmm/build.sh          # builds and signs out/bloodsim
./setup.sh vm         # makes a VM from the SDK's system image
out/bloodsim vm       # opens a window
```

`adb` finds it with `adb connect 127.0.0.1:5601`.

| In the window | |
| --- | --- |
| Click, drag, scroll | Touch |
| Right click or Esc | Back |
| Typing | Hardware keyboard |
| Close, or Cmd-Q | Save and quit |

```
out/bloodsim VM_DIR [--cold] [--headless] [--port N]
```

`--cold` boots from scratch instead of resuming. `--headless` runs without a window and takes commands on standard input: `save`, `quit`, `stop`, `shot FILE`, `tap X Y`, `swipe X0 Y0 X1 Y1 MS`, `key CODE`.

From inside Android, `10.0.2.2` is your Mac, as in the stock emulator.

## What works, and what does not

Works: the display with GPU rendering (OpenGL ES through Google's renderer), touch, keyboard, `adb`, Wi-Fi with internet access, battery status, snapshots of the whole machine including the GPU's state.

Does not work:

- Audio, camera, Bluetooth, telephony, GPS and other sensors, hardware video decoding.
- Incoming network connections, IPv6, and `ping` beyond the gateway. Use `adb forward` for incoming connections.
- The guest's clock after a restore. It carries on from the time of the save. `adb shell cmd network_time_update_service force_refresh` corrects it.
- Google Play images, x86 images, and any API level other than 35: untested.
- Other computers. It needs an Apple silicon Mac.

## How it works

| | |
| --- | --- |
| [`vmm/`](vmm) | The virtual machine: CPUs, interrupt controller, device tree, PCI, and virtio disks, input, vsock and Wi-Fi. |
| [`gfx/`](gfx) | The virtual GPU's devices, the bridge to the renderer, and the window. Details in [`gfx/NOTES.md`](gfx/NOTES.md). |

**Starting is quick because little happens before Android runs.** The kernel, the RAM snapshot and the disks are mapped rather than read, and the guest starts within milliseconds of launch. The renderer starts alongside it, on another thread.

**A snapshot restore does not copy memory.** The saved RAM file is mapped copy-on-write, so pages load as the guest touches them, while a few threads read ahead. Disks are APFS clones, which cost nothing until written.

**`adb` goes through vsock** straight to the guest's daemon, with no network stack in between.

**Wi-Fi is an access point written in Blood.** The guest's own virtual radio joins it, and a small user-mode TCP/IP stack behind it turns the traffic into ordinary Mac sockets. It needs no special privileges.

**The GPU renderer is Google's.** bloodsim loads `libgfxstream_backend.dylib` from the emulator in your SDK and talks to it through a C++ shim, because its interface is C++ only. The window is a small Objective-C++ file. Everything else is Blood. An SDK emulator update can break this: 37.3.10 is the version tested.

## Benchmarks

Close everything heavy first. The stock run **wipes the AVD you name** and replaces its quick-boot snapshot, so make one for the purpose: API 35 AOSP arm64, `hw.cpu.ncore=4`, `hw.ramSize=4096`, 1080×2400 at 420 dpi, `hw.gpu.mode=host`.

```sh
python3 tools/bench.py stock AVD_NAME
python3 tools/bench.py blood "$ANDROID_HOME/system-images/android-35/default/arm64-v8a"
```

Each takes several minutes and writes `out/bench-NAME.json`.

## Tests

```sh
blood test                        # unit tests
python3 tools/window_test.py      # the rest need a VM in vm/
python3 tools/gfxsnap_test.py
python3 tools/net_test.py
```

## Licence

MIT. The header files in `gfx/third_party/gfxstream` come from the Android Open Source Project under the Apache License 2.0. No Android images are included. Android is a trademark of Google LLC; this project is not affiliated with Google.
