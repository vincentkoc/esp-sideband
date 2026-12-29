#include "sideband_ui.h"

#include "halfpane_icons.h"

typedef struct {
  char at[20];
} text;

static const char *const band_names[SB_BANDS] = {"2.4G", "SUB-G", "CSI", "LORA", "AIR-SEA"};
static const char *const theme_names[] = {"OLED", "AMBER", "FLIPPER", "DMG", "PAPER"};
enum { THEMES = sizeof theme_names / sizeof *theme_names };

static int32_t largest(int32_t a, int32_t b) { return a > b ? a : b; }
static int32_t least(int32_t a, int32_t b) { return a < b ? a : b; }

static const char *number(text *out, int32_t value, int decimals, const char *unit) {
  char digits[12];
  int n = 0, to = 0;
  if (value == SB_UNKNOWN) return "--";
  uint32_t left = value < 0 ? 0u - (uint32_t)value : (uint32_t)value;
  do {
    digits[n++] = (char)('0' + left % 10);
    left /= 10;
    if (n == decimals) digits[n++] = '.';
  } while (left || n <= decimals + (decimals > 0));
  if (value < 0) out->at[to++] = '-';
  while (n) out->at[to++] = digits[--n];
  for (; unit && *unit && to < (int)sizeof out->at - 1; unit++) out->at[to++] = *unit;
  out->at[to] = 0;
  return out->at;
}

static int32_t csi_khz(int32_t channel) {
  return channel == 14 ? 2484000 : channel ? 2407000 + channel * 5000 : 0;
}

uint8_t sb_heat(float change) {
  float level = change * (255.0f / 0.075f);
  return level >= 255.0f ? 255 : level > 0.0f ? (uint8_t)level : 0;
}

static const char *csi_state(const sb_csi *c) {
  if (c->phase == SB_SEARCHING) return "NO SIGNAL";
  if (c->phase == SB_CALIBRATING) return "HOLD STILL";
  return c->motion ? "MOTION" : "QUIET";
}

static hp_opt csi_ink(const sb_csi *c) {
  hp_opt o = {0};
  o.ink = c->phase == SB_WATCHING && c->motion ? HP_C : HP_INK;
  return o;
}

static void movement(hp_ui *ui, const char *label, const sb_csi *c) {
  hp_opt o = csi_ink(c);
  int32_t level[SB_COLS], limit = largest(c->limit, 1);
  for (int i = 0; i < c->scores; i++) {
    int32_t score = largest(c->history[i], 0);
    level[i] = score <= limit ? score * 500 / limit : 1000 - 500 * limit / score;
  }
  hp_curve(ui, label, level, c->scores, 0, 1000, &o);
}

static void subcarriers(hp_ui *ui, const char *label, const sb_csi *c) {
  hp_opt o = {0};
  o.ink = HP_A;
  hp_waterfall(ui, label, c->heat[0], SB_COLS, SB_SUBCARRIERS, SB_SUBCARRIERS - 1, &o);
}

static void happened(hp_ui *ui, const sb_csi *c) {
  static const char *const lanes[] = {"MOTION, S", "MARKS"};
  hp_event events[SB_COLS + SB_TARGETS];
  hp_opt o = {0};
  int n = 0;
  int32_t end = c->scores ? c->at_ms[c->scores - 1] : 0;
  int32_t from = c->scores ? (c->at_ms[0] - end) / 100 : -10;
  for (int i = 0; i < c->scores; i++)
    if (c->moving[i]) events[n++] = (hp_event){(c->at_ms[i] - end) / 100, 0, HP_MARK_SQUARE, HP_C};
  for (int i = 0; i < c->marks && i < SB_TARGETS; i++)
    events[n++] = (hp_event){(c->mark_ms[i] - end) / 100, 1, HP_MARK_DIAMOND, HP_INK};
  o.decimals = 1;
  hp_timeline(ui, lanes, 2, events, n, from, 0, 1, &o);
}

static void calibration(hp_ui *ui, const sb_csi *c) {
  hp_opt o = {0};
  o.unit = "%";
  hp_meter(ui, "LEARNING THE ROOM", c->calibrated_percent, 0, 100, &o);
}

