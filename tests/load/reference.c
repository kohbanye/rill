/* Answers as tests/live/echo_server does, with as little work as it can, on 127.0.0.1:$RILL_PORT. It trusts its client, which
   sends one well-formed request at a time. What the generator gets from it is near the most that the generator can measure. */

#include "wire.h"

struct connection {
    int file;
    struct bytes request, reply;
    size_t room, sent;
};

static void grow(struct connection *connection, size_t needed) {
    if (needed <= connection->room)
        return;
    connection->room = needed * 2;
    connection->request.data = realloc(connection->request.data, connection->room);
    connection->reply.data = realloc(connection->reply.data, connection->room + 256);
    check(connection->request.data && connection->reply.data, "realloc");
}

static void answer(struct connection *connection, size_t head_size) {
    struct bytes request = connection->request;
    const char *version = memmem(request.data, head_size, " HTTP/", 6);
    if (!version)
        fail("a malformed request");
    size_t method_and_target = version - request.data;
    size_t body = request.size - head_size;
    char *reply = connection->reply.data;
    size_t size = sprintf(reply, "HTTP/1.1 200 OK\r\nContent-Length: %zu\r\n\r\n", method_and_target + 1 + body);
    memcpy(reply + size, request.data, method_and_target);
    size += method_and_target;
    reply[size++] = '\n';
    memcpy(reply + size, request.data + head_size, body);
    connection->reply.size = size + body;
    connection->sent = connection->request.size = 0;
}

static void write_more(int poller, struct connection *connection, uint32_t index, bool was_waiting) {
    size_t left = connection->reply.size - connection->sent;
    ssize_t count = send(connection->file, connection->reply.data + connection->sent, left, MSG_NOSIGNAL);
    if (count > 0)
        connection->sent += count;
    bool is_waiting = connection->sent < connection->reply.size;
    if (is_waiting != was_waiting)
        watch(poller, EPOLL_CTL_MOD, connection->file, index, is_waiting);
}

static bool read_more(int poller, struct connection *connection, uint32_t index) {
    grow(connection, connection->request.size + CHUNK);
    struct bytes *request = &connection->request;
    ssize_t count = recv(connection->file, request->data + request->size, connection->room - request->size, 0);
    if (count <= 0)
        return count < 0 && errno == EAGAIN;
    request->size += count;
    struct frame frame;
    if (has_head(*request, &frame) && request->size >= frame.head_size + frame.body_size) {
        answer(connection, frame.head_size);
        write_more(poller, connection, index, false);
    }
    return true;
}

static int listen_on(uint16_t port) {
    int listener = socket(AF_INET, SOCK_STREAM | SOCK_NONBLOCK, 0), yes = 1;
    struct sockaddr_in address = loopback(port);
    check(listener >= 0 && setsockopt(listener, SOL_SOCKET, SO_REUSEADDR, &yes, sizeof yes) == 0, "socket");
    check(bind(listener, (struct sockaddr *)&address, sizeof address) == 0 && listen(listener, 1024) == 0, "listen");
    return listener;
}

int main(void) {
    enum { PLACES = 4096 };
    static struct connection connections[PLACES];
    static struct epoll_event events[MOST_EVENTS];
    const char *port = getenv("RILL_PORT");
    if (!port)
        fail("RILL_PORT is not set");
    int listener = listen_on(atoi(port)), poller = epoll_create1(0);
    check(poller >= 0, "epoll_create1");
    watch(poller, EPOLL_CTL_ADD, listener, listener, false);
    while (true) {
        int count = epoll_wait(poller, events, MOST_EVENTS, -1);
        check(count >= 0 || errno == EINTR, "epoll_wait");
        for (int i = 0; i < count; i++) {
            uint32_t file = events[i].data.u32;
            struct connection *connection = &connections[file];
            if ((int)file == listener) {
                int client = accept4(listener, NULL, NULL, SOCK_NONBLOCK);
                if (client < 0)
                    continue;
                if (client >= PLACES)
                    fail("too many connections");
                send_at_once(client);
                connections[client].file = client;
                connections[client].request.size = connections[client].reply.size = connections[client].sent = 0;
                watch(poller, EPOLL_CTL_ADD, client, client, false);
            } else if (connection->sent < connection->reply.size) {
                write_more(poller, connection, file, true);
            } else if (!read_more(poller, connection, file)) {
                close(connection->file);
            }
        }
    }
}
