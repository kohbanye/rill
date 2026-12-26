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

/* The size of a message with a complete head, or 0. */
static size_t message_size(struct bytes received, size_t *head_size) {
    static const char field[] = "\r\ncontent-length:";
    const char *end = memmem(received.data, received.size, "\r\n\r\n", 4);
    if (!end)
        return 0;
    *head_size = end + 4 - received.data;
    for (const char *line = received.data; line < end; line++)
        if (strncasecmp(line, field, sizeof field - 1) == 0)
            return *head_size + strtoull(line + sizeof field - 1, NULL, 10);
    return *head_size;
}
