#include "halfpane_icons.h"
#include "halfpane_smooth.h"
#include "sideband_ui.h"

enum { MEMORY = 16384, STRIP = 131072, SPOKEN = 2048, SCRATCH = 256, THEMES = 5 };

#define EXPORT(name) __attribute__((export_name(#name)))
#define COLOR(rgb) HP_RGB((rgb) >> 16, (rgb) >> 8 & 255, (rgb) & 255)

static const uint16_t themes[THEMES][HP_INKS] = {
    {COLOR(0x000000), COLOR(0xffffff), COLOR(0xa2b0a8), COLOR(0x16201b), COLOR(0x6b9983), COLOR(0x3dff8b), COLOR(0xff7a00), COLOR(0xe6f5ec)},
    {COLOR(0x000000), COLOR(0xffc436), COLOR(0xc98a18), COLOR(0x1f1402), COLOR(0xa86e0c), COLOR(0xffd966), COLOR(0xff5500), COLOR(0xffe9ad)},
    {COLOR(0x000000), COLOR(0xff8c1a), COLOR(0xc86710), COLOR(0x1f0f02), COLOR(0xb85a09), COLOR(0xff8c1a), COLOR(0xffe135), COLOR(0xffb469)},
    {COLOR(0xd4e4a8), COLOR(0x0b2b0b), COLOR(0x2b542b), COLOR(0xa8c426), COLOR(0x2b542b), COLOR(0x1f471f), COLOR(0x0b2b0b), COLOR(0x0b2b0b)},
    {COLOR(0xf5f2e9), COLOR(0x111110), COLOR(0x545047), COLOR(0xe5dfd0), COLOR(0x635e52), COLOR(0x156b43), COLOR(0xc23a10), COLOR(0x111110)},
};

static hp_ui ui;
static hp_panel panel;
static sb_console console;
static uint32_t memory[MEMORY / 4];
static uint8_t strip[STRIP];
static uint32_t colors[STRIP / 2];
static char spoken[SPOKEN], selected[96], scratch[SCRATCH];
static size_t spoken_n;

__attribute__((import_module("env"), import_name("flush"))) void js_flush(int x, int y, int w, int h, const uint32_t *px);

void *memset(void *to, int byte, size_t n) {
  for (uint8_t *p = to; n--;) *p++ = (uint8_t)byte;
  return to;
}

void *memcpy(void *restrict to, const void *restrict from, size_t n) {
  const uint8_t *q = from;
  for (uint8_t *p = to; n--;) *p++ = *q++;
  return to;
}

static void flush(void *user, const hp_rect *r, const uint8_t *px, size_t len, int plane) {
  (void)user;
  (void)plane;
  for (size_t i = 0; i < len / 2; i++) {
    uint32_t c = (uint32_t)px[2 * i] << 8 | px[2 * i + 1], red = c >> 11, green = c >> 5 & 63, blue = c & 31;
    colors[i] = 0xFF000000u | (blue * 527 + 23) >> 6 << 16 | (green * 259 + 33) >> 6 << 8 | (red * 527 + 23) >> 6;
  }
  js_flush(r->x, r->y, r->w, r->h, colors);
}

static void tell(void *user, const hp_about *about) {
  (void)user;
  size_t room = SPOKEN - spoken_n;
  if (room > 96) {
    size_t said = hp_say(about, spoken + spoken_n, room - 2);
    spoken_n += said;
    if (said) spoken[spoken_n++] = '\n';
    spoken[spoken_n] = 0;
  }
  if (about->selected) hp_say(about, selected, sizeof selected);
}

static void copy(char *to, size_t size) {
  size_t i = 0;
  for (; i + 1 < size && scratch[i]; i++) to[i] = scratch[i];
  to[i] = 0;
}

static int row(int i, int n) { return i < 0 ? 0 : i >= n ? n - 1 : i; }

