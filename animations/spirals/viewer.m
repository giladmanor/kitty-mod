/* A window showing the spirals. Frames go to the screen through two IOSurfaces,
   and only the rectangle that changed is copied.
   Keys: space pause, r restart, + / - speed, q quit. */
#import <Cocoa/Cocoa.h>
#import <QuartzCore/QuartzCore.h>
#import <IOSurface/IOSurface.h>
#include <getopt.h>
#include "spiral.h"

static World world;
static double fps = 10;

@interface Viewer : NSObject <NSApplicationDelegate>
@property (strong) NSWindow *window;
@end

@implementation Viewer {
    IOSurfaceRef surface[2];
    uint8_t *previous;
    int front;
    BOOL paused;
    dispatch_source_t timer;
    CFTimeInterval last;
}

- (void)present {
    size_t tiles = (size_t)world.columns * world.rows;
    if (!memchr(world.dirty, 1, tiles)) return;
    /* The back surface is two frames old: it needs this change and the one before. */
    front ^= 1;
    IOSurfaceRef s = surface[front];
    IOSurfaceLock(s, 0, NULL);
    uint8_t *base = IOSurfaceGetBaseAddress(s);
    size_t stride = IOSurfaceGetBytesPerRow(s);
    for (size_t t = 0; t < tiles; t++) {
        if (!world.dirty[t] && !previous[t]) continue;
        int x = (int)(t % world.columns) * TILE, y = (int)(t / world.columns) * TILE;
        int wide = MIN(TILE, world.width - x), end = MIN(y + TILE, world.height);
        for (; y < end; y++)
            memcpy(base + y * stride + x * 4, world.pixels + (size_t)y * world.width + x, (size_t)wide * 4);
    }
    IOSurfaceUnlock(s, 0, NULL);
    memcpy(previous, world.dirty, tiles);
    memset(world.dirty, 0, tiles);
    [CATransaction begin];
    [CATransaction setDisableActions:YES];
    self.window.contentView.layer.contents = (__bridge id)s;
    [CATransaction commit];
}

- (void)tick {
    CFTimeInterval now = CACurrentMediaTime();
    double dt = MIN(now - last, 0.5);   /* no jump after sleep */
    last = now;
    if (paused || !(self.window.occlusionState & NSWindowOcclusionStateVisible)) return;
    world_step(&world, dt);
    [self present];
}

- (void)applicationDidFinishLaunching:(NSNotification *)note {
    for (int i = 0; i < 2; i++)
        surface[i] = IOSurfaceCreate((__bridge CFDictionaryRef)@{
            (id)kIOSurfaceWidth: @(world.width), (id)kIOSurfaceHeight: @(world.height),
            (id)kIOSurfaceBytesPerElement: @4, (id)kIOSurfacePixelFormat: @((uint32_t)'BGRA') });
    CGFloat scale = NSScreen.mainScreen.backingScaleFactor;
    self.window = [[NSWindow alloc]
        initWithContentRect:NSMakeRect(0, 0, world.width / scale, world.height / scale)
                  styleMask:NSWindowStyleMaskTitled | NSWindowStyleMaskClosable | NSWindowStyleMaskMiniaturizable
                    backing:NSBackingStoreBuffered defer:NO];
    self.window.title = @"spirals";
    self.window.contentView.wantsLayer = YES;
    [self.window center];
    [self.window makeKeyAndOrderFront:nil];
    [NSApp activateIgnoringOtherApps:YES];

    [NSEvent addLocalMonitorForEventsMatchingMask:NSEventMaskKeyDown handler:^NSEvent *(NSEvent *e) {
        if (e.modifierFlags & NSEventModifierFlagCommand) return e;
        NSString *key = e.charactersIgnoringModifiers;
        if ([key isEqualToString:@"q"]) [NSApp terminate:nil];
        else if ([key isEqualToString:@" "]) self->paused = !self->paused;
        else if ([key isEqualToString:@"r"]) { world_reset(&world); [self present]; }
        else if ([key isEqualToString:@"+"] || [key isEqualToString:@"="]) world.speed *= 2;
        else if ([key isEqualToString:@"-"]) world.speed /= 2;
        else return e;
        self.window.title = [NSString stringWithFormat:@"spirals  %g px/s%@", world.speed, self->paused ? @"  paused" : @""];
        return nil;
    }];

    previous = calloc((size_t)world.columns, world.rows);
    memset(previous, 1, (size_t)world.columns * world.rows);
    [self present];
    last = CACurrentMediaTime();
    timer = dispatch_source_create(DISPATCH_SOURCE_TYPE_TIMER, 0, 0, dispatch_get_main_queue());
    uint64_t every = (uint64_t)(NSEC_PER_SEC / fps);
    dispatch_source_set_timer(timer, DISPATCH_TIME_NOW, every, every / 10);  /* leeway saves wakeups */
    __weak Viewer *me = self;
    dispatch_source_set_event_handler(timer, ^{ [me tick]; });
    dispatch_resume(timer);
}

- (BOOL)applicationShouldTerminateAfterLastWindowClosed:(NSApplication *)app { return YES; }
@end

static int snapshot(const char *path, double seconds)
{
    for (double t = 0; t < seconds; t += 1 / fps) world_step(&world, 1 / fps);
    FILE *f = fopen(path, "wb");
    if (!f) { perror(path); return 1; }
    fprintf(f, "P6\n%d %d\n255\n", world.width, world.height);
    for (size_t i = 0, n = (size_t)world.width * world.height; i < n; i++) {
        uint32_t p = world.pixels[i];
        uint8_t rgb[3] = { p >> 16, p >> 8, p };
        fwrite(rgb, 1, 3, f);
    }
    fclose(f);
    printf("%d of %d growing, %d started\n", world.alive, world.count, world.next_id);
    return 0;
}

int main(int argc, char **argv)
{
    int width = 1200, height = 750, seeds = 10, opt;
    double speed = 30, seconds = 0;
    const char *out = NULL;
    static const struct option options[] = {
        {"seeds", 1, 0, 'n'}, {"speed", 1, 0, 's'}, {"width", 1, 0, 'w'}, {"height", 1, 0, 'h'},
        {"fps", 1, 0, 'f'}, {"snapshot", 1, 0, 'o'}, {"after", 1, 0, 'a'}, {0, 0, 0, 0} };
    while ((opt = getopt_long(argc, argv, "", options, NULL)) != -1) {
        switch (opt) {
        case 'n': seeds = atoi(optarg); break;
        case 's': speed = atof(optarg); break;
        case 'w': width = atoi(optarg); break;
        case 'h': height = atoi(optarg); break;
        case 'f': fps = atof(optarg); break;
        case 'o': out = optarg; break;
        case 'a': seconds = atof(optarg); break;
        default:
            fprintf(stderr, "usage: spirals [--seeds n] [--speed px/s] [--width px] [--height px] [--fps n]\n"
                            "               [--snapshot file.ppm --after seconds]\n");
            return 2;
        }
    }
    if (width < 16 || height < 16 || width > 8192 || height > 8192 || fps <= 0 || speed <= 0) {
        fprintf(stderr, "spirals: bad size, fps or speed\n");
        return 2;
    }
    if (!world_init(&world, width, height, seeds, speed, ((uint64_t)arc4random() << 32) | arc4random()))
        return 1;
    if (out) return snapshot(out, seconds);
    @autoreleasepool {
        NSApplication *app = NSApplication.sharedApplication;
        app.activationPolicy = NSApplicationActivationPolicyRegular;
        Viewer *viewer = [Viewer new];
        app.delegate = viewer;
        [app run];
    }
    return 0;
}
