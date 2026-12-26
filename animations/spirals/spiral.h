/* Growing nautilus spirals in a BGRA pixel buffer. Plain C, no OS calls. */
#ifndef SPIRAL_H
#define SPIRAL_H

#include <stdint.h>

#define SPIRAL_MAX 254
#define TILE 32              /* changes are tracked in TILE x TILE squares */

typedef struct {
    double cx, cy;      /* seed */
    double s;           /* arc length drawn, pixels */
    double owed;        /* length earned, not yet drawn */
    double phase, turn; /* start angle; +1 or -1 */
    double hue;         /* 0 .. 6 */
    uint8_t r, g, b;
    int alive;
    uint16_t id;        /* its mark in the owner map; never reused until a reset */
    double spoke;       /* arc length since the last fill line */
    double from, to;    /* fill hue offset: blending from one to the next */
    int last, next;     /* the primes (pixels from the seed) the blend runs between */
} Spiral;

typedef struct {
    int width, height, count, alive;
    double speed;       /* pixels a second along the line */
    uint32_t *pixels;   /* width * height, BGRA */
    uint16_t *owner;    /* width * height, id of the spiral line there, 0 = none */
    Spiral spiral[SPIRAL_MAX];
    int columns, rows;  /* tiles */
    uint8_t *dirty;     /* columns * rows, set when a tile changes; the caller clears it */
    uint16_t next_id;
    double retry;       /* seconds until seeds are tried again */
    uint64_t rng;
} World;

int  world_init(World *w, int width, int height, int count, double speed, uint64_t seed);
void world_reset(World *w);              /* new seeds, empty screen */
void world_step(World *w, double dt);    /* grow, and replace spirals that stopped */
void world_free(World *w);

#endif
