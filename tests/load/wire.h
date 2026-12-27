#define _GNU_SOURCE
#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/epoll.h>
#include <sys/socket.h>
#include <time.h>
#include <unistd.h>

#include <arpa/inet.h>
#include <netinet/in.h>
#include <netinet/tcp.h>

enum { MOST_EVENTS = 1024, CHUNK = 1 << 18 };

struct bytes {
    char *data;
    size_t size;
};

static void fail(const char *what) {
    fprintf(stderr, "%s\n", what);
    exit(1);
}

static void check(bool works, const char *what) {
    if (!works) {
        perror(what);
        exit(1);
    }
}

static struct sockaddr_in loopback(uint16_t port) {
    return (struct sockaddr_in){.sin_family = AF_INET, .sin_port = htons(port), .sin_addr.s_addr = htonl(INADDR_LOOPBACK)};
}

static void send_at_once(int file) {
    int yes = 1;
    check(setsockopt(file, IPPROTO_TCP, TCP_NODELAY, &yes, sizeof yes) == 0, "TCP_NODELAY");
}

static void watch(int poller, int change, int file, uint32_t index, bool wants_room) {
    struct epoll_event event = {.events = EPOLLIN | (wants_room ? EPOLLOUT : 0), .data.u32 = index};
    check(epoll_ctl(poller, change, file, &event) == 0, "epoll_ctl");
}

static const char NAME[] = "!#$%&'*+-.^_`|~0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ";

struct frame {
    size_t head_size, body_size;
    int lengths;
    bool is_malformed;
};

static bool starts_field(const char *line, const char *name) {
    return strncasecmp(line, name, strlen(name)) == 0;
}

/* Whether the head is complete, and how it frames the body. */
static bool has_head(struct bytes received, struct frame *frame) {
    const char *end = memmem(received.data, received.size, "\r\n\r\n", 4);
    if (!end)
        return false;
    *frame = (struct frame){.head_size = end + 4 - received.data};
    for (const char *at = received.data; at < end; at++) {
        bool ends_line = at[0] == '\r' && at[1] == '\n';
        frame->is_malformed |= !ends_line && *at != '\t' && ((unsigned char)*at < ' ' || *at == 127);
        at += ends_line;
    }
    const char *line = received.data;
    while ((line = (const char *)memmem(line, end + 2 - line, "\r\n", 2) + 2) < end) {
        size_t name = strspn(line, NAME);
        frame->is_malformed |= name == 0 || line[name] != ':';
        if (starts_field(line, "transfer-encoding:"))
            frame->is_malformed = true;
        if (!starts_field(line, "content-length:"))
            continue;
        const char *digits = line + strlen("content-length:");
        digits += strspn(digits, " \t");
        size_t count = strspn(digits, "0123456789");
        const char *rest = digits + count + strspn(digits + count, " \t");
        frame->is_malformed |= count == 0 || count > 12 || strncmp(rest, "\r\n", 2) != 0;
        frame->body_size = 0;
        for (size_t i = 0; i < count && i < 12; i++)
            frame->body_size = frame->body_size * 10 + (digits[i] - '0');
        frame->lengths++;
    }
    return true;
}