EXPORT(open) int open_screen(int w, int h, int zoom, int theme) {
  panel = hp_panel_web(w, h, zoom);
  panel.format = HP_FMT_565;
  panel.palette = themes[row(theme, THEMES)];
  panel.flush = flush;
  panel.tell = tell;
  console.theme = row(theme, THEMES);
  return hp_init(&ui, &panel, memory, sizeof memory, strip, sizeof strip) && hp_font(&ui, hp_icons, HP_ICONS_SIZE) &&
         hp_font(&ui, hp_smooth, HP_SMOOTH_SIZE);
}

EXPORT(background) uint32_t background(int theme) { return themes[row(theme, THEMES)][HP_PAPER]; }

EXPORT(frame) int frame(uint32_t now) {
  spoken_n = 0;
  spoken[0] = selected[0] = 0;
  hp_begin(&ui, now);
  sb_event event = sb_draw_console(&ui, &console);
  int result = hp_end(&ui);
  return result >= HP_ERR_MEMORY ? -result : (int)event;
}

EXPORT(wake) uint32_t wake(void) { return hp_wake_ms(&ui); }
EXPORT(used) uint32_t used(void) { return (uint32_t)hp_used(&ui); }
EXPORT(all_said) const char *all_said(void) { return spoken; }
EXPORT(selected_said) const char *selected_said(void) { return selected; }
EXPORT(text) char *text_buffer(void) { return scratch; }
EXPORT(key) void key(int k) { hp_key(&ui, k); }
EXPORT(editing) int editing(void) { return ui.edit != 0; }
EXPORT(touch) void touch(int x, int y, int down) {
  if (down) sb_point(&console, x / panel.zoom, y / panel.zoom);
  hp_touch(&ui, x, y, down != 0);
}

EXPORT(page) int page(void) { return console.page; }
EXPORT(tune) int tune(void) { return console.tune; }
EXPORT(theme) int theme(void) { return console.theme; }
EXPORT(sound) int sound(void) { return console.sound; }
EXPORT(menu) int menu(void) { return console.menu; }
EXPORT(set_page) void set_page(int p) { console.page = row(p, SB_PAGES); }
EXPORT(set_sound) void set_sound(int on) { console.sound = on != 0; }
EXPORT(set_menu) void set_menu(int on) { console.menu = on != 0; }
EXPORT(set_compare) void set_compare(int on) { console.energy.compare = on != 0; }
EXPORT(compare) int compare(void) { return console.energy.compare; }

EXPORT(move_cursor) int move_cursor(int by) {
  int32_t *at = console.page == SB_ENERGY ? &console.energy.at : console.page == SB_SUBG ? &console.subg.at : NULL;
  int32_t n = console.page == SB_ENERGY ? console.energy.n : console.page == SB_SUBG ? console.subg.n : 0;
  if (!at || !n) return 0;
  *at = row(*at + by, n);
  return 1;
}

EXPORT(set_header) void set_header(int scan, int sweep, int marks, int tunable) {
  copy(console.source, sizeof console.source);
  console.scan = scan;
  console.sweep = sweep;
  console.marks = marks;
  console.tunable = tunable != 0;
}

EXPORT(set_line) void set_line(int i, int n) {
  console.lines = row(n, SB_LINES + 1);
  if (n) copy(console.line[row(i, SB_LINES)], SB_LINE);
}

EXPORT(set_device) void set_device(int i, int n) {
  console.devices = row(n, SB_DEVICES + 1);
  if (n) copy(console.device[row(i, SB_DEVICES)], sizeof console.device[0]);
}
EXPORT(set_device_status) void set_device_status(int i) { copy(console.status[row(i, SB_DEVICES)], SB_NAME); }

EXPORT(set_energy) void set_energy(int n, int gain, int clipped, int has_active, int at) {
  sb_energy *e = &console.energy;
  if (row(n, SB_CHANNELS + 1) != e->n) e->at = at;
  e->n = row(n, SB_CHANNELS + 1);
  e->gain = gain;
  e->clipped = clipped;
  e->has_active = has_active != 0;
}
EXPORT(set_channel) void set_channel(int i, int id, int mhz, int base, int active, int p95) {
  sb_channel *c = &console.energy.channel[row(i, SB_CHANNELS)];
  c->number = (uint8_t)id;
  c->mhz = (int16_t)mhz;
  c->base = base;
  c->active = active;
  c->p95 = p95;
  copy(c->wifi, sizeof c->wifi);
}

