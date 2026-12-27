/* SPDX-License-Identifier: GPL-2.0-or-later */
/* The TCP calls c6747run and its links make, on POSIX and on Windows. */
#ifndef HOST_SOCK_H
#define HOST_SOCK_H

#ifdef _WIN32
#include <winsock2.h>
#include <ws2tcpip.h>
#define poll WSAPoll
#define SHUT_RDWR SD_BOTH
#else
#include <arpa/inet.h>
#include <errno.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <poll.h>
#include <signal.h>
#include <sys/socket.h>
#include <unistd.h>
#endif
#include <sys/types.h>
#ifdef __APPLE__
#include <fcntl.h>
#endif

/* Before the first socket. A peer that has gone is an error of the send, not
 * a signal. */
static inline void sock_start(void)
{
#ifdef _WIN32
    WSADATA d;

    WSAStartup(MAKEWORD(2, 2), &d);
#else
    signal(SIGPIPE, SIG_IGN);
#endif
}

static inline void sock_close(int fd)
{
#ifdef _WIN32
    closesocket(fd);
#else
    close(fd);
#endif
}

static inline ssize_t sock_recv(int fd, void *buf, size_t len)
{
    return recv(fd, buf, len, 0);
}

static inline ssize_t sock_send(int fd, const void *buf, size_t len)
{
    return send(fd, buf, len, 0);
}

/* What is there now, and as much as fits now; -1 for nothing. Winsock has no
 * MSG_DONTWAIT, and macOS takes no notice of it in a send. */
static inline ssize_t sock_recv_now(int fd, void *buf, size_t len)
{
#ifdef _WIN32
    WSAPOLLFD p = { .fd = fd, .events = POLLIN };

    return WSAPoll(&p, 1, 0) > 0 ? recv(fd, buf, len, 0) : -1;
#else
    return recv(fd, buf, len, MSG_DONTWAIT);
#endif
}

/* What arrives within timeout_ms, as recv() returns it; SOCK_NOTHING for
 * nothing. The runner looks at its links after every step, and on macOS
 * poll() gives up the processor even with nothing to wait for: half a DSP's
 * speed and more. */
#define SOCK_NOTHING (-2)
static inline ssize_t sock_recv_within(int fd, void *buf, size_t len, int timeout_ms)
{
    struct pollfd p = { .fd = fd, .events = POLLIN };

#ifndef _WIN32
    if (!timeout_ms) {
        ssize_t n = sock_recv_now(fd, buf, len);

        return n < 0 && (errno == EAGAIN || errno == EINTR) ? SOCK_NOTHING : n;
    }
#endif
    return poll(&p, 1, timeout_ms) > 0 ? sock_recv(fd, buf, len) : SOCK_NOTHING;
}

static inline ssize_t sock_send_now(int fd, const void *buf, size_t len)
{
#ifdef _WIN32
    u_long on = 1, off = 0;
    ssize_t n;

    ioctlsocket(fd, FIONBIO, &on);
    n = send(fd, buf, len, 0);
    ioctlsocket(fd, FIONBIO, &off);
    return n;
#elif defined(__APPLE__)
    int flags = fcntl(fd, F_GETFL);
    ssize_t n;

    fcntl(fd, F_SETFL, flags | O_NONBLOCK);
    n = send(fd, buf, len, 0);
    fcntl(fd, F_SETFL, flags);
    return n;
#else
    return send(fd, buf, len, MSG_DONTWAIT);
#endif
}

#endif
