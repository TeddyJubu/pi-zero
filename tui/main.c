#ifdef __APPLE__
#define _DARWIN_C_SOURCE
#endif
#define _POSIX_C_SOURCE 200809L
#include "ui.h"
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#ifdef __APPLE__
#include <mach-o/dyld.h>
#endif
#include <poll.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/un.h>
#include <sys/wait.h>
#include <termios.h>
#include <time.h>
#include <unistd.h>

int busy, raw, rows = 24, cols = 80, turns, tools;
long latency;
/* No initialized pointers here: a rebase would dirty a data page in core mode. */
const char *model, *sock;
static const char *binary, *url, *system_text, *limit;
static const char *self;
static char *custom, *custom_url;
#ifdef __APPLE__
static char self_path[PATH_MAX];
#endif
static int alt = 1, wakeup[2], channel = -1, connecting, reply, tui_key;
static volatile sig_atomic_t done;
static pid_t child;
static long long started, last_interrupt;
static char outgoing[65536], *line;
static size_t sent, pending, used, capacity;

static long long millis(void)
{
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return t.tv_sec * 1000LL + t.tv_nsec / 1000000;
}

static void notify(int sig)
{
    int saved = errno;
    unsigned char c = (unsigned char)sig;
    if (sig != SIGWINCH && sig != SIGINT) done = 1;
    if (write(wakeup[1], &c, 1) < 0) {}
    errno = saved;
}

static int nonblock(int fd)
{
    return fcntl(fd, F_SETFL, O_NONBLOCK);
}

static void resize(void)
{
    struct winsize w;
    if (!ioctl(1, TIOCGWINSZ, &w) && w.ws_col && w.ws_row) {
        rows = w.ws_row;
        cols = w.ws_col;
    }
}

static void disconnect(void)
{
    if (channel >= 0) close(channel);
    channel = -1;
    if (child > 0) {
        /* The REPL owns a process group, including tools still in that group. */
        kill(-child, SIGKILL);
        kill(child, SIGKILL);
        while (waitpid(child, NULL, 0) < 0 && errno == EINTR) {}
        child = 0;
    }
    pending = used = connecting = 0;
    free(line);
    line = NULL;
    capacity = 0;
}

static void finish(const char *error)
{
    if (busy) latency = (long)(millis() - started);
    busy = 0;
    if (error) add(ERROR, error);
    if (sock || error) disconnect();
}

void quit(void) { done = 1; }

void interrupt_turn(void)
{
    long long now = millis();
    if (last_interrupt && now - last_interrupt < 750) quit();
    else if (busy) finish("Cancelled");
    last_interrupt = now;
}

static int launch(void)
{
    int pair[2];
    if (socketpair(AF_UNIX, SOCK_STREAM, 0, pair)) return -1;
    child = fork();
    if (!child) {
        const char *args[12];
        int n = 0;
        setpgid(0, 0);
        close(pair[0]);
        close(wakeup[0]); close(wakeup[1]);
        for (int i = 0; i <= 2; i++) if (dup2(pair[1], i) < 0) _exit(126);
        if (pair[1] > 2) close(pair[1]);
        signal(SIGPIPE, SIG_DFL);
        signal(SIGQUIT, SIG_DFL);
        signal(SIGTSTP, SIG_DFL);
        /* A key entered in the TUI trusts exactly the endpoint typed with it;
         * a shell-exported key still needs an explicit OPENAI_BASE_URL. */
        if (tui_key && url && !getenv("OPENAI_BASE_URL")) setenv("OPENAI_BASE_URL", url, 1);
        args[n++] = binary ? binary : self;
        args[n++] = "--json";
        args[n++] = "--model"; args[n++] = model;
        if (url) { args[n++] = "--api-url"; args[n++] = url; }
        if (limit) { args[n++] = "--max-turns"; args[n++] = limit; }
        if (system_text) { args[n++] = "--system"; args[n++] = system_text; }
        args[n] = NULL;
        /* Without --pi-bin the backend is this same executable's core. */
        if (!binary) {
#ifdef __APPLE__
            if (*self_path) execv(self_path, (char *const *)args);
#else
            execv("/proc/self/exe", (char *const *)args);
#endif
        }
        execvp(args[0], (char *const *)args);
        static const char msg[] = "Cannot execute pi-zero; check --pi-bin\n";
        if (write(2, msg, sizeof msg - 1) < 0) {}
        _exit(127);
    }
    close(pair[1]);
    channel = pair[0];
    if (child < 0) return -1;
    setpgid(child, child);
    return nonblock(channel);
}

