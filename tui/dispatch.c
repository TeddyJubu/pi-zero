/* One executable: `pi-zero --tui` / `pi-zero tui` runs the C TUI in-process;
 * everything else enters the hand-authored Zerolang core, which never returns
 * and never touches the TUI's data pages. */
#include <string.h>

int pi_zero_tui_main(int argc, char **argv, const char *argv0);
void pi_zero_core_main(int argc, char **argv, char **envp) __attribute__((noreturn));

int main(int argc, char **argv, char **envp)
{
    if (argc > 1 && (!strcmp(argv[1], "--tui") || !strcmp(argv[1], "tui")))
        return pi_zero_tui_main(argc - 1, argv + 1, argv[0]);
    pi_zero_core_main(argc, argv, envp);
}
