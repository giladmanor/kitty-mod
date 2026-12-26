#include "spiral.h"

#include <math.h>
#include <stdlib.h>
#include <string.h>

/* A nautilus shell widens about three times each turn: r = R0 * e^(GROWTH * angle). */
#define GROWTH   (log(3.0) / (2.0 * M_PI))
#define R0       3.0
#define LINE     1.6          /* line width, pixels */
#define STEP     0.5          /* arc length between stamps */
#define BACKGROUND 0xFF000000u
#define OUTLINE  0.28         /* the spiral line's brightness, just above the fill's */
#define SPOKE    1.0          /* arc length between fill lines */
#define FAINT    0.22         /* fill line brightness, of the spiral's */
#define NOISE    1.0          /* how far a fill line's hue may stray; 6 is the whole wheel */
#define ROOM     10           /* clear pixels a new seed needs around it */
#define RETRY    1.0          /* seconds between looks for room */

static double rnd(World *w)   /* [0, 1) */
{
    w->rng ^= w->rng << 13;
    w->rng ^= w->rng >> 7;
    w->rng ^= w->rng << 17;
    return (double)(w->rng >> 11) / 9007199254740992.0;
}

static void touch(World *w, int x, int y)
{
    w->dirty[(y / TILE) * w->columns + x / TILE] = 1;
}

static void hue_color(double hue, uint8_t rgb[3])
{
    for (int i = 0; i < 3; i++) {
        double k = fmod((const double[]){5, 3, 1}[i] + hue + 6.0, 6.0);
        double v = fmin(fmin(k, 4.0 - k), 1.0);
        rgb[i] = (uint8_t)((1.0 - 0.75 * fmax(v, 0.0)) * 255);
    }
}

static void point_at(const Spiral *s, double len, double *x, double *y)
{
    /* Radius grows linearly with arc length on a logarithmic spiral. */
    double radius = R0 + len * GROWTH / sqrt(1.0 + GROWTH * GROWTH);
    double angle = s->phase + s->turn * log(radius / R0) / GROWTH;
    *x = s->cx + radius * cos(angle);
    *y = s->cy + radius * sin(angle);
}

static int blocked(const World *w, uint16_t id, double x, double y)
{
    int px = (int)floor(x), py = (int)floor(y);
    if (px < 1 || py < 1 || px >= w->width - 1 || py >= w->height - 1) return 1;
    for (int j = py - 1; j <= py + 1; j++)
        for (int i = px - 1; i <= px + 1; i++) {
            uint16_t o = w->owner[(size_t)j * w->width + i];
            if (o && o != id) return 1;
        }
    return 0;
}

/* An anti-aliased dot; keeps the strongest coverage so overlapping stamps do not thicken. */
static void stamp(World *w, const Spiral *s, double x, double y)
{
    double reach = LINE / 2 + 0.5;
    struct { int x0, y0, x1, y1; } r = { (int)floor(x - reach), (int)floor(y - reach),
                                         (int)ceil(x + reach) + 1, (int)ceil(y + reach) + 1 };
    if (r.x0 < 0) r.x0 = 0;
    if (r.y0 < 0) r.y0 = 0;
    if (r.x1 > w->width) r.x1 = w->width;
    if (r.y1 > w->height) r.y1 = w->height;
    for (int j = r.y0; j < r.y1; j++)
        for (int i = r.x0; i < r.x1; i++) {
            double cover = reach - hypot(i + 0.5 - x, j + 0.5 - y);
            if (cover <= 0) continue;
            if (cover > 1) cover = 1;
            size_t at = (size_t)j * w->width + i;
            uint32_t old = w->pixels[at];
            uint32_t red = (uint32_t)(s->r * cover), green = (uint32_t)(s->g * cover),
                     blue = (uint32_t)(s->b * cover);
            if (((old >> 16) & 255) > red) red = (old >> 16) & 255;
            if (((old >> 8) & 255) > green) green = (old >> 8) & 255;
            if ((old & 255) > blue) blue = old & 255;
            w->pixels[at] = BACKGROUND | red << 16 | green << 8 | blue;
            if (cover >= 0.5) w->owner[at] = s->id;
            touch(w, i, j);
        }
}

/* A faint line from a point of the spiral towards its seed, up to the next spiral line. */
static int next_prime(int n)
{
    for (;;) {
        int d = 2;
        n++;
        while (d * d <= n && n % d) d++;
        if (n > 1 && d * d > n) return n;
    }
}

/* A new fill colour at every prime pixel from the start of the spiral. */
static double fill_hue(World *w, Spiral *s)
{
    int n = (int)s->s;
    while (n >= s->next) {
        s->from = s->to;
        s->to = NOISE * (rnd(w) - 0.5);
        s->last = s->next;
        s->next = next_prime(s->next);
    }
    return s->hue + s->from + (s->to - s->from) * (n - s->last) / (s->next - s->last);
}

