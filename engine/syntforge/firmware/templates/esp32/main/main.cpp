// SPDX-License-Identifier: MIT-0
// ESP32-C3 platform layer: sample, publish over MQTT, sleep.
//
// No credentials are compiled in. Set them once over the serial console (115200 baud):
//   ssid <name> | pass <secret> | mqtt <uri> | show | restart
// They are kept in NVS. Use an mqtts:// address to have the broker's certificate checked.
#include <atomic>
#include <cstdio>
#include <cstring>

#include "app.h"
#include "driver/gpio.h"
#include "driver/i2c_master.h"
#include "driver/uart.h"
#include "esp_adc/adc_cali.h"
#include "esp_adc/adc_cali_scheme.h"
#include "esp_adc/adc_oneshot.h"
#include "esp_crt_bundle.h"
#include "esp_event.h"
#include "esp_log.h"
#include "esp_mac.h"
#include "esp_netif.h"
#include "esp_sleep.h"
#include "esp_timer.h"
#include "esp_wifi.h"
#include "freertos/FreeRTOS.h"
#include "freertos/event_groups.h"
#include "freertos/task.h"
#include "mqtt_client.h"
#include "nvs_flash.h"

namespace {

constexpr char kTag[] = "app";
constexpr EventBits_t kWifiUp = BIT0, kMqttUp = BIT1, kPublished = BIT2;
constexpr uint32_t kNetworkTimeoutMs = 15000;
constexpr uint16_t kRadioCutoffMv = 3500, kEmptyMv = 3200;  // below these: no radio, then hourly sleep only

EventGroupHandle_t events;
esp_mqtt_client_handle_t mqtt = nullptr;
char topic[48];
std::atomic<App*> app_for_commands{nullptr};

class EspI2c final : public I2cBus {
 public:
  void begin() {
#if BOARD_HAS_I2C
    i2c_master_bus_config_t config = {};
    config.i2c_port = I2C_NUM_0;
    config.sda_io_num = static_cast<gpio_num_t>(BOARD_PIN_SDA);
    config.scl_io_num = static_cast<gpio_num_t>(BOARD_PIN_SCL);
    config.clk_source = I2C_CLK_SRC_DEFAULT;
    config.glitch_ignore_cnt = 7;
    ESP_ERROR_CHECK(i2c_new_master_bus(&config, &bus_));
#endif
  }
  bool write(uint8_t address, const uint8_t* data, size_t length) override {
    i2c_master_dev_handle_t d = device(address);
    return d != nullptr && i2c_master_transmit(d, data, length, kTimeoutMs) == ESP_OK;
  }
  bool read(uint8_t address, const uint8_t* out, size_t out_length, uint8_t* in, size_t in_length) override {
    i2c_master_dev_handle_t d = device(address);
    if (d == nullptr) return false;
    if (out_length == 0) return i2c_master_receive(d, in, in_length, kTimeoutMs) == ESP_OK;
    return i2c_master_transmit_receive(d, out, out_length, in, in_length, kTimeoutMs) == ESP_OK;
  }
  void delay_ms(uint16_t ms) override { vTaskDelay(pdMS_TO_TICKS(ms) + 1); }

