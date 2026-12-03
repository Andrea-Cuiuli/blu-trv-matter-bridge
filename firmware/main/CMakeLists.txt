idf_component_register(SRCS "app_main.cpp" "trv_diagnostic_logs.cpp" "enrollment_actions.cpp" "room_source.cpp" "trv_room_rpc.cpp" "matter_trv_position.cpp" "trv_valve_cluster.cpp" "physical_battery.cpp" "physical_thermostat.cpp" "ble_diagnostics.cpp" "trv_gatt_probe.cpp" "trv_update.cpp" "trv_binding_store.cpp" PRIV_INCLUDE_DIRS "." REQUIRES esp_matter bridge_core nvs_flash app_update console esp_timer openthread esp_wifi bt PRIV_REQUIRES esp_driver_gpio espressif__cjson)
target_compile_options(${COMPONENT_LIB} PRIVATE "-DCHIP_HAVE_CONFIG_H")

# Only the explicit local hardware-trial build stages manufacturer's application bytes.
if(BLU_TRV_152_PILOT)
    set(trv_package "${CMAKE_CURRENT_LIST_DIR}/../../build/trv-pilot/trv_1_5_2.gbl")
    set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS "${trv_package}")
    file(SHA256 "${trv_package}" trv_digest)
    if(NOT trv_digest STREQUAL "3021de6071ccb740da71eff647548a87b0c9ac103dd26864eb4327441174e80c")
        message(FATAL_ERROR "Run tools/prepare_trv_update.py to stage the exact pilot application")
    endif()
    target_add_binary_data(${COMPONENT_LIB} "${trv_package}" BINARY RENAME_TO pilot_trv_image)
    target_compile_definitions(${COMPONENT_LIB} PRIVATE BLU_TRV_152_PILOT=1 BLU_TRV_IMAGE_SHA256="${trv_digest}")
endif()
