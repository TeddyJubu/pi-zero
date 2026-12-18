#define _XOPEN_SOURCE 700
#include "ui.h"

#include <locale.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <wchar.h>

#define LOG_BYTES 65536u
#define LOG_RECORDS 512u
#define RECORD_BYTES 32768u
#define EDITOR_ROWS 4

struct record {
    size_t start, len;
    enum Kind kind;
};

static unsigned char arena[LOG_BYTES];
static struct record history[LOG_RECORDS];
static size_t first, count, tail, occupied, offset;

/* A source can be a contiguous string or a slice of the circular arena. */
struct source {
    const unsigned char *text;
    size_t start, len;
};

struct glyph {
    unsigned char bytes[4];
    unsigned int cp;
    size_t start, end, len;
    int width;
};

static void init_width(void)
{
    static int initialized;
    if (initialized)
        return;
    initialized = 1;
    if (MB_CUR_MAX == 1)
        (void)setlocale(LC_CTYPE, "");
    if (MB_CUR_MAX == 1 && !setlocale(LC_CTYPE, "C.UTF-8"))
        (void)setlocale(LC_CTYPE, "en_US.UTF-8");
}

static unsigned int byte_at(struct source s, size_t i)
{
    return s.text ? s.text[i] : arena[(s.start + i) % LOG_BYTES];
}

static unsigned int decode(struct source s, size_t p, size_t *end)
{
    unsigned int a = byte_at(s, p), cp, low;
    size_t n, i;
    *end = p + 1;
    if (a <= 0x9f)
        return a; /* Recognize bare C1 controls as well as UTF-8 C1. */
    if (a >= 0xc2 && a <= 0xdf) {
        n = 2; cp = a & 0x1f; low = 0x80;
    } else if (a >= 0xe0 && a <= 0xef) {
        n = 3; cp = a & 0x0f; low = 0x800;
    } else if (a >= 0xf0 && a <= 0xf4) {
        n = 4; cp = a & 0x07; low = 0x10000;
    } else {
        return 0xfffd;
    }
    if (s.len - p < n)
        return 0xfffd;
    for (i = 1; i < n; ++i) {
        a = byte_at(s, p + i);
        if ((a & 0xc0) != 0x80)
            return 0xfffd;
        cp = (cp << 6) | (a & 0x3f);
    }
    if (cp < low || cp > 0x10ffff || (cp >= 0xd800 && cp <= 0xdfff))
        return 0xfffd;
    *end = p + n;
    return cp;
}

static size_t skip_csi(struct source s, size_t p)
{
    while (p < s.len) {
        size_t next;
        unsigned int cp = decode(s, p, &next);
        if (cp == 0x1b || (cp >= 0x80 && cp <= 0x9f))
            return p; /* Let the scanner handle a new introducer. */
        p = next;
        if ((cp >= 0x40 && cp <= 0x7e) || cp == 0x18 || cp == 0x1a)
            break;
    }
    return p;
}

static size_t skip_string(struct source s, size_t p, int osc)
{
    while (p < s.len) {
        size_t next;
        unsigned int cp = decode(s, p, &next);
        p = next;
        if (cp == 0x9c || cp == 0x18 || cp == 0x1a || (osc && cp == 7))
            break;
        if (cp == 0x1b && p < s.len && byte_at(s, p) == '\\')
            return p + 1;
    }
    return p;
}

static size_t skip_escape(struct source s, size_t p)
{
    unsigned int b;
    if (p == s.len)
        return p;
    b = byte_at(s, p);
    if (b == '[')
        return skip_csi(s, p + 1);
    if (b == ']' || b == 'P' || b == 'X' || b == '^' || b == '_')
        return skip_string(s, p + 1, b == ']');
    /* Other ESC sequences: zero or more intermediates, then a final. */
    while (p < s.len && byte_at(s, p) >= 0x20 && byte_at(s, p) <= 0x2f)
        ++p;
    if (p < s.len && byte_at(s, p) >= 0x30 && byte_at(s, p) <= 0x7e)
        ++p;
    return p;
}

/* The only path from untrusted bytes to the screen. Newlines are layout
 * markers, never terminal output; tabs become ordinary spaces. */
