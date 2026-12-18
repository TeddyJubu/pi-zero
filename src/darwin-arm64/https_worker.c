/* Optional full-duplex fd 0 worker for the independently linked Mach-O.
 * Protocol and build instructions: https-worker.md. */
#define _POSIX_C_SOURCE 200809L
#define _DARWIN_C_SOURCE 1
#include <curl/curl.h>
#include <errno.h>
#include <poll.h>
#include <signal.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include <sys/socket.h>
#include <unistd.h>

#ifndef PI_HTTPS_IDLE_MS
#define PI_HTTPS_IDLE_MS 30000
#endif

enum {
    CHANNEL = STDIN_FILENO, READY = 1, ACK = 2,
    URL_LIMIT = 64 * 1024, KEY_LIMIT = 16 * 1024, DATA_LIMIT = 2 * 1024 * 1024
};
static char url[URL_LIMIT + 1];
static char request[DATA_LIMIT];
static char response[DATA_LIMIT];
static size_t response_len, body_len, body_offset;
static const char bearer[] = "Authorization: Bearer ";
static char auth[sizeof bearer + KEY_LIMIT];

static uint32_t unpack(const unsigned char *in)
{
    return (uint32_t)in[0] | (uint32_t)in[1] << 8 |
           (uint32_t)in[2] << 16 | (uint32_t)in[3] << 24;
}

static int read_all(void *data, size_t len)
{
    unsigned char *p = data;
    while (len) {
        struct pollfd fd = { CHANNEL, POLLIN, 0 };
        int ready;
        do { ready = poll(&fd, 1, PI_HTTPS_IDLE_MS); } while (ready < 0 && errno == EINTR);
        if (ready <= 0) return 0;
        ssize_t n = read(CHANNEL, p, len);
        if (n < 0 && errno == EINTR) continue;
        if (n <= 0) return 0;
        p += n;
        len -= (size_t)n;
    }
    return 1;
}

static int write_all(const void *data, size_t len)
{
    const unsigned char *p = data;
    while (len) {
        ssize_t n = write(CHANNEL, p, len);
        if (n < 0 && errno == EINTR) continue;
        if (n <= 0) return 0;
        p += n;
        len -= (size_t)n;
    }
    return 1;
}

static int send_word(uint32_t n)
{
    unsigned char out[4] = {
        (unsigned char)n, (unsigned char)(n >> 8),
        (unsigned char)(n >> 16), (unsigned char)(n >> 24)
    };
    return write_all(out, sizeof out);
}

static size_t capture(char *buf, size_t size, size_t count, void *unused)
{
    (void)unused;
    if (size && count > (sizeof response - response_len) / size) return 0;
    size_t n = size * count;
    if (memchr(buf, '\0', n)) return 0;
    memcpy(response + response_len, buf, n);
    response_len += n;
    return n;
}

static size_t upload(char *buf, size_t size, size_t count, void *unused)
{
    (void)unused;
    if (size && count > SIZE_MAX / size) return CURL_READFUNC_ABORT;
    size_t want = size * count, n = body_len - body_offset;
    if (n > want) n = want;
    memcpy(buf, request + body_offset, n);
    body_offset += n;
    return n;
}

/* Do not let libcurl rewind a POST body after consuming it. */
static int no_rewind(void *unused, curl_off_t offset, int origin)
{
    (void)unused; (void)offset; (void)origin;
    return CURL_SEEKFUNC_FAIL;
}

static int parent_disconnected(void *unused, curl_off_t a, curl_off_t b,
                               curl_off_t c, curl_off_t d)
{
    (void)unused; (void)a; (void)b; (void)c; (void)d;
    char byte;
    ssize_t n = recv(CHANNEL, &byte, 1, MSG_PEEK | MSG_DONTWAIT);
    return n == 0 || (n < 0 && errno != EAGAIN && errno != EWOULDBLOCK && errno != EINTR);
}

/* Scrub the copy made for the header after the transfer. */
static void wipe(char *p, size_t n)
{
    volatile char *v = p;
    while (n--) *v++ = 0;
}

