// SPDX-License-Identifier: Apache-2.0
#pragma once
#include "bridge/trv_firmware.hpp"
#include <array>
#include <cstddef>
#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <memory>
#include <optional>
#include <string_view>

namespace bridge {
struct TrvRelease {
    std::array<unsigned, 3> version{};
    std::string_view label;
};

inline std::optional<TrvRelease> parse_trv_release(std::string_view id) {
    auto digit = [](char c) { return c >= '0' && c <= '9'; };
    if (id.size() > 64 || id.size() < 29 || id[8] != '-' || id.substr(15, 2) != "/v")
        return {};
    for (size_t i = 0; i < 15; ++i)
        if (i != 8 && !digit(id[i]))
            return {};
    TrvRelease release;
    size_t i = 17;
    for (unsigned part = 0; part < 3; ++part) {
        size_t start = i;
        while (i < id.size() && digit(id[i])) {
            if (i - start == 3)
                return {};
            release.version[part] = release.version[part] * 10 + unsigned(id[i++] - '0');
        }
        if (start == i || i == id.size() || id[i++] != (part == 2 ? '@' : '.'))
            return {};
    }
    release.label = id.substr(17, i - 18);
    if (id.size() - i < 6 || id.size() - i > 40)
        return {};
    for (; i < id.size(); ++i)
        if (!digit(id[i]) && !(id[i] >= 'a' && id[i] <= 'f'))
            return {};
    return release;
}

inline bool newer_trv_release(std::string_view target, std::string_view installed) {
    const auto a = parse_trv_release(target), b = parse_trv_release(installed);
    return a && b && a->version > b->version;
}

struct TrvPackage {
    TrvFirmware build{};
    std::array<char, 65> digest{};
    uint8_t *bytes = nullptr;
    size_t size = 0;
    TrvPackage() = default;
    TrvPackage(const TrvPackage &) = delete;
    TrvPackage &operator=(const TrvPackage &) = delete;
    ~TrvPackage() { std::free(bytes); }
};
using StagedTrvPackage = std::shared_ptr<const TrvPackage>;

// Publish only complete bytes bracketed by matching catalogue reads. Existing readers keep
// their immutable package even if a different release becomes ready in the meantime.
template <typename ReadBuild, typename ReadImage, typename Publish>
const char *stage_trv_release(const StagedTrvPackage &previous, ReadBuild read_build, ReadImage read_image,
                              Publish publish) {
    TrvFirmware before{}, after{};
    if (!read_build(before) || !parse_trv_release(before.data()))
        return "catalogue_error";
    if (previous && before == previous->build)
        return "ready";
    if (previous && !newer_trv_release(before.data(), previous->build.data()))
        return "version";
    auto image = std::make_shared<TrvPackage>();
    image->build = before;
    if (const char *error = read_image(*image))
        return error;
    if (!read_build(after) || after != before || (previous && image->digest == previous->digest))
        return "changed";
    publish(StagedTrvPackage(image));
    return "ready";
}

inline constexpr size_t max_trv_package = 2 * 1024 * 1024;
// BLU1 carries one length-prefixed release ID and one bounded GBL file. This
// fills a private candidate only. Publication requires a separate Matter action.
template <typename Read, typename Allocate, typename Verify>
const char *read_local_package(TrvPackage &image, const StagedTrvPackage &previous, Read read,
                               Allocate allocate, Verify verify) {
    uint8_t header[9];
    if (!read(header, sizeof(header)) || std::memcmp(header, "BLU1", 4) != 0 || !header[4] || header[4] > 64)
        return "format";
    image.size =
        (uint32_t(header[5]) << 24) | (uint32_t(header[6]) << 16) | (uint32_t(header[7]) << 8) | header[8];
    if (image.size < 28 || image.size > bridge::max_trv_package || !read(image.build.data(), header[4]) ||
        !bridge::parse_trv_release({image.build.data(), header[4]}))
        return "format";
    if (previous && image.build != previous->build &&
        !bridge::newer_trv_release(image.build.data(), previous->build.data()))
        return "version";
    image.bytes = allocate(image.size);
    if (!image.bytes)
        return "memory";
    if (!read(image.bytes, image.size))
        return "local_error";
    if (const char *error = verify(image))
        return error;
    if (previous && ((image.build == previous->build) != (image.digest == previous->digest)))
        return "changed";
    return nullptr;
}

// Check the public GBL v3 framing of the encrypted application profile used by SBTR-001AEU.
// The manufacturer bootloader validates and decrypts the inner application.
inline bool valid_trv_package(const uint8_t *bytes, size_t size, uint32_t crc) {
    auto word = [bytes](size_t i) {
        return uint32_t(bytes[i]) | (uint32_t(bytes[i + 1]) << 8) | (uint32_t(bytes[i + 2]) << 16) |
               (uint32_t(bytes[i + 3]) << 24);
    };
    if (!bytes || size < 28 || size > max_trv_package || crc != 0x2144df1c || word(0) != 0x03a617eb ||
        word(4) != 8 || word(8) != 0x03000000 || word(12) != 1)
        return false;
    bool encryption_header = false, ciphertext = false;
    for (size_t i = 16; size - i >= 8;) {
        const auto tag = word(i), len = word(i + 4);
        i += 8;
        if (len > size - i)
            return false;
        if (tag == 0xfc0404fc)
            return len == 4 && i + len == size && ciphertext;
        if (tag == 0xfa0606fa && !encryption_header && len == 16)
            encryption_header = true;
        else if (tag == 0xf90707f9 && encryption_header && len > 0)
            ciphertext = true;
        else
            return false;
        i += len;
    }
    return false;
}
} // namespace bridge
