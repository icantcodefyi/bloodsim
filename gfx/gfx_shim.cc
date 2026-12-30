// C entry points over gfxstream's C++ host interface.
//
// Needed because libgfxstream_backend.dylib exposes the renderer only as C++: virtual methods on
// RenderLib/Renderer/RenderChannel, std::shared_ptr and std::string by value, and std::function
// callbacks. Blood's FFI cannot express those. All device and pipe logic lives in Blood.
//
// The interface headers in third_party/gfxstream are unmodified upstream files. Vtable order was
// compared slot by slot with emulator 37.3.10. Two methods upstream added later,
// addressSpaceGraphicsConsumer{WaitForPause,CancelPreSave}, are absent there: do not call them.
#include <dlfcn.h>
#include <crt_externs.h>
#include <errno.h>
#include <mach-o/dyld.h>
#include <stdlib.h>
#include <string.h>
#include <fcntl.h>
#include <sys/mman.h>
#include <sys/param.h>
#include <sys/stat.h>
#include <unistd.h>

#include <map>
#include <mutex>
#include <string>
#include <vector>

#include "render-utils/RenderLib.h"

using namespace gfxstream;

// window.mm
void gfx_on_ui_thread(void (*f)(void*), void* data, bool wait);
bool gfx_is_ui_thread();

// Implemented in renderer.blood. All may be called from renderer threads.
extern "C" {
void gfx_on_map(uint64_t hub, uint64_t gpa, uint64_t hva, uint64_t size);
void gfx_on_unmap(uint64_t hub, uint64_t gpa, uint64_t size);
uint64_t gfx_on_host_ptr(uint64_t hub, uint64_t gpa);
void gfx_on_sync(uint64_t hub, uint32_t cmd, uint64_t timeline, uint32_t arg);
void gfx_on_wake(uint64_t pipe, uint32_t flags);
int32_t gfx_on_as_alloc(uint64_t hub, uint64_t size, uint64_t fixed_offset, uint64_t* offset);
int32_t gfx_on_as_free(uint64_t hub, uint64_t offset);
uint64_t gfx_on_as_start(uint64_t hub);
}