EXPORT(set_subg) void set_subg(int n, int floor, int live, int sweeps, int at) {
  sb_subg *g = &console.subg;
  int before = g->n;
  g->n = row(n, SB_STEPS + 1);
  g->floor = floor;
  g->live = live != 0;
  g->sweeps = row(sweeps, SB_SWEEPS + 1);
  if (g->n != before) g->at = at;
}
EXPORT(set_peaks) void set_peaks(int n) { console.subg.peaks = row(n, SB_PEAKS + 1); }
EXPORT(set_peak) void set_peak(int i, int at) { console.subg.strongest[row(i, SB_PEAKS)] = row(at, SB_STEPS); }
EXPORT(set_step) void set_step(int i, int khz, int peak, int median) {
  i = row(i, SB_STEPS);
  console.subg.khz[i] = khz;
  console.subg.peak[i] = peak;
  console.subg.median[i] = median;
}
EXPORT(set_sweep) void set_sweep(int sweep, int i, float above_floor) {
  float level = above_floor * (255.0f / 20.0f);
  if (i < 0 || i >= console.subg.n) return;
  console.subg.heat[row(sweep, SB_SWEEPS) * console.subg.n + i] = level >= 255.0f ? 255 : level > 0.0f ? (uint8_t)level : 0;
}

EXPORT(set_csi) void set_csi(int phase, int channel, int rate10, int score, int limit, int events, int cadence, int motion,
                             int calibrated, int quiet_ms) {
  sb_csi *c = &console.csi;
  if (channel != c->channel) console.tune = channel;
  c->phase = (sb_phase)row(phase, SB_WATCHING + 1);
  c->channel = channel;
  c->packets_per_s10 = rate10;
  c->score = score;
  c->limit = limit;
  c->events = events;
  c->cadence = cadence;
  c->motion = motion != 0;
  c->calibrated_percent = calibrated;
  c->quiet_ms = quiet_ms;
}
EXPORT(set_csi_counts) void set_csi_counts(int cols, int scores, int marks) {
  sb_csi *c = &console.csi;
  if (cols != console.cols) memset(console.heat, 0, sizeof console.heat);
  console.cols = row(cols, SB_COLS + 1);
  c->scores = row(scores, SB_COLS + 1);
  c->marks = row(marks, SB_TARGETS + 1);
}
EXPORT(set_cell) void set_cell(int col, int subcarrier, float change) {
  console.heat[row(subcarrier, SB_SUBCARRIERS)][row(SB_COLS - console.cols + col, SB_COLS)] = sb_heat(change);
}
EXPORT(set_score) void set_score(int i, int ms, int score, int moving) {
  i = row(i, SB_COLS);
  console.csi.at_ms[i] = ms;
  console.csi.history[i] = score;
  console.csi.moving[i] = moving != 0;
}
EXPORT(set_mark) void set_mark(int i, int ms) { console.csi.mark_ms[row(i, SB_TARGETS)] = ms; }

EXPORT(set_lora) void set_lora(int khz, int spreading, int bandwidth, int matches, int misses, int timeouts) {
  sb_lora *l = &console.lora;
  l->khz = khz;
  l->spreading = spreading;
  l->bandwidth = bandwidth;
  l->matches = matches;
  l->misses = misses;
  l->timeouts = timeouts;
}
EXPORT(set_lora_text) void set_lora_text(int which) {
  sb_lora *l = &console.lora;
  if (which == 0) copy(l->rate, sizeof l->rate);
  if (which == 1) copy(l->sync, sizeof l->sync);
  if (which == 2) copy(l->marker, sizeof l->marker);
}

EXPORT(set_traffic) void set_traffic(int sea, int n, int messages) {
  sb_traffic *t = sea ? &console.sea : &console.air;
  t->n = row(n, SB_KINDS + 1);
  t->messages = messages;
}
EXPORT(set_kind) void set_kind(int sea, int i, int count) {
  sb_traffic *t = sea ? &console.sea : &console.air;
  i = row(i, SB_KINDS);
  t->count[i] = count;
  copy(t->name[i], SB_NAME);
}
