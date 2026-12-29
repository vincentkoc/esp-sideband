#include "screen.h"

#include <string.h>

#include "driver/i2c_master.h"
#include "esp_lcd_panel_io.h"
#include "esp_lcd_panel_ops.h"
#include "esp_lcd_panel_ssd1306.h"
#include "esp_log.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/queue.h"
#include "freertos/task.h"
#include "halfpane_icons.h"
#include "view.h"

enum { SDA = 22, SCL = 23, ADDRESS = 0x3C, WIDTH = 128, HEIGHT = 64, PROBE_MS = 50, FRAME_US = 200000, RETRY_US = 1000000, WAIT_MS = 100 };

static volatile QueueHandle_t packets;
static volatile uint8_t tuned;
static i2c_master_bus_handle_t bus;
static esp_lcd_panel_handle_t oled;
static esp_err_t sent;
static motion_meter meter;
static csi_view view;
static hp_ui ui;
static hp_panel panel;
static uint32_t memory[512];
static uint8_t strip[WIDTH * HEIGHT / 8];

static void flush(void *user, const hp_rect *r, const uint8_t *px, size_t len, int plane) {
  esp_err_t err = esp_lcd_panel_draw_bitmap(oled, r->x, r->y, r->x + r->w, r->y + r->h, px);
  if (err != ESP_OK) sent = err;
}

static bool answers(void) {
  if (i2c_master_probe(bus, ADDRESS, PROBE_MS) == ESP_OK) return true;
  i2c_master_bus_reset(bus);
  return i2c_master_probe(bus, ADDRESS, PROBE_MS) == ESP_OK;
}

static bool set_up(void) { return esp_lcd_panel_init(oled) == ESP_OK && esp_lcd_panel_mirror(oled, false, false) == ESP_OK; }

static bool find_oled(void) {
  static const char *const chatty[] = {"i2c.master", "lcd_panel.io.i2c", "lcd_panel.ssd1306"};
  for (int i = 0; i < 3; i++) esp_log_level_set(chatty[i], ESP_LOG_NONE);
  const i2c_master_bus_config_t bus_config = {
      .i2c_port = -1,
      .sda_io_num = SDA,
      .scl_io_num = SCL,
      .clk_source = I2C_CLK_SRC_DEFAULT,
      .glitch_ignore_cnt = 7,
      .flags.enable_internal_pullup = true,
  };
  if (i2c_new_master_bus(&bus_config, &bus) != ESP_OK) return false;
  if (!answers()) {
    i2c_del_master_bus(bus);
    return false;
  }
  const esp_lcd_panel_io_i2c_config_t io_config = {
      .dev_addr = ADDRESS,
      .scl_speed_hz = 400000,
      .control_phase_bytes = 1,
      .dc_bit_offset = 6,
      .lcd_cmd_bits = 8,
      .lcd_param_bits = 8,
  };
  esp_lcd_panel_ssd1306_config_t height = {.height = HEIGHT};
  const esp_lcd_panel_dev_config_t oled_config = {.reset_gpio_num = -1, .bits_per_pixel = 1, .vendor_config = &height};
  esp_lcd_panel_io_handle_t io;
  return esp_lcd_new_panel_io_i2c(bus, &io_config, &io) == ESP_OK &&
         esp_lcd_new_panel_ssd1306(io, &oled_config, &oled) == ESP_OK && set_up();
}

static void draw(uint32_t now_us, uint8_t channel) {
  view_refresh(&view, &meter, channel, now_us);
  hp_begin(&ui, (uint32_t)(esp_timer_get_time() / 1000));
  sb_draw_csi(&ui, &view.csi);
  hp_end(&ui);
}

static void start(uint32_t now_us, uint8_t channel) {
  sent = ESP_OK;
  hp_invalidate(&ui);
  draw(now_us, channel);
  if (sent == ESP_OK) sent = esp_lcd_panel_disp_on_off(oled, true);
}

static void take(const csi_item_t *item) {
  motion_link link = {.channel = item->channel, .format = item->fmt, .len = item->len};
  memcpy(link.mac, item->mac, sizeof link.mac);
  view_packet(&view, &meter, motion_feed(&meter, &link, item->timestamp, item->buf), item->timestamp);
}

static void screen_task(void *arg) {
  static csi_item_t item;
  uint8_t channel = tuned;
  uint32_t drawn_us = 0;
  start((uint32_t)esp_timer_get_time(), channel);
  while (true) {
    bool got = xQueueReceive(packets, &item, pdMS_TO_TICKS(WAIT_MS)) == pdTRUE;
    if (channel != tuned) {
      channel = tuned;
      motion_reset(&meter);
    }
    if (got && item.channel == channel) take(&item);
    uint32_t now_us = (uint32_t)esp_timer_get_time();
    motion_tick(&meter, now_us);
    if (now_us - drawn_us < (sent == ESP_OK ? FRAME_US : RETRY_US)) continue;
    drawn_us = now_us;
    if (sent == ESP_OK)
      draw(now_us, channel);
    else if (answers() && set_up())
      start(now_us, channel);
  }
}

bool screen_start(uint8_t channel) {
  if (!find_oled()) return false;
  tuned = channel;
  panel = hp_panel_oled_128x64();
  panel.flush = flush;
  if (!hp_init(&ui, &panel, memory, sizeof memory, strip, sizeof strip) || !hp_font(&ui, hp_icons, HP_ICONS_SIZE)) return false;
  QueueHandle_t made = xQueueCreate(8, sizeof(csi_item_t));
  if (!made) return false;
  packets = made;
  if (xTaskCreate(screen_task, "screen", 8192, NULL, 3, NULL) == pdPASS) return true;
  packets = NULL;
  vQueueDelete(made);
  return false;
}

void screen_tuned(uint8_t channel) { tuned = channel; }

void screen_packet(const csi_item_t *item) {
  QueueHandle_t to = packets;
  if (to) xQueueSend(to, item, 0);
}