static int open_socket(void)
{
    struct sockaddr_un addr = {0};
    addr.sun_family = AF_UNIX;
    strcpy(addr.sun_path, sock);
    channel = socket(AF_UNIX, SOCK_STREAM, 0);
    if (channel < 0 || nonblock(channel)) return -1;
    if (connect(channel, (struct sockaddr *)&addr, sizeof addr) == 0) return 0;
    connecting = errno == EINPROGRESS;
    return connecting ? 0 : -1;
}

/* Saved key lives at ~/.pi-zero/key; an exported OPENAI_API_KEY wins. */
static int key_path(char *out, size_t size)
{
    const char *home = getenv("HOME");
    return home && *home && snprintf(out, size, "%s/.pi-zero/key", home) < (int)size ? 0 : -1;
}

static void load_key(void)
{
    char path[PATH_MAX], buf[4096];
    if (getenv("OPENAI_API_KEY") || key_path(path, sizeof path)) return;
    int fd = open(path, O_RDONLY | O_NOFOLLOW);  /* never read through a symlink */
    if (fd < 0) return;
    ssize_t n = read(fd, buf, sizeof buf - 1);
    close(fd);
    if (n > 0) {
        buf[n] = 0;
        buf[strcspn(buf, "\r\n")] = 0;
        if (*buf && !setenv("OPENAI_API_KEY", buf, 1)) tui_key = 1;
    }
}

/* Called by /key after OPENAI_API_KEY is set for this session. Writes a temp
 * file and renames it into place, so a failed save leaves any previously
 * saved key intact instead of truncating or corrupting it; rename() also
 * replaces a symlink at the target rather than writing through it. */
static void save_key(const char *k)
{
    char path[PATH_MAX], tmp[PATH_MAX];
    if (key_path(path, sizeof path)) { add(ERROR, "HOME unset; key kept for this session only"); return; }
    int n = snprintf(tmp, sizeof tmp, "%s.tmp.%ld", path, (long)getpid());
    if (n < 0 || (size_t)n >= sizeof tmp) { add(ERROR, "Cannot save key; kept for this session only"); return; }
    char *slash = strrchr(path, '/');
    *slash = 0;
    if (mkdir(path, 0700) && errno != EEXIST) { add(ERROR, "Cannot create ~/.pi-zero; key not saved"); return; }
    *slash = '/';
    int fd = open(tmp, O_WRONLY | O_CREAT | O_TRUNC | O_NOFOLLOW, 0600);  /* owner-only: it's a secret */
    if (fd < 0) { add(ERROR, "Cannot save key; kept for this session only"); return; }
    size_t len = strlen(k);
    int ok = !fchmod(fd, 0600) && write(fd, k, len) == (ssize_t)len && write(fd, "\n", 1) == 1;
    if (close(fd) || !ok || rename(tmp, path)) {
        unlink(tmp);
        add(ERROR, "Cannot save key; kept for this session only");
    }
}

static void command(void)
{
    if (!strcmp(input, "/quit")) quit();
    else if (!strcmp(input, "/help"))
        add(INFO, "/help  /clear  /status  /raw  /model NAME  /url URL  /key KEY  /quit\nPgUp/PgDn: scroll   Ctrl-C: cancel   Ctrl-D: exit");
    else if (!strcmp(input, "/status")) {
        char status[256];
        snprintf(status, sizeof status, "Status: %s  %s  turns:%d tools:%d  last:%ldms",
                 sock ? "daemon" : "direct", model, turns, tools, latency);
        add(INFO, status);
    } else if (!strcmp(input, "/clear")) {
        disconnect(); clear_log(); turns = tools = latency = 0;
        add(INFO, "Cleared");
    } else if (!strcmp(input, "/raw")) raw = !raw;
    else if (!strncmp(input, "/model ", 7) && input[7]) {
        if (sock) { add(ERROR, "Set --model on the daemon and restart it."); return; }
        char *name = strdup(input + 7);
        if (!name) { add(ERROR, "Out of memory"); return; }
        disconnect(); free(custom); model = custom = name;
        add(INFO, "Model changed; new session");
    } else if (!strncmp(input, "/url ", 5) && input[5]) {
        if (sock) { add(ERROR, "Set --api-url on the daemon and restart it."); return; }
        char *u = strdup(input + 5);
        if (!u) { add(ERROR, "Out of memory"); return; }
        /* The key is only sent to a matching base, so trust exactly this endpoint. */
        if (setenv("OPENAI_BASE_URL", u, 1)) { free(u); add(ERROR, "Cannot set URL"); return; }
        disconnect(); free(custom_url); url = custom_url = u;
        add(INFO, "API URL changed; new session");
    } else if (!strncmp(input, "/key ", 5) && input[5]) {
        if (sock) { add(ERROR, "Set OPENAI_API_KEY in the daemon's environment."); return; }
        if (setenv("OPENAI_API_KEY", input + 5, 1)) { add(ERROR, "Cannot set key"); return; }
        tui_key = 1;
        save_key(input + 5);
        disconnect();
        add(INFO, "API key set; new session");
    } else add(ERROR, "Unknown command; try /help");
}

