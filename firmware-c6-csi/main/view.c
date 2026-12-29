#include "view.h"

#include <string.h>

static int32_t ten_thousandths(float value) { return (int32_t)(value * 10000 + 0.5f); }

void view_reset(csi_view *v) { memset(v, 0, sizeof *v); }

static void add_point(sb_csi *c) {
  memmove(c->history, c->history + 1, (SB_COLS - 1) * sizeof *c->history);
  c->history[SB_COLS - 1] = 0;
  c->scores = SB_COLS;
}

void view_packet(csi_view *v, const motion_meter *m, motion_result result, uint32_t at_us) {
  if (result == MOTION_IGNORED) return;
  v->packets++;
  if (result != MOTION_SCORED) return;
  if (!v->csi.scores || at_us - v->point_us >= VIEW_POINT_US) {
    v->point_us = at_us;
    add_point(&v->csi);
  }
  int32_t *newest = &v->csi.history[SB_COLS - 1], score = ten_thousandths(m->score);
  if (score > *newest) *newest = score;
}

void view_refresh(csi_view *v, const motion_meter *m, uint8_t channel, uint32_t now_us) {
  static const sb_phase phases[] = {
      [MOTION_SEARCHING] = SB_SEARCHING, [MOTION_CALIBRATING] = SB_CALIBRATING, [MOTION_WATCHING] = SB_WATCHING};
  uint32_t passed = now_us - v->rate_us;
  if (passed >= VIEW_RATE_US) {
    v->csi.packets_per_s10 = (int32_t)((uint64_t)v->packets * 10000000 / passed);
    v->packets = 0;
    v->rate_us = now_us;
  }
  v->csi.phase = phases[m->phase];
  v->csi.channel = channel;
  v->csi.score = ten_thousandths(m->score);
  v->csi.limit = ten_thousandths(m->limit);
  v->csi.events = (int32_t)m->events;
  v->csi.motion = m->active;
  v->csi.quiet_ms = m->moved_us ? (int32_t)((m->clock_us - m->moved_us) / 1000) : SB_UNKNOWN;
  v->csi.calibrated_percent = motion_calibrated_percent(m);
}
