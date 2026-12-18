#include "ui.h"

#include <limits.h>
#include <stdlib.h>
#include <string.h>

/* Spans borrow the input. Validate the full line before producing any UI rows. */
typedef struct {
    const char *start, *end;
} Span;

static const char *space(const char *p)
{
    while (*p == ' ' || *p == '\t' || *p == '\n' || *p == '\r')
        ++p;
    return p;
}

static int hex4(const char **pos, unsigned long *value)
{
    const char *p = *pos;
    unsigned long n = 0;
    int i;

    for (i = 0; i < 4; ++i, ++p) {
        unsigned char c = (unsigned char)*p;
        n <<= 4;
        if (c >= '0' && c <= '9') n |= c - '0';
        else if (c >= 'a' && c <= 'f') n |= c - 'a' + 10;
        else if (c >= 'A' && c <= 'F') n |= c - 'A' + 10;
        else return 0;
    }
    *pos = p;
    *value = n;
    return 1;
}

/* Read one scalar inside a JSON string (the caller handles quotes). */
static int scalar(const char **pos, unsigned long *value)
{
    const char *p = *pos;
    unsigned long c = (unsigned char)*p++;

    if (c < 0x20) return 0;
    if (c == '\\') {
        if (!*p) return 0;
        switch (*p++) {
        case '"': c = '"'; break;
        case '\\': c = '\\'; break;
        case '/': c = '/'; break;
        case 'b': c = '\b'; break;
        case 'f': c = '\f'; break;
        case 'n': c = '\n'; break;
        case 'r': c = '\r'; break;
        case 't': c = '\t'; break;
        case 'u':
            if (!hex4(&p, &c)) return 0;
            if (c >= 0xd800 && c <= 0xdbff) {
                unsigned long low;
                if (p[0] != '\\' || p[1] != 'u') return 0;
                p += 2;
                if (!hex4(&p, &low) || low < 0xdc00 || low > 0xdfff)
                    return 0;
                c = 0x10000 + ((c - 0xd800) << 10) + (low - 0xdc00);
            } else if (c >= 0xdc00 && c <= 0xdfff) {
                return 0;
            }
            break;
        default: return 0;
        }
    } else if (c >= 0x80) {
        unsigned long min;
        int more;

        if (c >= 0xc2 && c <= 0xdf) {
            c &= 0x1f; min = 0x80; more = 1;
        } else if (c >= 0xe0 && c <= 0xef) {
            c &= 0xf; min = 0x800; more = 2;
        } else if (c >= 0xf0 && c <= 0xf4) {
            c &= 7; min = 0x10000; more = 3;
        } else {
            return 0;
        }
        while (more--) {
            unsigned char b = (unsigned char)*p;
            if ((b & 0xc0) != 0x80) return 0;
            ++p;
            c = (c << 6) | (b & 0x3f);
        }
        if (c < min || c > 0x10ffff || (c >= 0xd800 && c <= 0xdfff))
            return 0;
    }
    *pos = p;
    *value = c;
    return 1;
}

static const char *string_end(const char *p)
{
    unsigned long c;

    if (*p++ != '"') return NULL;
    while (*p != '"')
        if (!scalar(&p, &c)) return NULL;
    return p + 1;
}

static int digit(char c)
{
    return c >= '0' && c <= '9';
}

static const char *value_end(const char *p, unsigned depth)
{
    char close;
    int object;

    switch (*p) {
    case '"': return string_end(p);
    case 'n': return strncmp(p, "null", 4) == 0 ? p + 4 : NULL;
    case 't': return strncmp(p, "true", 4) == 0 ? p + 4 : NULL;
    case 'f': return strncmp(p, "false", 5) == 0 ? p + 5 : NULL;
    case '{': case '[':
        if (depth == 64) return NULL;
        object = *p == '{';
        close = object ? '}' : ']';
        p = space(p + 1);
        if (*p == close) return p + 1;
        for (;;) {
            if (object) {
                p = string_end(p);
                if (!p) return NULL;
                p = space(p);
                if (*p != ':') return NULL;
                p = space(p + 1);
            }
            p = value_end(p, depth + 1);
            if (!p) return NULL;
            p = space(p);
            if (*p == close) return p + 1;
            if (*p != ',') return NULL;
            p = space(p + 1);
        }
    default:
        if (*p == '-') ++p;
        if (!digit(*p)) return NULL;
        if (*p == '0') ++p;
        else do { ++p; } while (digit(*p));
        if (*p == '.') {
            if (!digit(*++p)) return NULL;
            do { ++p; } while (digit(*p));
        }
        if (*p == 'e' || *p == 'E') {
            ++p;
            if (*p == '+' || *p == '-') ++p;
            if (!digit(*p)) return NULL;
            do { ++p; } while (digit(*p));
        }
        return p;
    }
}