static int next_glyph(struct source s, size_t *p, struct glyph *g)
{
    while (*p < s.len) {
        size_t i, end, start = *p;
        unsigned int cp = decode(s, start, &end);
        *p = end;
        if (cp == 0x1b) {
            *p = skip_escape(s, end);
            continue;
        }
        if (cp == 0x9b) {
            *p = skip_csi(s, end);
            continue;
        }
        if (cp == 0x9d || cp == 0x90 || cp == 0x98 || cp == 0x9e || cp == 0x9f) {
            *p = skip_string(s, end, cp == 0x9d);
            continue;
        }
        if ((cp < 0x20 && cp != '\n' && cp != '\t') ||
            (cp >= 0x7f && cp <= 0x9f) || cp == 0x061c ||
            cp == 0x200e || cp == 0x200f || (cp >= 0x202a && cp <= 0x202e) ||
            (cp >= 0x2066 && cp <= 0x2069))
            continue;

        g->start = start;
        g->end = end;
        g->cp = cp == '\t' ? ' ' : cp;
        g->width = g->cp == '\n' ? 0 : g->cp < 0x7f ? 1 : wcwidth((wchar_t)g->cp);
        g->len = end - start;
        if (cp == '\t' || g->width < 0) {
            g->cp = cp == '\t' ? ' ' : '?';
            g->bytes[0] = (unsigned char)g->cp;
            g->width = 1;
            g->len = 1;
        } else if (cp == 0xfffd) {
            g->bytes[0] = 0xef;
            g->bytes[1] = 0xbf;
            g->bytes[2] = 0xbd;
            g->len = 3;
        } else {
            for (i = 0; i < g->len; ++i)
                g->bytes[i] = (unsigned char)byte_at(s, start + i);
        }
        return 1;
    }
    return 0;
}

struct line {
    size_t end, next;
    int more;
};

static int cells(const struct glyph *g, int limit)
{
    return g->width > limit ? 1 : g->width;
}

static struct line wrap_line(struct source s, size_t start, int limit)
{
    struct glyph g;
    size_t p = start, split = start, after_split = start;
    int used = 0, word = 0, spaces = 0;
    struct line l;
    while (next_glyph(s, &p, &g)) {
        int w = cells(&g, limit);
        if (g.cp == '\n') {
            l = (struct line){g.start, p, 1};
            return l;
        }
        if (g.cp == ' ' && word) {
            if (!spaces)
                split = g.start;
            after_split = p;
            spaces = 1;
        } else if (g.cp != ' ') {
            word = 1;
            spaces = 0;
        }
        if (w > limit - used) {
            if (after_split > start) {
                if (g.cp != ' ') {
                    l = (struct line){split, after_split, 1};
                    return l;
                }
                /* Consume the remainder of the separator, not the next word. */
                while (next_glyph(s, &p, &g)) {
                    if (g.cp == ' ')
                        continue;
                    l = (struct line){split, g.cp == '\n' ? p : g.start, 1};
                    return l;
                }
                l = (struct line){split, s.len, 0};
                return l;
            }
            l = (struct line){g.start, g.start, 1};
            return l;
        }
        used += w;
    }
    l = (struct line){s.len, s.len, 0};
    return l;
}

static void display_range(struct source s, size_t start, size_t end, int limit)
{
    struct glyph g;
    int used = 0;
    s.len = end;
    while (next_glyph(s, &start, &g)) {
        int w = cells(&g, limit);
        if (g.cp == '\n' || w > limit - used)
            break;
        if (g.width > limit)
            (void)fputc('?', stdout);
        else
            (void)fwrite(g.bytes, 1, g.len, stdout);
        used += w;
    }
}

static struct source string_source(const char *s, size_t n)
{
    struct source src = {(const unsigned char *)s, 0, n};
    return src;
}

static int visible(enum Kind kind)
{
    if (kind == RAW)
        return raw != 0;
    if (kind == ANSWER || kind == TOOL)
        return raw == 0;
    return 1;
}

struct style {
    const char *label, *sgr;
    int indent;
};

static struct style record_style(enum Kind kind, int width)
{
    struct style st;
    switch (kind) {
    case ANSWER: st = (struct style){"pi  > ", "\033[0m", 0}; break;
    case PROSE:  st = (struct style){"pi  > ", "\033[0m", 0}; break;
    case INFO:   st = (struct style){"  *  ", "\033[33m", 0}; break;
    case USER:  st = (struct style){"you > ", "\033[1;34m", 0}; break;
    case TOOL:  st = (struct style){"tool | ", "\033[36m", 0}; break;
    case ERROR: st = (struct style){"Error: ", "\033[1;31m", 0}; break;
    case RAW:   st = (struct style){"raw | ", "\033[2m", 0}; break;
    default:    st = (struct style){"", "", 0}; break;
    }
    st.indent = (int)strlen(st.label);
    if (st.indent >= width) {
        st.label = "";
        st.indent = 0;
    }
    return st;
}

