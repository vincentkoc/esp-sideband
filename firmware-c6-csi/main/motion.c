#include "motion.h"

#include <math.h>
#include <stdlib.h>
#include <string.h>

enum { LAG_US = 200000, GAP_US = 300000, HOLD_US = 350000, CALIBRATION_US = 10000000, MIN_SAMPLES = 50, HEADER_BYTES = 4 };

static bool same(const motion_link *a, const motion_link *b) {
  return !memcmp(a->mac, b->mac, sizeof a->mac) && a->channel == b->channel && a->format == b->format && a->len == b->len;
}

static int ascending(const void *a, const void *b) {
  float x = *(const float *)a, y = *(const float *)b;
  return (x > y) - (x < y);
}

static float median(float *values, int n) {
  qsort(values, (size_t)n, sizeof *values, ascending);
  return n % 2 ? values[n / 2] : (values[n / 2 - 1] + values[n / 2]) / 2;
}

void motion_reset(motion_meter *m) {
  uint32_t events = m->events;
  memset(m, 0, sizeof *m);
  m->events = events;
}

void motion_tick(motion_meter *m, uint32_t now_us) {
  uint32_t quiet = now_us - m->last_us;
  if (m->phase != MOTION_SEARCHING && quiet < 1u << 31 && quiet >= MOTION_SILENCE_US) motion_reset(m);
}

static void choose(motion_meter *m, const motion_link *link) {
  int at = 0;
  while (at < m->links && !same(&m->seen[at].link, link)) at++;
  if (at == m->links && at < MOTION_LINKS) m->seen[m->links++].link = *link;
  if (at < MOTION_LINKS) m->seen[at].packets++;
  if (++m->watched < MOTION_LOCK_PACKETS) return;
  int best = 0;
  for (int i = 1; i < m->links; i++)
    if (m->seen[i].packets > m->seen[best].packets) best = i;
  m->link = m->seen[best].link;
  m->values = (m->link.len - HEADER_BYTES) / 2;
  m->phase = MOTION_CALIBRATING;
}

static bool normalize(const int8_t *iq, int values, float *out) {
  float energy = 0;
  for (int i = 0; i < values; i++) {
    float re = iq[HEADER_BYTES + 2 * i], im = iq[HEADER_BYTES + 2 * i + 1];
    energy += re * re + im * im;
    out[i] = sqrtf(re * re + im * im);
  }
  if (energy <= 0) return false;
  float scale = 1 / sqrtf(energy);
  for (int i = 0; i < values; i++) out[i] *= scale;
  return true;
}

static void learn(motion_meter *m, float score) {
  if (!m->samples) m->start_us = m->clock_us;
  if (m->samples < MOTION_SAMPLES) m->sample[m->samples++] = score;
  if (m->clock_us - m->start_us < CALIBRATION_US || m->samples < MIN_SAMPLES) return;
  float center = median(m->sample, m->samples);
  for (int i = 0; i < m->samples; i++) m->spread[i] = fabsf(m->sample[i] - center);
  m->limit = center + fmaxf(0.04f, 8 * median(m->spread, m->samples));
  m->phase = MOTION_WATCHING;
}

static void watch(motion_meter *m, float score) {
  bool over = score > m->limit;
  m->score = score;
  m->streak = over ? m->streak + 1 : 0;
  if (over) m->hold_us = m->clock_us + HOLD_US;
  if (!m->active && m->streak >= 3) {
    m->events++;
    m->active = true;
  } else if (m->clock_us >= m->hold_us && score < m->limit * 0.8f) {
    m->active = false;
  }
  if (m->active) m->moved_us = m->clock_us;
}

static void interrupted(motion_meter *m) {
  m->vectors = m->recents = m->next_recent = m->streak = 0;
  m->active = false;
  if (m->phase == MOTION_CALIBRATING) m->samples = 0;
}

motion_result motion_feed(motion_meter *m, const motion_link *link, uint32_t at_us, const int8_t *iq) {
  if (link->len < 64 || link->len % 2 || (link->len - HEADER_BYTES) / 2 > MOTION_VALUES) return MOTION_IGNORED;
  motion_tick(m, at_us);
  if (m->phase == MOTION_SEARCHING) {
    choose(m, link);
    m->last_us = at_us;
    return MOTION_IGNORED;
  }
  if (!same(&m->link, link)) return MOTION_IGNORED;
  uint32_t step = at_us - m->last_us;
  if (step >= 1u << 31 || (m->vectors && step < MOTION_SPACING_US)) return MOTION_IGNORED;

  float value[MOTION_VALUES] = {0};
  if (!normalize(iq, m->values, value)) return MOTION_IGNORED;
  m->last_us = at_us;
  m->clock_us += step;
  if (step > GAP_US) interrupted(m);

  int slot = (m->oldest + m->vectors) % MOTION_VECTORS;
  m->vector[slot].at_us = m->clock_us;
  memcpy(m->vector[slot].value, value, sizeof value);
  m->vectors++;
  while (m->vectors > 1 && m->clock_us - m->vector[(m->oldest + 1) % MOTION_VECTORS].at_us >= LAG_US) {
    m->oldest = (m->oldest + 1) % MOTION_VECTORS;
    m->vectors--;
  }
  if (m->clock_us - m->vector[m->oldest].at_us < LAG_US) return MOTION_ACCEPTED;

  float distance = 0;
  for (int i = 0; i < m->values; i++) {
    float change = value[i] - m->vector[m->oldest].value[i];
    distance += change * change;
  }
  m->recent[m->next_recent] = sqrtf(distance);
  m->next_recent = (m->next_recent + 1) % 5;
  if (m->recents < 5 && ++m->recents < 5) return MOTION_ACCEPTED;

  float sorted[5];
  memcpy(sorted, m->recent, sizeof sorted);
  float score = median(sorted, 5);
  if (m->phase == MOTION_CALIBRATING) learn(m, score);
  if (m->phase != MOTION_WATCHING) return MOTION_ACCEPTED;
  watch(m, score);
  return MOTION_SCORED;
}

int motion_calibrated_percent(const motion_meter *m) {
  if (m->phase == MOTION_WATCHING) return 100;
  if (m->phase == MOTION_SEARCHING || !m->samples) return 0;
  uint64_t percent = (m->clock_us - m->start_us) * 100 / CALIBRATION_US;
  return percent < 99 ? (int)percent : 99;
}
