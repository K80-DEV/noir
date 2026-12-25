/* noir-witness: the third voice for two NOIR servers.
 *
 * It answers one question: which of the two is active? It never sees chats, names or passwords.
 * One file, no libraries, a few hundred bytes of memory. Linux, FreeBSD (OPNsense), macOS, Windows.
 *
 *   cc -O2 -o noir-witness noir_witness.c          (Windows: add -lws2_32)
 *   noir-witness -k KEYFILE [-s STATEFILE] [-p PORT] [-b ADDRESS] [-t SECONDS]
 *
 * KEYFILE holds the 64 hex digits that NOIR shows. STATEFILE is written only when the active server
 * changes, so flash memory does not wear out. No correct clock is needed.
 *
 * Every message is 96 bytes over UDP and signed with HMAC-SHA256:
 *    0 magic "NOIRW1" (question) or "NOIRW2" (answer)
 *    6 type      question: 1 look, 2 claim or keep, 3 release    answer: 0x81 state, 0x82 yours, 0x83 not yours, 0x84 other start, 0x85 old counter
 *    7 node      question: who asks (1 or 2)                      answer: who is active (0 nobody)
 *    8 epoch     counts every change of the active server
 *   16 counter   question: must rise                             answer: milliseconds since the active one was heard (0x85: the last counter)
 *   24 start     random number of this start of the witness (16)
 *   40 nonce     chosen by the asker, returned in the answer (16)
 *   56 spare     answer: milliseconds since the other one was heard
 *   64 HMAC-SHA256 of the 64 bytes before
 * Anything unsigned gets no answer. A recorded message is useless later: the counter must rise, and after
 * a restart of the witness its start number is another one.
 */
#ifndef _WIN32
#define _POSIX_C_SOURCE 200112L
#endif
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#ifdef _WIN32
#include <winsock2.h>
#include <ws2tcpip.h>
#include <windows.h>
#define RtlGenRandom SystemFunction036
BOOLEAN NTAPI RtlGenRandom(PVOID, ULONG);
typedef int socklen_t;
#else
#include <arpa/inet.h>
#include <netinet/in.h>
#include <signal.h>
#include <sys/socket.h>
#include <time.h>
#include <unistd.h>
#endif

#define SIZE 96

/* ---- SHA-256 (FIPS 180-4) and HMAC (RFC 2104) ---- */
static const uint32_t K[64] = {
    0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5, 0xd807aa98, 0x12835b01,
    0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174, 0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc,
    0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da, 0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147,
    0x06ca6351, 0x14292967, 0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
    0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070, 0x19a4c116, 0x1e376c08,
    0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3, 0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208,
    0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2};
#define ROT(x, n) (((x) >> (n)) | ((x) << (32 - (n))))

static void block(uint32_t h[8], const uint8_t *p) {
    uint32_t w[64], v[8];
    int i;
    for (i = 0; i < 16; i++)
        w[i] = (uint32_t)p[4 * i] << 24 | (uint32_t)p[4 * i + 1] << 16 | (uint32_t)p[4 * i + 2] << 8 | p[4 * i + 3];
    for (; i < 64; i++)
        w[i] = w[i - 16] + (ROT(w[i - 15], 7) ^ ROT(w[i - 15], 18) ^ (w[i - 15] >> 3)) + w[i - 7]
             + (ROT(w[i - 2], 17) ^ ROT(w[i - 2], 19) ^ (w[i - 2] >> 10));
    memcpy(v, h, sizeof v);
    for (i = 0; i < 64; i++) {
        uint32_t a = v[7] + (ROT(v[4], 6) ^ ROT(v[4], 11) ^ ROT(v[4], 25)) + ((v[4] & v[5]) ^ (~v[4] & v[6])) + K[i] + w[i];
        uint32_t b = (ROT(v[0], 2) ^ ROT(v[0], 13) ^ ROT(v[0], 22)) + ((v[0] & v[1]) ^ (v[0] & v[2]) ^ (v[1] & v[2]));
        memmove(v + 1, v, 7 * sizeof v[0]);
        v[4] += a;
        v[0] = a + b;
    }
    for (i = 0; i < 8; i++) h[i] += v[i];
}