namespace {

// Passed back to every gfx_on_* callback.
uint64_t g_hub;

// The one display the guest sees, id 0. Commands from different render threads reach it.
struct Display {
    std::mutex lock;
    int32_t x = 0, y = 0;
    uint32_t width = 0, height = 0, dpi = 0, color_buffer = 0, power = 2;  // 2 = on
    float color[16] = {1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1};
} g_display;

RenderLibPtr g_lib;
RendererPtr g_renderer;
const address_space_device_control_ops* g_as;
gfxstream_sync_trigger_wait_t g_trigger_wait;
char g_error[512];

// Values from linux/goldfish/goldfish_sync.h, as carried in struct goldfish_sync_hostcmd.
constexpr uint32_t kSyncTimelineInc = 3, kSyncDestroyTimeline = 4;
constexpr uint64_t kAnyOffset = ~0ull;

int32_t fail(int32_t code, const char* what, const char* detail) {
    snprintf(g_error, sizeof g_error, "%s: %s", what, detail ? detail : "unknown error");
    return code;
}

void vm_map(uint64_t gpa, void* hva, uint64_t size) { gfx_on_map(g_hub, gpa, (uint64_t)hva, size); }
void vm_unmap(uint64_t gpa, uint64_t size) { gfx_on_unmap(g_hub, gpa, size); }
void* vm_host_ptr(uint64_t gpa) { return (void*)gfx_on_host_ptr(g_hub, gpa); }

int as_alloc(uint64_t size, uint64_t* off) { return gfx_on_as_alloc(g_hub, size, kAnyOffset, off); }
int as_alloc_fixed(uint64_t size, uint64_t at) { uint64_t o; return gfx_on_as_alloc(g_hub, size, at, &o); }
int as_free(uint64_t off) { return gfx_on_as_free(g_hub, off); }
uint64_t as_start() { return gfx_on_as_start(g_hub); }
uint32_t as_page_size() { return 16384; }
const AddressSpaceHwFuncs kAsFuncs = {as_alloc, as_free,      as_alloc,     as_free,
                                      as_start, as_start, as_page_size, as_alloc_fixed};

// The library's own address-space code reads QAndroidVmOperations, a flat table of function
// pointers. Only slots 16, 17 and 23 are used; the rest get a harmless default.
uint64_t vm_nop() { return 0; }
void* g_vm_table[64];

// The library's address-space graphics code asks the emulator's global "console agents" for two
// hardware settings. This stand-in answers only that path:
// factory vtable slot 23 -> settings table, slot 2 -> AndroidHwConfig, ints at 0xa8 and 0xac.
int32_t g_hw_config[1024];
void* g_settings_table[64];
void* g_factory_vtable[32];
void** g_factory = g_factory_vtable;
void* hw_config() { return g_hw_config; }
void* settings_agent(void*) { return g_settings_table; }

void fill_agents() {
    g_hw_config[0xa8 / 4] = 1048576;  // hw.gltransport.asg.writeBufferSize
    g_hw_config[0xac / 4] = 4096;     // hw.gltransport.asg.writeStepSize
    for (void*& slot : g_settings_table) slot = (void*)vm_nop;
    for (void*& slot : g_factory_vtable) slot = (void*)vm_nop;
    g_settings_table[2] = (void*)hw_config;
    g_factory_vtable[23] = (void*)settings_agent;
}

template <class F> F sym(void* lib, const char* name) {
    F f = (F)dlsym(lib, name);
    if (!f) fail(0, "missing symbol", name);
    return f;
}

// The renderer names its siblings through @rpath but carries no rpath. Loading them first, in
// dependency order, lets dyld match them by install name. RTLD_GLOBAL is required: these
// libraries bind some symbols through the flat namespace.
const char* const kLibs[] = {
    "libabseil_dll",         "libandroid-emu-base-logging", "libandroid-emu-curl",
    "libprotobuf.28.4.0",    "libandroid-emu-protos",       "libandroid-emu-agents",
    "libandroid-emu-metrics", "libglib2_darwin-aarch64",    "libemugl_common",
    "libandroid-emu-tracing", "libgfxstream_backend"};

template <class T, class V> void put(T* out, V v) { if (out) *out = v; }

bool display_info(uint32_t id, int32_t* x, int32_t* y, uint32_t* w, uint32_t* h, uint32_t* dpi,
                  uint32_t* flags, uint32_t* cb) {
    if (id) return false;
    std::lock_guard<std::mutex> hold(g_display.lock);
    put(x, g_display.x);
    put(y, g_display.y);
    put(w, g_display.width);
    put(h, g_display.height);
    put(dpi, g_display.dpi);
    put(flags, 0u);
    put(cb, g_display.color_buffer);
    return true;
}

// Runs `f` on display 0. Status codes follow the emulator's MultiDisplay: 0 or -EINVAL.
template <class F> int on_display(uint32_t id, F f) {
    if (id) return -EINVAL;
    std::lock_guard<std::mutex> hold(g_display.lock);
    f(g_display);
    return 0;
}

gfxstream_multi_display_ops display_ops() {
    gfxstream_multi_display_ops d = {};
    d.is_multi_display_enabled = d.is_multi_window = d.is_pixel_fold = []() { return false; };
    d.get_combined_size = [](uint32_t* w, uint32_t* h) {
        display_info(0, nullptr, nullptr, w, h, nullptr, nullptr, nullptr);
    };
    d.get_display_info = [](uint32_t id, int32_t* x, int32_t* y, uint32_t* w, uint32_t* h,
                            uint32_t* dpi, uint32_t* flags, bool* on) {
        put(on, id == 0);
        return display_info(id, x, y, w, h, dpi, flags, nullptr);
    };
    d.get_next_display_info = [](int32_t prev, uint32_t* id, int32_t* x, int32_t* y, uint32_t* w,
                                 uint32_t* h, uint32_t* dpi, uint32_t* flags, uint32_t* cb) {
        if (prev >= 0) return false;
        put(id, 0u);
        return display_info(0, x, y, w, h, dpi, flags, cb);
    };
    d.create_display = [](uint32_t* id) { return *id ? -EINVAL : 0; };
    d.destroy_display = [](uint32_t) { return -EINVAL; };
    d.get_display_color_buffer = [](uint32_t id, uint32_t* cb) {
        return on_display(id, [&](Display& d) { *cb = d.color_buffer; });
    };
    d.set_display_color_buffer = [](uint32_t id, uint32_t cb) {
        return on_display(id, [&](Display& d) { d.color_buffer = cb; });
    };
    d.get_color_buffer_display = [](uint32_t cb, uint32_t* id) {
        std::lock_guard<std::mutex> hold(g_display.lock);
        if (g_display.color_buffer != cb) return -EINVAL;
        *id = 0;
        return 0;
    };
    d.get_display_pose = [](uint32_t id, int32_t* x, int32_t* y, uint32_t* w, uint32_t* h) {
        return on_display(id, [&](Display& d) { *x = d.x, *y = d.y, *w = d.width, *h = d.height; });
    };
    d.set_display_pose = [](uint32_t id, int32_t x, int32_t y, uint32_t w, uint32_t h,
                            uint32_t dpi) {
        return on_display(id, [&](Display& d) {
            d.x = x, d.y = y, d.width = w, d.height = h, d.dpi = dpi;
        });
    };
    d.get_color_transform_matrix = [](uint32_t id, float* m) {
        return on_display(id, [&](Display& d) { memcpy(m, d.color, sizeof d.color); });
    };
    d.set_color_transform_matrix = [](uint32_t id, const float* m) {
        return on_display(id, [&](Display& d) { memcpy(d.color, m, sizeof d.color); });
    };
    d.get_display_power_mode = [](uint32_t id, uint32_t* mode) {
        return on_display(id, [&](Display& d) { *mode = d.power; });
    };
    d.set_display_power_mode = [](uint32_t id, uint32_t mode) {
        return on_display(id, [&](Display& d) { d.power = mode; });
    };
    return d;
}

// ---- snapshot file ----
//
// Header, texture index, main stream, textures. The renderer's state and the Blood devices share
// the main stream in the order they were written. Textures are read straight from the mapping.

struct Header { uint64_t magic, main_size, textures; };
struct TextureEntry { uint64_t id, offset, size; };
constexpr uint64_t kMagic = 0x31474647444f4c42;  // "BLODGFG1"

class SaveStream : public StreamWithErrorLogger {
  public:
    std::vector<char> data;
    ssize_t read(void*, size_t) override { return -EIO; }
    ssize_t write(const void* p, size_t n) override {
        data.insert(data.end(), (const char*)p, (const char*)p + n);
        return (ssize_t)n;
    }
};

class LoadStream : public StreamWithErrorLogger {
  public:
    LoadStream(const char* p, size_t n) : at(p), end(p + n) {}
    ssize_t read(void* out, size_t n) override {
        n = MIN(n, (size_t)(end - at));
        memcpy(out, at, n);
        at += n;
        return (ssize_t)n;
    }
    ssize_t write(const void*, size_t) override { return -EIO; }