void sb_draw_csi(hp_ui *ui, const sb_csi *c) {
  hp_rect r = hp_peek(ui);
  hp_opt ink = csi_ink(c);
  text ch, rate;
  const char *badges[] = {number(&rate, c->packets_per_s10 / 10, 0, "/S"), HP_ICON_SIGNAL};
  char title[16] = "CSI CH ";
  const char *digits = number(&ch, c->channel, 0, NULL);
  for (int i = 0; digits[i] && i < 4; i++) title[7 + i] = digits[i];
  if (r.h < 56) {
    hp_rows(ui, 2, NULL);
    hp_title(ui, csi_state(c), &ink);
    movement(ui, NULL, c);
    hp_done(ui);
    return;
  }
  static const int16_t split[4] = {-8, 4, 3, -8};
  hp_rows(ui, 4, split);
  hp_status(ui, title, badges, 2, NULL);
  subcarriers(ui, NULL, c);
  if (c->phase == SB_WATCHING)
    movement(ui, NULL, c);
  else
    calibration(ui, c);
  text events;
  const char *state[] = {csi_state(c)};
  hp_status(ui, number(&events, c->events, 0, c->events == 1 ? " EVENT" : " EVENTS"), state, 1, &ink);
  hp_done(ui);
}

static void frequency(hp_ui *ui, int32_t khz) {
  hp_opt o = {0};
  o.unit = "MHZ";
  o.decimals = 3;
  hp_value(ui, NULL, khz, &o);
}

static void pointable(hp_ui *ui, sb_console *s, int32_t n, int32_t widest) {
  s->graph = hp_peek(ui);
  s->graph_n = n;
  s->graph_w = least(s->graph.w, n * widest);
}

bool sb_point(sb_console *s, int x, int y) {
  hp_rect r = s->graph;
  int32_t *at = s->band == SB_ENERGY ? &s->energy.at : &s->subg.at;
  int32_t from = r.x + (r.w - s->graph_w) / 2;
  if (s->menu || !s->graph_n || x < from || x >= from + s->graph_w || y < r.y || y >= r.y + r.h) return false;
  *at = (x - from) * s->graph_n / s->graph_w;
  return true;
}

static void csi_page(hp_ui *ui, sb_console *s, bool wide) {
  const sb_csi *c = &s->csi;
  static const int16_t across[2] = {1, -132}, down[3] = {5, 4, -31}, side[3] = {-26, -30, 1};
  static const char *const names[] = {"PACKETS/S", "LIMIT", "SCORE", "EVENTS", "CADENCE HZ", "MARKS"};
  if (!wide) {
    static const int16_t small[2] = {4, 5};
    hp_rows(ui, 2, small);
    subcarriers(ui, NULL, c);
    if (c->phase == SB_WATCHING)
      movement(ui, NULL, c);
    else
      calibration(ui, c);
    hp_done(ui);
    return;
  }
  hp_opt ink = csi_ink(c);
  text t[6];
  const char *values[] = {number(&t[0], c->packets_per_s10, 1, NULL), number(&t[1], c->limit, 4, NULL),
                          number(&t[2], c->score, 4, NULL),           number(&t[3], c->events, 0, NULL),
                          number(&t[4], c->cadence, 2, NULL),         number(&t[5], s->marks, 0, NULL)};
  hp_cols(ui, 2, across);
  hp_rows(ui, 3, down);
  subcarriers(ui, "SUBCARRIERS, NEWEST ON THE RIGHT", c);
  if (c->phase == SB_WATCHING)
    movement(ui, "MOVEMENT, THE MIDDLE LINE IS THE LIMIT", c);
  else
    calibration(ui, c);
  happened(ui, c);
  hp_done(ui);
  hp_rows(ui, 3, side);
  frequency(ui, csi_khz(c->channel));
  hp_title(ui, csi_state(c), &ink);
  hp_table(ui, names, values, 6, NULL);
  hp_done(ui);
  hp_done(ui);
}

