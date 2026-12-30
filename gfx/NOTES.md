# Driving Google's host GPU renderer from Blood

`libgfxstream_backend.dylib` from the installed SDK emulator (37.3.10) runs inside the simulator's own process. The three goldfish devices the guest talks to are plain Blood; a C++ shim starts the renderer and a small Cocoa file shows its window. Device tests run with `blood test`; `tools/gfxsnap_test.py` checks a real guest.

Rules that hold here:

- **Callbacks run on renderer threads.** `set_irq` runs under a device lock, so it must not call back into the device.
- **One start per process.** The library keeps global state.
- **Never call `Renderer::finish()` before a save.** It stops the render threads for good. Pause with `pauseAllPreSave`, once.
- **Leave with `_exit`.** The library's static destructors are not safe with threads running.
- **Unknown pipe names** are refused and printed to stderr. Add services in `attach` in `pipe.blood`.
- **The window size passed to `showOpenGLSubwindow` is in points,** for the framebuffer too; the renderer multiplies by the pixel ratio.
- **Loading the library is slow** because of weak-symbol lookups. The simulator re-executes itself once with the libraries in `DYLD_INSERT_LIBRARIES`.

Boot properties the stock emulator sets for this path:

    androidboot.hardware.gltransport=pipe
    androidboot.qemu.gltransport.name=pipe
    androidboot.qemu.gltransport.drawFlushInterval=800
    androidboot.opengles.version=196608
    androidboot.hardware.vulkan=ranchu
    androidboot.qemu.cpuvulkan.version=4206592

Leave out `androidboot.qemu.hwcodec.*`. Stock sets those to 2; they select host video decoding through address-space type 1, which is not implemented here.

## Why there is a C++ shim

`gfx_shim.cc` exists because the dylib exports the renderer only as C++: virtual methods, `std::shared_ptr` and `std::string` by value, and `std::function` callbacks. Blood's FFI cannot express those. It also uses `dlopen`, since a Blood package cannot link against a library outside itself. Device and pipe logic is all in Blood.

`third_party/gfxstream/render-utils` holds unmodified Apache-2.0 headers from gfxstream b66a9ae. `gfxstream/host/features.h` beside them is my own forward declaration. The kernel drivers and qemu glue are GPL-2.0, so only interface facts were taken from them.

## Start sequence

Source: gfxstream b66a9ae, aemu 18a5bae, qemu 09c9c8d (qemu says 37.4.5; no 37.3 branch is public). Checked against 37.3.10 by disassembling `startOpenglesRendererImpl` in `qemu-system-aarch64-headless`.

1. Set `ANDROID_EMULATOR_LAUNCHER_DIR` (finds `lib64/vulkan`), `ANDROID_EMU_VK_ICD=kosmickrisp`, and `LD_LIBRARY_PATH=<emulator>/lib64` (the library searches it itself for `libshadertranslator.dylib`).
2. `dlopen` 11 libraries by absolute path in dependency order with `RTLD_NOW|RTLD_GLOBAL`. They carry no usable rpath, and some symbols bind through the flat namespace.
3. `initLibrary() -> unique_ptr<RenderLib>`; `setLogLevel` (1 fatal to 6 verbose), `setRenderer(HOST=1)`, `setGuestAndroidApiLevel(35)`.
4. Build a `FeatureSet` with the exported copy constructor `_ZN9gfxstream4host10FeatureSetC1ERKS1_` (0x1d18 bytes) and `processFeatureString("Name:enabled", reason)`. This avoids depending on its layout.
5. `setSyncDevice` (6 functions), `setGrallocImplementation(GOLDFISH=1)`, `setDmaOps` (2), `setVmOps` (10), `address_space_set_vm_operations` (flat table; slot 16 map, 17 unmap, 23 gpa to hva), `address_space_set_hw_funcs` (8), `setAddressSpaceDeviceControlOps`, `setWindowOps` (5), `setDisplayOps` (17).
6. `initRenderer(w, h, features, useSubWindow=true) -> shared_ptr<Renderer>`.
7. `injectConsoleAgents` with a stand-in. The address-space code reads two ints from `AndroidHwConfig` through factory slot 23, then slot 2: 0xa8 write buffer size (1048576) and 0xac write step (4096).
8. `AddressSpaceGraphicsContext::setConsumer(ConsumerInterface)` with 10 `std::function`s.

Vtables dumped from the dylib match the headers in order: RenderLib 17 slots, RenderChannel 10, Renderer 49. The last two Renderer methods in the headers (`addressSpaceGraphicsConsumerWaitForPause`, `...CancelPreSave`) are missing in 37.3.10 and must not be called.

The `opengles` pipe service is not in the dylib. It lives in Google's qemu binary, so `pipe.blood` implements it over `createRenderChannel`, `tryWrite`, `tryRead`, `setWantedEvents` and `setEventCallback`.

An SDK emulator update can break steps 4, 5, 7 and the vtable order. Recheck them after one.

