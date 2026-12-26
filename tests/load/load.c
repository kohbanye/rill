/* load PORT REQUEST BODY CONNECTIONS RATE SECONDS WARMUP
   Sends the request in the file REQUEST again and again to 127.0.0.1:PORT, and fails unless each reply is a 200 with exactly
   the body in the file BODY.

   With a RATE, request k is due k/RATE seconds after the start, whatever the server does. If no connection is free then, it
   waits for one. Its latency counts from when it was due, so a server that stands still can't hide the requests that it kept
   from being sent. RATE 0 asks again as soon as a reply is there: this finds the most that the server does, but its latencies
   leave those requests out. */

#include "wire.h"

static const uint64_t SECOND = 1000000000;
static const uint64_t PATIENCE = 5 * SECOND;

struct connection {
    int file;
    size_t sent, received;
    uint64_t due;
    bool is_asking;
    char *reply;
};

struct numbers {
    uint64_t *values;
    size_t count, room;
};

static struct bytes request, body;
static struct connection *connections;
static uint32_t *idle;
static size_t places, first_idle, idle_count;
static int poller;

static uint64_t clock_now(void) {
    struct timespec time;
    clock_gettime(CLOCK_MONOTONIC, &time);
    return time.tv_sec * SECOND + time.tv_nsec;
}

static struct bytes contents(const char *path) {
    FILE *file = fopen(path, "rb");
    check(file && fseek(file, 0, SEEK_END) == 0, path);
    struct bytes read = {.size = ftell(file)};
    rewind(file);
    read.data = malloc(read.size + 1);
    check(read.data && fread(read.data, 1, read.size, file) == read.size, path);
    fclose(file);
    return read;
}

static size_t reply_room(void) {
    return body.size + 65536;
}

static void add(struct numbers *numbers, uint64_t value) {
    if (numbers->count == numbers->room) {
        numbers->room = numbers->room ? numbers->room * 2 : 1 << 20;
        numbers->values = realloc(numbers->values, numbers->room * sizeof value);
        check(numbers->values, "realloc");
    }
    numbers->values[numbers->count++] = value;
}

static int ascending(const void *left, const void *right) {
    uint64_t a = *(const uint64_t *)left, b = *(const uint64_t *)right;
    return (a > b) - (a < b);
}

static double microseconds_at(struct numbers sorted, uint64_t per_thousand) {
    size_t rank = (sorted.count * per_thousand + 999) / 1000;
    return sorted.count ? sorted.values[rank ? rank - 1 : 0] / 1000.0 : 0;
}

static void rest(uint32_t index) {
    idle[(first_idle + idle_count++) % places] = index;
}

static void connect_all(uint16_t port) {
    struct sockaddr_in address = loopback(port);
    connections = calloc(places, sizeof *connections);
    idle = calloc(places, sizeof *idle);
    check(connections && idle, "calloc");
    for (uint32_t i = 0; i < places; i++) {
        int file = socket(AF_INET, SOCK_STREAM, 0);
        check(file >= 0 && connect(file, (struct sockaddr *)&address, sizeof address) == 0, "connect");
        send_at_once(file);
        connections[i] = (struct connection){.file = file, .reply = malloc(reply_room())};
        check(connections[i].reply, "malloc");
        watch(poller, EPOLL_CTL_ADD, file, i, false);
        rest(i);
    }
}

static void send_more(uint32_t index, bool was_waiting) {
    struct connection *connection = &connections[index];
    ssize_t count = send(connection->file, request.data + connection->sent, request.size - connection->sent, MSG_NOSIGNAL | MSG_DONTWAIT);
    check(count >= 0 || errno == EAGAIN, "a connection failed");
    connection->sent += count > 0 ? count : 0;
    bool is_waiting = connection->sent < request.size;
    if (is_waiting != was_waiting)
        watch(poller, EPOLL_CTL_MOD, connection->file, index, is_waiting);
}

static void ask(uint64_t due) {
    uint32_t index = idle[first_idle];
    first_idle = (first_idle + 1) % places;
    idle_count--;
    struct connection *connection = &connections[index];
    connection->sent = connection->received = 0;
    connection->due = due;
    connection->is_asking = true;
    send_more(index, false);
}

