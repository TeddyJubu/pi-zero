#include "ui.h"

#include <string.h>
#include <stdlib.h>


char input[65536];
size_t pos;

#define HISTORY_SIZE 64

static size_t len;
static char *history[HISTORY_SIZE];
static size_t oldest, count, entry, history_bytes;
static int overflow;
static char draft[sizeof input];
static size_t draft_pos;

static enum { NORMAL, ESC, CSI, SS3 } escape;
static char params[32];
static size_t param_len;
static int param_overflow;
static int pasting;
static size_t paste_match;

static unsigned char utf8[4];
static size_t utf8_len, utf8_need;

static void insert(const unsigned char *s, size_t n)
{
    if (n > sizeof input - 1 - len) {
        if (!overflow) add(ERROR, "Prompt exceeds 65535 bytes; edit or clear before sending");
        overflow = 1;
        return;
    }
    memmove(input + pos + n, input + pos, len - pos + 1);
    memcpy(input + pos, s, n);
    pos += n;
    len += n;
}

static int continuation(unsigned char c)
{
    return (c & 0xc0) == 0x80;
}

/* Buffer complete UTF-8 characters so neither edits nor truncation split one. */
static void text_byte(unsigned char c)
{
    if (utf8_len) {
        unsigned char lead = utf8[0];
        if (continuation(c) && !(utf8_len == 1 &&
            ((lead == 0xe0 && c < 0xa0) || (lead == 0xed && c >= 0xa0) ||
             (lead == 0xf0 && c < 0x90) || (lead == 0xf4 && c >= 0x90) ||
             (lead == 0xc2 && c < 0xa0)))) {
            utf8[utf8_len++] = c;
            if (utf8_len == utf8_need) {
                insert(utf8, utf8_len);
                utf8_len = 0;
            }
            return;
        }
        utf8_len = 0;
    }
    if (c >= 0x20 && c < 0x7f) {
        insert(&c, 1);
    } else if (c >= 0xc2 && c <= 0xf4) {
        utf8[0] = c;
        utf8_len = 1;
        utf8_need = c < 0xe0 ? 2 : c < 0xf0 ? 3 : 4;
    }
}

static size_t left(size_t p)
{
    if (p)
        while (continuation((unsigned char)input[--p]) && p)
            ;
    return p;
}

static size_t right(size_t p)
{
    if (p < len)
        while (++p < len && continuation((unsigned char)input[p]))
            ;
    return p;
}

static void erase(size_t from, size_t to)
{
    memmove(input + from, input + to, len - to + 1);
    if (to > from) overflow = 0;
    len -= to - from;
    pos = from;
}

static void erase_word(void)
{
    size_t start = pos;
    while (start && input[start - 1] == ' ')
        --start;
    while (start && input[start - 1] != ' ')
        start = left(start);
    erase(start, pos);
}

static void clear_input(void)
{
    input[0] = '\0';
    overflow = 0;
    len = pos = 0;
    entry = count;
}

static void remember(void)
{
    char *copy = malloc(len + 1);
    if (!copy)
        return;
    memcpy(copy, input, len + 1);
    while (count == HISTORY_SIZE || history_bytes + len + 1 > sizeof input) {
        history_bytes -= strlen(history[oldest]) + 1;
        free(history[oldest]);
        oldest = (oldest + 1) % HISTORY_SIZE;
        --count;
    }
    history[(oldest + count) % HISTORY_SIZE] = copy;
    history_bytes += len + 1;
    ++count;
}

static void recall(int older)
{
    const char *s;
    if (older) {
        if (!entry)
            return;
        if (entry == count) {
            memcpy(draft, input, len + 1);
            draft_pos = pos;
        }
        --entry;
    } else {
        if (entry == count)
            return;
        ++entry;
    }
    overflow = 0;
    s = entry == count ? draft : history[(oldest + entry) % HISTORY_SIZE];
    len = strlen(s);
    memcpy(input, s, len + 1);
    pos = entry == count ? draft_pos : len;
}

