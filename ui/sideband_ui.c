#include "sideband_ui.h"

#include "halfpane_icons.h"

typedef struct {
  char at[48];
  int n;
} text;

static const char *const page_names[SB_PAGES] = {"ALL", "2.4G", "SUB-G", "MOTION", "LORA", "AIR-SEA"};
static const char *const theme_names[] = {"OLED", "AMBER", "FLIPPER", "DMG", "PAPER"};
enum { THEMES = sizeof theme_names / sizeof *theme_names, OFTEN = 128 };

static int32_t largest(int32_t a, int32_t b) { return a > b ? a : b; }
static int32_t least(int32_t a, int32_t b) { return a < b ? a : b; }
static hp_opt ink(uint8_t color) {
  hp_opt o = {0};
  o.ink = color;
  return o;
}

static const char *add(text *t, const char *words) {
  while (*words && t->n < (int)sizeof t->at - 1) t->at[t->n++] = *words++;
  t->at[t->n] = 0;
  return t->at;
}

static text *add_to(text *t, const char *words) {
  add(t, words);
  return t;
}

static const char *add_number(text *t, int32_t value, int decimals) {
  char digits[14], word[16];
  int n = 0, to = 0;
  if (value == SB_UNKNOWN) return add(t, "--");
  uint32_t left = value < 0 ? 0u - (uint32_t)value : (uint32_t)value;
  do {
    digits[n++] = (char)('0' + left % 10);
    left /= 10;
    if (n == decimals) digits[n++] = '.';
  } while (left || n <= decimals + (decimals > 0));
  if (value < 0) word[to++] = '-';
  while (n) word[to++] = digits[--n];
  word[to] = 0;
  return add(t, word);
}

static const char *number(text *t, int32_t value, int decimals, const char *unit) {
  t->n = 0;
  add_number(t, value, decimals);
  return add(t, value == SB_UNKNOWN ? "" : unit);
}

static const char *phrase(text *t, const char *before, int32_t value, int decimals, const char *after) {
  t->n = 0;
  add(t, before);
  add_number(t, value, decimals);
  return add(t, after);
}

static const char *ago(text *t, int32_t ms) {
  int32_t s = ms / 1000;
  if (ms == SB_UNKNOWN) return number(t, SB_UNKNOWN, 0, "");
  t->n = 0;
  if (s < 1) return add(t, "NOW");
  if (s < 60) return number(t, s, 0, " S AGO");
  if (s < 3600) return number(t, s / 60, 0, " MIN AGO");
  return number(t, s / 3600, 0, " H AGO");
}

uint8_t sb_heat(float change) {
  float level = change * (255.0f / 0.075f);
  return level >= 255.0f ? 255 : level > 0.0f ? (uint8_t)level : 0;
}

static const char *csi_state(const sb_csi *c) {
  if (c->phase == SB_SEARCHING) return "LISTENING";
  if (c->phase == SB_CALIBRATING) return "HOLD STILL";
  return c->motion ? "MOTION" : "QUIET";
}

static hp_opt csi_ink(const sb_csi *c) { return ink(c->phase == SB_WATCHING && c->motion ? HP_C : HP_INK); }

static void movement(hp_ui *ui, const char *label, const sb_csi *c) {
  hp_opt o = csi_ink(c);
  int32_t level[SB_COLS], limit = largest(c->limit, 1);
  for (int i = 0; i < c->scores; i++) {
    int32_t score = largest(c->history[i], 0);
    level[i] = score <= limit ? score * 500 / limit : 1000 - 500 * limit / score;
  }
  hp_curve(ui, label, level, c->scores, 0, 1000, &o);
}

static void learning(hp_ui *ui, const char *label, const sb_csi *c) {
  hp_opt o = {0};
  o.unit = "%";
  if (c->phase == SB_CALIBRATING)
    hp_meter(ui, label, c->calibrated_percent, 0, 100, &o);
  else
    hp_skip(ui);
}