/* SHA-256 of at most 128 bytes, which is all that is needed here. */
static void sha256(const uint8_t *data, size_t size, uint8_t out[32]) {
    uint32_t h[8] = {0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a, 0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19};
    uint8_t text[192] = {0};
    size_t whole = (size + 9 + 63) / 64 * 64, i;
    memcpy(text, data, size);
    text[size] = 0x80;
    text[whole - 2] = (uint8_t)(size * 8 >> 8);
    text[whole - 1] = (uint8_t)(size * 8);
    for (i = 0; i < whole; i += 64) block(h, text + i);
    for (i = 0; i < 32; i++) out[i] = (uint8_t)(h[i / 4] >> (24 - 8 * (i % 4)));
}

static void sign(const uint8_t key[32], const uint8_t data[64], uint8_t out[32]) {
    uint8_t text[128];
    int i;
    for (i = 0; i < 64; i++) text[i] = (uint8_t)((i < 32 ? key[i] : 0) ^ 0x36);
    memcpy(text + 64, data, 64);
    sha256(text, 128, out);
    for (i = 0; i < 64; i++) text[i] = (uint8_t)((i < 32 ? key[i] : 0) ^ 0x5c);
    memcpy(text + 64, out, 32);
    sha256(text, 96, out);
}

static int same(const uint8_t *a, const uint8_t *b, size_t size) {
    uint8_t d = 0;
    while (size--) d |= (uint8_t)(*a++ ^ *b++);
    return d == 0;
}

static uint64_t get64(const uint8_t *p) {
    uint64_t v = 0;
    int i;
    for (i = 0; i < 8; i++) v = v << 8 | p[i];
    return v;
}

static void put64(uint8_t *p, uint64_t v) {
    int i;
    for (i = 7; i >= 0; i--, v >>= 8) p[i] = (uint8_t)v;
}

/* ---- the few things that differ between systems ---- */
static uint64_t now_ms(void) {
#ifdef _WIN32
    return GetTickCount64();
#else
    struct timespec t;
    if (clock_gettime(CLOCK_MONOTONIC, &t)) exit(1);
    return (uint64_t)t.tv_sec * 1000 + (uint64_t)t.tv_nsec / 1000000;
#endif
}

static int random_bytes(uint8_t *out, size_t size) {
#ifdef _WIN32
    return RtlGenRandom(out, (ULONG)size);
#else
    FILE *f = fopen("/dev/urandom", "rb");
    size_t got = f ? fread(out, 1, size, f) : 0;
    if (f) fclose(f);
    return got == size;
#endif
}

/* ---- the witness ---- */
static int holder;             /* who is active: 1, 2 or 0 for nobody */
static uint64_t epoch;
static uint64_t heard[3];      /* when node 1 and 2 were heard last */
static uint64_t kept;          /* when the active one was heard as the active one */
static uint64_t counters[3];

static int save(const char *path) {
    char part[1024];
    FILE *f;
    int ok;
    if (!path) return 1;
    if (snprintf(part, sizeof part, "%s.new", path) >= (int)sizeof part || !(f = fopen(part, "w"))) return 0;
    ok = fprintf(f, "%d %llu\n", holder, (unsigned long long)epoch) > 0 && fflush(f) == 0;
#ifdef _WIN32
    ok = fclose(f) == 0 && ok;
    return ok && MoveFileExA(part, path, MOVEFILE_REPLACE_EXISTING | MOVEFILE_WRITE_THROUGH);
#else
    ok = fsync(fileno(f)) == 0 && ok;
    ok = fclose(f) == 0 && ok;
    return ok && rename(part, path) == 0;
#endif
}

static int read_key(const char *path, uint8_t key[32]) {
    FILE *f = fopen(path, "r");
    int i;
    unsigned v;
    if (!f) return 0;
    for (i = 0; i < 32 && fscanf(f, "%2x", &v) == 1; i++) key[i] = (uint8_t)v;
    fclose(f);
    return i == 32;
}

