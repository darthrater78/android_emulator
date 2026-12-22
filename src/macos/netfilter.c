// Network profiles for one device: loaded into its emulator process (DYLD_INSERT_LIBRARIES, which Google's emulator
// allows), it refuses outgoing connections by profile, live. The profile is the size in bytes of the file named by
// AEMU_PROFILE_FILE (one stat() per connection); no file means HOME.
//   HOME        everything
//   OUTSIDE     no private or link-local addresses and no IPv6 (a LAN's IPv6 addresses look public)
//   RESTRICTED  as OUTSIDE, and only TCP 80 and 443
//   OFFLINE     nothing
// Always allowed: loopback (the emulator needs it) and, except OFFLINE, DNS to the servers in AEMU_ALLOW_DNS.
// Never allowed, in any profile: the web manager's port on loopback, which Android reaches as 10.0.2.2. The manager has a
// page there that needs no sign-in. A Chromebook's VM runs inside limactl, which gets the same filter: from the VM the
// Mac's loopback is 192.168.5.2. The port is the size of the file named by AEMU_PORT_FILE; no file means 8443.
//
// With AEMU_WINDOW=minimized it also sends the emulator's window to the Dock when the device starts. Done from
// inside the process, that needs no macOS permission.
#include <arpa/inet.h>
#include <dispatch/dispatch.h>
#include <errno.h>
#include <fcntl.h>
#include <netdb.h>
#include <netinet/in.h>
#include <resolv.h>
#include <objc/message.h>
#include <objc/runtime.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <unistd.h>

#define MAX_DNS 4
static uint32_t dns[MAX_DNS];
static int dns_count;
static char profile_file[1024], port_file[1024];
enum { HOME, OUTSIDE, RESTRICTED, OFFLINE };

static int private4(uint32_t a) {   // host byte order
  return a >> 24 == 10 || a >> 20 == 0xAC1 || a >> 16 == 0xC0A8 || a >> 16 == 0xA9FE   // RFC 1918, link-local
      || a >> 22 == 0x191 || a >> 28 >= 0xE;                                           // carrier NAT, multicast and above
}

#ifdef CI_VM   // no file that could be missing: always Outside
static int profile(void) { return OUTSIDE; }
#else
static int profile(void) {
  struct stat st;
  int saved = errno, p = profile_file[0] && stat(profile_file, &st) == 0 ? (int)(st.st_size > OFFLINE ? OFFLINE : st.st_size) : HOME;
  errno = saved;
  return p;
}
#endif

#ifdef CI_VM   // tools/mac-ci.py: a CI job has no business with any service of this Mac
static int off_limits(uint16_t port) { (void)port; return 1; }
#else
static uint16_t manager_port(void) {
  struct stat st;
  int saved = errno, p = port_file[0] && stat(port_file, &st) == 0 && st.st_size > 0 && st.st_size < 65536 ? (int)st.st_size : 8443;
  errno = saved;
  return (uint16_t)p;
}
static int off_limits(uint16_t port) { return port == manager_port(); }
#endif

static int is_manager(const struct sockaddr *sa, socklen_t len) {
  uint32_t a;
  uint16_t port;
  if (sa->sa_family == AF_INET) {
    const struct sockaddr_in *in = (const void *)sa;
    if (len < sizeof *in) return 1;
    a = ntohl(in->sin_addr.s_addr), port = in->sin_port;
  } else {
    const struct sockaddr_in6 *in6 = (const void *)sa;
    if (len < sizeof *in6) return 1;
    port = in6->sin6_port;
    if (IN6_IS_ADDR_LOOPBACK(&in6->sin6_addr) || IN6_IS_ADDR_UNSPECIFIED(&in6->sin6_addr)) a = INADDR_LOOPBACK;
    else if (IN6_IS_ADDR_V4MAPPED(&in6->sin6_addr)) memcpy(&a, in6->sin6_addr.s6_addr + 12, 4), a = ntohl(a);
    else return 0;
  }
  return (a >> 24 == 127 || a == 0) && off_limits(ntohs(port));   // macOS takes 0.0.0.0 as loopback too
}