## goldfish_pipe v2

MMIO 0x0a060000, `google,android-pipe`, SPI 0x14 level. All registers are 32-bit.

| Offset | Register | Meaning |
| --- | --- | --- |
| 0x00 | CMD | write a pipe id: run the command in its page |
| 0x04 / 0x08 | SIGNAL_BUFFER high / low | array of `{u32 id, u32 flags}` |
| 0x0c | SIGNAL_BUFFER_COUNT | its capacity (64) |
| 0x14 / 0x18 | OPEN_BUFFER high / low | `{u64 command_page, u32 rw_max}` |
| 0x24 | VERSION | driver writes 4, reads 2; the read resets the device |
| 0x30 | GET_SIGNALLED | read: fill the buffer, return the count; IRQ drops when none remain |

Command page, with `rw_max` = 336 in the Linux driver:

    0  s32 cmd        4  s32 id      8  s32 status     12 reserved
    16 u32 buffers    20 s32 consumed
    24 u64 ptrs[rw_max]              24 + 8*rw_max  u32 sizes[rw_max]

- Commands: 1 OPEN, 2 CLOSE, 3 POLL, 4 WRITE, 5 WAKE_ON_WRITE, 6 READ, 7 WAKE_ON_READ.
- Errors: -1 INVAL, -2 AGAIN, -3 NOMEM, -4 IO. Poll bits: 1 in, 2 out, 4 hang-up. Wake flags: 1 closed, 2 read, 4 write.
- OPEN takes its page from OPEN_BUFFER; later commands reuse it.
- The first write names the service: `pipe:<name>[:<args>]\0`. Only the bytes through the NUL are consumed.
- A host-closed pipe answers IO to everything but CLOSE. CLOSE of an unknown id returns 0.
- `GLProcessPipe`: write u32 100, read a u64 process id; closing it frees that process's host objects.
- `refcount`: write a u32 colour-buffer handle; closing drops the last reference.
- `opengles`: a u32 of client flags, then packets of `{u32 opcode, u32 total_size, args}`.

Not implemented: the pipe DMA commands. `GlDma` is therefore left out of the feature list; stock enables it.

## goldfish_sync

MMIO 0x0a070000, size 0x2000, `google,goldfish-sync`, SPI 0x15 level.

| Offset | Register | Meaning |
| --- | --- | --- |
| 0x00 | BATCH_COMMAND | read: next host command into the batch page, all zero when empty (IRQ drops) |
| 0x04 | BATCH_GUESTCOMMAND | write: run the guest command page |
| 0x08 / 0x0c | batch page low / high | reads back |
| 0x10 / 0x14 | guest page low / high | reads back |
| 0x18 | INIT | write: drop pending commands |

- Host command: `{u64 timeline, u64 reply_handle, u32 cmd, u32 arg}`. Used: 3 TIMELINE_INC, 4 DESTROY_TIMELINE.
- Guest command: `{u64 cmd, u64 glsync, u64 thread, u64 timeline}`. Used: 5 TRIGGER_HOST_WAIT.
- Commands 1 CREATE_TIMELINE and 2 CREATE_FENCE want a guest reply. Only upstream tests send them, so they are stubbed.

## goldfish_address_space (PCI)

Vendor 0x607d, device 0xf153, revision 1. BAR0: 4 KiB, 32-bit memory. BAR1 (with BAR2): 64-bit memory, 8 GiB in stock. The driver uses no interrupt. Stock places BAR1 at 0x800000000.

| Offset | Register | Offset | Register |
| --- | --- | --- | --- |
| 0 | COMMAND | 28 | PING (write a handle) |
| 4 | STATUS | 32 / 36 | PING_INFO_ADDR low / high |
| 8 | GUEST_PAGE_SIZE (always 16384 here) | 40 | HANDLE |
| 12 / 16 | BLOCK_SIZE low / high | 44 / 48 | PHYS_START low / high |
| 20 / 24 | BLOCK_OFFSET low / high | | |

- Commands: 1 ALLOCATE_BLOCK, 2 DEALLOCATE_BLOCK, 3 GEN_HANDLE, 4 DESTROY_HANDLE, 5 TELL_PING_INFO_ADDR.
- STATUS after allocate and free: 0, 12 ENOMEM (offset reads all ones) or 22 EINVAL. Commands 3 to 5 return 0 here. qemu returns ENOSYS, which the driver ignores.
- Ping page: `{u64 phys_addr, size, metadata, wait_phys_addr; u32 wait_flags, direction}`.
- The first ping on a handle picks its type through `metadata`: 0 graphics, 1 media, 5 host memory, 6 shared slots. The host leaves 0, or -1 on failure.
- Graphics pings after that: 0 GET_RING, 1 GET_BUFFER, 2 SET_VERSION, 3 NOTIFY_AVAILABLE, 4 GET_CONFIG.
- Host memory pings after that: 1 allocate, 2 free, with the guest-physical address and size.