 private:
  static constexpr int kTimeoutMs = 50;
  struct Slot {
    uint8_t address;
    i2c_master_dev_handle_t handle;
  };
  i2c_master_dev_handle_t device(uint8_t address) {
    for (auto& s : slots_) {
      if (s.handle != nullptr && s.address == address) return s.handle;
      if (s.handle == nullptr && bus_ != nullptr) {
        i2c_device_config_t config = {};
        config.device_address = address;
        config.scl_speed_hz = 400000;
        if (i2c_master_bus_add_device(bus_, &config, &s.handle) != ESP_OK) return nullptr;
        s.address = address;
        return s.handle;
      }
    }
    return nullptr;
  }
  i2c_master_bus_handle_t bus_ = nullptr;
  Slot slots_[6] = {};
};

class Hardware final : public Platform {
 public:
  uint16_t analog_millivolts(uint8_t channel) override {
#ifdef BOARD_EMULATED
    (void)channel;
    return 1900;
#else
    adc_oneshot_unit_handle_t unit = nullptr;
    adc_oneshot_unit_init_cfg_t unit_config = {};
    unit_config.unit_id = ADC_UNIT_1;
    if (adc_oneshot_new_unit(&unit_config, &unit) != ESP_OK) return 0;
    const auto ch = static_cast<adc_channel_t>(channel);
    adc_oneshot_chan_cfg_t config = {};
    config.atten = ADC_ATTEN_DB_12;
    config.bitwidth = ADC_BITWIDTH_DEFAULT;
    adc_cali_handle_t cal = nullptr;
    adc_cali_curve_fitting_config_t cal_config = {};
    cal_config.unit_id = ADC_UNIT_1;
    cal_config.chan = ch;
    cal_config.atten = config.atten;
    cal_config.bitwidth = config.bitwidth;
    int sum = 0, count = 0;
    if (adc_oneshot_config_channel(unit, ch, &config) == ESP_OK && adc_cali_create_scheme_curve_fitting(&cal_config, &cal) == ESP_OK) {
      for (int i = 0; i < 16; i++) {
        int mv = 0;
        if (adc_oneshot_get_calibrated_result(unit, cal, ch, &mv) == ESP_OK) sum += mv, count++;
      }
      adc_cali_delete_scheme_curve_fitting(cal);
    }
    adc_oneshot_del_unit(unit);
    return static_cast<uint16_t>(count ? sum / count : 0);
#endif
  }
  void set_output(uint8_t index, bool on) override {
#if BOARD_OUTPUT_COUNT > 0
    const auto pin = static_cast<gpio_num_t>(board::kOutputs[index].pin);
    gpio_set_level(pin, on);
    gpio_set_direction(pin, GPIO_MODE_OUTPUT);
    gpio_set_level(pin, on);
#else
    (void)index, (void)on;
#endif
  }
};

struct Settings {
  char ssid[33] = "", password[65] = "", broker[129] = "";

  void load() {
    nvs_handle_t h;
    if (nvs_open("net", NVS_READONLY, &h) != ESP_OK) return;
    get(h, "ssid", ssid, sizeof ssid);
    get(h, "pass", password, sizeof password);
    get(h, "mqtt", broker, sizeof broker);
    nvs_close(h);
  }
  static bool store(const char* key, const char* value) {
    nvs_handle_t h;
    if (nvs_open("net", NVS_READWRITE, &h) != ESP_OK) return false;
    const bool ok = nvs_set_str(h, key, value) == ESP_OK && nvs_commit(h) == ESP_OK;
    nvs_close(h);
    return ok;
  }

