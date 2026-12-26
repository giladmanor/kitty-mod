/* The spirals as a wallpaper animation. The protocol, for any animation program:
     started as:  program --width PX --height PX
     on stdin:    "frame SECONDS\n"  (time since the last one)
     on stdout:   for each changed rectangle, four uint16 (x, y, width, height) and
                  width * height RGB bytes; then four zeros. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
#include "spiral.h"

int main(int argc, char **argv)
{
    int width = 0, height = 0, seeds = 10;
    double speed = 30, seconds;
    for (int i = 1; i + 1 < argc; i += 2) {
        if (!strcmp(argv[i], "--width")) width = atoi(argv[i + 1]);
        else if (!strcmp(argv[i], "--height")) height = atoi(argv[i + 1]);
        else if (!strcmp(argv[i], "--seeds")) seeds = atoi(argv[i + 1]);
        else if (!strcmp(argv[i], "--speed")) speed = atof(argv[i + 1]);
    }
    World world;
    if (width < 16 || height < 16 || width > 16384 || height > 16384 ||
        !world_init(&world, width, height, seeds, speed, (uint64_t)time(NULL) ^ (uint64_t)getpid() << 20)) {
        fprintf(stderr, "spirals: --width and --height are needed\n");
        return 2;
    }
    char line[64];
    static uint8_t rgb[TILE * TILE * 3];
    while (fgets(line, sizeof line, stdin)) {
        if (sscanf(line, "frame %lf", &seconds) != 1) continue;
        world_step(&world, seconds < 0 ? 0 : seconds > 0.5 ? 0.5 : seconds);
        for (int t = 0; t < world.columns * world.rows; t++) {
            if (!world.dirty[t]) continue;
            world.dirty[t] = 0;
            int x = t % world.columns * TILE, y = t / world.columns * TILE;
            uint16_t head[4] = { (uint16_t)x, (uint16_t)y,
                                 (uint16_t)(width - x < TILE ? width - x : TILE),
                                 (uint16_t)(height - y < TILE ? height - y : TILE) };
            uint8_t *out = rgb;
            for (int j = 0; j < head[3]; j++)
                for (int i = 0; i < head[2]; i++) {
                    uint32_t p = world.pixels[(size_t)(y + j) * width + x + i];
                    *out++ = p >> 16; *out++ = p >> 8; *out++ = p;
                }
            fwrite(head, sizeof head, 1, stdout);
            fwrite(rgb, 1, (size_t)(out - rgb), stdout);
        }
        static const uint16_t end[4];
        fwrite(end, sizeof end, 1, stdout);
        if (fflush(stdout)) break;
    }
    world_free(&world);
    return 0;
}
