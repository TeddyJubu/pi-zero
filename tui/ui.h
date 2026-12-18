#ifndef UI_H
#define UI_H
#include <stddef.h>
enum Kind { USER, ANSWER, TOOL, ERROR, INFO, RAW, PROSE };
extern int busy, raw, rows, cols, turns, tools;
extern long latency;
extern const char *model, *sock;
extern char input[65536];
extern size_t pos;
void add(enum Kind, const char *);
void clear_log(void);
void scroll_view(int);
void draw(void);
int message(const char *);
void key(unsigned char);
void submit(void);
void interrupt_turn(void);
void quit(void);
#endif