int main(int argc, char **argv) {
    const char *keyfile = NULL, *state = NULL, *address = "0.0.0.0";
    long port = 8472, seconds = 10;
    uint8_t key[32], start[16];
    struct sockaddr_in me;
    int i;
#ifdef _WIN32
    WSADATA wsa;
    SOCKET s;
    WSAStartup(MAKEWORD(2, 2), &wsa);
#else
    int s;
    signal(SIGPIPE, SIG_IGN);
#endif
    for (i = 1; i + 1 < argc && argv[i][0] == '-' && argv[i][1] && !argv[i][2]; i += 2) {
        if (argv[i][1] == 'k') keyfile = argv[i + 1];
        else if (argv[i][1] == 's') state = argv[i + 1];
        else if (argv[i][1] == 'b') address = argv[i + 1];
        else if (argv[i][1] == 'p') port = strtol(argv[i + 1], NULL, 10);
        else if (argv[i][1] == 't') seconds = strtol(argv[i + 1], NULL, 10);
        else break;
    }
    if (i != argc || !keyfile || port < 1 || port > 65535 || seconds < 3 || seconds > 3600) {
        fprintf(stderr, "usage: noir-witness -k KEYFILE [-s STATEFILE] [-p PORT] [-b ADDRESS] [-t SECONDS]\n");
        return 2;
    }
    if (!read_key(keyfile, key)) {
        fprintf(stderr, "noir-witness: %s does not hold the 64 hex digits that NOIR shows\n", keyfile);
        return 2;
    }
    if (state) {
        FILE *f = fopen(state, "r");
        unsigned long long e = 0;
        if (f) {
            if (fscanf(f, "%d %llu", &holder, &e) != 2 || holder < 0 || holder > 2) {
                fprintf(stderr, "noir-witness: %s is damaged; delete it to start again\n", state);
                return 2;
            }
            epoch = e;
            fclose(f);
        }
    }
    if (!random_bytes(start, sizeof start)) {
        fprintf(stderr, "noir-witness: no random numbers\n");
        return 1;
    }
    memset(&me, 0, sizeof me);
    me.sin_family = AF_INET;
    me.sin_port = htons((uint16_t)port);
    if (inet_pton(AF_INET, address, &me.sin_addr) != 1) {
        fprintf(stderr, "noir-witness: %s is not an IPv4 address\n", address);
        return 2;
    }
    s = socket(AF_INET, SOCK_DGRAM, 0);
    if (bind(s, (struct sockaddr *)&me, sizeof me)) {
        fprintf(stderr, "noir-witness: cannot listen on %s port %ld\n", address, port);
        return 1;
    }
    printf("noir-witness listens on %s port %ld, active: %d, epoch %llu\n", address, port, holder, (unsigned long long)epoch);
    fflush(stdout);
    heard[1] = heard[2] = kept = now_ms();   /* after a start, the active server first gets its full time */

    for (;;) {
        uint8_t m[SIZE + 1], mac[32];
        struct sockaddr_in from;
        socklen_t size = sizeof from;
        long got = (long)recvfrom(s, (char *)m, sizeof m, 0, (struct sockaddr *)&from, &size);
        int type, node, answer = 0x81;
        uint64_t asked, counter, now;
        if (got != SIZE || memcmp(m, "NOIRW1", 6)) continue;
        sign(key, m, mac);
        if (!same(mac, m + 64, 32)) continue;
        type = m[6];
        node = m[7];
        asked = get64(m + 8);
        counter = get64(m + 16);
        if (node < 1 || node > 2) continue;
        now = now_ms();
        if (!same(m + 24, start, 16)) {
            answer = 0x84;
        } else {
            if (counter <= counters[node]) {
                answer = 0x85;   /* recorded, or the server's clock went back: it may ask again with a higher one */
            } else {
                counters[node] = counter;
                heard[node] = now;
            }
            if (answer == 0x81 && type == 2) {
                int old = holder;
                uint64_t before = epoch;
                answer = 0x83;
                if (holder == node && asked == epoch) answer = 0x82;
                else if (asked > epoch && (holder == node || !holder || now - kept >= (uint64_t)seconds * 1000)) {
                    holder = node;
                    epoch = asked;
                    answer = 0x82;
                    if (!save(state)) {   /* a promise that would be forgotten is not given */
                        fprintf(stderr, "noir-witness: cannot write %s\n", state);
                        holder = old;
                        epoch = before;
                        answer = 0x83;
                    } else {
                        printf("active: %d, epoch %llu\n", holder, (unsigned long long)epoch);
                        fflush(stdout);
                    }
                }
                if (answer == 0x82) kept = now;
            } else if (answer == 0x81 && type == 3 && holder == node && asked >= epoch) {
                holder = 0;
                if (!save(state)) holder = node;
            }
        }
        m[5] = '2';
        m[6] = (uint8_t)answer;
        m[7] = (uint8_t)holder;
        put64(m + 8, epoch);
        put64(m + 16, answer == 0x85 ? counters[node] : now - kept);
        memcpy(m + 24, start, 16);
        put64(m + 56, now - heard[3 - node]);
        sign(key, m, m + 64);
        sendto(s, (const char *)m, SIZE, 0, (struct sockaddr *)&from, size);
    }
}