static void energy_page(hp_ui *ui, sb_console *s, bool wide) {
  sb_energy *e = &s->energy;
  static const int16_t across[2] = {1, -132}, side[3] = {-26, -20, 1};
  if (!e->n) {
    hp_notice(ui, HP_ICON_SIGNAL, "No 2.4 GHz sweep yet. Press SWEEP, or start with --energy-json.", NULL);
    return;
  }
  const char *names[SB_CHANNELS];
  text label[SB_CHANNELS], t[6];
  int32_t before[SB_CHANNELS], active[SB_CHANNELS], top = 350;
  bool both = e->has_active && e->compare;
  hp_opt hot = {0};
  hot.ink = HP_C;
  for (int i = 0; i < e->n; i++) {
    names[i] = number(&label[i], e->channel[i].number, 0, NULL);
    before[i] = e->channel[i].base;
    active[i] = largest(e->channel[i].active, 0);
    top = largest(top, largest(before[i], active[i]) * 9 / 8);
  }
  e->at = largest(0, least(e->at, e->n - 1));
  const sb_channel *c = &e->channel[e->at];
  if (wide) {
    hp_cols(ui, 2, across);
    pointable(ui, s, e->n, 24);
    hp_rows(ui, both ? 2 : 1, NULL);
    hp_levels(ui, both ? "BEFORE, SHARE OF TIME BUSY" : "SHARE OF TIME BUSY", names, before, e->n, 0, top, e->at, NULL);
    if (both) hp_levels(ui, "ACTIVE", names, active, e->n, 0, top, e->at, &hot);
    hp_done(ui);
    hp_rows(ui, 3, side);
    frequency(ui, c->mhz * 1000);
    int32_t at = c->number;
    if (hp_stepper(ui, "CHANNEL", &at, e->channel[0].number, e->channel[e->n - 1].number, NULL))
      for (int i = 0; i < e->n; i++)
        if (e->channel[i].number == at) e->at = i;
    const char *facts[] = {"WI-FI", "BUSY", "ACTIVE", "P95 DBFS", "GAIN", "CLIPPED"};
    const char *values[] = {c->wifi[0] ? c->wifi : "--",         number(&t[0], c->base, 1, "%"),
                            number(&t[1], c->active, 1, "%"),    number(&t[2], c->p95, 1, NULL),
                            number(&t[3], e->gain, 0, NULL),     number(&t[4], e->clipped, 0, NULL)};
    hp_table(ui, facts, values, 6, NULL);
    hp_done(ui);
    hp_done(ui);
    return;
  }
  pointable(ui, s, e->n, 24);
  hp_rows(ui, both ? 2 : 1, NULL);
  hp_levels(ui, NULL, names, before, e->n, 0, top, e->at, NULL);
  if (both) hp_levels(ui, NULL, names, active, e->n, 0, top, e->at, &hot);
  hp_done(ui);
}

static void subg_page(hp_ui *ui, sb_console *s, bool wide) {
  sb_subg *g = &s->subg;
  static const int16_t across[2] = {1, -132}, side[3] = {-26, -20, 1}, down[2] = {4, 3};
  if (!g->n) {
    hp_notice(ui, HP_ICON_SIGNAL, "No 433 MHz scan yet. Press SCAN, or start with --subg-json.", NULL);
    return;
  }
  g->at = largest(0, least(g->at, g->n - 1));
  text t[5];
  int32_t peak = g->peak[g->at];
  int x = g->n > 1 ? (int)(g->at * 200 / (g->n - 1)) - 100 : 0, y = (int)((peak + 1040) * 200 / 440) - 100;
  const char *spot[] = {"DBM"}, *level[] = {number(&t[0], peak, 1, NULL)};
  bool history = g->sweeps > 1 && hp_peek(ui).h >= 70;
  hp_opt hot = {0}, tuned = {0};
  hot.ink = HP_C;
  if (wide) hp_cols(ui, 2, across);
  pointable(ui, s, g->n, 4096);
  hp_rows(ui, history ? 2 : 1, down);
  hp_curve(ui, wide ? "STRONGEST SIGNAL, -104 TO -60 DBM" : NULL, g->peak, g->n, -1040, -600, NULL);
  hp_callout(ui, x, y, spot, level, 1, &hot);
  if (history)
    hp_waterfall(ui, wide ? "SWEEPS, NEWEST AT THE TOP" : NULL, g->heat, g->n, g->sweeps, g->sweeps - 1, NULL);
  hp_done(ui);
  if (!wide) return;
  const char *facts[] = {"PEAK DBM", "MEDIAN", "FLOOR", "SWEEPS", "SCAN"};
  const char *values[] = {level[0], number(&t[1], g->median[g->at], 1, NULL), number(&t[2], g->floor, 1, NULL),
                          number(&t[3], g->sweeps, 0, NULL), g->live ? "LIVE" : "SAVED"};
  hp_rows(ui, 3, side);
  frequency(ui, g->khz[g->at]);
  tuned.step = 1;
  hp_stepper(ui, "STEP", &g->at, 0, g->n - 1, &tuned);
  hp_table(ui, facts, values, 5, NULL);
  hp_done(ui);
  hp_done(ui);
}

