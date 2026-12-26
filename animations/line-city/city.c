#include "city.h"

#include <math.h>
#include <stdlib.h>
#include <string.h>

#define TAU        6.283185307179586
#define SLOWEST    3.0        /* pixels a second */
#define FASTEST    10.0
#define WIDTH      1.6        /* main line width, pixels */
#define STEP       0.5        /* length between stamps */
#define ADVANCE    2.0        /* a line moves this much at a time: fewer tiles for the terminal */
#define BATCH      4.0        /* and its fill follows in strips this wide */
#define OUTLINE    0.24       /* brightness of a main line */
#define FILL       0.27       /* brightness of a fill line */
#define REACH      0.30       /* length of a fill line, as a share of the main line's length */
#define REACH_NOISE 0.04      /* the noise moves that share up or down by at most this */
#define LENGTH_STEPS 14       /* fill lines from one noisy length to the next */
#define COLOUR_STEPS 40       /* and from one noisy colour and alpha to the next */
#define STRAY      0.45       /* how far the noise takes a fill's colour from the main line's */
#define FAINTEST   0.25       /* lowest alpha the noise gives, at the main line */
#define FADE       0.70       /* share of the alpha lost at a fill line's far end */
#define ROOM       12         /* pixels between a new seed and any main line */
#define CROWDING   50         /* how soon the chance of a seed drops, going out from the centre */
#define TIGHTNESS  3.0        /* how tightly seeds gather around the centre; higher is tighter */
#define TRIES      2000       /* places looked at for one seed */
#define RETRY      1.0        /* seconds between looks for room */

static double rnd(City *c)   /* [0, 1) */
{
    c->rng ^= c->rng << 13;
    c->rng ^= c->rng >> 7;
    c->rng ^= c->rng << 17;
    return (double)(c->rng >> 11) / 9007199254740992.0;
}

/* Noise that moves in straight runs. For each of the n values: picks a new number in [0, 1)
   and gives the step that takes the current value there in `steps` steps. n is 1 for a single
   value such as a length, more for a vector such as colour and alpha. */
static void noise(City *c, int steps, const double *current, double *step, int n)
{
    for (int i = 0; i < n; i++) step[i] = (rnd(c) - current[i]) / steps;
}

static void hue_colour(double hue, double rgb[3])   /* each 0 .. 1 */
{
    for (int i = 0; i < 3; i++) {
        double k = fmod((const double[]){5, 3, 1}[i] + hue, 6.0);
        rgb[i] = 1.0 - 0.7 * fmax(fmin(fmin(k, 4.0 - k), 1.0), 0.0);
    }
}

static uint32_t pack(const double rgb[3], double brightness)
{
    uint32_t packed = 0;
    for (int i = 0; i < 3; i++) packed = packed << 8 | (uint32_t)(rgb[i] * brightness * 255);
    return packed;
}

static uint32_t mix(uint32_t a, uint32_t b, double share)   /* share of b */
{
    uint32_t rgb = 0;
    for (int shift = 16; shift >= 0; shift -= 8) {
        int from = a >> shift & 255, to = b >> shift & 255;
        rgb |= (uint32_t)(from + (to - from) * share + 0.5) << shift;
    }
    return rgb;
}

static void touch(City *c, int x, int y)
{
    c->dirty[(y / TILE) * c->columns + x / TILE] = 1;
}

/* Another main line, or the edge of the screen, at or next to this point. */
static int blocked(const City *c, uint16_t id, double x, double y)
{
    int px = (int)floor(x), py = (int)floor(y);
    if (px < 1 || py < 1 || px >= c->width - 1 || py >= c->height - 1) return 1;
    for (int j = py - 1; j <= py + 1; j++)
        for (int i = px - 1; i <= px + 1; i++) {
            uint16_t o = c->owner[(size_t)j * c->width + i];
            if (o && o != id) return 1;
        }
    return 0;
}

/* An anti-aliased dot of the main line. */
static void stamp(City *c, const Line *l, double x, double y)
{
    double reach = WIDTH / 2 + 0.5;
    int x0 = (int)fmax(floor(x - reach), 0), x1 = (int)fmin(ceil(x + reach), c->width - 1);
    int y0 = (int)fmax(floor(y - reach), 0), y1 = (int)fmin(ceil(y + reach), c->height - 1);
    for (int j = y0; j <= y1; j++)
        for (int i = x0; i <= x1; i++) {
            double cover = fmin(reach - hypot(i + 0.5 - x, j + 0.5 - y), 1);
            size_t at = (size_t)j * c->width + i;
            /* A solid pixel is final: edges of later stamps must not thin it. */
            if (cover <= 0 || c->pixels[at] == l->colour) continue;
            c->pixels[at] = mix(c->pixels[at], l->colour, cover);
            if (cover >= 0.5) c->owner[at] = l->id;
            touch(c, i, j);
        }
}

/* One fill line: from the main line to its right, up to the next main line. It is the strip of
   pixels whose centres lie between `at` and `at + 1` along the main line, so neighbours leave
   no holes and no pixel is blended twice. */
