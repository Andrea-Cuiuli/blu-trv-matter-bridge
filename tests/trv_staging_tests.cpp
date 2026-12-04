// SPDX-License-Identifier: Apache-2.0
#include "bridge/trv_package.hpp"
#include <cassert>
#include <cstring>
#include <fstream>
#include <iterator>
#include <vector>

using namespace bridge;
namespace {
uint32_t crc32(const std::vector<uint8_t> &b) {
    uint32_t crc = 0xffffffff;
    for (auto v : b) {
        crc ^= v;
        for (int bit = 0; bit < 8; ++bit)
            crc = (crc >> 1) ^ ((crc & 1) ? 0xedb88320 : 0);
    }
    return ~crc;
}
void append(std::vector<uint8_t> &b, uint32_t v) {
    for (unsigned i = 0; i < 32; i += 8)
        b.push_back(uint8_t(v >> i));
}
bool valid(const std::vector<uint8_t> &bytes) {
    return valid_trv_package(bytes.data(), bytes.size(), crc32(bytes));
}
std::vector<uint8_t> fixture(unsigned data) {
    std::vector<uint8_t> bytes;
    for (auto v : {0x03a617ebu, 8u, 0x03000000u, 1u, 0xfa0606fau, 16u, 0u, 0u, 0u, 0u, 0xf90707f9u, 4u, data,
                   0xfc0404fcu, 4u})
        append(bytes, v);
    append(bytes, crc32(bytes));
    return bytes;
}
} // namespace
int main(int argc, char **argv) {
    // An optional locally obtained GBL exercises identical framing without distributing vendor bytes.
    if (argc == 2) {
        std::ifstream file(argv[1], std::ios::binary);
        std::vector<uint8_t> bytes(std::istreambuf_iterator<char>(file), {});
        return valid(bytes) ? 0 : 1;
    }
    constexpr char a[] = "20261118-081429/v1.5.2@1cf4e423";
    constexpr char b[] = "20261203-090000/v1.5.10@12345678";
    assert(parse_trv_release(b)->label == "1.5.10");
    assert(newer_trv_release(b, a) && !newer_trv_release(a, b) && !newer_trv_release(a, a));
    for (auto invalid : {"", "20261118-081429/v1.5000.2@123456", "20261118-081429/v1.2.3@12345g"})
        assert(!parse_trv_release(invalid));
    auto bytes = fixture(1);
    assert(valid(bytes));
    auto malformed = bytes;
    malformed[24] ^= 1;
    assert(!valid(malformed));
    malformed = bytes;
    malformed[20] = 255; // Invalid length, even after repairing the container CRC.
    malformed.resize(malformed.size() - 4);
    append(malformed, crc32(malformed));
    assert(!valid(malformed));
    malformed = bytes;
    malformed.pop_back();
    assert(!valid(malformed));
    assert(!valid_trv_package(bytes.data(), max_trv_package + 1, 0x2144df1c));

    StagedTrvPackage published;
    unsigned downloads = 0;
    auto run = [&](const char *before, const char *after) {
        unsigned reads = 0;
        return std::string_view(stage_trv_release(
            published,
            [&](TrvFirmware &build) {
                const char *source = reads++ ? after : before;
                if (!source)
                    return false;
                std::strcpy(build.data(), source);
                return true;
            },
            [&](TrvPackage &image) -> const char * {
                ++downloads;
                if (!valid(bytes))
                    return "format";
                image.bytes = static_cast<uint8_t *>(std::malloc(bytes.size()));
                assert(image.bytes);
                std::memcpy(image.bytes, bytes.data(), bytes.size());
                image.size = bytes.size();
                image.digest[0] = char(bytes.at(48));
                return nullptr;
            },
            [&](StagedTrvPackage candidate) { published = candidate; }));
    };
    assert(run(nullptr, nullptr) == "catalogue_error" && !published);
    assert(run(a, a) == "ready" && downloads == 1);
    auto active_transfer = published;
    assert(run(a, a) == "ready" && downloads == 1 && published == active_transfer);
    assert(run(b, b) == "changed" && published == active_transfer); // same bytes under a new ID
    bytes = fixture(2);
    assert(run(b, a) == "changed" && published == active_transfer);
    assert(run(b, nullptr) == "changed" && published == active_transfer);
    bytes.pop_back();
    assert(run(b, b) == "format" && published == active_transfer);
    bytes = fixture(2);
    assert(run(b, b) == "ready" && published != active_transfer);
    assert(std::strcmp(published->build.data(), b) == 0 && published->bytes[48] == 2);
    assert(std::strcmp(active_transfer->build.data(), a) == 0 && active_transfer->bytes[48] == 1);
    assert(run(a, a) == "version" && published->bytes[48] == 2);
    // Exercise the same bounded receiver as the S3, including interrupted frames.
    const std::string label(a);
    auto payload = fixture(5);
    std::vector<uint8_t> wire{'B', 'L', 'U', '1', uint8_t(label.size()), 0, 0, 0, uint8_t(payload.size())};
    wire.insert(wire.end(), label.begin(), label.end());
    wire.insert(wire.end(), payload.begin(), payload.end());
    auto receive = [&](const std::vector<uint8_t> &src, StagedTrvPackage previous = {}) {
        size_t pos = 0;
        TrvPackage image;
        const char *error = read_local_package(
            image, previous,
            [&](void *out, size_t len) {
                if (len > src.size() - pos)
                    return false;
                std::memcpy(out, src.data() + pos, len);
                pos += len;
                return true;
            },
            [](size_t n) { return static_cast<uint8_t *>(std::malloc(n)); },
            [](TrvPackage &file) -> const char * {
                std::vector<uint8_t> v(file.bytes, file.bytes + file.size);
                return valid(v) ? nullptr : "format";
            });
        if (!error)
            assert(image.build.data() == label && image.size == payload.size());
        return error == nullptr;
    };
    assert(receive(wire));
    for (size_t n = 0; n < wire.size(); ++n)
        assert(!receive({wire.begin(), wire.begin() + n}));
    auto broken = wire;
    broken[5] = 0x7f;
    assert(!receive(broken));
    broken = wire;
    broken[4] = 0;
    assert(!receive(broken));
    broken = wire;
    broken.back() ^= 1;
    assert(!receive(broken));
    assert(!receive(wire, published)); // Older candidate cannot displace the newer stage.
    return 0;
}