static void fill(World *w, Spiral *s, double x, double y)
{
    double length = hypot(s->cx - x, s->cy - y);
    if (length < 3) return;
    double dx = (s->cx - x) / length, dy = (s->cy - y) / length;
    uint8_t rgb[3];       /* one colour for the whole line, noise in the hue only */
    hue_color(fill_hue(w, s), rgb);
    uint32_t colour = BACKGROUND | (uint32_t)(rgb[0] * FAINT) << 16 |
                      (uint32_t)(rgb[1] * FAINT) << 8 | (uint32_t)(rgb[2] * FAINT);
    for (double d = 2; d < length; d += 0.7) {
        int i = (int)floor(x + dx * d), j = (int)floor(y + dy * d);
        if (i < 0 || j < 0 || i >= w->width || j >= w->height) return;
        size_t at = (size_t)j * w->width + i;
        if (w->owner[at]) return;
        if (w->pixels[at] != BACKGROUND) continue;   /* the first line to reach a pixel keeps it */
        w->pixels[at] = colour;
        touch(w, i, j);
    }
}

static int clear_around(const World *w, int x, int y)
{
    if (x - ROOM < 0 || y - ROOM < 0 || x + ROOM >= w->width || y + ROOM >= w->height) return 0;
    for (int j = -ROOM; j <= ROOM; j++)
        for (int i = -ROOM; i <= ROOM; i++)
            if (i * i + j * j <= ROOM * ROOM &&
                w->pixels[(size_t)(y + j) * w->width + x + i] != BACKGROUND) return 0;
    return 1;
}

/* A new spiral on untouched ground, away from the other growing seeds when possible. */
static int seed(World *w, Spiral *s)
{
    if (w->next_id == UINT16_MAX) return 0;
    double apart = 0.5 * sqrt((double)w->width * w->height / w->count);
    for (int attempt = 0; attempt < 300; attempt++) {
        int x = (int)(w->width * rnd(w)), y = (int)(w->height * rnd(w));
        if (!clear_around(w, x, y)) continue;
        int near = 0;
        for (int m = 0; m < w->count && attempt < 100; m++)
            near |= w->spiral[m].alive && hypot(x - w->spiral[m].cx, y - w->spiral[m].cy) < apart;
        if (near) continue;
        *s = (Spiral){ .cx = x, .cy = y, .phase = rnd(w) * 2 * M_PI,
                       .turn = rnd(w) < 0.5 ? -1 : 1, .alive = 1, .id = ++w->next_id, .next = 2 };
        s->hue = rnd(w) * 6.0;
        uint8_t rgb[3];
        hue_color(s->hue, rgb);
        s->r = (uint8_t)(rgb[0] * OUTLINE);
        s->g = (uint8_t)(rgb[1] * OUTLINE);
        s->b = (uint8_t)(rgb[2] * OUTLINE);
        w->alive++;
        return 1;
    }
    return 0;
}

void world_reset(World *w)
{
    size_t n = (size_t)w->width * w->height;
    for (size_t i = 0; i < n; i++) w->pixels[i] = BACKGROUND;
    memset(w->owner, 0, n * sizeof *w->owner);
    memset(w->dirty, 1, (size_t)w->columns * w->rows);
    memset(w->spiral, 0, sizeof w->spiral);
    w->next_id = 0;
    w->alive = 0;
    w->retry = 0;
    for (int k = 0; k < w->count; k++) seed(w, &w->spiral[k]);
}

int world_init(World *w, int width, int height, int count, double speed, uint64_t random)
{
    memset(w, 0, sizeof *w);
    w->width = width;
    w->height = height;
    w->count = count < 1 ? 1 : count > SPIRAL_MAX ? SPIRAL_MAX : count;
    w->speed = speed;
    w->rng = random * 0x9E3779B97F4A7C15ull + 1;
    w->columns = (width + TILE - 1) / TILE;
    w->rows = (height + TILE - 1) / TILE;
    w->pixels = malloc((size_t)width * height * sizeof *w->pixels);
    w->owner = malloc((size_t)width * height * sizeof *w->owner);
    w->dirty = malloc((size_t)w->columns * w->rows);
    if (!w->pixels || !w->owner || !w->dirty) { world_free(w); return 0; }
    world_reset(w);
    return 1;
}

void world_step(World *w, double dt)
{
    w->retry -= dt;
    int look = w->retry <= 0;
    if (look) w->retry = RETRY;
    for (int k = 0; k < w->count; k++) {
        Spiral *s = &w->spiral[k];
        if (!s->alive) {
            if (!look || !seed(w, s)) continue;
        }
        s->owed += w->speed * dt;
        while (s->owed >= STEP) {
            double x, y;
            point_at(s, s->s + STEP, &x, &y);
            if (blocked(w, s->id, x, y)) {
                s->alive = 0;
                w->alive--;
                seed(w, s);       /* the next one starts at once if there is room */
                break;
            }
            stamp(w, s, x, y);
            s->s += STEP;
            s->owed -= STEP;
            s->spoke += STEP;
            if (s->spoke >= SPOKE) { fill(w, s, x, y); s->spoke = 0; }
        }
    }
}

void world_free(World *w)
{
    free(w->pixels);
    free(w->owner);
    free(w->dirty);
    w->pixels = NULL;
    w->owner = NULL;
    w->dirty = NULL;
}
