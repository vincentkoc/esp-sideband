#ifndef SIDEBAND_MOTION_H
#define SIDEBAND_MOTION_H

#include <stdbool.h>
#include <stdint.h>

enum {
  MOTION_VALUES = 254,
  MOTION_VECTORS = 24,
  MOTION_LINKS = 16,
  MOTION_LOCK_PACKETS = 25,
  MOTION_SAMPLES = 1100,
  MOTION_SPACING_US = 10000,
  MOTION_SILENCE_US = 10000000,
};

typedef enum { MOTION_SEARCHING, MOTION_CALIBRATING, MOTION_WATCHING } motion_phase;
typedef enum { MOTION_IGNORED, MOTION_ACCEPTED, MOTION_SCORED } motion_result;

typedef struct {
  uint8_t mac[6], channel, format;
  uint16_t len;
} motion_link;

typedef struct {
  motion_phase phase;
  motion_link link;
  struct {
    motion_link link;
    uint8_t packets;
  } seen[MOTION_LINKS];
  int links, watched;

  uint32_t last_us;
  uint64_t clock_us, start_us, hold_us, moved_us;
  struct {
    uint64_t at_us;
    float value[MOTION_VALUES];
  } vector[MOTION_VECTORS];
  int values, oldest, vectors;

  float recent[5];
  int recents, next_recent;
  float sample[MOTION_SAMPLES], spread[MOTION_SAMPLES];
  int samples, streak;
  float score, limit;
  bool active;
  uint32_t events;
} motion_meter;

void motion_reset(motion_meter *m);
void motion_tick(motion_meter *m, uint32_t now_us);
motion_result motion_feed(motion_meter *m, const motion_link *link, uint32_t at_us, const int8_t *iq);
int motion_calibrated_percent(const motion_meter *m);

#endif