 private:
  static void get(nvs_handle_t h, const char* key, char* out, size_t size) {
    if (nvs_get_str(h, key, out, &size) != ESP_OK) out[0] = 0;
  }
} settings;

void led(bool on) {
#if BOARD_HAS_STATUS_LED
  const auto pin = static_cast<gpio_num_t>(BOARD_PIN_LED_N);
  gpio_set_level(pin, !on);
  gpio_set_direction(pin, GPIO_MODE_OUTPUT);
#else
  (void)on;
#endif
}

#if BOARD_USE_WIFI
void on_event(void*, esp_event_base_t base, int32_t id, void*) {
  if (base == WIFI_EVENT && id == WIFI_EVENT_STA_START) esp_wifi_connect();
  if (base == WIFI_EVENT && id == WIFI_EVENT_STA_DISCONNECTED) {
    xEventGroupClearBits(events, kWifiUp);
    esp_wifi_connect();
  }
  if (base == IP_EVENT && id == IP_EVENT_STA_GOT_IP) xEventGroupSetBits(events, kWifiUp);
}

void on_mqtt(void*, esp_event_base_t, int32_t id, void* data) {
  auto* e = static_cast<esp_mqtt_event_handle_t>(data);
  if (id == MQTT_EVENT_CONNECTED) {
    char commands[sizeof topic + 8];
    snprintf(commands, sizeof commands, "%s/set", topic);
    esp_mqtt_client_subscribe(mqtt, commands, 1);
    xEventGroupSetBits(events, kMqttUp);
  } else if (id == MQTT_EVENT_DISCONNECTED) {
    xEventGroupClearBits(events, kMqttUp);
  } else if (id == MQTT_EVENT_PUBLISHED) {
    xEventGroupSetBits(events, kPublished);
  } else if (id == MQTT_EVENT_DATA) {
    char text[24];
    App* app = app_for_commands;
    if (app != nullptr && e->data_len > 0 && static_cast<size_t>(e->data_len) < sizeof text && e->current_data_offset == 0) {
      memcpy(text, e->data, static_cast<size_t>(e->data_len));
      text[e->data_len] = 0;
      if (!app->command(text)) ESP_LOGW(kTag, "ignored command");
    }
  }
}

bool network_begin() {
  if (settings.ssid[0] == 0 || settings.broker[0] == 0) return false;
  ESP_ERROR_CHECK(esp_netif_init());
  esp_netif_create_default_wifi_sta();
  wifi_init_config_t init = WIFI_INIT_CONFIG_DEFAULT();
  ESP_ERROR_CHECK(esp_wifi_init(&init));
  ESP_ERROR_CHECK(esp_event_handler_register(WIFI_EVENT, ESP_EVENT_ANY_ID, on_event, nullptr));
  ESP_ERROR_CHECK(esp_event_handler_register(IP_EVENT, IP_EVENT_STA_GOT_IP, on_event, nullptr));
  wifi_config_t config = {};
  strlcpy(reinterpret_cast<char*>(config.sta.ssid), settings.ssid, sizeof config.sta.ssid);
  strlcpy(reinterpret_cast<char*>(config.sta.password), settings.password, sizeof config.sta.password);
  config.sta.threshold.authmode = settings.password[0] ? WIFI_AUTH_WPA2_PSK : WIFI_AUTH_OPEN;
  ESP_ERROR_CHECK(esp_wifi_set_mode(WIFI_MODE_STA));
  ESP_ERROR_CHECK(esp_wifi_set_config(WIFI_IF_STA, &config));
  ESP_ERROR_CHECK(esp_wifi_start());
  if (!(xEventGroupWaitBits(events, kWifiUp, pdFALSE, pdTRUE, pdMS_TO_TICKS(kNetworkTimeoutMs)) & kWifiUp)) return false;
  esp_mqtt_client_config_t client = {};
  client.broker.address.uri = settings.broker;
  client.broker.verification.crt_bundle_attach = esp_crt_bundle_attach;
  mqtt = esp_mqtt_client_init(&client);
  if (mqtt == nullptr) return false;
  esp_mqtt_client_register_event(mqtt, MQTT_EVENT_ANY, on_mqtt, nullptr);
  return esp_mqtt_client_start(mqtt) == ESP_OK;
}

void publish(const char* text) {
  if (mqtt == nullptr) return;
  if (!(xEventGroupWaitBits(events, kMqttUp, pdFALSE, pdTRUE, pdMS_TO_TICKS(kNetworkTimeoutMs)) & kMqttUp)) return;
  xEventGroupClearBits(events, kPublished);
  if (esp_mqtt_client_publish(mqtt, topic, text, 0, 1, 0) >= 0)
    xEventGroupWaitBits(events, kPublished, pdFALSE, pdTRUE, pdMS_TO_TICKS(5000));
}
#endif

void handle_line(char* line, App& app) {
  char* value = strchr(line, ' ');
  if (value != nullptr) *value++ = 0;
  bool ok = false;
  if (value != nullptr && strcmp(line, "ssid") == 0) ok = strlen(value) < sizeof settings.ssid && Settings::store("ssid", value);
  else if (value != nullptr && strcmp(line, "pass") == 0) ok = strlen(value) < sizeof settings.password && Settings::store("pass", value);
  else if (value != nullptr && strcmp(line, "mqtt") == 0) ok = strlen(value) < sizeof settings.broker && Settings::store("mqtt", value);
  else if (strcmp(line, "show") == 0) {
    settings.load();
    printf("ssid=%s mqtt=%s topic=%s\n", settings.ssid, settings.broker, topic);  // the password is never echoed
    ok = true;
  } else if (strcmp(line, "restart") == 0) esp_restart();
  else ok = app.command(line);
  printf(ok ? "{\"ok\":true}\n" : "{\"ok\":false}\n");
}

// Reads the console for up to `ms`. Returns early once a command has been handled.
void console(App& app, uint32_t ms) {
  static char line[160];
  static size_t length = 0;
  const int64_t end = esp_timer_get_time() + static_cast<int64_t>(ms) * 1000;
  while (esp_timer_get_time() < end) {
    char c;
    if (uart_read_bytes(UART_NUM_0, &c, 1, pdMS_TO_TICKS(100)) != 1) continue;
    if (c == '\r' || c == '\n') {
      if (length == 0) continue;
      line[length] = 0;
      length = 0;
      handle_line(line, app);
    } else if (length + 1 < sizeof line) {
      line[length++] = c;
    }
  }
}

[[noreturn]] void deep_sleep(uint32_t seconds) {
  esp_sleep_enable_timer_wakeup(static_cast<uint64_t>(seconds) * 1000000ULL);
#if BOARD_HAS_LIS3DH
  esp_deep_sleep_enable_gpio_wakeup(BIT(BOARD_PIN_MOTION_INT), ESP_GPIO_WAKEUP_GPIO_HIGH);
#endif
#if BOARD_HAS_BUTTON
  esp_deep_sleep_enable_gpio_wakeup(BIT(BOARD_PIN_BUTTON_N), ESP_GPIO_WAKEUP_GPIO_LOW);
#endif
  esp_deep_sleep_start();
}

}  // namespace

