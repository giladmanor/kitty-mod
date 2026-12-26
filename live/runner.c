/* kitty-live: runs an animation program as a subprocess and paints what it draws
   behind the terminal's text, with the kitty graphics protocol.

     kitty-live --tty DEV [--watch PID] [--fps N] [--tile PX] [--control FILE] [--stats FILE] -- PROGRAM [ARGS]

   The screen is cut into tiles of whole cells; only tiles that changed are sent,
   each as one write, its pixels through shared memory.
   SIGHUP: read the frame rate from --control again. SIGUSR1: send everything again.
   SIGTERM: take the picture down and leave. Animation protocol: animations/spirals/main.c. */
#include <errno.h>
#include <fcntl.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <sys/resource.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

#define Z_INDEX   (-1073741900)   /* as the still background: under cell backgrounds and the widgets */
#define FIRST_ID  20000
#define KEPT      8192            /* shared-memory names remembered until the terminal had time to take them */
#define KEEP_FOR  2.0

static volatile sig_atomic_t stop, reread, redraw;

static int tty = -1, cols, rows, cell_w, cell_h, width, height;
static int across, down, tile_cols, tile_rows;
static uint8_t *frame, *dirty;
static FILE *to_child, *from_child;
static pid_t child;
static unsigned long long sent_tiles, sent_bytes;
static struct { char name[24]; double at; } kept[KEPT];
static unsigned kept_next;

static void on_signal(int s)
{
    if (s == SIGHUP) reread = 1;
    else if (s == SIGUSR1) redraw = 1;
    else stop = 1;
}

static double now(void)
{
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return t.tv_sec + t.tv_nsec / 1e9;
}

static int put(const char *data, size_t n)
{
    while (n) {
        ssize_t w = write(tty, data, n);
        if (w < 0 && errno == EINTR) continue;
        if (w <= 0) return 0;
        data += w;
        n -= (size_t)w;
    }
    return 1;
}

static void base64(const char *in, char *out)
{
    static const char *abc = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    size_t n = strlen(in);
    for (size_t i = 0; i < n; i += 3) {
        uint32_t v = (uint8_t)in[i] << 16 | (i + 1 < n ? (uint8_t)in[i + 1] << 8 : 0) | (i + 2 < n ? (uint8_t)in[i + 2] : 0);
        *out++ = abc[v >> 18];
        *out++ = abc[v >> 12 & 63];
        *out++ = i + 1 < n ? abc[v >> 6 & 63] : '=';
        *out++ = i + 2 < n ? abc[v & 63] : '=';
    }
    *out = 0;
}

