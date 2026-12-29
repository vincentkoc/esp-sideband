#include <string.h>

#include "halfpane_icons.h"

#include "../firmware-c6-csi/main/view.h"

static motion_meter meter;
static csi_view view;
static hp_ui ui;
static hp_panel panel;
static uint32_t memory[512];
static uint8_t strip[128 * 8], frame[128 * 8];

static void flush(void *user, const hp_rect *r, const uint8_t *px, size_t len, int plane) {
  (void)user, (void)len, (void)plane;
  for (int page = 0; page < r->h / 8; page++) memcpy(frame + (r->y / 8 + page) * 128 + r->x, px + page * r->w, (size_t)r->w);
}

int host_open(void) {
  memset(&meter, 0, sizeof meter);
  view_reset(&view);
  panel = hp_panel_oled_128x64();
  panel.flush = flush;
  return hp_init(&ui, &panel, memory, sizeof memory, strip, sizeof strip) && hp_font(&ui, hp_icons, HP_ICONS_SIZE);
}

int host_feed(const uint8_t *mac, int channel, int format, int len, uint32_t at_us, const int8_t *iq) {
  motion_link link = {.channel = (uint8_t)channel, .format = (uint8_t)format, .len = (uint16_t)len};
  memcpy(link.mac, mac, sizeof link.mac);
  motion_result result = motion_feed(&meter, &link, at_us, iq);
  view_packet(&view, &meter, result, at_us);
  return result;
}

void host_tick(uint32_t now_us) { motion_tick(&meter, now_us); }
void host_reset(void) { motion_reset(&meter); }
int host_phase(void) { return meter.phase; }
int host_locked(void) { return meter.link.mac[5]; }
int host_events(void) { return (int)meter.events; }
int host_active(void) { return meter.active; }
int host_percent(void) { return motion_calibrated_percent(&meter); }
float host_score(void) { return meter.score; }
float host_limit(void) { return meter.limit; }

int host_points(void) {
  int seen = 0;
  for (int i = 0; i < SB_COLS; i++) seen += view.csi.history[i] > 0;
  return seen;
}

int host_quiet(uint64_t still_ms) {
  meter.clock_us = meter.moved_us + still_ms * 1000;
  view_refresh(&view, &meter, 11, 0);
  return view.csi.quiet_ms;
}

int host_draw(uint32_t now_us, uint8_t *out) {
  view_refresh(&view, &meter, 11, now_us);
  hp_begin(&ui, now_us / 1000);
  sb_draw_csi(&ui, &view.csi);
  int result = hp_end(&ui);
  memcpy(out, frame, sizeof frame);
  return result;
}
