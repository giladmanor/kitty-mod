/* Straight lines growing over each other's colours, in a pixel buffer. Plain C, no OS calls. */
#ifndef CITY_H
#define CITY_H

#include <stdint.h>

#define LINES 20
#define TILE 32              /* changes are tracked in TILE x TILE squares */

typedef struct {
    double x, y;        /* seed */
    double dx, dy;      /* direction, unit length */
    double speed;       /* pixels a second */
    double length;      /* drawn so far */
    int filled;         /* length that has its fill lines */
    double owed;        /* length earned, not yet drawn */
    double rgb[3];      /* its colour at full brightness */
    double reach, reach_step;       /* noise for the fill's length, and its step per fill line */
    double rgba[4], rgba_step[4];   /* the same for the fill's colour and alpha */
    uint32_t colour;
    int alive;
    uint16_t id;        /* its mark in the owner map */
} Line;

typedef struct {
    int width, height;
    uint32_t *pixels;   /* width * height, 0xRRGGBB */
    uint16_t *owner;    /* width * height, id of the main line there, 0 = none */
    double cx, cy;      /* the centre of the city, where most seeds start */
    Line line[LINES];
    int columns, rows;  /* tiles */
    uint8_t *dirty;     /* columns * rows, set when a tile changes; the caller clears it */
    uint16_t last_id;
    double retry;       /* seconds until seeds are tried again */
    uint64_t rng;
} City;

int  city_init(City *c, int width, int height, uint64_t random);   /* 0 when out of memory */
void city_step(City *c, double dt);    /* grow, and replace lines that stopped */
void city_free(City *c);

#endif
