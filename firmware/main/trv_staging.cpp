// SPDX-License-Identifier: Apache-2.0
#include "trv_staging.h"
#include "bridge/trv_package.hpp"
#include <algorithm>
#include <atomic>
#include <cstdio>
#include <cstring>
#include <ctime>
#include <esp_crt_bundle.h>
#include <esp_heap_caps.h>
#include <esp_http_client.h>
#include <esp_openthread.h>
#include <esp_openthread_lock.h>
#include <esp_rom_crc.h>
#include <esp_timer.h>
#include <freertos/FreeRTOS.h>
#include <freertos/task.h>
#include <lwip/sockets.h>
#include <openthread/dns_client.h>
#include <openthread/netdata.h>
#include <openthread/thread.h>
#include <psa/crypto.h>

namespace trv_staging {
namespace {
constexpr char host[] = "repo.shelly.cloud";
constexpr char catalogue[] = "/firmware/BLE_DEVICES/SBTR-001AEU.txt";
constexpr char application[] = "/firmware/BLE_DEVICES/SBTR-001AEU.gbl";
Package published;
Package candidate;
std::atomic<bool> approved{false};
// Only the Matter thread opens windows, allocates IDs and checks the advertised ID.
uint16_t local_action = 0;
uint16_t (*allocate_action)() = nullptr;
constexpr uint16_t local_port = 58271;
std::atomic<const char *> phase{"waiting"};
std::atomic<bool> running{false};
std::atomic<int64_t> next_check{0};

struct Resolution {
    TaskHandle_t waiter;
    char address[OT_IP6_ADDRESS_STRING_SIZE]{};
};
void resolved(otError error, const otDnsAddressResponse *response, void *ctx) {
    auto &result = *static_cast<Resolution *>(ctx);
    otIp6Address address{};
    if (error == OT_ERROR_NONE &&
        otDnsAddressResponseGetAddress(response, 0, &address, nullptr) == OT_ERROR_NONE)
        otIp6AddressToString(&address, result.address, sizeof(result.address));
    xTaskNotifyGive(result.waiter);
}
const char *resolve(Resolution &result) {
    if (!esp_openthread_lock_acquire(pdMS_TO_TICKS(1000)))
        return "thread_wait";
    auto *ot = esp_openthread_get_instance();
    bool started = false;
    bool attached = ot && otThreadGetDeviceRole(ot) >= OT_DEVICE_ROLE_CHILD;
    bool nat64 = false;
    if (attached) {
        otNetworkDataIterator it = OT_NETWORK_DATA_ITERATOR_INIT;
        otExternalRouteConfig route{};
        while (otNetDataGetNextRoute(ot, &it, &route) == OT_ERROR_NONE)
            nat64 |= route.mNat64;
        auto cfg = *otDnsClientGetDefaultConfig(ot);
        cfg.mNat64Mode = OT_DNS_NAT64_ALLOW;
        cfg.mResponseTimeout = 4000;
        cfg.mMaxTxAttempts = 2;
        started = otDnsClientResolveAddress(ot, host, resolved, &result, &cfg) == OT_ERROR_NONE;
    }
    esp_openthread_lock_release();
    if (started)
        ulTaskNotifyTake(pdTRUE,
                         portMAX_DELAY); // OpenThread completes the bounded query, including failures.
    if (result.address[0])
        return nullptr;
    if (!attached)
        return "thread_wait";
    return nat64 ? "dns" : "dns_no_nat64";
}

template <typename Append> bool download(const char *address, const char *path, size_t limit, Append append) {
    esp_http_client_config_t config{};
    config.host = address;
    config.path = path;
    config.port = 443;
    config.addr_type = HTTP_ADDR_TYPE_INET6;
    config.transport_type = HTTP_TRANSPORT_OVER_SSL;
    config.common_name = host;
    config.crt_bundle_attach = esp_crt_bundle_attach;
    config.disable_auto_redirect = true;
    config.timeout_ms = 30000;
    config.buffer_size = 2048;
    auto client = esp_http_client_init(&config);
    if (!client)
        return false;
    bool ok = esp_http_client_set_header(client, "Host", host) == ESP_OK &&
              esp_http_client_set_header(client, "Accept-Encoding", "identity") == ESP_OK &&
              esp_http_client_open(client, 0) == ESP_OK;
    int64_t length = ok ? esp_http_client_fetch_headers(client) : -1;
    ok = ok && length >= 0 && uint64_t(length) <= limit && esp_http_client_get_status_code(client) == 200;
    size_t total = 0;
    const auto deadline = esp_timer_get_time() + 1800LL * 1000000;
    std::array<char, 1024> buffer;
    while (ok && esp_timer_get_time() < deadline) {
        int n = esp_http_client_read(client, buffer.data(), buffer.size());
        if (n <= 0) {
            ok = n == 0;
            break;
        }
        total += size_t(n);
        ok = total <= limit && append(buffer.data(), size_t(n), size_t(length));
    }
    ok = ok && total && esp_http_client_is_complete_data_received(client) &&
         (!length || uint64_t(length) == total);
    esp_http_client_cleanup(client);
    return ok;
}

bool read_build(const char *address, bridge::TrvFirmware &build) {
    char text[128];
    size_t count = 0;
    if (!download(address, catalogue, sizeof(text), [&](const char *part, size_t n, size_t) {
            memcpy(text + count, part, n);
            count += n;
            return true;
        }))
        return false;
    while (count && (text[count - 1] == '\r' || text[count - 1] == '\n'))
        --count;
    if (!bridge::parse_trv_release({text, count}))
        return false;
    memcpy(build.data(), text, count);
    return true;
}
const char *verify_image(bridge::TrvPackage &image) {
    auto crc = esp_rom_crc32_le(0, image.bytes, image.size);
    uint8_t hash[32];
    size_t hash_size = 0;
    if (!bridge::valid_trv_package(image.bytes, image.size, crc) ||
        psa_hash_compute(PSA_ALG_SHA_256, image.bytes, image.size, hash, sizeof(hash), &hash_size) !=
            PSA_SUCCESS ||
        hash_size != sizeof(hash)) {
        return "format";
    }
    for (size_t i = 0; i < sizeof(hash); ++i)
        snprintf(image.digest.data() + 2 * i, 3, "%02x", hash[i]);
    return nullptr;
}
const char *read_image(const char *address, bridge::TrvPackage &image) {
    phase = "downloading";
    size_t capacity = 0;
    bool memory_error = false;
    if (!download(
            address, application, bridge::max_trv_package, [&](const char *part, size_t n, size_t length) {
                if (capacity < image.size + n) {
                    size_t needed =
                        length ? length
                               : std::min(bridge::max_trv_package, std::max(size_t(16384), capacity * 2));
                    if (needed < image.size + n)
                        return false;
                    auto allocation =
                        heap_caps_realloc(image.bytes, needed, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
                    if (!allocation) {
                        memory_error = true;
                        return false;
                    }
                    image.bytes = static_cast<uint8_t *>(allocation);
                    capacity = needed;
                }
                memcpy(image.bytes + image.size, part, n);
                image.size += n;
                return true;
            })) {
        return memory_error ? "memory" : "download_error";
    }
    return verify_image(image);
}
bool stage() {
    if (std::time(nullptr) < 1704067200) {
        phase = "clock";
        return false;
    }
    phase = "resolving";
    Resolution dns{xTaskGetCurrentTaskHandle()};
    if (const char *error = resolve(dns)) {
        phase = error;
        return false;
    }
    phase = "catalogue";
    const char *result = bridge::stage_trv_release(
        current(), [&](bridge::TrvFirmware &build) { return read_build(dns.address, build); },
        [&](bridge::TrvPackage &image) { return read_image(dns.address, image); },
        [](Package image) { std::atomic_store(&published, std::move(image)); });
    phase = result;
    return std::strcmp(result, "ready") == 0;
}
// A CASE administrator opens one window. An upload is only a candidate until
// the administrator compares its complete build and digest over Matter and
// invokes the action allocated for these immutable bytes.
struct Socket {
    int fd;
    ~Socket() {
        if (fd >= 0)
            close(fd);
    }
};
bool receive_exact(int fd, void *target, size_t count, int64_t deadline) {
    auto *out = static_cast<uint8_t *>(target);
    while (count && esp_timer_get_time() < deadline) {
        const auto n = recv(fd, out, std::min(count, size_t(4096)), 0);
        if (n <= 0)
            return false;
        out += n;
        count -= size_t(n);
    }
    return count == 0;
}
const char *receive_local() {
    Socket listener{socket(AF_INET6, SOCK_STREAM, IPPROTO_TCP)};
    sockaddr_in6 addr{};
    addr.sin6_family = AF_INET6;
    addr.sin6_port = htons(local_port);
    int reuse = 1;
    if (listener.fd < 0 || setsockopt(listener.fd, SOL_SOCKET, SO_REUSEADDR, &reuse, sizeof(reuse)) < 0 ||
        bind(listener.fd, reinterpret_cast<sockaddr *>(&addr), sizeof(addr)) < 0 ||
        listen(listener.fd, 1) < 0)
        return "local_error";
    phase = "local_wait";
    fd_set readers;
    FD_ZERO(&readers);
    FD_SET(listener.fd, &readers);
    timeval timeout{45, 0};
    if (select(listener.fd + 1, &readers, nullptr, nullptr, &timeout) != 1)
        return "local_error";
    Socket peer{accept(listener.fd, nullptr, nullptr)};
    close(listener.fd);
    listener.fd = -1;
    timeout = {30, 0};
    if (peer.fd < 0 || setsockopt(peer.fd, SOL_SOCKET, SO_RCVTIMEO, &timeout, sizeof(timeout)) < 0)
        return "local_error";
    phase = "local_receiving";
    const auto deadline = esp_timer_get_time() + 1800LL * 1000000;
    auto image = std::make_shared<bridge::TrvPackage>();
    if (const char *error = bridge::read_local_package(
            *image, current(),
            [&](void *out, size_t count) { return receive_exact(peer.fd, out, count, deadline); },
            [](size_t size) {
                return static_cast<uint8_t *>(heap_caps_malloc(size, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT));
            },
            verify_image))
        return error;
    std::atomic_store(&candidate, Package(image));
    phase = "local_verify";
    send(peer.fd, "OK", 2, 0);
    return nullptr;
}

void local_worker(void *) {
    auto result = receive_local();
    if (!result) {
        const auto deadline = esp_timer_get_time() + 120LL * 1000000;
        while (!approved.load() && esp_timer_get_time() < deadline)
            vTaskDelay(pdMS_TO_TICKS(100));
        if (approved.load()) {
            std::atomic_store(&published, std::atomic_load(&candidate));
            result = "ready";
        } else {
            result = "local_error";
        }
    }
    std::atomic_store(&candidate, Package{});
    phase = result;
    // HA now tracks the catalogue. Keep serving the verified package between
    // releases even on a network with no vendor-facing route.
    next_check = strcmp(result, "ready") == 0 ? INT64_MAX : esp_timer_get_time() + 300LL * 1000000;
    running = false;
    vTaskDelete(nullptr);
}
void worker(void *) {
    bool ok = stage();
    static unsigned failures = 0;
    failures = ok ? 0 : std::min(7u, failures + 1);
    auto seconds = ok ? 43200 : 15 << (failures - 1);
    next_check.store(esp_timer_get_time() + int64_t(seconds) * 1000000);
    running = false;
    vTaskDelete(nullptr);
}
} // namespace
void poll() {
    if (esp_timer_get_time() < next_check.load() || running.exchange(true))
        return;
    if (xTaskCreate(worker, "trv_catalogue", 8192, nullptr, 3, nullptr) != pdPASS) {
        phase = "memory";
        next_check = esp_timer_get_time() + 60000000;
        running = false;
    }
}
bool open_local(uint16_t (*allocate)()) {
    if (running.exchange(true))
        return false;
    allocate_action = allocate;
    local_action = 0;
    approved = false;
    if (xTaskCreate(local_worker, "trv_local", 4608, nullptr, 3, nullptr) != pdPASS) {
        running = false;
        return false;
    }
    return true;
}
Package pending() { return std::atomic_load(&candidate); }
uint16_t approval_action() {
    if (!pending())
        return 0;
    if (!local_action && allocate_action) {
        local_action = allocate_action();
        allocate_action = nullptr;
    }
    return local_action;
}
bool approve(uint16_t id) {
    if (!id || id != approval_action())
        return false;
    approved = true;
    return true;
}
Package current() { return std::atomic_load(&published); }
const char *state() { return phase.load(); }
} // namespace trv_staging