static void lora_page(hp_ui *ui, sb_console *s, bool wide) {
  const sb_lora *l = &s->lora;
  static const int16_t across[2] = {3, 2}, down[2] = {-26, 1}, small[2] = {3, 2}, counts[4] = {-40, -40, -40, 1};
  static const char *const names[] = {"STATE", "SPREADING", "BANDWIDTH KHZ", "CODING", "SYNC", "MARKER"};
  text t[2];
  const char *values[] = {l->state, number(&t[0], l->spreading, 0, NULL), number(&t[1], l->bandwidth, 0, NULL),
                          l->rate,  l->sync,                              l->marker};
  hp_opt good = {0};
  good.ink = HP_B;
  if (wide) {
    hp_cols(ui, 2, across);
    hp_rows(ui, 2, down);
    frequency(ui, l->khz);
    hp_table(ui, names, values, 6, NULL);
    hp_done(ui);
    hp_rows(ui, 4, counts);
  } else {
    hp_rows(ui, 2, small);
    hp_table(ui, names, values, 6, NULL);
    hp_cols(ui, 3, NULL);
  }
  hp_value(ui, "MATCHES", l->matches, &good);
  hp_value(ui, "MISSES", l->misses, NULL);
  hp_value(ui, "TIMEOUTS", l->timeouts, NULL);
  hp_done(ui);
  hp_done(ui);
}

static void airsea_page(hp_ui *ui, sb_console *s, bool wide) {
  const sb_airsea *a = &s->airsea;
  static const int16_t across[2] = {3, 2}, side[2] = {-30, 1};
  const char *names[SB_TARGETS], *counts[SB_TARGETS];
  for (int i = 0; i < a->n; i++) {
    names[i] = a->name[i];
    counts[i] = a->count[i];
  }
  hp_cols(ui, 2, across);
  hp_scope(ui, wide ? "MESSAGE TYPES, NOT POSITIONS" : NULL, a->blip, a->n, a->n ? a->sweep : -1, NULL);
  hp_rows(ui, 2, side);
  hp_cols(ui, 2, NULL);
  hp_value(ui, "AIR", a->aircraft, NULL);
  hp_value(ui, "SEA", a->vessels, NULL);
  hp_done(ui);
  if (a->n)
    hp_table(ui, names, counts, a->n, NULL);
  else
    hp_label(ui, wide ? "Pipe dump1090 --raw into: esp-sideband airsea adsb --push URL" : "No messages yet", NULL);
  hp_done(ui);
  hp_done(ui);
}

static sb_event trigger(hp_ui *ui, const char *label, int32_t state, sb_event event) {
  hp_opt hot = {0};
  hot.ink = HP_C;
  if (state == SB_BUSY) {
    hp_press(ui, "BUSY", &hot);
    return SB_NOTHING;
  }
  return hp_press(ui, label, NULL) ? event : SB_NOTHING;
}

static sb_event menu_page(hp_ui *ui, sb_console *s, bool wide) {
  sb_event event = SB_NOTHING;
  const char *names[SB_DEVICES], *states[SB_DEVICES];
  static const int16_t across[2] = {3, 2}, list[6] = {-18, -18, -20, -20, -20, 1};
  int triggers = (s->scan != SB_ABSENT) + (s->sweep != SB_ABSENT);
  if (wide) {
    hp_cols(ui, 2, across);
    hp_rows(ui, 4 + triggers, list);
  } else {
    hp_auto(ui, 4 + triggers, 96, 18);
  }
  if (hp_select(ui, "THEME", theme_names, THEMES, &s->theme, NULL)) event = SB_THEME;
  hp_switch(ui, "SOUND", &s->sound, NULL);
  if (!wide && hp_press(ui, "MARK", NULL)) event = SB_MARK;
  if (hp_press(ui, "EXPORT SESSION", NULL)) event = SB_EXPORT;
  if (s->scan != SB_ABSENT) event = (sb_event)largest(event, trigger(ui, "SCAN 433 MHZ", s->scan, SB_SCAN));
  if (s->sweep != SB_ABSENT) event = (sb_event)largest(event, trigger(ui, "SWEEP 2.4 GHZ", s->sweep, SB_SWEEP));
  hp_done(ui);
  if (!wide) return event;
  for (int i = 0; i < s->devices; i++) {
    names[i] = s->device[i];
    states[i] = s->status[i];
  }
  hp_table(ui, names, states, s->devices, NULL);
  hp_done(ui);
  return event;
}