static int send_tile(int t)
{
    int col = t % across * tile_cols, row = t / across * tile_rows;
    int c = cols - col < tile_cols ? cols - col : tile_cols;
    int r = rows - row < tile_rows ? rows - row : tile_rows;
    int w = c * cell_w, h = r * cell_h;
    size_t size = (size_t)w * h * 3;
    uint64_t random;
    arc4random_buf(&random, sizeof random);
    char name[24], coded[40], command[256];
    snprintf(name, sizeof name, "/kmod-%016llx", (unsigned long long)random);
    int fd = shm_open(name, O_CREAT | O_EXCL | O_RDWR, 0600);
    if (fd < 0) return 0;
    uint8_t *map = MAP_FAILED;
    if (!ftruncate(fd, (off_t)size)) map = mmap(NULL, size, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
    close(fd);
    if (map == MAP_FAILED) { shm_unlink(name); return 0; }
    for (int j = 0; j < h; j++)
        memcpy(map + (size_t)j * w * 3, frame + ((size_t)(row * cell_h + j) * width + col * cell_w) * 3, (size_t)w * 3);
    munmap(map, size);

    if (kept[kept_next].name[0]) shm_unlink(kept[kept_next].name);
    snprintf(kept[kept_next].name, sizeof kept[0].name, "%s", name);
    kept[kept_next].at = now();
    kept_next = (kept_next + 1) % KEPT;

    base64(name, coded);
    int n = snprintf(command, sizeof command,
        "\0337\033[%d;%dH\033_Ga=T,f=24,s=%d,v=%d,i=%d,p=1,c=%d,r=%d,z=%d,C=1,q=2,t=s,S=%zu;%s\033\\\0338",
        row + 1, col + 1, w, h, FIRST_ID + t, c, r, Z_INDEX, size, coded);
    sent_tiles++;
    sent_bytes += size;
    return put(command, (size_t)n);
}

static void sweep(double older_than)
{
    for (unsigned i = 0; i < KEPT; i++)
        if (kept[i].name[0] && now() - kept[i].at >= older_than) {
            shm_unlink(kept[i].name);   /* already gone when the terminal took it */
            kept[i].name[0] = 0;
        }
}

static void take_down(void)
{
    char command[64];
    for (int t = 0; t < across * down; t++) {
        int n = snprintf(command, sizeof command, "\033_Ga=d,d=I,i=%d,q=2\033\\", FIRST_ID + t);
        if (!put(command, (size_t)n)) return;
    }
}

static void end_child(void)
{
    if (to_child) fclose(to_child);
    if (from_child) fclose(from_child);
    to_child = from_child = NULL;
    if (child > 0) { kill(child, SIGTERM); waitpid(child, NULL, 0); }
    child = 0;
}

static int start_child(char **argv, int argc)
{
    int in[2], out[2];
    if (pipe(in) || pipe(out)) return 0;
    char w[12], h[12];
    snprintf(w, sizeof w, "%d", width);
    snprintf(h, sizeof h, "%d", height);
    char **args = calloc((size_t)argc + 5, sizeof *args);
    memcpy(args, argv, (size_t)argc * sizeof *args);
    args[argc] = "--width"; args[argc + 1] = w; args[argc + 2] = "--height"; args[argc + 3] = h;
    child = fork();
    if (child == 0) {
        dup2(in[0], 0);
        dup2(out[1], 1);
        close(in[0]); close(in[1]); close(out[0]); close(out[1]); close(tty);
        execvp(args[0], args);
        _exit(127);
    }
    free(args);
    close(in[0]); close(out[1]);
    to_child = fdopen(in[1], "w");
    from_child = fdopen(out[0], "r");
    return child > 0 && to_child && from_child;
}

/* One frame: ask the animation, lay its rectangles over ours, mark their tiles. */
static int draw(double seconds)
{
    static uint8_t *row;
    static size_t room;
    if (fprintf(to_child, "frame %.4f\n", seconds) < 0 || fflush(to_child)) return 0;
    for (;;) {
        uint16_t r[4];
        if (fread(r, sizeof r, 1, from_child) != 1) return 0;
        if (!r[2]) return 1;
        if (r[0] + r[2] > width || r[1] + r[3] > height || !r[3]) return 0;
        if (room < (size_t)r[2] * 3) row = realloc(row, room = (size_t)r[2] * 3);
        for (int j = 0; j < r[3]; j++) {
            if (fread(row, 3, r[2], from_child) != r[2]) return 0;
            memcpy(frame + ((size_t)(r[1] + j) * width + r[0]) * 3, row, (size_t)r[2] * 3);
        }
        int tw = tile_cols * cell_w, th = tile_rows * cell_h;
        for (int y = r[1] / th; y <= (r[1] + r[3] - 1) / th; y++)
            for (int x = r[0] / tw; x <= (r[0] + r[2] - 1) / tw; x++)
                dirty[y * across + x] = 1;
    }
}

/* Reads the terminal's size; 1 when it changed. */
static int measure(int tile)
{
    struct winsize size;
    if (ioctl(tty, TIOCGWINSZ, &size) || !size.ws_col || !size.ws_row) return 0;
    int cw = size.ws_xpixel ? size.ws_xpixel / size.ws_col : 10;
    int ch = size.ws_ypixel ? size.ws_ypixel / size.ws_row : 20;
    if (size.ws_col == cols && size.ws_row == rows && cw == cell_w && ch == cell_h) return 0;
    if (frame) take_down();
    cols = size.ws_col; rows = size.ws_row; cell_w = cw; cell_h = ch;
    width = cols * cw; height = rows * ch;
    tile_cols = tile / cw > 0 ? tile / cw : 1;
    tile_rows = tile / ch > 0 ? tile / ch : 1;
    across = (cols + tile_cols - 1) / tile_cols;
    down = (rows + tile_rows - 1) / tile_rows;
    free(frame); free(dirty);
    frame = calloc((size_t)width * height, 3);
    dirty = calloc((size_t)across * down, 1);
    if (!frame || !dirty) exit(1);
    return 1;
}

static double read_fps(const char *path, double fps)
{
    FILE *f = path ? fopen(path, "r") : NULL;
    if (!f) return fps;
    double v;
    if (fscanf(f, "fps %lf", &v) == 1 && v >= 1 && v <= 60) fps = v;
    fclose(f);
    return fps;
}

static double cpu_seconds(void)
{
    struct rusage u;
    getrusage(RUSAGE_SELF, &u);
    return u.ru_utime.tv_sec + u.ru_stime.tv_sec + (u.ru_utime.tv_usec + u.ru_stime.tv_usec) / 1e6;
}

int main(int argc, char **argv)
{
    const char *device = NULL, *control = NULL, *stats = NULL;
    double fps = 25;
    int tile = 128, watch = 0, i = 1;
    for (; i + 1 < argc && strcmp(argv[i], "--"); i += 2) {
        if (!strcmp(argv[i], "--tty")) device = argv[i + 1];
        else if (!strcmp(argv[i], "--watch")) watch = atoi(argv[i + 1]);
        else if (!strcmp(argv[i], "--fps")) fps = atof(argv[i + 1]);
        else if (!strcmp(argv[i], "--tile")) tile = atoi(argv[i + 1]);
        else if (!strcmp(argv[i], "--control")) control = argv[i + 1];
        else if (!strcmp(argv[i], "--stats")) stats = argv[i + 1];
        else break;
    }
    if (!device || i + 1 >= argc || strcmp(argv[i], "--") || fps < 1 || fps > 60 || tile < 16 || tile > 1024) {
        fprintf(stderr, "usage: kitty-live --tty DEV [--watch PID] [--fps 1-60] [--tile PX] "
                        "[--control FILE] [--stats FILE] -- PROGRAM [ARGS]\n");
        return 2;
    }
    char **program = argv + i + 1;
    int words = argc - i - 1;
    tty = open(device, O_WRONLY | O_NOCTTY);
    if (tty < 0) { perror(device); return 1; }
    /* SA_RESTART: a signal in the middle of reading a frame must not break it. */
    struct sigaction action = { .sa_handler = on_signal, .sa_flags = SA_RESTART };
    int signals[] = { SIGHUP, SIGUSR1, SIGTERM, SIGINT };
    for (int k = 0; k < 4; k++) sigaction(signals[k], &action, NULL);
    signal(SIGPIPE, SIG_IGN);
    fps = read_fps(control, fps);

    double due = now(), last = due, checked = 0, told = due, cpu = cpu_seconds();
    unsigned long frames = 0;
    int status = 0;
    while (!stop) {
        double t = now();
        if (t - checked >= 1) {
            checked = t;
            if (watch && kill(watch, 0) && errno == ESRCH) break;
            if (measure(tile)) {
                end_child();
                if (!start_child(program, words)) { status = 1; break; }
            }
            sweep(KEEP_FOR);
        }
        if (!frame) { fprintf(stderr, "kitty-live: %s has no size\n", device); status = 1; break; }
        if (reread) { reread = 0; fps = read_fps(control, fps); }
        if (redraw) { redraw = 0; memset(dirty, 1, (size_t)across * down); }
        if (!draw(t - last)) {
            if (!stop) { fprintf(stderr, "kitty-live: the animation stopped answering\n"); status = 1; }
            break;
        }
        last = t;
        frames++;
        for (int k = 0; k < across * down && !stop; k++)
            if (dirty[k]) {
                dirty[k] = 0;
                if (!send_tile(k)) { stop = 1; status = errno == EINTR ? 0 : 1; }
            }
        if (stats && t - told >= 2) {
            FILE *f = fopen(stats, "w");
            if (f) {
                double span = t - told, used = cpu_seconds();
                fprintf(f, "{\"fps\": %g, \"achieved\": %.1f, \"tiles\": %.0f, \"megabytes\": %.2f, \"cpu\": %.1f, "
                           "\"child\": %d, \"width\": %d, \"height\": %d}\n",
                        fps, frames / span, sent_tiles / span, sent_bytes / span / 1e6,
                        (used - cpu) / span * 100, (int)child, width, height);
                fclose(f);
                cpu = used;
            }
            told = t; frames = 0; sent_tiles = sent_bytes = 0;
        }
        due += 1 / fps;
        double wait = due - now();
        if (wait <= 0) due = now();
        else {
            struct timespec pause = { (time_t)wait, (long)((wait - (time_t)wait) * 1e9) };
            nanosleep(&pause, NULL);
        }
    }
    end_child();
    take_down();
    usleep(300000);
    sweep(0);
    return status;
}