static void page(int older)
{
    int step = rows > 2 ? rows - 2 : 1;
    scroll_view(older ? step : -step);
}

static void sequence(unsigned char final)
{
    switch (final) {
    case 'A': case 'B': case 'C': case 'D': case 'H': case 'F':
        if (params[0] && (params[0] < '0' || params[0] > '9'))
            break;
        switch (final) {
        case 'A': recall(1); break;
        case 'B': recall(0); break;
        case 'C': pos = right(pos); break;
        case 'D': pos = left(pos); break;
        case 'H': pos = 0; break;
        case 'F': pos = len; break;
        }
        break;
    case '~':
        if (!strcmp(params, "1") || !strcmp(params, "7"))
            pos = 0;
        else if (!strcmp(params, "4") || !strcmp(params, "8"))
            pos = len;
        else if (!strcmp(params, "3"))
            erase(pos, right(pos));
        else if (!strcmp(params, "5"))
            page(1);
        else if (!strcmp(params, "6"))
            page(0);
        else if (!strcmp(params, "200")) {
            pasting = 1;
            paste_match = 0;
        }
        break;
    case 'M':
        if (!strncmp(params, "<64;", 4))
            scroll_view(3);
        else if (!strncmp(params, "<65;", 4))
            scroll_view(-3);
        break;
    }
}

static void paste_byte(unsigned char c)
{
    static const unsigned char end[] = "\033[201~";
    size_t i;
    if (c == end[paste_match]) {
        if (++paste_match == sizeof end - 1) {
            pasting = 0;
            paste_match = utf8_len = 0;
        }
        return;
    }
    /* A false prefix is paste data, never a command. text_byte drops ESC. */
    for (i = 0; i < paste_match; ++i)
        text_byte(end[i]);
    paste_match = 0;
    if (c == end[0]) {
        utf8_len = 0;
        paste_match = 1;
    } else {
        text_byte(c == '\r' || c == '\n' || c == '\t' ? ' ' : c);
    }
}

void key(unsigned char c)
{
    if (pasting) {
        paste_byte(c);
        return;
    }
    if (c == '\033') {
        utf8_len = 0;
        escape = ESC;
        return;
    }
    if (escape == ESC) {
        escape = NORMAL;
        if (c == '[' || c == 'O') {
            escape = c == '[' ? CSI : SS3;
            param_len = 0;
            param_overflow = 0;
            return;
        }
    } else if (escape == CSI || escape == SS3) {
        if (c >= 0x20 && c <= 0x3f && escape == CSI) {
            if (param_len < sizeof params - 1)
                params[param_len++] = (char)c;
            else
                param_overflow = 1;
            return;
        }
        escape = NORMAL;
        if (c >= 0x40 && c <= 0x7e) {
            params[param_len] = '\0';
            if (!param_overflow)
                sequence(c);
            return;
        }
    }
    if (c >= 0x20 && c != 0x7f) {
        text_byte(c);
        return;
    }
    utf8_len = 0;
    switch (c) {
    case '\r': case '\n':
        if (!overflow && len && (!busy || !strcmp(input, "/quit"))) {
            if (strncmp(input, "/key ", 5)) remember();  /* never keep secrets in Up-arrow history */
            scroll_view(-1000000);
            submit();
            clear_input();
        }
        break;
    case 1: pos = 0; break;                     /* Ctrl-A */
    case 2: page(1); break;                     /* Ctrl-B */
    case 3: clear_input(); interrupt_turn(); break;
    case 4: if (!len) quit(); else erase(pos, right(pos)); break;
    case 5: pos = len; break;                   /* Ctrl-E */
    case 6: page(0); break;                     /* Ctrl-F */
    case 11: erase(pos, len); break;            /* Ctrl-K */
    case 21: erase(0, pos); break;              /* Ctrl-U */
    case 23: erase_word(); break;               /* Ctrl-W */
    case '\b': case 0x7f: erase(left(pos), pos); break;
    }
}