  private:
    const char* at;
    const char* end;
};

struct TextureSaver : ITextureSaver {
    std::mutex lock;
    std::vector<std::pair<uint32_t, std::vector<char>>> textures;
    void saveTexture(uint32_t id, const saver_t& save) override {
        SaveStream s;
        SmallFixedVector<unsigned char, 128> scratch;
        save(&s, &scratch);
        std::lock_guard<std::mutex> hold(lock);
        textures.emplace_back(id, std::move(s.data));
    }
};

struct TextureLoader : ITextureLoader {
    const char* file = nullptr;
    std::map<uint32_t, TextureEntry> index;
    bool start() override { return true; }
    void loadTexture(uint32_t id, const loader_t& load) override {
        auto it = index.find(id);
        LoadStream s(it == index.end() ? file : file + it->second.offset,
                     it == index.end() ? 0 : it->second.size);
        load(&s);
    }
};

std::unique_ptr<SaveStream> g_save;
std::shared_ptr<TextureSaver> g_texture_saver;
std::unique_ptr<LoadStream> g_load;
std::shared_ptr<TextureLoader> g_texture_loader;
// While set, this file owns the pause: the address-space save must not pause everything again.
bool g_snapshotting = false;

// These take the emulator's own Stream class. Its first four virtual slots (two destructors,
// read, write) match gfxstream's, and they are the only ones used.
void as_state(const char* symbol, Stream* s) {
    if (auto f = sym<int (*)(void*)>(RTLD_DEFAULT, symbol)) f(s);
}

struct Channel {
    RenderChannelPtr ch;
    RenderChannel::Buffer in;
    size_t left = 0;
};

}  // namespace

