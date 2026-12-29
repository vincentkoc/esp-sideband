#ifndef SIDEBAND_UI_H
#define SIDEBAND_UI_H

#include "halfpane.h"

enum { SB_COLS = 96, SB_SUBCARRIERS = 32, SB_CHANNELS = 16, SB_STEPS = 128, SB_SWEEPS = 36, SB_TARGETS = 16 };
enum { SB_LINES = 4, SB_DEVICES = 8, SB_LINE = 64, SB_NAME = 24, SB_PEAKS = 3, SB_KINDS = 7, SB_UNKNOWN = INT32_MIN };

typedef enum { SB_ALL, SB_ENERGY, SB_SUBG, SB_CSI, SB_LORA, SB_AIRSEA, SB_PAGES } sb_page;
typedef enum { SB_SEARCHING, SB_CALIBRATING, SB_WATCHING } sb_phase;
typedef enum {
  SB_NOTHING,
  SB_MARK,
  SB_SCAN,
  SB_SWEEP,
  SB_EXPORT,
  SB_THEME,
  SB_COMPARE,
  SB_TUNE,
  SB_PROBE,
  SB_CLEAR
} sb_event;
typedef enum { SB_ABSENT, SB_READY, SB_BUSY } sb_trigger;

typedef struct {
  int32_t base, active, p95;
  int16_t mhz;
  uint8_t number;
  char wifi[8];
} sb_channel;

typedef struct {
  sb_channel channel[SB_CHANNELS];
  int32_t n, at, gain, clipped;
  bool compare, has_active;
} sb_energy;

typedef struct {
  int32_t khz[SB_STEPS], peak[SB_STEPS], median[SB_STEPS];
  uint8_t heat[SB_SWEEPS * SB_STEPS];
  int32_t n, at, sweeps, floor, peaks, strongest[SB_PEAKS];
  bool live;
} sb_subg;

typedef struct {
  sb_phase phase;
  int32_t channel, packets_per_s10, score, limit, events, cadence, calibrated_percent, quiet_ms;
  bool motion;
  int32_t scores, marks;
  int32_t history[SB_COLS], at_ms[SB_COLS];
  bool moving[SB_COLS];
  int32_t mark_ms[SB_TARGETS];
} sb_csi;

typedef struct {
  int32_t khz, spreading, bandwidth, matches, misses, timeouts;
  char rate[8], sync[8], marker[16];
} sb_lora;

typedef struct {
  char name[SB_KINDS][SB_NAME];
  int32_t count[SB_KINDS], n, messages;
} sb_traffic;

typedef struct {
  sb_energy energy;
  sb_subg subg;
  sb_csi csi;
  uint8_t heat[SB_SUBCARRIERS][SB_COLS];
  int32_t cols;
  sb_lora lora;
  sb_traffic air, sea;
  char source[SB_NAME];
  char line[SB_LINES][SB_LINE];
  char device[SB_DEVICES][SB_NAME * 2], status[SB_DEVICES][SB_NAME];
  int32_t lines, devices, page, theme, marks;
  int32_t scan, sweep, tune;
  bool menu, sound, tunable;
  hp_rect graph;
  int32_t graph_n, graph_w;
} sb_console;

uint8_t sb_heat(float change);
void sb_draw_csi(hp_ui *ui, const sb_csi *csi);
sb_event sb_draw_console(hp_ui *ui, sb_console *console);
bool sb_point(sb_console *console, int x, int y);

#endif
