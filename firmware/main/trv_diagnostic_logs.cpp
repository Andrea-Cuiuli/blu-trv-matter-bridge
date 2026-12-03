// SPDX-License-Identifier: Apache-2.0
#include "trv_diagnostic_logs.h"
#include "matter_trv_position.h"
#include <algorithm>
#include <array>
#include <cstring>
#include <data_model_provider/clusters/diagnostic_logs/integration.h>

namespace {
using namespace chip;
using namespace chip::app::Clusters::DiagnosticLogs;
using Buffer = std::array<char, 400>; // Header and at most four physical enrollments.
class TrvLogs final : public DiagnosticLogsProviderDelegate {
    Buffer session{};
    size_t size = 0, offset = 0;
    LogSessionHandle handle = kInvalidLogSessionHandle;
    size_t capture(IntentEnum intent, Buffer &out) {
        if (intent == IntentEnum::kNetworkDiag)
            return format_trv_update_log(out.data(), out.size());
        return intent == IntentEnum::kEndUserSupport ? format_trv_diagnostics(out.data(), out.size()) : 0;
    }

  public:
    size_t GetSizeForIntent(IntentEnum intent) override {
        Buffer buffer;
        return capture(intent, buffer);
    }
    CHIP_ERROR GetLogForIntent(IntentEnum intent, MutableByteSpan &out, Optional<uint64_t> &,
                               Optional<uint64_t> &) override {
        Buffer buffer;
        auto count = capture(intent, buffer);
        VerifyOrReturnError(count, CHIP_ERROR_NOT_FOUND);
        return CopySpanToMutableSpan(ByteSpan(reinterpret_cast<const uint8_t *>(buffer.data()), count), out);
    }
    CHIP_ERROR StartLogCollection(IntentEnum intent, LogSessionHandle &outHandle, Optional<uint64_t> &,
                                  Optional<uint64_t> &) override {
        outHandle = kInvalidLogSessionHandle;
        VerifyOrReturnError(handle == kInvalidLogSessionHandle, CHIP_ERROR_BUSY);
        size = capture(intent, session);
        VerifyOrReturnError(size, CHIP_ERROR_NOT_FOUND);
        offset = 0;
        outHandle = handle = 0;
        return CHIP_NO_ERROR;
    }
    CHIP_ERROR CollectLog(LogSessionHandle id, MutableByteSpan &out, bool &end) override {
        VerifyOrReturnError(id == handle && id != kInvalidLogSessionHandle, CHIP_ERROR_INCORRECT_STATE);
        const size_t count = std::min(out.size(), size - offset);
        memcpy(out.data(), session.data() + offset, count);
        out.reduce_size(count);
        offset += count;
        end = offset == size;
        return CHIP_NO_ERROR;
    }
    CHIP_ERROR EndLogCollection(LogSessionHandle id, CHIP_ERROR) override {
        VerifyOrReturnError(id == handle && id != kInvalidLogSessionHandle, CHIP_ERROR_INCORRECT_STATE);
        handle = kInvalidLogSessionHandle;
        return CHIP_NO_ERROR;
    }
};
TrvLogs logs;
} // namespace
void add_trv_diagnostic_logs(esp_matter::endpoint_t *root) {
    using namespace esp_matter;
    if (!cluster::get(root, chip::app::Clusters::DiagnosticLogs::Id)) {
        cluster::diagnostic_logs::config_t config{};
        ESP_ERROR_CHECK(cluster::diagnostic_logs::create(root, &config, CLUSTER_FLAG_SERVER) ? ESP_OK
                                                                                             : ESP_FAIL);
    }
}
void activate_trv_diagnostic_logs(intptr_t) {
    chip::app::Clusters::DiagnosticLogs::SetDiagnosticLogsProviderDelegate(&logs);
}