static void send_prompt(void);

void submit(void)
{
    if (*input == '/') { command(); return; }
    if (turns < INT_MAX) turns++;
    add(USER, input);
    reply = 0; sent = 0;
    started = millis();
    busy = 1;
    if (channel < 0 && (sock ? open_socket() : launch())) {
        finish(sock ? "Daemon offline; check --socket and retry" : "Cannot start pi-zero");
        return;
    }
    pending = strlen(input);
    memcpy(outgoing, input, pending);
    outgoing[pending++] = '\n';
    if (!connecting) send_prompt();
}

static void send_prompt(void)
{
    if (connecting) {
        int err;
        socklen_t size = sizeof err;
        if (getsockopt(channel, SOL_SOCKET, SO_ERROR, &err, &size) || err) {
            finish("Daemon connection failed"); return;
        }
        connecting = 0;
    }
    ssize_t n = write(channel, outgoing + sent, pending - sent);
    if (n < 0) {
        if (errno != EAGAIN && errno != EWOULDBLOCK && errno != EINTR)
            finish("Could not send prompt");
        return;
    }
    sent += (size_t)n;
    if (pending == sent) {
        pending = 0;
        if (sock && shutdown(channel, SHUT_WR)) finish("Daemon disconnected");
    }
}

static void record(void)
{
    if (!used) return;
    line[used] = 0;
    used = 0;
    int kind = message(line);
    if (!kind) {
        if (!sock || !strncmp(line, "pi-zero:", 8)) { finish(line); return; }
        if (reply == 2 || !strncmp(line, "{\"role\"", 7)) {
            finish("Incomplete or invalid daemon JSONL"); return;
        }
        add(PROSE, line);
        reply = 1;
    } else {
        reply = kind;
        if (!sock && kind == 1) finish(NULL);
    }
    if (capacity > 65536) { free(line); line = NULL; capacity = 0; }
}

static void receive(void)
{
    char buf[8192];
    ssize_t n = read(channel, buf, sizeof buf);
    if (n < 0) {
        if (errno != EINTR && errno != EAGAIN && errno != EWOULDBLOCK)
            finish("Connection lost");
    } else if (!n) {
        record();
        if (channel >= 0) {
            if (busy) finish(sock && reply == 1 ? NULL : "Disconnected before final reply");
            else disconnect();
        }
    } else for (ssize_t i = 0; i < n && channel >= 0; i++) {
        if (buf[i] == '\n') { record(); continue; }
        if (used + 1 >= capacity) {
            if (capacity > 2097152) { finish("Reply line exceeds 2 MiB"); return; }
            size_t size = capacity ? capacity * 2 : 4096;
            if (size > 2097152) size = 2097153;
            char *p = realloc(line, size);
            if (!p) { finish("Out of memory"); return; }
            capacity = size; line = p;
        }
        line[used++] = buf[i] ? buf[i] : ' ';
    }
}

static void run(void)
{
    unsigned char buf[8192];
    resize();
    while (!done) {
        draw();
        if (ferror(stdout) || done) break;
        struct pollfd fds[] = {{0, POLLIN, 0}, {wakeup[0], POLLIN, 0},
                              {channel, POLLIN | (pending ? POLLOUT : 0), 0}};
        if (poll(fds, 3, -1) < 0) {
            if (errno == EINTR && !done) {
                /* Process queued signal bytes before drawing again. */
                fds[0].revents = fds[2].revents = 0;
                fds[1].revents = POLLIN;
            } else break;
        }
        if (done) break;
        if (fds[1].revents) {
            ssize_t n = read(wakeup[0], buf, sizeof buf);
            for (ssize_t i = 0; i < n; i++) if (buf[i] == SIGINT) key(3);
            resize();
        }
        if (channel >= 0 && fds[2].revents) {
            if (pending && (fds[2].revents & POLLOUT)) send_prompt();
            if (channel >= 0 && (fds[2].revents & (POLLIN | POLLHUP | POLLERR))) receive();
        }
        if (fds[0].revents) {
            ssize_t n = read(0, buf, sizeof buf);
            if (n < 0 && errno == EINTR) continue;
            if (n <= 0) break;
            for (ssize_t i = 0; i < n && !done; i++) {
                if (buf[i] != 3) last_interrupt = 0;
                key(buf[i]);
            }
        }
    }
}