static void fill(City *c, Line *l, int at)
{
    if (at % LENGTH_STEPS == 0) noise(c, LENGTH_STEPS, &l->reach, &l->reach_step, 1);
    if (at % COLOUR_STEPS == 0) noise(c, COLOUR_STEPS, l->rgba, l->rgba_step, 4);
    l->reach += l->reach_step;
    for (int i = 0; i < 4; i++) l->rgba[i] += l->rgba_step[i];

    double reach = at * (REACH + REACH_NOISE * (2 * l->reach - 1)), rgb[3];
    for (int i = 0; i < 3; i++) rgb[i] = l->rgb[i] + (l->rgba[i] - l->rgb[i]) * STRAY;
    uint32_t colour = pack(rgb, FILL);
    double alpha = FAINTEST + (1 - FAINTEST) * l->rgba[3];

    double rx = -l->dy, ry = l->dx;     /* right of the direction; y points down */
    double x = l->x + l->dx * (at + 0.5), y = l->y + l->dy * (at + 0.5);
    int wide = fabs(rx) >= fabs(ry);    /* walk column by column, or row by row */
    double major = wide ? rx : ry, slope = wide ? ry / rx : rx / ry;
    int sign = major < 0 ? -1 : 1, first = (int)floor(wide ? x : y) - sign;
    for (int k = 0; k <= reach * fabs(major) + 3; k++) {
        int a = first + sign * k;
        int b = (int)floor((wide ? y : x) + (a + 0.5 - (wide ? x : y)) * slope);
        for (int n = b - 1; n <= b + 1; n++) {
            int i = wide ? a : n, j = wide ? n : a;
            if (i < 0 || j < 0 || i >= c->width || j >= c->height) continue;
            double px = i + 0.5 - l->x, py = j + 0.5 - l->y;
            double along = px * l->dx + py * l->dy, d = px * rx + py * ry;
            if (along < at || along >= at + 1 || d < WIDTH / 2 + 0.5 || d >= reach) continue;
            size_t p = (size_t)j * c->width + i;
            if (c->owner[p] == l->id) continue;
            if (c->owner[p]) return;
            c->pixels[p] = mix(c->pixels[p], colour, alpha * (1 - FADE * d / reach));
            touch(c, i, j);
        }
    }
}

static int clear_around(const City *c, int x, int y)
{
    if (x < ROOM || y < ROOM || x + ROOM >= c->width || y + ROOM >= c->height) return 0;
    for (int j = y - ROOM; j <= y + ROOM; j++)
        for (int i = x - ROOM; i <= x + ROOM; i++)
            if (c->owner[(size_t)j * c->width + i]) return 0;
    return 1;
}

/* The chance that a seed may start here: 1 at the city's centre, falling with the logarithm of
   the distance to 0 at the farthest corner of the screen, and sharpened by TIGHTNESS. */
static double chance(const City *c, double x, double y)
{
    double far = hypot(fmax(c->cx, c->width - c->cx), fmax(c->cy, c->height - c->cy));
    double fall = log1p(CROWDING * hypot(x - c->cx, y - c->cy) / far) / log1p(CROWDING);
    return pow(fmax(1 - fall, 0), TIGHTNESS);
}

static int seed(City *c, Line *l)
{
    for (int attempt = 0; attempt < TRIES; attempt++) {
        int x = (int)(c->width * rnd(c)), y = (int)(c->height * rnd(c));
        if (rnd(c) >= chance(c, x, y) || !clear_around(c, x, y)) continue;
        double angle = rnd(c) * TAU;
        if (++c->last_id == 0) c->last_id = 1;
        *l = (Line){ .x = x + 0.5, .y = y + 0.5, .dx = cos(angle), .dy = sin(angle),
                     .speed = SLOWEST + (FASTEST - SLOWEST) * rnd(c), .reach = rnd(c),
                     .alive = 1, .id = c->last_id };
        hue_colour(rnd(c) * 6, l->rgb);
        l->colour = pack(l->rgb, OUTLINE);
        for (int i = 0; i < 4; i++) l->rgba[i] = rnd(c);
        stamp(c, l, l->x, l->y);
        return 1;
    }
    return 0;
}

static void fill_up_to(City *c, Line *l, double length)
{
    for (; l->filled + 1 <= length; l->filled++) fill(c, l, l->filled);
}

static void grow(City *c, Line *l)
{
    for (double end = l->length + ADVANCE; l->length < end; l->length += STEP) {
        double x = l->x + l->dx * (l->length + STEP), y = l->y + l->dy * (l->length + STEP);
        if (blocked(c, l->id, x, y)) {
            l->alive = 0;
            break;
        }
        stamp(c, l, x, y);
    }
    if (!l->alive || l->length - l->filled >= BATCH) fill_up_to(c, l, l->length);
}

int city_init(City *c, int width, int height, uint64_t random)
{
    memset(c, 0, sizeof *c);
    c->width = width;
    c->height = height;
    c->rng = random * 0x9E3779B97F4A7C15ull;
    if (!c->rng) c->rng = 1;
    c->columns = (width + TILE - 1) / TILE;
    c->rows = (height + TILE - 1) / TILE;
    size_t n = (size_t)width * height, tiles = (size_t)c->columns * c->rows;
    c->pixels = calloc(n, sizeof *c->pixels);
    c->owner = calloc(n, sizeof *c->owner);
    c->dirty = malloc(tiles);
    if (!c->pixels || !c->owner || !c->dirty) { city_free(c); return 0; }
    memset(c->dirty, 1, tiles);
    c->cx = width * rnd(c);
    c->cy = height * rnd(c);
    for (int k = 0; k < LINES; k++) seed(c, &c->line[k]);
    return 1;
}

void city_step(City *c, double dt)
{
    c->retry -= dt;
    int look = c->retry <= 0;
    if (look) c->retry = RETRY;
    for (int k = 0; k < LINES; k++) {
        Line *l = &c->line[k];
        if (!l->alive && (!look || !seed(c, l))) continue;
        l->owed += l->speed * dt;
        while (l->alive && l->owed >= ADVANCE) {
            l->owed -= ADVANCE;
            grow(c, l);
        }
        if (!l->alive) seed(c, l);      /* the next one starts at once if there is room */
    }
}

void city_free(City *c)
{
    free(c->pixels);
    free(c->owner);
    free(c->dirty);
    c->pixels = NULL;
    c->owner = NULL;
    c->dirty = NULL;
}