static int32_t shown_khz(const sb_console *s) {
  if (s->band == SB_CSI) return csi_khz(s->csi.channel);
  if (s->band == SB_LORA) return s->lora.khz;
  if (s->band == SB_ENERGY && s->energy.n) return s->energy.channel[s->energy.at].mhz * 1000;
  if (s->band == SB_SUBG && s->subg.n) return s->subg.khz[s->subg.at];
  return 0;
}

static sb_event action(hp_ui *ui, const sb_console *s) {
  if (s->band == SB_SUBG && s->scan != SB_ABSENT) return trigger(ui, "SCAN", s->scan, SB_SCAN);
  if (s->band == SB_ENERGY && s->sweep != SB_ABSENT) return trigger(ui, "SWEEP", s->sweep, SB_SWEEP);
  hp_skip(ui);
  return SB_NOTHING;
}

sb_event sb_draw_console(hp_ui *ui, sb_console *s) {
  static void (*const pages[SB_BANDS])(hp_ui *, sb_console *, bool) = {energy_page, subg_page, csi_page, lora_page,
                                                                    airsea_page};
  hp_rect r = hp_peek(ui);
  bool wide = r.w >= 360 && r.h >= 200;
  static const int16_t large[3] = {-13, 1, -36}, small[4] = {-13, -16, 1, -8};
  static const int16_t head[2] = {1, -178}, foot[2] = {1, -190}, little[2] = {1, -36};
  const char *lines[SB_LINES];
  const char *source[] = {"RX ONLY", "", s->source};
  hp_opt quiet = {0};
  sb_event event = SB_NOTHING;
  s->band = largest(0, least(s->band, SB_BANDS - 1));
  s->graph_n = 0;
  quiet.ink = HP_MUTED;
  for (int i = 0; i < s->lines; i++) lines[i] = s->line[s->lines - 1 - i];
  if (wide) {
    hp_rows(ui, 3, large);
    hp_cols(ui, 2, head);
    hp_status(ui, "ESP-SIDEBAND", source, 3, &quiet);
    hp_select(ui, NULL, band_names, SB_BANDS, &s->band, NULL);
    hp_done(ui);
    if (s->menu)
      event = menu_page(ui, s, true);
    else
      pages[s->band](ui, s, true);
    hp_cols(ui, 2, foot);
    hp_log(ui, lines, s->lines, NULL);
    hp_cols(ui, 3, NULL);
    event = (sb_event)largest(event, action(ui, s));
    if (hp_press(ui, "MARK", NULL)) event = SB_MARK;
    if (hp_press(ui, s->menu ? "BACK" : "MENU", NULL)) s->menu = !s->menu;
    hp_done(ui);
    hp_done(ui);
    hp_done(ui);
    return event;
  }
  hp_rows(ui, s->menu ? 2 : 4, s->menu ? large : small);
  hp_cols(ui, 2, little);
  hp_select(ui, NULL, band_names, SB_BANDS, &s->band, NULL);
  if (hp_press(ui, s->menu ? "BACK" : "MENU", NULL)) s->menu = !s->menu;
  hp_done(ui);
  if (s->menu) {
    event = menu_page(ui, s, false);
    hp_done(ui);
    return event;
  }
  if (s->band == SB_AIRSEA)
    hp_title(ui, "1090 / 162 MHZ", NULL);
  else
    frequency(ui, shown_khz(s));
  pages[s->band](ui, s, false);
  if (s->band == SB_CSI) {
    hp_opt ink = csi_ink(&s->csi);
    text n;
    const char *state[] = {csi_state(&s->csi)};
    hp_status(ui, number(&n, s->csi.events, 0, s->csi.events == 1 ? " EVENT" : " EVENTS"), state, 1, &ink);
  } else {
    hp_log(ui, lines + (s->lines ? s->lines - 1 : 0), s->lines ? 1 : 0, NULL);
  }
  hp_done(ui);
  return event;
}