static int init(CURL *curl)
{
    const curl_version_info_data *version = curl_version_info(CURLVERSION_NOW);
#define SET(option, value) (curl_easy_setopt(curl, option, value) == CURLE_OK)
#if LIBCURL_VERSION_NUM >= 0x075500
    int protocol_ok = SET(CURLOPT_PROTOCOLS_STR, "https");
#else
    int protocol_ok = SET(CURLOPT_PROTOCOLS, (long)CURLPROTO_HTTPS);
#endif
    return protocol_ok && SET(CURLOPT_FOLLOWLOCATION, 0L) &&
        SET(CURLOPT_PROXY, "") && SET(CURLOPT_NETRC, (long)CURL_NETRC_IGNORED) &&
        SET(CURLOPT_SSL_VERIFYPEER, 1L) && SET(CURLOPT_SSL_VERIFYHOST, 2L) &&
#ifdef PI_HTTPS_TEST_CA_FILE
        SET(CURLOPT_CAINFO, PI_HTTPS_TEST_CA_FILE) &&
#endif
        SET(CURLOPT_NOSIGNAL, 1L) && SET(CURLOPT_TIMEOUT, 120L) &&
        SET(CURLOPT_TCP_NODELAY, 1L) && SET(CURLOPT_HTTP_VERSION,
            (long)((version->features & CURL_VERSION_HTTP2) ?
                    CURL_HTTP_VERSION_2TLS : CURL_HTTP_VERSION_1_1)) &&
        SET(CURLOPT_WRITEFUNCTION, capture) && SET(CURLOPT_POST, 1L) &&
        SET(CURLOPT_READFUNCTION, upload) && SET(CURLOPT_SEEKFUNCTION, no_rewind) &&
        SET(CURLOPT_XFERINFOFUNCTION, parent_disconnected) && SET(CURLOPT_NOPROGRESS, 0L);
}

static void transfer(CURL *curl, size_t request_len, size_t auth_len)
{
    response_len = 0;
    struct curl_slist *headers = curl_slist_append(NULL, "Content-Type: application/json");
    if (!headers) return;
    if (auth_len) {
        /* The parent sends a key only for a validated OPENAI_BASE_URL match. */
        for (size_t i = 0; i < auth_len; i++) {
            unsigned char c = (unsigned char)auth[sizeof bearer - 1 + i];
            if (c < 0x21 || c > 0x7e) goto done;
        }
        struct curl_slist *with_auth = curl_slist_append(headers, auth);
        if (!with_auth) goto done;
        headers = with_auth;
    }
    long status = 0;
    body_len = request_len;
    body_offset = 0;
    if (!SET(CURLOPT_URL, url) || !SET(CURLOPT_HTTPHEADER, headers) ||
        !SET(CURLOPT_POSTFIELDSIZE_LARGE, (curl_off_t)request_len) || curl_easy_perform(curl) != CURLE_OK ||
        curl_easy_getinfo(curl, CURLINFO_RESPONSE_CODE, &status) != CURLE_OK ||
        status < 200 || status >= 300) response_len = 0;
    curl_easy_setopt(curl, CURLOPT_HTTPHEADER, (struct curl_slist *)NULL);
    if (auth_len) wipe(headers->next->data, sizeof bearer - 1 + auth_len);
done:
    curl_slist_free_all(headers);
}
#undef SET

int main(void)
{
    if (signal(SIGPIPE, SIG_IGN) == SIG_ERR || curl_global_init(CURL_GLOBAL_DEFAULT) != CURLE_OK)
        return EXIT_FAILURE;
    CURL *curl = curl_easy_init();
    if (curl && init(curl) && send_word(READY)) {
        unsigned char frame[12];
        memcpy(auth, bearer, sizeof bearer);
        while (read_all(frame, sizeof frame)) {
            uint32_t u = unpack(frame), b = unpack(frame + 4), k = unpack(frame + 8);
            if (!u || u > URL_LIMIT || !b || b > DATA_LIMIT || k > KEY_LIMIT ||
                !send_word(ACK) || !read_all(url, u) ||
                !read_all(auth + sizeof bearer - 1, k) || !read_all(request, b)) break;
            url[u] = '\0';
            auth[sizeof bearer - 1 + k] = '\0';
            response_len = 0;
            if (!memchr(url, '\0', u) && strncasecmp(url, "https://", 8) == 0 && url[8])
                transfer(curl, b, k);
            wipe(auth + sizeof bearer - 1, k);
            if (!send_word((uint32_t)response_len) || !write_all(response, response_len)) break;
        }
    }
    wipe(auth, sizeof auth);
    if (curl) curl_easy_cleanup(curl);
    curl_global_cleanup();
    return EXIT_SUCCESS;
}
