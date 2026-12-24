idf_component_register(
  SRCS "main.cpp" "../../common/app.cpp" "../../common/sensors.cpp"
  INCLUDE_DIRS "../../common"
  REQUIRES driver esp_adc esp_driver_gpio esp_driver_i2c esp_driver_uart esp_wifi nvs_flash esp_netif esp_event mqtt mbedtls esp_timer)
target_compile_options(${COMPONENT_LIB} PRIVATE -Wall -Wextra -Werror -Wno-missing-field-initializers)
if(EMULATION)  # test build only: Espressif's QEMU does not model the ADC
  target_compile_definitions(${COMPONENT_LIB} PRIVATE BOARD_EMULATED=1)
endif()