void sb_draw_csi(hp_ui *ui, const sb_csi *c) {
  static const int16_t tall[4] = {-8, -22, 1, -8}, low[2] = {3, 2};
  hp_opt mood = csi_ink(c);
  text channel, rate, events, moved;
  if (hp_peek(ui).h < 56) {
    hp_rows(ui, 2, low);
    hp_title(ui, csi_state(c), &mood);
    if (c->phase == SB_WATCHING)
      movement(ui, NULL, c);
    else
      learning(ui, NULL, c);
    hp_done(ui);
    return;
  }
  const char *badges[] = {number(&rate, c->packets_per_s10 / 10, 0, "/S"), HP_ICON_SIGNAL};
  hp_rows(ui, 4, tall);
  hp_status(ui, phrase(&channel, "CH ", c->channel, 0, ""), badges, 2, NULL);
  if (c->phase == SB_WATCHING && c->motion)
    hp_plate(ui, NULL, "MOTION", NULL, NULL);
  else
    hp_title(ui, csi_state(c), NULL);
  if (c->phase == SB_WATCHING) {
    const char *last[] = {ago(&moved, c->quiet_ms)};
    movement(ui, NULL, c);
    hp_status(ui, number(&events, c->events, 0, c->events == 1 ? " EVENT" : " EVENTS"), last, c->quiet_ms != SB_UNKNOWN, NULL);
  } else {
    learning(ui, NULL, c);
    hp_label(ui, c->phase == SB_CALIBRATING ? "LEARNING THE ROOM" : "FINDING A STATION", NULL);
  }
  hp_done(ui);
}

static void frequency(hp_ui *ui, const char *label, int32_t khz) {
  hp_opt o = {0};
  o.unit = "MHZ";
  o.decimals = 3;
  hp_value(ui, label, khz, &o);
}

static void pointable(hp_ui *ui, sb_console *s, int32_t n, int32_t widest) {
  s->graph = hp_peek(ui);
  s->graph_n = n;
  s->graph_w = least(s->graph.w, n * widest);
}

bool sb_point(sb_console *s, int x, int y) {
  hp_rect r = s->graph;
  int32_t *at = s->page == SB_ENERGY ? &s->energy.at : &s->subg.at;
  int32_t from = r.x + (r.w - s->graph_w) / 2;
  if (s->menu || !s->graph_n || x < from || x >= from + s->graph_w || y < r.y || y >= r.y + r.h) return false;
  *at = (x - from) * s->graph_n / s->graph_w;
  return true;
}

static int quietest(const sb_energy *e) {
  int best = 0;
  for (int i = 1; i < e->n; i++)
    if (largest(e->channel[i].base, e->channel[i].active) < largest(e->channel[best].base, e->channel[best].active)) best = i;
  return best;
}

static int busiest(const sb_energy *e) {
  int best = 0;
  for (int i = 1; i < e->n; i++)
    if (largest(e->channel[i].base, e->channel[i].active) > largest(e->channel[best].base, e->channel[best].active)) best = i;
  return best;
}

static int32_t top_level(const sb_energy *e, int32_t *base, int32_t *active) {
  int32_t top = 350;
  for (int i = 0; i < e->n; i++) {
    base[i] = e->channel[i].base;
    active[i] = largest(e->channel[i].active, 0);
    top = largest(top, largest(base[i], active[i]) * 9 / 8);
  }
  return top;
}

static bool heard(const sb_console *s, int page) {
  switch (page) {
    case SB_ENERGY: return s->energy.n > 0;
    case SB_SUBG: return s->subg.n > 0;
    case SB_CSI: return s->tunable || s->csi.phase != SB_SEARCHING || s->csi.packets_per_s10 > 0;
    case SB_LORA: return s->lora.matches + s->lora.misses + s->lora.timeouts > 0;
    default: return s->air.messages + s->sea.messages > 0;
  }
}

