// The simulator's window: a Cocoa window that the renderer draws into, and its mouse and keyboard.
//
// Objective-C++ because AppKit needs classes. Everything it learns goes to Blood through callbacks.
#import <Cocoa/Cocoa.h>

#include <atomic>

#include "render-utils/RenderLib.h"

gfxstream::Renderer* gfx_renderer();  // gfx_shim.cc
std::atomic<bool> gfx_windowed{false};

namespace {
struct Input {
    uint64_t ctx;
    void (*touch)(uint64_t ctx, uint32_t x, uint32_t y, uint32_t down);  // 0..32767
    void (*key)(uint64_t ctx, uint32_t linux_code, uint32_t down);
    uint32_t (*ready)(uint64_t ctx);
    void (*close)(uint64_t ctx);
} g_in;

// macOS virtual key code -> Linux input code.
const uint8_t kKeys[128] = {
    30, 31, 32, 33, 35, 34, 44, 45, 46, 47, 0,  48, 16, 17, 18, 19, 21, 20, 2,  3,  4,  5,
    7,  6,  13, 10, 8,  12, 9,  11, 27, 24, 22, 26, 23, 25, 28, 38, 36, 40, 37, 39, 43, 51,
    53, 49, 50, 52, 15, 57, 41, 14, 0,  158 /* Esc: Back */};
uint32_t linux_key(unsigned short code) {
    switch (code) {
        case 56: return 42;   // left shift
        case 60: return 54;   // right shift
        case 115: return 102; // Home
        case 117: return 111; // forward delete
        case 123: return 105;
        case 124: return 106;
        case 125: return 108;
        case 126: return 103;
        default: return code < 54 ? kKeys[code] : 0;
    }
}
}  // namespace

@interface SimWindow : NSWindow <NSWindowDelegate>
@end

@implementation SimWindow {
    BOOL _shown, _touching, _scrolling;
    NSPoint _finger;
}

- (void)attach:(NSTimer*)timer {
    if (_shown) return [timer invalidate];
    if (!g_in.ready(g_in.ctx)) return;
    [timer invalidate];
    _shown = YES;
    [self place:YES];
}

- (void)place:(BOOL)fresh {
    if (!_shown) return;
    const NSSize s = self.contentView.bounds.size;
    gfx_renderer()->showOpenGLSubwindow((__bridge void*)self, 0, 0, s.width, s.height, s.width,
                                        s.height, self.backingScaleFactor, 0, fresh, false);
}

- (void)windowDidResize:(NSNotification*)n { [self place:NO]; }
- (void)windowDidChangeBackingProperties:(NSNotification*)n { [self place:NO]; }

- (BOOL)windowShouldClose:(NSWindow*)w {
    [self orderOut:nil];
    dispatch_after(dispatch_time(DISPATCH_TIME_NOW, 50 * NSEC_PER_MSEC), dispatch_get_main_queue(),
                   ^{ g_in.close(g_in.ctx); });
    return NO;
}

- (void)finger:(NSPoint)p down:(BOOL)down {
    const NSSize s = self.contentView.bounds.size;
    const double x = MIN(MAX(p.x / s.width, 0), 1), y = MIN(MAX(1 - p.y / s.height, 0), 1);
    g_in.touch(g_in.ctx, x * 32767, y * 32767, down);
}