static int is_web(int s, uint16_t port) {
  int type = 0;
  socklen_t n = sizeof type;
  return (port == 80 || port == 443) && getsockopt(s, SOL_SOCKET, SO_TYPE, &type, &n) == 0 && type == SOCK_STREAM;
}

static int blocked4(int s, uint32_t a, uint16_t port, int p) {
  if (a >> 24 == 127) return 0;
  if (p == OFFLINE) return 1;
  for (int i = 0; port == 53 && i < dns_count; i++)
    if (dns[i] == a) return 0;
  return private4(a) || (p == RESTRICTED && !is_web(s, port));
}

static int blocked(int s, const struct sockaddr *sa, socklen_t len) {
  if (!sa || (sa->sa_family != AF_INET && sa->sa_family != AF_INET6)) return 0;
  if (is_manager(sa, len)) return 1;
  int p = profile();
  if (p == HOME) return 0;
  if (sa->sa_family == AF_INET) {
    const struct sockaddr_in *in = (const void *)sa;
    return len < sizeof *in || blocked4(s, ntohl(in->sin_addr.s_addr), ntohs(in->sin_port), p);
  }
  const struct sockaddr_in6 *in6 = (const void *)sa;
  if (len < sizeof *in6) return 1;
  if (!IN6_IS_ADDR_V4MAPPED(&in6->sin6_addr)) return !IN6_IS_ADDR_LOOPBACK(&in6->sin6_addr);
  uint32_t a;
  memcpy(&a, in6->sin6_addr.s6_addr + 12, 4);
  return blocked4(s, ntohl(a), ntohs(in6->sin6_port), p);
}

#define REFUSE do { errno = ENETUNREACH; return -1; } while (0)

static int f_connect(int s, const struct sockaddr *a, socklen_t n) {
  if (blocked(s, a, n)) REFUSE;
  return connect(s, a, n);
}
static int f_connectx(int s, const sa_endpoints_t *e, sae_associd_t id, unsigned int fl, const struct iovec *v,
                      unsigned int c, size_t *len, sae_connid_t *cid) {
  if (e && blocked(s, e->sae_dstaddr, e->sae_dstaddrlen)) REFUSE;
  return connectx(s, e, id, fl, v, c, len, cid);
}
static ssize_t f_sendto(int s, const void *b, size_t l, int fl, const struct sockaddr *a, socklen_t n) {
  if (blocked(s, a, n)) REFUSE;
  return sendto(s, b, l, fl, a, n);
}
static ssize_t f_sendmsg(int s, const struct msghdr *m, int fl) {
  if (m && blocked(s, m->msg_name, m->msg_namelen)) REFUSE;
  return sendmsg(s, m, fl);
}

// Lima answers DNS for its VMs by asking macOS, whose own process then does the talking. Offline has to stop that here,
// and so does a CI job's VM, which asks its DNS servers itself.
#ifdef CI_VM
static int no_lookups(void) { return 1; }
#else
static int no_lookups(void) { return profile() == OFFLINE; }
#endif
static int f_getaddrinfo(const char *host, const char *service, const struct addrinfo *hints, struct addrinfo **res) {
  if (host && !(hints && hints->ai_flags & AI_NUMERICHOST) && no_lookups()) return EAI_NONAME;
  return getaddrinfo(host, service, hints, res);
}
#ifdef CI_VM
static int f_getnameinfo(const struct sockaddr *a, socklen_t n, char *host, socklen_t hl, char *serv, socklen_t sl, int fl) {
  if (host && hl && !(fl & NI_NUMERICHOST)) return EAI_NONAME;
  return getnameinfo(a, n, host, hl, serv, sl, fl);
}
#endif
static int f_res_nsearch(res_state state, const char *name, int class, int type, u_char *answer, int len) {
  if (no_lookups()) { h_errno = NO_RECOVERY; return -1; }
  return res_nsearch(state, name, class, type, answer, len);
}

#define INTERPOSE(mine, real) \
  __attribute__((used, section("__DATA,__interpose"))) static const struct { const void *a, *b; } \
      swap_##real = {(const void *)(uintptr_t)&mine, (const void *)(uintptr_t)&real}