static void answer(const sb_console *s, int page, text *big, text *small) {
  const sb_energy *e = &s->energy;
  const sb_subg *g = &s->subg;
  big->n = small->n = 0;
  if (!heard(s, page)) {
    static const char *const how[SB_PAGES] = {"", "Sweep, or start with --energy-json", "Scan, or start with --subg-json",
                                              "Connect a C6 with --csi-port", "Test with: esp-sideband device lora-rx",
                                              "Pipe a decoder into: esp-sideband airsea"};
    add(big, "NO DATA");
    add(small, how[page]);
    return;
  }
  if (page == SB_ENERGY) {
    int low = quietest(e), high = busiest(e);
    phrase(big, "CH ", e->channel[low].number, 0, " QUIET");
    phrase(small, "Busiest is CH ", e->channel[high].number, 0, ", in use ");
    add_number(small, largest(e->channel[high].base, e->channel[high].active) / 10, 0);
    add(small, "% of the time");
  } else if (page == SB_SUBG) {
    int at = g->peaks ? g->strongest[0] : g->at;
    number(big, g->khz[at], 3, " MHZ");
    phrase(small, "Strongest signal, ", g->peak[at], 1, " dBm");
  } else if (page == SB_CSI) {
    text when;
    add(big, csi_state(&s->csi));
    if (s->csi.phase == SB_SEARCHING)
      phrase(small, "Nothing steady on CH ", s->csi.channel, 0, " yet");
    else if (s->csi.phase == SB_CALIBRATING)
      phrase(small, "Learning the room, ", s->csi.calibrated_percent, 0, "%");
    else if (s->csi.motion)
      add(small, "Moving now");
    else if (s->csi.quiet_ms == SB_UNKNOWN)
      add(small, "No movement so far");
    else
      add(add_to(small, "Last movement "), s->csi.quiet_ms < 1000 ? "just now" : ago(&when, s->csi.quiet_ms));
  } else if (page == SB_LORA) {
    phrase(big, "", s->lora.matches, 0, s->lora.matches == 1 ? " MATCH" : " MATCHES");
    phrase(small, "", s->lora.misses, 0, " misses, ");
    add_number(small, s->lora.timeouts, 0);
    add(small, " timeouts");
  } else {
    phrase(big, "", s->air.messages + s->sea.messages, 0, " HEARD");
    phrase(small, "", s->air.messages, 0, " from aircraft, ");
    add_number(small, s->sea.messages, 0);
    add(small, " from ships");
  }
}

static void glimpse(hp_ui *ui, const sb_console *s, int page) {
  int32_t base[SB_CHANNELS], active[SB_CHANNELS];
  if (!heard(s, page) || page > SB_CSI) {
    hp_skip(ui);
  } else if (page == SB_ENERGY) {
    int32_t top = top_level(&s->energy, base, active);
    hp_levels(ui, NULL, NULL, s->energy.has_active ? active : base, s->energy.n, 0, top, -1, NULL);
  } else if (page == SB_SUBG) {
    hp_curve(ui, NULL, s->subg.peak, s->subg.n, -1040, -600, NULL);
  } else if (s->csi.phase == SB_WATCHING) {
    movement(ui, NULL, &s->csi);
  } else {
    learning(ui, NULL, &s->csi);
  }
}

static void hint(hp_ui *ui, const char *words) {
  static const int16_t rows[2] = {-48, 1};
  hp_rows(ui, 2, rows);
  hp_notice(ui, HP_ICON_SIGNAL, words, NULL);
  hp_done(ui);
}