static int view_width(void)
{
    /* Reserve the last column for the editor cursor and avoid autowrap. */
    return cols > 1 ? cols - 1 : 1;
}

static size_t record_lines(struct record r, int width)
{
    struct source s = {NULL, r.start, r.len};
    struct style st = record_style(r.kind, width);
    struct line l;
    size_t p = 0, n = 0;
    do {
        l = wrap_line(s, p, width - st.indent);
        p = l.next;
        ++n;
    } while (l.more);
    return n;
}

static void drop_oldest(void)
{
    occupied -= history[first].len;
    first = (first + 1) % LOG_RECORDS;
    --count;
}

static void store_bytes(const unsigned char *s, size_t len)
{
    size_t i;
    while (len > LOG_BYTES - occupied)
        drop_oldest();
    for (i = 0; i < len; ++i) {
        arena[tail] = s[i];
        tail = (tail + 1) % LOG_BYTES;
    }
    occupied += len;
}

void add(enum Kind kind, const char *text)
{
    static const unsigned char marker[] = " [truncated]";
    struct record r = {tail, 0, kind};
    struct source s;
    struct glyph g;
    size_t p = 0;
    if (!text || !*text)
        return;
    init_width();
    s = string_source(text, strlen(text));
    while (next_glyph(s, &p, &g)) {
        if (r.len + g.len > RECORD_BYTES - (sizeof marker - 1)) {
            store_bytes(marker, sizeof marker - 1);
            r.len += sizeof marker - 1;
            break;
        }
        store_bytes(g.bytes, g.len);
        r.len += g.len;
    }
    if (!r.len)
        return;
    if (count == LOG_RECORDS)
        drop_oldest();
    history[(first + count) % LOG_RECORDS] = r;
    ++count;
    if (offset && visible(kind))
        offset += record_lines(r, view_width());
}

void clear_log(void)
{
    first = count = tail = occupied = offset = 0;
}

struct editor {
    struct source source;
    size_t start;
    int height, indent, cursor_x, cursor_row;
};

static struct editor editor_layout(int height, int width)
{
    struct editor e;
    size_t p = 0, n = 0, cursor, begin[EDITOR_ROWS];
    struct line l;
    int max_height = height > 2 ? height - 2 : 1;
    if (max_height > EDITOR_ROWS)
        max_height = EDITOR_ROWS;
    e.source = string_source(input, strnlen(input, sizeof input));
    cursor = pos < e.source.len ? pos : e.source.len;
    e.indent = width > 2 ? 2 : 0;
    for (;;) {
        l = wrap_line(e.source, p, width - e.indent);
        begin[n % (size_t)max_height] = p;
        if (cursor < l.next || !l.more) {
            struct glyph g;
            size_t q = p, at = cursor < l.end ? cursor : l.end;
            int used = 0;
            /* Measure whole glyphs only, even if pos is inside UTF-8 or ESC. */
            while (next_glyph(e.source, &q, &g) && g.end <= at)
                used += cells(&g, width - e.indent);
            e.cursor_x = 1 + e.indent + used;
            break;
        }
        p = l.next;
        ++n;
    }
    if (n >= (size_t)max_height) {
        e.start = begin[(n + 1) % (size_t)max_height];
        e.cursor_row = e.height = max_height;
    } else {
        e.start = 0;
        e.cursor_row = e.height = (int)n + 1;
        while (l.more && e.height < max_height) {
            l = wrap_line(e.source, l.next, width - e.indent);
            ++e.height;
        }
    }
    return e;
}

static size_t total_lines(int width)
{
    size_t i, total = 0;
    for (i = 0; i < count; ++i) {
        struct record r = history[(first + i) % LOG_RECORDS];
        if (visible(r.kind))
            total += record_lines(r, width);
    }
    return total;
}

static size_t max_offset(size_t total, int body)
{
    return body > 0 && total > (size_t)body ? total - (size_t)body : 0;
}