static int equals(Span s, const char *ascii)
{
    const char *p;
    unsigned long c;

    if (!s.start || *s.start != '"') return 0;
    for (p = s.start + 1; p < s.end - 1; ++ascii) {
        if (!*ascii || !scalar(&p, &c) || c != (unsigned char)*ascii)
            return 0;
    }
    return !*ascii;
}

/* Only used on already-validated spans; nested keys are never matched. */
static Span member(Span object, const char *name)
{
    Span absent = { NULL, NULL };
    const char *p;

    if (!object.start || *object.start != '{') return absent;
    p = space(object.start + 1);
    while (*p != '}') {
        Span key, value;
        key.start = p;
        key.end = string_end(p);
        value.start = space(space(key.end) + 1);
        value.end = value_end(value.start, 0);
        if (equals(key, name)) return value;
        p = space(value.end);
        if (*p == ',') p = space(p + 1);
    }
    return absent;
}

static int string_span(Span s)
{
    return s.start && *s.start == '"';
}

/* add() accepts C strings, so display escaped NUL as U+FFFD, not a terminator. */
static char *decode(Span s, char *out)
{
    const char *p = s.start + 1;
    unsigned long c;
    unsigned char *q = (unsigned char *)out;

    while (p < s.end - 1 && scalar(&p, &c)) {
        if (!c) c = 0xfffd;
        if (c < 0x80) {
            *q++ = (unsigned char)c;
        } else {
            if (c < 0x800) {
                *q++ = (unsigned char)(0xc0 | (c >> 6));
            } else {
                if (c < 0x10000) {
                    *q++ = (unsigned char)(0xe0 | (c >> 12));
                } else {
                    *q++ = (unsigned char)(0xf0 | (c >> 18));
                    *q++ = (unsigned char)(0x80 | ((c >> 12) & 0x3f));
                }
                *q++ = (unsigned char)(0x80 | ((c >> 6) & 0x3f));
            }
            *q++ = (unsigned char)(0x80 | (c & 0x3f));
        }
    }
    *q = 0;
    return (char *)q;
}

static const char *next_call(const char *p, Span *name, Span *args)
{
    Span call, function;
    call.start = p;
    call.end = value_end(p, 0);
    function = member(call, "function");
    *name = member(function, "name");
    *args = member(function, "arguments");
    p = space(call.end);
    return *p == ',' ? space(p + 1) : p;
}

int message(const char *line)
{
    Span root, content, calls, name, args;
    const char *first = NULL, *p;
    char *buf, *out;

    if (!line) return 0;
    root.start = space(line);
    if (*root.start != '{') return 0;
    root.end = value_end(root.start, 0);
    if (!root.end || *space(root.end) || !equals(member(root, "role"), "assistant"))
        return 0;
    content = member(root, "content");
    if (content.start && !string_span(content) && *content.start != 'n')
        return 0;
    calls = member(root, "tool_calls");
    if (calls.start && *calls.start != 'n') {
        if (*calls.start != '[') return 0;
        p = space(calls.start + 1);
        if (*p != ']') first = p;
        while (*p != ']') {
            p = next_call(p, &name, &args);
            if (!string_span(name) || !string_span(args)) return 0;
        }
    }

    /* Decoding never expands a source span. Tool cards use fewer extra
       bytes than the syntax around their source strings. */
    buf = malloc(strlen(line) + 1);
    if (!buf) return 0;
    add(RAW, line);
    if (string_span(content)) {
        decode(content, buf);
        add(ANSWER, buf);
    }
    if (first) {
        for (p = first; *p != ']';) {
            p = next_call(p, &name, &args);
            buf[0] = '[';
            out = decode(name, buf + 1);
            *out++ = ']';
            *out++ = ' ';
            decode(args, out);
            add(TOOL, buf);
            if (tools < INT_MAX) ++tools;
        }
    }
    free(buf);
    return first ? 2 : 1;
}
