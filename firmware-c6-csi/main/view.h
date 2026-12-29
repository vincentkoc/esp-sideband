#ifndef SIDEBAND_VIEW_H
#define SIDEBAND_VIEW_H

#include "../../ui/sideband_ui.h"
#include "motion.h"

enum { VIEW_POINT_US = 1000000, VIEW_RATE_US = 1000000 };

typedef struct {
  sb_csi csi;
  uint32_t point_us, rate_us;
  int packets;
} csi_view;

void view_reset(csi_view *v);
void view_packet(csi_view *v, const motion_meter *m, motion_result result, uint32_t at_us);
void view_refresh(csi_view *v, const motion_meter *m, uint8_t channel, uint32_t now_us);

#endif
