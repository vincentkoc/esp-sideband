#ifndef SIDEBAND_SCREEN_H
#define SIDEBAND_SCREEN_H

#include <stdbool.h>
#include <stdint.h>

#define CSI_MAX_BYTES 512

typedef struct {
    uint32_t seq;
    uint32_t timestamp;
    uint8_t  mac[6];
    int8_t   rssi;
    uint8_t  rate;
    int8_t   noise_floor;
    uint8_t  channel;
    uint16_t sig_len;
    uint8_t  fmt;
    uint16_t len;
    uint8_t  first_word_invalid;
    int8_t   buf[CSI_MAX_BYTES];
} csi_item_t;

bool screen_start(uint8_t channel);
void screen_tuned(uint8_t channel);
void screen_packet(const csi_item_t *item);

#endif