Renderer* gfx_renderer() { return g_renderer.get(); }

extern "C" {

const char* gfx_error() { return g_error; }

// Restarts this program once with the renderer's libraries preloaded. Bound at launch they take
// about 30 ms; opened later, dyld searches every loaded image for their weak symbols, which takes
// over 300 ms. Returns if already restarted, or if that is not possible: gfx_start works anyway.
void gfx_exec_preloaded(const char* emulator_dir) {
    if (getenv("DYLD_INSERT_LIBRARIES")) return;
    const std::string dir = std::string(emulator_dir) + "/lib64";
    std::string all;
    for (const char* name : kLibs) {
        const std::string path = dir + "/" + name + ".dylib";
        if (access(path.c_str(), R_OK)) return;
        all += (all.empty() ? "" : ":") + path;
    }
    char self[4096];
    uint32_t size = sizeof self;
    if (_NSGetExecutablePath(self, &size)) return;
    setenv("DYLD_LIBRARY_PATH", dir.c_str(), 1);
    setenv("DYLD_INSERT_LIBRARIES", all.c_str(), 1);
    execv(self, *_NSGetArgv());
}

// `emulator_dir` is the SDK's "emulator" directory; `features` is a comma-separated list of
// gfxstream feature strings ("Name:enabled"). `hub` comes from connect_renderer. Returns 0, or a negative code with gfx_error() set.
int32_t gfx_start(uint64_t hub, const char* emulator_dir, int32_t width, int32_t height, int32_t api_level,
                  int32_t log_level, const char* features) {
    if (g_renderer) return fail(-1, "gfx_start", "already started");
    g_hub = hub;
    // The library finds lib64/vulkan under the launcher directory.
    setenv("ANDROID_EMULATOR_LAUNCHER_DIR", emulator_dir, 1);
    setenv("ANDROID_EMU_VK_ICD", "kosmickrisp", 0);
    // It opens libshadertranslator.dylib by bare name and searches this variable itself.
    setenv("LD_LIBRARY_PATH", (std::string(emulator_dir) + "/lib64").c_str(), 1);

    void* lib = nullptr;
    for (const char* name : kLibs) {
        const std::string path = std::string(emulator_dir) + "/lib64/" + name + ".dylib";
        lib = dlopen(path.c_str(), RTLD_NOW | RTLD_GLOBAL);
        if (!lib) return fail(-2, "dlopen", dlerror());
    }

    auto init = sym<RenderLibPtr (*)()>(lib, "initLibrary");
    auto fs_copy = sym<void (*)(void*, const void*)>(
        lib, "_ZN9gfxstream4host10FeatureSetC1ERKS1_");
    auto fs_set = sym<bool (*)(void*, std::string, std::string)>(
        lib, "_ZN9gfxstream4host10FeatureSet20processFeatureStringENSt3__112basic_stringIcNS2_"
             "11char_traitsIcEENS2_9allocatorIcEEEES8_");
    auto as_ops = sym<address_space_device_control_ops* (*)()>(
        lib, "get_address_space_device_control_ops");
    auto as_hw = sym<const AddressSpaceHwFuncs* (*)(const AddressSpaceHwFuncs*)>(
        lib, "address_space_set_hw_funcs");
    auto as_vm = sym<void (*)(const void*)>(lib, "address_space_set_vm_operations");
    auto set_consumer = sym<void (*)(ConsumerInterface)>(
        lib, "_ZN7android9emulation3asg27AddressSpaceGraphicsContext11setConsumerEN9gfxstream"
             "17ConsumerInterfaceE");
    auto inject = sym<void (*)(const void*)>(
        RTLD_DEFAULT, "_ZN7android9emulation19injectConsoleAgentsERKNS0_21AndroidConsoleFactoryE");
    if (!init || !fs_copy || !fs_set || !as_ops || !as_hw || !as_vm || !set_consumer || !inject)
        return -3;

    g_display.width = width;
    g_display.height = height;
    g_lib = init();
    if (!g_lib) return fail(-4, "initLibrary", "returned null");
    g_lib->setLogLevel((gfxstream_logging_level)log_level);
    g_lib->setRenderer(SELECTED_RENDERER_HOST);
    g_lib->setGuestAndroidApiLevel(api_level);

    // Copy-constructing from an empty map (FeatureSet's first member) yields the library's own
    // defaults. 0x1d18 bytes in 37.3.10; the slack covers later releases. Never freed.
    const std::map<std::string, void*> none;
    void* set = calloc(1, 65536);
    fs_copy(set, &none);
    for (const char* p = features; *p;) {
        const size_t n = strcspn(p, ",");
        const std::string item(p, n);
        if (n && !fs_set(set, item, "vmm")) return fail(-5, "unknown feature", item.c_str());
        p += n + (p[n] == ',');
    }

    g_lib->setSyncDevice(
        // Creating host-side timelines and fences is only done by upstream's functional tests.
        []() -> uint64_t { return 0; }, [](uint64_t, uint32_t) -> int { return -1; },
        [](uint64_t t, uint32_t n) { gfx_on_sync(g_hub, kSyncTimelineInc, t, n); },
        [](uint64_t t) { gfx_on_sync(g_hub, kSyncDestroyTimeline, t, 0); },
        [](gfxstream_sync_trigger_wait_t f) { g_trigger_wait = f; }, []() { return true; });
    g_lib->setGrallocImplementation(GOLDFISH_GRALLOC);
    // Screenshots read pixels straight into memory the guest names by physical address:
    // usually a mapping made by the address-space device, otherwise ordinary RAM.
    g_lib->setDmaOps({[](uint64_t gpa) -> void* {
                          void* p = g_as ? g_as->get_host_ptr(gpa) : nullptr;
                          return p ? p : vm_host_ptr(gpa);
                      },
                      [](uint64_t) {}});
    g_lib->setVmOps({vm_map, vm_unmap, vm_unmap, vm_host_ptr, [](uint64_t, const char*) {},
                     [](uint64_t) {}, [](bool) {}, [](uint32_t) {}, []() {}, [](const char*) {}});

    for (void*& slot : g_vm_table) slot = (void*)vm_nop;
    g_vm_table[16] = (void*)vm_map;
    g_vm_table[17] = (void*)vm_unmap;
    g_vm_table[23] = (void*)vm_host_ptr;
    as_vm(g_vm_table);
    as_hw(&kAsFuncs);
    g_as = as_ops();
    g_lib->setAddressSpaceDeviceControlOps(as_ops());

    g_lib->setWindowOps({gfx_is_ui_thread, gfx_on_ui_thread,
                         [](uint32_t, uint32_t) { return false; }, []() { return false; },
                         [](int*, int*, int*, int*) { return false; }});
    g_lib->setDisplayOps(display_ops());

    g_renderer = g_lib->initRenderer(width, height, *(const host::FeatureSet*)set, true);
    if (!g_renderer) return fail(-6, "initRenderer", "returned null; see the renderer log");

    fill_agents();
    inject(&g_factory);
    ConsumerInterface c;
    c.create = [](const AsgConsumerCreateInfo& i, Stream* s) {
        return g_renderer->addressSpaceGraphicsConsumerCreate(i, s);
    };
    c.destroy = [](void* p) { g_renderer->addressSpaceGraphicsConsumerDestroy(p); };
    c.preSave = [](void* p) { g_renderer->addressSpaceGraphicsConsumerPreSave(p); };
    c.globalPreSave = [] { if (!g_snapshotting) g_renderer->pauseAllPreSave(); };
    c.save = [](void* p, Stream* s) { g_renderer->addressSpaceGraphicsConsumerSave(p, s); };
    c.globalPostSave = [] { if (!g_snapshotting) g_renderer->resumeAll(); };
    c.postSave = [](void* p) { g_renderer->addressSpaceGraphicsConsumerPostSave(p); };
    c.postLoad = [](void* p) {
        g_renderer->addressSpaceGraphicsConsumerRegisterPostLoadRenderThread(p);
    };
    c.globalPreLoad = [] {};
    c.reloadRingConfig = [](void* p) {
        g_renderer->addressSpaceGraphicsConsumerReloadRingConfig(p);
    };
    set_consumer(c);
    return 0;
}

// Stops every render thread. The library supports one start per process.
void gfx_stop() {
    if (g_renderer) g_renderer->stop(true);
}

// ---- "opengles" pipe channels ----

static Channel* open_channel(uint64_t pipe, Stream* from) {
    if (!g_renderer) return nullptr;
    auto* c = new Channel;
    c->ch = g_renderer->createRenderChannel(from, ~0u);
    if (!c->ch) {
        delete c;
        return nullptr;
    }
    c->ch->setEventCallback([pipe](RenderChannel::State s) {
        const uint32_t bits = (uint32_t)s;
        // Stopped -> CLOSED(1), CanRead -> READ(2), CanWrite -> WRITE(4)
        const uint32_t wake = (bits & 4 ? 1 : 0) | (bits & 1 ? 2 : 0) | (bits & 2 ? 4 : 0);
        if (wake) gfx_on_wake(pipe, wake);
    });
    return c;
}

// `pipe` is handed back to the wake callback.
Channel* gfx_channel_open(uint64_t pipe) { return open_channel(pipe, nullptr); }

// No wake callback for the pipe runs after this returns.
void gfx_channel_close(Channel* c) {
    c->ch->stop();
    delete c;
}

// Sends one message gathered from `count` (address, size) pairs. Returns bytes, or
// -2 when the queue is full and -4 when the channel is stopped.
int32_t gfx_channel_send(Channel* c, const uint64_t* iov, uint32_t count) {
    size_t total = 0;
    for (uint32_t i = 0; i < count; i++) total += iov[2 * i + 1];
    if (total > INT32_MAX) return -1;
    RenderChannel::Buffer b;
    b.resize_noinit(total);
    char* p = b.data();
    for (uint32_t i = 0; i < count; i++) {
        memcpy(p, (const void*)iov[2 * i], iov[2 * i + 1]);
        p += iov[2 * i + 1];
    }
    switch (c->ch->tryWrite(std::move(b))) {
        case RenderChannel::IoResult::Ok: return (int32_t)total;
        case RenderChannel::IoResult::Error: return -4;
        default: return -2;
    }
}

// Fills the buffers with whatever has arrived. Returns bytes, -2 when nothing is ready, or -4.
int32_t gfx_channel_recv(Channel* c, const uint64_t* iov, uint32_t count) {
    int32_t done = 0;
    for (uint32_t i = 0; i < count; i++) {
        char* out = (char*)iov[2 * i];
        size_t room = iov[2 * i + 1];
        while (room) {
            if (!c->left) {
                // Most replies arrive faster than a guest round trip, so retry briefly.
                auto r = RenderChannel::IoResult::TryAgain;
                for (int spin = 0; spin < 20 && r == RenderChannel::IoResult::TryAgain; spin++) {
                    r = c->ch->tryRead(&c->in);
                    if (done) break;
                }
                if (r != RenderChannel::IoResult::Ok) {
                    if (done) return done;
                    return r == RenderChannel::IoResult::Error ? -4 : -2;
                }
                c->left = c->in.size();
                if (!c->left) continue;
            }
            const size_t n = MIN(room, c->left);
            memcpy(out, c->in.end() - c->left, n);
            c->left -= n;
            out += n;
            room -= n;
            done += (int32_t)n;
        }
    }
    return done;
}

// Pipe poll bits: IN=1, OUT=2, HUP=4.
uint32_t gfx_channel_poll(Channel* c) { return (uint32_t)c->ch->state() | (c->left ? 1 : 0); }

// `flags` uses pipe wake bits (READ=2, WRITE=4). Returns the bits that are ready now; the wake
// callback reports the others later.
uint32_t gfx_channel_wake_on(Channel* c, uint32_t flags) {
    const uint32_t state = gfx_channel_poll(c);
    const uint32_t ready = ((state & 1 ? 2 : 0) | (state & 2 ? 4 : 0)) & flags;
    const uint32_t later = (flags & 6) & ~ready;
    if (later) c->ch->setWantedEvents((RenderChannel::State)(later >> 1));
    return ready;
}

// ---- per-process and colour-buffer lifetime ----

// These do nothing until gfx_start succeeds, so a guest can boot without the renderer.
void gfx_process_create(uint64_t puid) {
    if (g_renderer) g_renderer->onGuestGraphicsProcessCreate(puid);
}
void gfx_process_destroy(uint64_t puid) {
    if (g_renderer) g_renderer->cleanupProcGLObjects(puid);
}
void gfx_color_buffer_last_ref(uint32_t handle) {
    if (g_renderer) g_lib->getOnLastColorBufferRef()(handle);
}

// ---- sync and address space ----

void gfx_sync_trigger_wait(uint64_t glsync, uint64_t thread, uint64_t timeline) {
    if (g_trigger_wait) g_trigger_wait(glsync, thread, timeline);
}

uint32_t gfx_as_gen_handle() { return g_as ? g_as->gen_handle() : 0; }
void gfx_as_destroy_handle(uint32_t h) {
    if (g_as) g_as->destroy_handle(h);
}
void gfx_as_tell_ping_info(uint32_t h, uint64_t gpa) {
    if (g_as) g_as->tell_ping_info(h, gpa);
}
void gfx_as_ping(uint32_t h) {
    if (g_as) g_as->ping(h);
}
void gfx_as_block_freed(uint64_t gpa) {
    if (g_as) g_as->run_deallocation_callbacks(gpa);
}

// ---- frames ----

// Copies the last posted frame as top-down RGBA8888. With out == 0 or too small a capacity it
// only reports the size. Returns 0, -2 if the buffer is too small, or another negative code.
int32_t gfx_read_frame(uint8_t* out, uint64_t cap, uint32_t* width, uint32_t* height,
                       uint64_t* needed) {
    if (!g_renderer) return -1;
    unsigned w = 0, h = 0;
    size_t n = out ? cap : 0;
    const int r = g_renderer->getScreenshot(4, &w, &h, out, &n);
    *width = w;
    *height = h;
    *needed = n;
    return r;
}

uint32_t gfx_has_frame() { return g_renderer && g_renderer->hasGuestPostedAFrame(); }

// Copies "vendor\nrenderer\nversion" into `out`; returns its length.
uint32_t gfx_hardware_strings(char* out, uint64_t cap) {
    if (!g_renderer || !cap) return 0;
    const auto s = g_renderer->getHardwareStrings();
    const std::string all = s.vendor + "\n" + s.renderer + "\n" + s.version;
    const size_t n = MIN(all.size(), cap);
    memcpy(out, all.data(), n);
    return (uint32_t)n;
}

// ---- snapshots ----
//
// Save: begin, any number of put and channel_save calls, end. Load: begin, the same calls in the
// same order, end. The guest's CPUs must be stopped throughout.

int32_t gfx_save_begin() {
    if (!g_renderer) return -1;
    g_snapshotting = true;
    g_save = std::make_unique<SaveStream>();
    g_texture_saver = std::make_shared<TextureSaver>();
    g_renderer->pauseAllPreSave();
    if (!g_renderer->save(g_save.get(), g_texture_saver)) return fail(-2, "save", "renderer refused");
    std::lock_guard<std::mutex> hold(g_display.lock);
    const uint32_t d[] = {g_display.width, g_display.height, g_display.dpi, g_display.color_buffer,
                          g_display.power};
    g_save->write(d, sizeof d);
    g_save->write(g_display.color, sizeof g_display.color);
    return 0;
}

void gfx_save_memory() {
    as_state("_ZN7android9emulation40goldfish_address_space_memory_state_saveEPNS_4base6StreamE",
             g_save.get());
}

void gfx_put(uint64_t from, uint64_t size) { g_save->write((const void*)from, size); }

void gfx_channel_save(Channel* c) {
    g_save->putBe64(c->left);
    g_save->write(c->in.end() - c->left, c->left);
    c->ch->onSave(g_save.get());
}

// Writes the file and lets the renderer run again.
int32_t gfx_save_end(const char* path) {
    g_renderer->resumeAll();
    g_snapshotting = false;
    const auto& tex = g_texture_saver->textures;
    const Header h = {kMagic, g_save->data.size(), tex.size()};
    std::vector<TextureEntry> index;
    uint64_t at = sizeof h + tex.size() * sizeof(TextureEntry) + h.main_size;
    for (const auto& [id, data] : tex) {
        index.push_back({id, at, data.size()});
        at += data.size();
    }
    // A restored guest still reads textures from the old file, so replace it, never truncate it.
    unlink(path);
    FILE* f = fopen(path, "wb");
    bool ok = f && fwrite(&h, sizeof h, 1, f) == 1 &&
              fwrite(index.data(), sizeof(TextureEntry), index.size(), f) == index.size() &&
              fwrite(g_save->data.data(), 1, h.main_size, f) == h.main_size;
    for (const auto& [id, data] : tex)
        ok = ok && fwrite(data.data(), 1, data.size(), f) == data.size();
    if (f && fclose(f)) ok = false;
    g_save.reset();
    g_texture_saver.reset();
    return ok ? 0 : fail(-3, "snapshot", strerror(errno));
}

int32_t gfx_load_begin(const char* path) {
    if (!g_renderer) return -1;
    const int fd = open(path, O_RDONLY);
    struct stat st;
    if (fd < 0 || fstat(fd, &st)) return fail(-2, path, strerror(errno));
    // Never unmapped: textures are loaded lazily.
    const char* p = (const char*)mmap(nullptr, st.st_size, PROT_READ, MAP_PRIVATE, fd, 0);
    close(fd);
    const Header* h = (const Header*)p;
    if (p == MAP_FAILED || (size_t)st.st_size < sizeof *h || h->magic != kMagic)
        return fail(-3, path, "not a graphics snapshot");
    g_texture_loader = std::make_shared<TextureLoader>();
    g_texture_loader->file = p;
    const TextureEntry* e = (const TextureEntry*)(h + 1);
    for (uint64_t i = 0; i < h->textures; i++) g_texture_loader->index[(uint32_t)e[i].id] = e[i];
    g_load = std::make_unique<LoadStream>((const char*)(e + h->textures), h->main_size);
    if (!g_renderer->load(g_load.get(), g_texture_loader)) return fail(-4, "load", "renderer refused");
    {
        std::lock_guard<std::mutex> hold(g_display.lock);
        uint32_t d[5];
        g_load->read(d, sizeof d);
        g_display.width = d[0], g_display.height = d[1], g_display.dpi = d[2];
        g_display.color_buffer = d[3], g_display.power = d[4];
        g_load->read(g_display.color, sizeof g_display.color);
    }
    g_snapshotting = true;
    return 0;
}

// Restores address-space contexts, which map host memory back into the guest. The device's own
// range table must be in place first.
void gfx_load_memory() {
    as_state("_ZN7android9emulation40goldfish_address_space_memory_state_loadEPNS_4base6StreamE",
             g_load.get());
}

void gfx_get(uint64_t to, uint64_t size) { g_load->read((void*)to, size); }

Channel* gfx_channel_load(uint64_t pipe) {
    const size_t left = g_load->getBe64();
    RenderChannel::Buffer in;
    in.resize_noinit(left);
    g_load->read(in.data(), left);
    Channel* c = open_channel(pipe, g_load.get());
    if (c) c->in = std::move(in), c->left = left;
    return c;
}

int32_t gfx_load_end() {
    g_renderer->resumeAll();
    g_snapshotting = false;
    const bool bad = g_load->hasErrors();
    if (bad) fail(-5, "snapshot", g_load->getErrors()->c_str());
    g_load.reset();
    return bad ? -5 : 0;
}

}  // extern "C"