INTERPOSE(f_connect, connect);
INTERPOSE(f_connectx, connectx);
INTERPOSE(f_sendto, sendto);
INTERPOSE(f_sendmsg, sendmsg);
INTERPOSE(f_getaddrinfo, getaddrinfo);
#ifdef CI_VM
INTERPOSE(f_getnameinfo, getnameinfo);
#endif
INTERPOSE(f_res_nsearch, res_9_nsearch);

// The emulator reopens its window several times while it starts, so minimizing it once isn't enough. Its windows are
// kept invisible for 6 seconds after the first one shows, then the main one goes to the Dock and all become visible again
// (the Dock opens it as usual). Runs on the main queue every 20 ms; gives up after a minute without a window.
enum { TICK_MS = 20, HOLD = 6000 / TICK_MS, SETTLE = 1000 / TICK_MS, GIVE_UP = 60000 / TICK_MS };

static id get(id o, const char *name) { return ((id (*)(id, SEL))objc_msgSend)(o, sel_registerName(name)); }
static BOOL is(id o, const char *name) { return ((BOOL (*)(id, SEL))objc_msgSend)(o, sel_registerName(name)); }

static void show(id window, BOOL yes) {
  ((void (*)(id, SEL, double))objc_msgSend)(window, sel_registerName("setAlphaValue:"), yes ? 1.0 : 0.0);
}

static void minimize(void *unused) {
  static int waited, held;
  id windows = get(get((id)objc_getClass("NSApplication"), "sharedApplication"), "windows");
  unsigned long n = ((unsigned long (*)(id, SEL))objc_msgSend)(windows, sel_registerName("count"));
  int last = held == HOLD + SETTLE;
  for (unsigned long i = 0; i < n; i++) {
    id w = ((id (*)(id, SEL, unsigned long))objc_msgSend)(windows, sel_registerName("objectAtIndex:"), i);
    show(w, last);
    if (!is(w, "isVisible") || !is(w, "canBecomeMainWindow")) continue;
    if (!held) held = 1;
    if (held == HOLD) ((void (*)(id, SEL, id))objc_msgSend)(w, sel_registerName("miniaturize:"), NULL);
  }
  if (held) held++;
  if (!last && (held || ++waited < GIVE_UP))
    dispatch_after_f(dispatch_time(DISPATCH_TIME_NOW, TICK_MS * NSEC_PER_MSEC), dispatch_get_main_queue(), unused, minimize);
}

// Reads the DNS list, then leaves a mark so the runner knows the filter is really in the emulator or VM (it stops the
// device otherwise).
__attribute__((constructor)) static void start(void) {
  const char *list = getenv("AEMU_ALLOW_DNS"), *mark = getenv("AEMU_FILTER_MARK"), *file = getenv("AEMU_PROFILE_FILE"),
             *ports = getenv("AEMU_PORT_FILE"), *window = getenv("AEMU_WINDOW"), *prog = getprogname();
  char copy[128] = "";
  if (file && strlcpy(profile_file, file, sizeof profile_file) >= sizeof profile_file) return;   // no mark: the runner stops the device
  if (ports && strlcpy(port_file, ports, sizeof port_file) >= sizeof port_file) return;
  if (list) strlcpy(copy, list, sizeof copy);
  for (char *p = copy, *ip; (ip = strsep(&p, ",")) && dns_count < MAX_DNS;) {
    struct in_addr a;
    if (inet_pton(AF_INET, ip, &a) == 1) dns[dns_count++] = ntohl(a.s_addr);
  }
  if (mark && prog && (strncmp(prog, "qemu-system", 11) == 0 || strcmp(prog, "limactl") == 0)) {
    int fd = open(mark, O_WRONLY | O_CREAT | O_TRUNC | O_NOFOLLOW, 0600);
    if (fd >= 0) close(fd);
  }
  if (window && prog && strcmp(window, "minimized") == 0 && strncmp(prog, "qemu-system", 11) == 0)
    dispatch_async_f(dispatch_get_main_queue(), NULL, minimize);
}