// Events are taken here because the renderer's view covers the whole window.
- (void)sendEvent:(NSEvent*)e {
    const NSPoint p = e.locationInWindow;
    const BOOL inside = NSPointInRect(p, self.contentView.frame);
    switch (e.type) {
        case NSEventTypeLeftMouseDown:
            if (inside) _touching = YES, [self finger:p down:YES];
            break;
        case NSEventTypeLeftMouseDragged:
            if (_touching) return [self finger:p down:YES];
            break;
        case NSEventTypeLeftMouseUp:
            if (_touching) _touching = NO, [self finger:p down:NO];
            break;
        case NSEventTypeRightMouseUp:
            g_in.key(g_in.ctx, 158, 1), g_in.key(g_in.ctx, 158, 0);  // Back
            return;
        case NSEventTypeScrollWheel: return [self scroll:e at:p];
        case NSEventTypeKeyDown:
        case NSEventTypeKeyUp:
            if (e.modifierFlags & NSEventModifierFlagCommand) break;
            if (const uint32_t k = linux_key(e.keyCode); k && !e.isARepeat)
                g_in.key(g_in.ctx, k, e.type == NSEventTypeKeyDown);
            return;
        case NSEventTypeFlagsChanged:
            if (const uint32_t k = linux_key(e.keyCode))
                g_in.key(g_in.ctx, k, (e.modifierFlags & NSEventModifierFlagShift) != 0);
            return;
        default: break;
    }
    [super sendEvent:e];
}

// A trackpad scroll becomes a finger drag. macOS supplies the momentum.
- (void)scroll:(NSEvent*)e at:(NSPoint)p {
    if (!_scrolling) _scrolling = YES, _finger = p, [self finger:p down:YES];
    const double unit = e.hasPreciseScrollingDeltas ? 1 : 12;
    _finger.x += e.scrollingDeltaX * unit;
    _finger.y -= e.scrollingDeltaY * unit;
    [self finger:_finger down:YES];
    [NSObject cancelPreviousPerformRequestsWithTarget:self];
    [self performSelector:@selector(endScroll) withObject:nil afterDelay:0.06];
}
- (void)endScroll {
    _scrolling = NO;
    [self finger:_finger down:NO];
}
@end

extern "C" {

// Marks the process as windowed, before the renderer starts, so its UI work goes to the main thread.
void gfx_window_prepare() { gfx_windowed = true; }

// Shows the window and runs the event loop. Never returns; call it on the main thread.
void gfx_window_run(uint64_t ctx, int32_t width, int32_t height, void* touch, void* key,
                    void* ready, void* close) {
    g_in = {ctx, (decltype(Input::touch))touch, (decltype(Input::key))key,
            (decltype(Input::ready))ready, (decltype(Input::close))close};
    @autoreleasepool {
        NSApplication* app = [NSApplication sharedApplication];
        app.activationPolicy = NSApplicationActivationPolicyRegular;
        NSMenu* bar = [NSMenu new];
        NSMenu* menu = [NSMenu new];
        [bar addItemWithTitle:@"" action:nil keyEquivalent:@""].submenu = menu;
        [menu addItemWithTitle:@"Save and Quit" action:@selector(performClose:) keyEquivalent:@"q"];
        app.mainMenu = bar;
        const double h = MIN(NSScreen.mainScreen.visibleFrame.size.height * 0.88, height / 2.0);
        SimWindow* w = [[SimWindow alloc]
            initWithContentRect:NSMakeRect(0, 0, round(h * width / height), h)
                      styleMask:NSWindowStyleMaskTitled | NSWindowStyleMaskClosable |
                                NSWindowStyleMaskMiniaturizable | NSWindowStyleMaskResizable
                        backing:NSBackingStoreBuffered
                          defer:NO];
        w.title = @"bloodsim";
        w.delegate = w;
        w.releasedWhenClosed = NO;
        w.backgroundColor = NSColor.blackColor;
        w.contentAspectRatio = NSMakeSize(width, height);
        [w center];
        [w makeKeyAndOrderFront:nil];
        [app activateIgnoringOtherApps:YES];
        [NSTimer scheduledTimerWithTimeInterval:0.004
                                         target:w
                                       selector:@selector(attach:)
                                       userInfo:nil
                                        repeats:YES];
        [app run];
    }
}

}  // extern "C"

void gfx_on_ui_thread(void (*f)(void*), void* data, bool wait) {
    if (!gfx_windowed || NSThread.isMainThread) return f(data);
    if (wait) dispatch_sync(dispatch_get_main_queue(), ^{ f(data); });
    else dispatch_async(dispatch_get_main_queue(), ^{ f(data); });
}
bool gfx_is_ui_thread() { return !gfx_windowed || NSThread.isMainThread; }