void scroll_view(int lines)
{
    int height = rows > 0 ? rows : 1, width = view_width();
    struct editor e;
    size_t max, step;
    if (lines <= -1000000) {
        offset = 0;
        return;
    }
    init_width();
    e = editor_layout(height, width);
    max = max_offset(total_lines(width), height - (height > 1) - e.height);
    if (offset > max)
        offset = max;
    if (lines >= 1000000) {
        offset = max;
    } else if (lines > 0) {
        step = (size_t)lines;
        offset += step < max - offset ? step : max - offset;
    } else if (lines < 0) {
        step = (size_t)-lines;
        offset -= step < offset ? step : offset;
    }
}

static void start_row(int y)
{
    (void)printf("\033[%d;1H\033[0m\033[2K", y);
}

static void draw_header(int width)
{
    char status[128];
    const char *brand = sock && *sock ? "pi-zero-tui daemon " : "pi-zero-tui direct ";
    const char *name = model ? model : "";
    struct source s = string_source(name, strlen(name));
    size_t p = 0;
    struct glyph g;
    int used, room, reserve;
    (void)snprintf(status, sizeof status, " turns:%d tools:%d %ldms scroll:%zu %s%s",
                   turns, tools, latency, offset, busy ? "busy" : "idle",
                   raw ? " raw" : "");
    start_row(1);
    (void)fputs("\033[1;36m", stdout);
    used = (int)strlen(brand);
    if (used >= width) {
        (void)fwrite(brand, 1, (size_t)width, stdout);
        return;
    }
    (void)fputs(brand, stdout);
    room = width - used;
    reserve = (int)strlen(status);
    if (reserve >= room) {
        /* Keep the state and scroll position readable even at 40 columns. */
        (void)snprintf(status, sizeof status, " %s%s scroll:%zu",
                       busy ? "busy" : "idle", raw ? " raw" : "", offset);
        reserve = (int)strlen(status);
    }
    while (room > reserve && next_glyph(s, &p, &g)) {
        if (g.cp == '\n') {
            (void)fputc(' ', stdout);
            --room;
        } else if (g.width <= room - reserve) {
            (void)fwrite(g.bytes, 1, g.len, stdout);
            room -= g.width;
        } else {
            break;
        }
    }
    if ((size_t)room > strlen(status))
        room = (int)strlen(status);
    (void)fputs(busy ? "\033[1;33m" : "\033[0;32m", stdout);
    (void)fwrite(status, 1, (size_t)room, stdout);
}

static int draw_log(int y, size_t skip, int available, int width)
{
    size_t i;
    for (i = 0; i < count && available; ++i) {
        struct record r = history[(first + i) % LOG_RECORDS];
        struct source s = {NULL, r.start, r.len};
        struct style st = record_style(r.kind, width);
        struct line l;
        size_t p = 0;
        if (!visible(r.kind))
            continue;
        do {
            l = wrap_line(s, p, width - st.indent);
            if (skip) {
                --skip;
            } else {
                start_row(y++);
                (void)fputs(st.sgr, stdout);
                if (p == 0)
                    (void)fputs(st.label, stdout);
                else if (st.indent && (r.kind == TOOL || r.kind == RAW))
                    (void)printf("%*s| ", st.indent - 2, "");
                else if (st.indent)
                    (void)printf("%*s", st.indent, "");
                display_range(s, p, l.end, width - st.indent);
                --available;
            }
            p = l.next;
        } while (l.more && available);
    }
    return y;
}

void draw(void)
{
    int height = rows > 0 ? rows : 1, width = view_width();
    struct editor e;
    int header = height > 1, body, y, editor_y, i, cursor_y;
    size_t total, max, skip, p;
    init_width();
    e = editor_layout(height, width);
    body = height - header - e.height;
    editor_y = height - e.height + 1;
    total = total_lines(width);
    max = max_offset(total, body);
    if (offset > max)
        offset = max;
    skip = max - offset;

    (void)fputs("\033[?25l", stdout);
    if (header)
        draw_header(width);
    y = draw_log(header + 1, skip, body, width);
    while (y < editor_y)
        start_row(y++);
    p = e.start;
    for (i = 0; i < e.height; ++i) {
        struct line l = wrap_line(e.source, p, width - e.indent);
        start_row(editor_y + i);
        if (e.indent)
            (void)fputs(p ? "  " : "\033[1;32m> \033[0m", stdout);
        display_range(e.source, p, l.end, width - e.indent);
        p = l.next;
    }
    cursor_y = editor_y + (e.cursor_row - 1);
    if (cols <= 1)
        e.cursor_x = 1;
    (void)printf("\033[0m\033[%d;%dH\033[?25h", cursor_y, e.cursor_x);
    (void)fflush(stdout);
}