extern "C" void app_main() {
  const bool cold = esp_sleep_get_wakeup_cause() == ESP_SLEEP_WAKEUP_UNDEFINED;
  esp_err_t nvs = nvs_flash_init();
  if (nvs == ESP_ERR_NVS_NO_FREE_PAGES || nvs == ESP_ERR_NVS_NEW_VERSION_FOUND) {
    ESP_ERROR_CHECK(nvs_flash_erase());
    nvs = nvs_flash_init();
  }
  ESP_ERROR_CHECK(nvs);
  ESP_ERROR_CHECK(esp_event_loop_create_default());
  ESP_ERROR_CHECK(uart_driver_install(UART_NUM_0, 512, 0, 0, nullptr, 0));
  events = xEventGroupCreate();
  settings.load();
  uint8_t mac[6] = {};
  esp_read_mac(mac, ESP_MAC_WIFI_STA);
  snprintf(topic, sizeof topic, "%s/%02x%02x%02x", BOARD_SLUG, mac[3], mac[4], mac[5]);
  printf("{\"device\":\"%s\",\"firmware\":\"%s\"}\n", BOARD_NAME, BOARD_FIRMWARE_VERSION);

  static EspI2c bus;
  static Hardware hardware;
  static App app(bus, hardware);
  static char report[BOARD_REPORT_BYTES];
  bus.begin();
  app.begin(cold);
  app_for_commands = &app;

  bool online = false;
  bool tried_network = false;
  for (;;) {
    led(true);
    const size_t length = app.sample(report, sizeof report);
    led(false);
    if (length) printf("%s\n", report);
    const uint16_t battery = app.battery_millivolts();
    const bool low = BOARD_BATTERY_POWERED && battery < kRadioCutoffMv;
#if BOARD_USE_WIFI
    if (length && !low) {
      if (!tried_network) online = network_begin();
      tried_network = settings.ssid[0] != 0;
      if (online) publish(report);
      else ESP_LOGW(kTag, "offline: %s", settings.ssid[0] ? "network not reached" : "no network configured");
    }
#endif
    (void)online, (void)tried_network;
    if (BOARD_BATTERY_POWERED && !app.any_output_on()) {
      if (cold) console(app, 20000);  // time to type settings after power-up
      if (!app.any_output_on()) deep_sleep(battery < kEmptyMv ? 3600 : BOARD_SAMPLE_INTERVAL_S);
    }
    console(app, BOARD_SAMPLE_INTERVAL_S * 1000UL);
  }
}