static sb_event all_page(hp_ui *ui, sb_console *s, bool wide) {
  static const int16_t across[3] = {-72, 5, 4}, narrow[2] = {-56, 1}, lines[2] = {-22, 1};
  bool roomy = hp_peek(ui).h / (SB_PAGES - 1) >= 36;
  hp_rows(ui, SB_PAGES - 1, NULL);
  for (int page = SB_ENERGY; page < SB_PAGES; page++) {
    text big, small;
    hp_opt mood = page == SB_CSI ? csi_ink(&s->csi) : ink(heard(s, page) ? HP_INK : HP_MUTED), quiet = ink(HP_MUTED);
    answer(s, page, &big, &small);
    hp_cols(ui, wide ? 3 : 2, wide ? across : narrow);
    if (hp_press(ui, page_names[page], NULL)) s->page = page;
    if (roomy) hp_rows(ui, 2, lines);
    hp_title(ui, big.at, &mood);
    if (roomy) {
      hp_label(ui, small.at, &quiet);
      hp_done(ui);
    }
    if (wide) glimpse(ui, s, page);
    hp_done(ui);
  }
  hp_done(ui);
  return SB_NOTHING;
}

static void subcarriers(hp_ui *ui, const char *label, const sb_console *s) {
  hp_opt o = ink(HP_A);
  hp_waterfall(ui, label, s->heat[0], SB_COLS, SB_SUBCARRIERS, SB_SUBCARRIERS - 1, &o);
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

static sb_event csi_page(hp_ui *ui, sb_console *s, bool wide) {
  const sb_csi *c = &s->csi;
  static const int16_t across[2] = {1, -148}, down[3] = {5, -31, 4}, side[3] = {-30, -20, 1}, fixed[2] = {-30, 1};
  static const int16_t small[2] = {5, 3};
  static const char *const names[] = {"LAST MOVED", "MOVEMENTS", "PACKETS/S", "SCORE", "LIMIT", "RHYTHM HZ", "MARKS"};
  sb_event event = SB_NOTHING;
  if (!heard(s, SB_CSI)) {
    hint(ui, "No Wi-Fi receiver. Connect an ESP32-C6 and start with --csi-port.");
    return event;
  }
  if (wide) hp_cols(ui, 2, across);
  hp_rows(ui, wide ? 3 : 2, wide ? down : small);
  if (c->phase == SB_WATCHING)
    movement(ui, wide ? "MOVEMENT, THE MIDDLE LINE IS THE LIMIT" : NULL, c);
  else if (c->phase == SB_CALIBRATING)
    learning(ui, "LEARNING THE ROOM", c);
  else
    hint(ui, "Waiting for a steady Wi-Fi station. If nothing comes, try another channel.");
  if (wide) happened(ui, c);
  subcarriers(ui, wide ? "WHERE THE SIGNAL CHANGES, NEWEST ON THE RIGHT" : NULL, s);
  hp_done(ui);
  if (!wide) return event;
  hp_opt mood = csi_ink(c);
  text t[7];
  const char *values[] = {c->motion ? "NOW" : ago(&t[6], c->quiet_ms),
                          number(&t[0], c->events, 0, ""), number(&t[1], c->packets_per_s10, 1, ""),
                          number(&t[2], c->score, 4, ""),  number(&t[3], c->limit, 4, ""),
                          number(&t[4], c->cadence, 2, ""), number(&t[5], s->marks, 0, "")};
  hp_rows(ui, s->tunable ? 3 : 2, s->tunable ? side : fixed);
  hp_title(ui, csi_state(c), &mood);
  if (s->tunable && hp_stepper(ui, "WI-FI CHANNEL", &s->tune, 1, 13, NULL)) event = SB_TUNE;
  hp_table(ui, names, values, 6, NULL);
  hp_done(ui);
  hp_done(ui);
  return event;
}

static sb_event energy_page(hp_ui *ui, sb_console *s, bool wide) {
  sb_energy *e = &s->energy;
  static const int16_t across[2] = {1, -148}, side[3] = {-30, -20, 1};
  if (!e->n) {
    hint(ui, "No 2.4 GHz sweep yet. Press SWEEP, or start with --energy-json.");
    return SB_NOTHING;
  }
  const char *names[SB_CHANNELS];
  text label[SB_CHANNELS], t[6];
  int32_t before[SB_CHANNELS], active[SB_CHANNELS];
  int32_t top = top_level(e, before, active);
  bool both = e->has_active && e->compare;
  hp_opt hot = ink(HP_C), plain = {0};
  for (int i = 0; i < e->n; i++) names[i] = number(&label[i], e->channel[i].number, 0, "");
  e->at = largest(0, least(e->at, e->n - 1));
  const sb_channel *c = &e->channel[e->at];
  if (wide) hp_cols(ui, 2, across);
  pointable(ui, s, e->n, 24);
  hp_rows(ui, both ? 2 : 1, NULL);
  hp_levels(ui, !wide ? NULL : both ? "BEFORE, SHARE OF TIME IN USE" : "SHARE OF TIME IN USE", names, before, e->n, 0, top, e->at,
            NULL);
  if (both) hp_levels(ui, wide ? "ACTIVE" : NULL, names, active, e->n, 0, top, e->at, &hot);
  hp_done(ui);
  if (!wide) return SB_NOTHING;
  hp_rows(ui, 3, side);
  hp_cols(ui, 2, NULL);
  hp_value(ui, "QUIETEST", e->channel[quietest(e)].number, &plain);
  hp_value(ui, "BUSIEST", e->channel[busiest(e)].number, &plain);
  hp_done(ui);
  int32_t at = c->number;
  if (hp_stepper(ui, "CHANNEL", &at, e->channel[0].number, e->channel[e->n - 1].number, NULL))
    for (int i = 0; i < e->n; i++)
      if (e->channel[i].number == at) e->at = i;
  bool shared = c->active != SB_UNKNOWN;
  const char *facts[] = {"MHZ", "WI-FI", "IN USE", "ACTIVE", "CHANGE", "STRENGTH DBFS"};
  const char *values[] = {number(&t[0], c->mhz, 0, ""),
                          c->wifi[0] ? c->wifi : "--",
                          number(&t[1], c->base, 1, "%"),
                          number(&t[2], c->active, 1, "%"),
                          shared && c->active > c->base ? phrase(&t[3], "+", c->active - c->base, 1, "%")
                                                        : number(&t[3], shared ? c->active - c->base : SB_UNKNOWN, 1, "%"),
                          number(&t[4], c->p95, 1, "")};
  hp_table(ui, facts, values, 6, NULL);
  hp_done(ui);
  hp_done(ui);
  return SB_NOTHING;
}

static int32_t seen(const sb_subg *g) {
  int32_t n = 0;
  for (int i = 0; i < g->sweeps; i++) n += g->heat[i * g->n + g->at] >= OFTEN;
  return n;
}

static sb_event subg_page(hp_ui *ui, sb_console *s, bool wide) {
  sb_subg *g = &s->subg;
  static const int16_t across[2] = {1, -148}, side[4] = {-22, -20, -86, 1}, down[2] = {4, 3};
  static const int16_t list[SB_PEAKS + 1] = {-8, 1, 1, 1};
  if (!g->n) {
    hint(ui, "No 433 MHz scan yet. Press SCAN, or start with --subg-json.");
    return SB_NOTHING;
  }
  g->at = largest(0, least(g->at, g->n - 1));
  text t[5];
  int32_t peak = g->peak[g->at];
  int x = g->n > 1 ? (int)(g->at * 200 / (g->n - 1)) - 100 : 0, y = (int)((peak + 1040) * 200 / 440) - 100;
  const char *spot[] = {"DBM"}, *level[] = {number(&t[0], peak, 1, "")};
  bool history = g->sweeps > 1 && hp_peek(ui).h >= 70;
  hp_opt hot = ink(HP_C);
  if (wide) hp_cols(ui, 2, across);
  pointable(ui, s, g->n, 4096);
  hp_rows(ui, history ? 2 : 1, down);
  hp_curve(ui, wide ? "STRONGEST SIGNAL, -104 TO -60 DBM" : NULL, g->peak, g->n, -1040, -600, NULL);
  hp_callout(ui, x, y, spot, level, 1, &hot);
  if (history) hp_waterfall(ui, wide ? "SWEEPS, NEWEST AT THE TOP" : NULL, g->heat, g->n, g->sweeps, g->sweeps - 1, NULL);
  hp_done(ui);
  if (!wide) return SB_NOTHING;
  hp_rows(ui, 4, side);
  frequency(ui, NULL, g->khz[g->at]);
  hp_stepper(ui, "STEP", &g->at, 0, g->n - 1, NULL);
  hp_rows(ui, SB_PEAKS + 1, list);
  hp_label(ui, "STRONGEST", NULL);
  for (int i = 0; i < SB_PEAKS; i++) {
    text label;
    if (i >= g->peaks) {
      hp_skip(ui);
    } else if (hp_press(ui, number(&label, g->khz[g->strongest[i]], 3, " MHZ"), NULL)) {
      g->at = g->strongest[i];
    }
  }
  hp_done(ui);
  const char *facts[] = {"ABOVE NOISE", "HEARD IN", "USUAL DBM", "SCAN"};
  phrase(&t[2], "", seen(g), 0, " OF ");
  add_number(&t[2], g->sweeps, 0);
  const char *values[] = {number(&t[1], g->floor == SB_UNKNOWN ? SB_UNKNOWN : (peak - g->floor) / 10, 0, " DB"), t[2].at,
                          number(&t[3], g->median[g->at], 1, ""), g->live ? "LIVE" : "SAVED"};
  hp_table(ui, facts, values, 4, NULL);
  hp_done(ui);
  hp_done(ui);
  return SB_NOTHING;
}

static sb_event lora_page(hp_ui *ui, sb_console *s, bool wide) {
  const sb_lora *l = &s->lora;
  static const int16_t across[2] = {3, 2}, down[2] = {-34, 1}, small[2] = {3, 2}, counts[4] = {-40, -40, -40, 1};
  static const char *const names[] = {"SPREADING", "BANDWIDTH KHZ", "CODING", "SYNC", "EXPECTED TEXT"};
  text t[2];
  const char *values[] = {number(&t[0], l->spreading, 0, ""), number(&t[1], l->bandwidth, 0, ""), l->rate, l->sync, l->marker};
  hp_opt good = ink(HP_B);
  if (wide) {
    hp_cols(ui, 2, across);
    hp_rows(ui, 2, down);
    frequency(ui, "LISTENS ON", l->khz);
    hp_table(ui, names, values, 5, NULL);
    hp_done(ui);
  } else {
    hp_rows(ui, 2, small);
    hp_table(ui, names, values, 5, NULL);
  }
  if (!heard(s, SB_LORA)) {
    hint(ui, "No lab packets yet. Test one with: esp-sideband device lora-rx");
  } else {
    if (wide)
      hp_rows(ui, 4, counts);
    else
      hp_cols(ui, 3, NULL);
    hp_value(ui, "MATCHES", l->matches, &good);
    hp_value(ui, "MISSES", l->misses, NULL);
    hp_value(ui, "TIMEOUTS", l->timeouts, NULL);
    hp_done(ui);
  }
  hp_done(ui);
  return SB_NOTHING;
}

static void traffic(hp_ui *ui, const char *label, const sb_traffic *t) {
  static const int16_t rows[SB_KINDS + 2] = {-34, -20, -20, -20, -20, -20, -20, -20, 1};
  int shown = (int)largest(0, least(t->n, (hp_peek(ui).h - 40) / 23));
  int32_t top = 1;
  int16_t heights[SB_KINDS + 2];
  for (int i = 0; i <= shown; i++) heights[i] = rows[i];
  heights[shown + 1] = 1;
  for (int i = 0; i < t->n; i++) top = largest(top, t->count[i]);
  hp_rows(ui, shown + 2, heights);
  hp_value(ui, label, t->messages, NULL);
  for (int i = 0; i < shown; i++) hp_meter(ui, t->name[i], t->count[i], 0, top, NULL);
  hp_done(ui);
}

static sb_event airsea_page(hp_ui *ui, sb_console *s, bool wide) {
  if (!heard(s, SB_AIRSEA)) {
    hint(ui, "No messages yet. Pipe dump1090 --raw into: esp-sideband airsea adsb --push URL");
    return SB_NOTHING;
  }
  hp_cols(ui, 2, NULL);
  traffic(ui, wide ? "AIRCRAFT MESSAGES" : "AIRCRAFT", &s->air);
  traffic(ui, wide ? "SHIP MESSAGES" : "SHIPS", &s->sea);
  hp_done(ui);
  return SB_NOTHING;
}

static sb_event trigger(hp_ui *ui, const char *label, int32_t state, sb_event event) {
  hp_opt hot = ink(HP_C);
  if (state == SB_BUSY) {
    hp_press(ui, "BUSY", &hot);
    return SB_NOTHING;
  }
  return hp_press(ui, label, NULL) ? event : SB_NOTHING;
}

static sb_event menu_page(hp_ui *ui, sb_console *s, bool wide) {
  sb_event event = SB_NOTHING;
  const char *names[SB_DEVICES], *states[SB_DEVICES];
  static const int16_t across[2] = {3, 2}, list[6] = {-18, -18, -20, -20, -20, 1}, side[2] = {1, -20};
  int extra = s->marks > 0;
  if (wide) {
    hp_cols(ui, 2, across);
    hp_rows(ui, 4 + extra, list);
  } else {
    hp_auto(ui, 4 + extra, 96, 18);
  }
  if (hp_select(ui, "THEME", theme_names, THEMES, &s->theme, NULL)) event = SB_THEME;
  hp_switch(ui, "SOUND", &s->sound, NULL);
  if (!wide && hp_press(ui, "MARK THIS MOMENT", NULL)) event = SB_MARK;
  if (hp_press(ui, "SAVE SESSION", NULL)) event = SB_EXPORT;
  if (extra && hp_press(ui, "CLEAR MARKS", NULL)) event = SB_CLEAR;
  hp_done(ui);
  if (!wide) return event;
  for (int i = 0; i < s->devices; i++) {
    names[i] = s->device[i];
    states[i] = s->status[i];
  }
  hp_rows(ui, 2, side);
  hp_table(ui, names, states, s->devices, NULL);
  if (hp_press(ui, "LOOK FOR DEVICES", NULL)) event = SB_PROBE;
  hp_done(ui);
  hp_done(ui);
  return event;
}

static int actions(const sb_console *s) {
  if (s->menu) return 0;
  if (s->page == SB_SUBG) return s->scan != SB_ABSENT;
  if (s->page == SB_ENERGY && s->sweep != SB_ABSENT) return s->energy.n ? 2 : 1;
  return 0;
}

static sb_event act(hp_ui *ui, const sb_console *s) {
  int n = actions(s);
  if (!n) return SB_NOTHING;
  if (s->page == SB_SUBG) return trigger(ui, "SCAN", s->scan, SB_SCAN);
  sb_event event = trigger(ui, "SWEEP", s->sweep, SB_SWEEP);
  if (n > 1) event = (sb_event)largest(event, trigger(ui, "COMPARE", s->sweep, SB_COMPARE));
  return event;
}

static void headline(hp_ui *ui, const sb_console *s) {
  text big, small;
  hp_opt mood = s->page == SB_CSI ? csi_ink(&s->csi) : ink(HP_INK);
  if (s->page == SB_ENERGY && s->energy.n) {
    const sb_channel *c = &s->energy.channel[largest(0, least(s->energy.at, s->energy.n - 1))];
    phrase(&big, "CH ", c->number, 0, ", ");
    add_number(&big, c->base, 1);
    add(&big, "%");
  } else if (s->page == SB_SUBG && s->subg.n) {
    number(&big, s->subg.khz[largest(0, least(s->subg.at, s->subg.n - 1))], 3, " MHZ");
  } else if (s->page == SB_LORA) {
    number(&big, s->lora.khz, 3, " MHZ");
  } else {
    answer(s, (int)s->page, &big, &small);
  }
  hp_title(ui, big.at, &mood);
}

static void last_line(hp_ui *ui, const sb_console *s) {
  text big, small;
  if (!heard(s, (int)s->page) || s->page == SB_LORA || s->page == SB_AIRSEA) {
    const char *line[] = {s->lines ? s->line[0] : ""};
    hp_log(ui, line, 1, NULL);
    return;
  }
  hp_opt quiet = ink(HP_MUTED);
  answer(s, (int)s->page, &big, &small);
  hp_label(ui, s->page == SB_ENERGY ? big.at : small.at, &quiet);
}

sb_event sb_draw_console(hp_ui *ui, sb_console *s) {
  static sb_event (*const pages[SB_PAGES])(hp_ui *, sb_console *, bool) = {all_page, energy_page, subg_page,
                                                                          csi_page, lora_page,   airsea_page};
  hp_rect r = hp_peek(ui);
  bool wide = r.w >= 360 && r.h >= 200;
  static const int16_t large[3] = {-13, 1, -36}, small[4] = {-13, -18, 1, -9}, brief[2] = {-13, 1};
  static const int16_t head[2] = {1, -250}, little[3] = {1, -30, -36};
  const char *lines[SB_LINES];
  const char *source[] = {"RX ONLY", "", s->source};
  hp_opt quiet = ink(HP_MUTED);
  sb_event event = SB_NOTHING;
  s->page = largest(0, least(s->page, SB_PAGES - 1));
  s->graph_n = 0;
  for (int i = 0; i < s->lines; i++) lines[i] = s->line[s->lines - 1 - i];
  if (wide) {
    hp_rows(ui, 3, large);
    hp_cols(ui, 2, head);
    hp_status(ui, "ESP-SIDEBAND", source, 3, &quiet);
    if (hp_select(ui, NULL, page_names, SB_PAGES, &s->page, NULL)) s->menu = false;
    hp_done(ui);
    event = s->menu ? menu_page(ui, s, true) : pages[s->page](ui, s, true);
    int buttons = 2 + actions(s);
    int16_t foot[2] = {1, (int16_t)(-64 * buttons)};
    hp_cols(ui, 2, foot);
    hp_log(ui, lines, s->lines, NULL);
    hp_cols(ui, buttons, NULL);
    event = (sb_event)largest(event, act(ui, s));
    if (hp_press(ui, "MARK", NULL)) event = SB_MARK;
    if (hp_press(ui, s->menu ? "BACK" : "MENU", NULL)) s->menu = !s->menu;
    hp_done(ui);
    hp_done(ui);
    hp_done(ui);
    return event;
  }
  bool whole = s->menu || s->page == SB_ALL;
  hp_rows(ui, whole ? 2 : 4, whole ? brief : small);
  hp_cols(ui, 3, little);
  int32_t before = s->page, page = before;
  hp_select(ui, NULL, page_names, SB_PAGES, &page, NULL);
  if (whole)
    hp_skip(ui);
  else if (hp_press(ui, "ALL", NULL))
    page = SB_ALL;
  bool toggled = hp_press(ui, s->menu ? "BACK" : "MENU", NULL) != 0;
  hp_done(ui);
  if (whole) {
    event = s->menu ? menu_page(ui, s, false) : all_page(ui, s, false);
  } else {
    headline(ui, s);
    event = pages[s->page](ui, s, false);
    last_line(ui, s);
  }
  hp_done(ui);
  if (page != before) {
    s->page = page;
    s->menu = false;
  }
  if (toggled) s->menu = !s->menu;
  return event;
}