static bool has_reply(uint32_t index) {
    struct connection *connection = &connections[index];
    ssize_t count = recv(connection->file, connection->reply + connection->received, reply_room() - connection->received, MSG_DONTWAIT);
    if (count < 0 && errno == EAGAIN)
        return false;
    check(count >= 0, "a connection failed");
    if (count == 0)
        fail("the server closed a connection");
    if (!connection->is_asking)
        fail("a reply that nothing asked for");
    connection->received += count;
    size_t head_size, size = message_size((struct bytes){connection->reply, connection->received}, &head_size);
    if (size ? connection->received < size && size <= reply_room() : connection->received < reply_room())
        return false;
    bool is_right = size && connection->received == size && connection->sent == request.size && size - head_size == body.size
        && memcmp(connection->reply, "HTTP/1.1 200 ", 13) == 0 && memcmp(connection->reply + head_size, body.data, body.size) == 0;
    if (!is_right)
        fail("a wrong reply");
    connection->is_asking = false;
    return true;
}

int main(int count, char **arguments) {
    if (count != 8)
        fail("load PORT REQUEST BODY CONNECTIONS RATE SECONDS WARMUP");
    request = contents(arguments[2]);
    body = contents(arguments[3]);
    places = strtoul(arguments[4], NULL, 10);
    if (!places)
        fail("no connections");
    double rate = atof(arguments[5]);
    uint64_t begin = atof(arguments[7]) * SECOND, end = begin + atof(arguments[6]) * SECOND;
    poller = epoll_create1(0);
    check(poller >= 0, "epoll_create1");
    connect_all(atoi(arguments[1]));

    static struct epoll_event events[MOST_EVENTS];
    struct numbers latencies = {0}, lateness = {0};
    uint64_t start = clock_now(), asked = 0, replies = 0, unsent = 0;
    bool was_held = false;
    while (true) {
        uint64_t now = clock_now() - start;
        uint64_t due = rate > 0 ? asked / rate * SECOND : now;
        bool is_due = due < end && due <= now && now < end + PATIENCE;
        if (!is_due)
            was_held = false;
        else if (!idle_count)
            was_held = true;
        for (int burst = 0; is_due && idle_count && burst < MOST_EVENTS; burst++) {
            if (rate > 0 && due >= begin && !was_held)
                add(&lateness, now - due);
            ask(due);
            asked++;
            now = clock_now() - start;
            due = rate > 0 ? asked / rate * SECOND : now;
            is_due = due < end && due <= now;
        }
        if (now >= end && idle_count == places && !is_due)
            break;
        if (now >= end + 2 * PATIENCE)
            fail("replies are missing");

        int ready = epoll_wait(poller, events, MOST_EVENTS, 0);
        check(ready >= 0 || errno == EINTR, "epoll_wait");
        for (int i = 0; i < ready; i++) {
            uint32_t index = events[i].data.u32;
            if (events[i].events & EPOLLOUT)
                send_more(index, true);
            if (!(events[i].events & ~EPOLLOUT) || !has_reply(index))
                continue;
            now = clock_now() - start;
            if (connections[index].due >= begin)
                add(&latencies, now - connections[index].due);
            replies += now >= begin && now < end;
            rest(index);
        }
    }
    while (rate > 0 && asked / rate * SECOND < end)
        unsent += asked++ / rate * SECOND >= begin;

    qsort(latencies.values, latencies.count, sizeof(uint64_t), ascending);
    qsort(lateness.values, lateness.count, sizeof(uint64_t), ascending);
    printf("{\"per_second\": %.1f, \"replies\": %zu, \"unsent\": %lu, \"p50\": %.1f, \"p99\": %.1f, \"p999\": %.1f, \"longest\": %.1f, "
           "\"sent_late_p99\": %.1f}\n",
           replies * (double)SECOND / (end - begin), latencies.count, unsent, microseconds_at(latencies, 500), microseconds_at(latencies, 990),
           microseconds_at(latencies, 999), microseconds_at(latencies, 1000), microseconds_at(lateness, 990));
}
