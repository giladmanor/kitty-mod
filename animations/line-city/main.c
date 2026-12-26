/* Line City as a wallpaper animation: the protocol loop. See animations/PROMPT.md. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
#include "city.h"

static int send_tile(const City *c, int x, int y)
{
    static uint8_t rgb[TILE * TILE * 3];
    int w = c->width - x < TILE ? c->width - x : TILE;
    int h = c->height - y < TILE ? c->height - y : TILE;
    uint16_t head[4] = { (uint16_t)x, (uint16_t)y, (uint16_t)w, (uint16_t)h };
    uint8_t *out = rgb;
    for (int j = 0; j < h; j++)
        for (int i = 0; i < w; i++) {
            uint32_t p = c->pixels[(size_t)(y + j) * c->width + x + i];
            *out++ = (uint8_t)(p >> 16);
            *out++ = (uint8_t)(p >> 8);
            *out++ = (uint8_t)p;
        }
    size_t size = (size_t)(out - rgb);
    return fwrite(head, sizeof head, 1, stdout) == 1 && fwrite(rgb, 1, size, stdout) == size;
}

static int send_frame(City *c)
{
    static const uint16_t end[4];
    for (int t = 0; t < c->columns * c->rows; t++) {
        if (!c->dirty[t]) continue;
        c->dirty[t] = 0;
        if (!send_tile(c, t % c->columns * TILE, t / c->columns * TILE)) return 0;
    }
    return fwrite(end, sizeof end, 1, stdout) == 1 && fflush(stdout) == 0;
}

int main(int argc, char **argv)
{
    int width = 0, height = 0;
    for (int i = 1; i + 1 < argc; i += 2) {
        if (!strcmp(argv[i], "--width")) width = atoi(argv[i + 1]);
        else if (!strcmp(argv[i], "--height")) height = atoi(argv[i + 1]);
    }
    if (width < 1 || height < 1 || width > 16384 || height > 16384) {
        fprintf(stderr, "line-city: --width and --height are needed, 1 to 16384\n");
        return 2;
    }
    City city;
    if (!city_init(&city, width, height, (uint64_t)time(NULL) ^ (uint64_t)getpid() << 20)) {
        fprintf(stderr, "line-city: out of memory\n");
        return 1;
    }
    char line[64];
    int ok = 1;
    while (ok && fgets(line, sizeof line, stdin)) {
        double seconds;
        if (sscanf(line, "frame %lf", &seconds) != 1) continue;
        city_step(&city, seconds > 0 ? seconds < 0.5 ? seconds : 0.5 : 0);
        ok = send_frame(&city);
    }
    if (!ok) fprintf(stderr, "line-city: cannot write to stdout\n");
    city_free(&city);
    return !ok;
}