static int options(int argc, char **argv)
{
    for (int i = 1; i < argc; i++) {
        const char *a = argv[i];
        if (!strcmp(a, "-v") || !strcmp(a, "--version")) {
            puts("pi-zero-tui 0.2.0"); exit(0);
        }
        if (!strcmp(a, "-h") || !strcmp(a, "--help")) {
            puts("Usage: pi-zero --tui [--socket PATH | --pi-bin PATH] [--api-url URL]\n"
                 "  [--model MODEL] [--system TEXT] [--max-turns N] [--no-alt-screen]\n"
                 "  -h, --help    -v, --version\nSocket mode uses the daemon's API settings. Type /help in the editor.");
            exit(0);
        }
        if (!strcmp(a, "--no-alt-screen")) { alt = 0; continue; }
        if (++i >= argc || !*argv[i]) return -1;
        const char *v = argv[i];
        if (!strcmp(a, "--socket")) sock = v;
        else if (!strcmp(a, "--pi-bin")) binary = v;
        else if (!strcmp(a, "--api-url")) url = v;
        else if (!strcmp(a, "--model")) model = v;
        else if (!strcmp(a, "--system")) system_text = v;
        else if (!strcmp(a, "--max-turns")) {
            errno = 0;
            unsigned long n = strtoul(v, NULL, 10);
            if (!n || n > INT_MAX || errno || v[strspn(v, "0123456789")]) return -1;
            limit = v;
        } else return -1;
    }
    if (sock && (strlen(sock) >= sizeof(((struct sockaddr_un *)0)->sun_path) || binary || url || system_text || limit)) return -1;
#ifdef __APPLE__
    uint32_t size = sizeof self_path;
    if (_NSGetExecutablePath(self_path, &size)) *self_path = 0;
#endif
    return 0;
}

int pi_zero_tui_main(int argc, char **argv, const char *argv0)
{
    struct termios old, tty;
    struct sigaction sa = {0};
    self = argv0;
    model = "gpt-4o-mini";
    if (options(argc, argv)) { fputs("Invalid option or value; try --help\n", stderr); return 2; }
    load_key();
    if (!isatty(0) || !isatty(1) || tcgetattr(0, &old)) {
        fputs("pi-zero --tui needs a TTY on stdin and stdout\n", stderr); return 1;
    }
    if (pipe(wakeup) || nonblock(wakeup[0]) || nonblock(wakeup[1])) return 1;
    sigemptyset(&sa.sa_mask);
    sa.sa_handler = notify;
    sigaction(SIGTERM, &sa, NULL); sigaction(SIGHUP, &sa, NULL);
    sa.sa_flags = SA_RESTART;
    sigaction(SIGINT, &sa, NULL); sigaction(SIGWINCH, &sa, NULL);
    signal(SIGPIPE, SIG_IGN); signal(SIGTSTP, SIG_IGN); signal(SIGQUIT, SIG_IGN);
    tty = old;
    tty.c_iflag &= ~(BRKINT | ICRNL | INLCR | IGNCR | INPCK | ISTRIP | IXON | IXOFF | PARMRK);
    tty.c_lflag &= ~(ECHO | ICANON | ISIG | IEXTEN | ECHONL);
    tty.c_cflag = (tty.c_cflag & ~(CSIZE | PARENB)) | CS8;
    tty.c_cc[VMIN] = 1; tty.c_cc[VTIME] = 0;
    if (tcsetattr(0, TCSANOW, &tty)) return 1;
    if (alt) fputs("\033[?1049h", stdout);
    fputs("\033[?2004h\033[?1000h\033[?1006h", stdout);
    run();
    while (tcsetattr(0, TCSANOW, &old) && errno == EINTR) {}
    clearerr(stdout);
    fputs("\033[0m\033[?1006l\033[?1000l\033[?2004l\033[?25h", stdout);
    fputs(alt ? "\033[?1049l" : "\r\n", stdout);
    fflush(stdout);
    disconnect();
    return 0;
}
