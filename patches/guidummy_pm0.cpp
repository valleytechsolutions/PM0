// PM0 framebuffer bridge for the Proxmark3 client.
// Copyright (C) 2026 Valleytech Custom Solutions.
// SPDX-License-Identifier: GPL-3.0-or-later
//
// This replaces only guidummy.cpp in a versioned upstream build. It implements
// the existing proxgui.h hooks and sends bounded binary frames to a local,
// user-owned Unix socket. It does not alter command names or RF logic.

#include "proxgui.h"
#include "graph.h"

#include <algorithm>
#include <cstddef>
#include <cstdint>
#include <cerrno>
#include <cstdlib>
#include <cstring>
#include <sys/socket.h>
#include <sys/un.h>
#include <unistd.h>
#include <vector>

#if __BYTE_ORDER__ != __ORDER_LITTLE_ENDIAN__
#error PM0 graph wire format requires a little-endian host
#endif

namespace {
constexpr uint32_t kMaxFrame = 16u * 1024u * 1024u;
constexpr uint8_t kGraph = 1, kPicture = 2, kBase64Picture = 3;
constexpr uint8_t kClearPictures = 4, kHidePictures = 5, kHideGraph = 6;

void put16(uint8_t *p, uint16_t value) {
    p[0] = static_cast<uint8_t>(value);
    p[1] = static_cast<uint8_t>(value >> 8);
}
void put32(uint8_t *p, uint32_t value) {
    p[0] = static_cast<uint8_t>(value);
    p[1] = static_cast<uint8_t>(value >> 8);
    p[2] = static_cast<uint8_t>(value >> 16);
    p[3] = static_cast<uint8_t>(value >> 24);
}
bool write_all(int fd, const void *data, size_t size) {
    const auto *p = static_cast<const uint8_t *>(data);
    while (size) {
        const ssize_t n = send(fd, p, size, MSG_NOSIGNAL);
        if (n < 0 && errno == EINTR) continue;
        if (n <= 0) return false;
        p += n;
        size -= static_cast<size_t>(n);
    }
    return true;
}
int connect_socket() {
    const char *path = getenv("PM0_GRAPH_SOCKET");
    sockaddr_un address{};
    if (!path || !*path || strlen(path) >= sizeof(address.sun_path)) return -1;
    const int fd = socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0);
    if (fd < 0) return -1;
    address.sun_family = AF_UNIX;
    strcpy(address.sun_path, path);
    if (connect(fd, reinterpret_cast<sockaddr *>(&address), sizeof(address)) != 0) {
        close(fd);
        return -1;
    }
    return fd;
}
bool header(int fd, uint8_t kind, uint32_t length) {
    uint8_t data[10] = {'P', 'M', '0', 'G', 1, kind, 0, 0, 0, 0};
    put32(data + 6, length);
    return write_all(fd, data, sizeof(data));
}
void control(uint8_t kind) {
    const int fd = connect_socket();
    if (fd < 0) return;
    header(fd, kind, 0);
    close(fd);
}
struct MarkerOut {
    uint32_t pos;
    const char *label;
    uint8_t size;
};
void add_marker(std::vector<MarkerOut> &out, const marker_t &marker, uint32_t count) {
    if (marker.pos >= count) return;
    const size_t size = strnlen(marker.label, sizeof(marker.label));
    if (!size) return;
    out.push_back({marker.pos, marker.label, static_cast<uint8_t>(size)});
}
void graph() {
    const size_t length = std::min(g_GraphTraceLen, static_cast<size_t>(MAX_GRAPH_TRACE_LEN));
    const uint32_t count = static_cast<uint32_t>(length);
    std::vector<MarkerOut> markers;
    markers.reserve(36);
    add_marker(markers, g_MarkerA, count);
    add_marker(markers, g_MarkerB, count);
    add_marker(markers, g_MarkerC, count);
    add_marker(markers, g_MarkerD, count);
    if (g_TempMarkers) {
        for (uint32_t i = 0; i < std::min<uint32_t>(g_TempMarkerSize, 32u); ++i) {
            add_marker(markers, g_TempMarkers[i], count);
        }
    }
    uint64_t total = 12ull + static_cast<uint64_t>(count) * 4u * (g_useOverlays ? 2u : 1u);
    for (const auto &m : markers) total += 5u + m.size;
    if (total > kMaxFrame) return;
    const int fd = connect_socket();
    if (fd < 0) return;
    uint8_t info[12];
    put32(info, count);
    put32(info + 4, static_cast<uint32_t>(markers.size()));
    put32(info + 8, g_useOverlays ? 1u : 0u);
    bool ok = header(fd, kGraph, static_cast<uint32_t>(total)) && write_all(fd, info, sizeof(info));
    if (ok) ok = write_all(fd, g_GraphBuffer, static_cast<size_t>(count) * 4u);
    if (ok && g_useOverlays) ok = write_all(fd, g_OverlayBuffer, static_cast<size_t>(count) * 4u);
    for (const auto &m : markers) {
        if (!ok) break;
        uint8_t meta[5];
        put32(meta, m.pos);
        meta[4] = m.size;
        ok = write_all(fd, meta, sizeof(meta)) && write_all(fd, m.label, m.size);
    }
    close(fd);
}
void picture(uint8_t kind, const char *title, const uint8_t *data, size_t length) {
    if (!data || length > kMaxFrame - 258u) return;
    const size_t title_size = title ? std::min(strlen(title), static_cast<size_t>(256)) : 0;
    const uint32_t total = static_cast<uint32_t>(2u + title_size + length);
    const int fd = connect_socket();
    if (fd < 0) return;
    uint8_t title_len[2];
    put16(title_len, static_cast<uint16_t>(title_size));
    if (header(fd, kind, total) && write_all(fd, title_len, sizeof(title_len)) &&
            write_all(fd, title, title_size)) {
        write_all(fd, data, length);
    }
    close(fd);
}
}  // namespace

extern "C" void ShowGraphWindow(void) { graph(); }
extern "C" void HideGraphWindow(void) { control(kHideGraph); }
extern "C" void RepaintGraphWindow(void) { graph(); }
extern "C" void ShowPictureWindow(const char *title, uint8_t *data, int len) {
    if (len >= 0) picture(kPicture, title, data, static_cast<size_t>(len));
}
extern "C" void ShowBase64PictureWindow(const char *title, char *b64) {
    if (b64) picture(kBase64Picture, title, reinterpret_cast<const uint8_t *>(b64), strlen(b64));
}
extern "C" void ClearPictureWindow(void) { control(kClearPictures); }
extern "C" void HidePictureWindow(void) { control(kHidePictures); }
extern "C" void RepaintPictureWindow(void) {}
extern "C" void MainGraphics(void) {}
extern "C" void InitGraphics(int, char **, char *, char *, bool) {}
extern "C" void ExitGraphics(void) {}
