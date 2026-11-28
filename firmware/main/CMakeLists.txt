idf_component_register(SRCS "app_main.cpp" "matter_trv_position.cpp" "trv_valve_cluster.cpp" "physical_battery.cpp" "physical_thermostat.cpp" "ble_diagnostics.cpp" "trv_gatt_probe.cpp" "trv_binding_store.cpp" PRIV_INCLUDE_DIRS "." REQUIRES esp_matter bridge_core nvs_flash app_update console esp_timer openthread esp_wifi bt)
target_compile_options(${COMPONENT_LIB} PRIVATE "-DCHIP_HAVE_CONFIG_H")
