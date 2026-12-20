/*
 * ESP-Sideband receive-only passive Wi-Fi CSI sniffer for Seeed Studio XIAO ESP32-C6.
 * Never associates or transmits. Emits 15-field Espressif-compatible CSI_DATA CSV.
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "freertos/queue.h"
#include "driver/gpio.h"
#include "esp_event.h"
#include "esp_log.h"
#include "esp_timer.h"
#include "esp_wifi.h"
#include "nvs_flash.h"

#define XIAO_C6_RF_SW_EN_GPIO   GPIO_NUM_3
#define XIAO_C6_RF_ANT_SEL_GPIO GPIO_NUM_14
#define CSI_MAX_BYTES           512
#define CSI_QUEUE_LEN           32
#define DEFAULT_CHANNEL         11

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

static QueueHandle_t s_csi_queue = NULL;
static volatile uint32_t s_seq = 0;
static volatile uint8_t s_channel = DEFAULT_CHANNEL;

static void select_xiao_onboard_antenna(void)
{
    gpio_config_t cfg = {
        .pin_bit_mask = (1ULL << XIAO_C6_RF_SW_EN_GPIO) | (1ULL << XIAO_C6_RF_ANT_SEL_GPIO),
        .mode = GPIO_MODE_OUTPUT,
        .pull_up_en = GPIO_PULLUP_DISABLE,
        .pull_down_en = GPIO_PULLDOWN_DISABLE,
        .intr_type = GPIO_INTR_DISABLE,
    };
    gpio_config(&cfg);
    gpio_set_level(XIAO_C6_RF_SW_EN_GPIO, 0);
    vTaskDelay(pdMS_TO_TICKS(100));
    gpio_set_level(XIAO_C6_RF_ANT_SEL_GPIO, 0);
    vTaskDelay(pdMS_TO_TICKS(20));
}

static void promiscuous_rx_cb(void *buf, wifi_promiscuous_pkt_type_t type)
{
    (void)buf;
    (void)type;
}

static void wifi_csi_rx_cb(void *ctx, wifi_csi_info_t *info)
{
    (void)ctx;
    if (!info || !info->buf || info->len < 64 || info->len > CSI_MAX_BYTES || (info->len & 1)) {
        return;
    }
    csi_item_t item;
    item.seq = ++s_seq;
    item.timestamp = (uint32_t)esp_timer_get_time();
    memcpy(item.mac, info->mac, 6);
    item.rssi = info->rx_ctrl.rssi;
    item.rate = info->rx_ctrl.rate;
    item.noise_floor = info->rx_ctrl.noise_floor;
    item.channel = info->rx_ctrl.channel ? info->rx_ctrl.channel : s_channel;
    item.sig_len = info->rx_ctrl.sig_len;
#if CONFIG_SOC_WIFI_MAC_VERSION_NUM == 3
    item.fmt = info->rx_ctrl.cur_bb_format;
#else
    item.fmt = 1;
#endif
    item.len = info->len;
    item.first_word_invalid = info->first_word_invalid ? 1 : 0;
    memcpy(item.buf, info->buf, info->len);
    xQueueSend(s_csi_queue, &item, 0);
}

static void csi_printer_task(void *arg)
{
    (void)arg;
    static char line[4096];
    csi_item_t item;
    while (true) {
        if (xQueueReceive(s_csi_queue, &item, portMAX_DELAY) != pdTRUE) {
            continue;
        }
        int pos = snprintf(
            line, sizeof(line),
            "CSI_DATA,%lu,%02x:%02x:%02x:%02x:%02x:%02x,%d,%u,%d,0,0,%u,%lu,%u,%u,%u,%u,\"[",
            (unsigned long)item.seq,
            item.mac[0], item.mac[1], item.mac[2], item.mac[3], item.mac[4], item.mac[5],
            (int)item.rssi, (unsigned)item.rate, (int)item.noise_floor,
            (unsigned)item.channel, (unsigned long)item.timestamp,
            (unsigned)item.sig_len, (unsigned)item.fmt,
            (unsigned)item.len, (unsigned)item.first_word_invalid
        );
        if (pos < 0 || pos >= (int)sizeof(line) - 16) {
            continue;
        }
        for (uint16_t i = 0; i < item.len && pos < (int)sizeof(line) - 16; i++) {
            pos += snprintf(line + pos, sizeof(line) - (size_t)pos,
                            i ? ",%d" : "%d", (int)item.buf[i]);
        }
        if (pos < (int)sizeof(line) - 4) {
            line[pos++] = ']';
            line[pos++] = '"';
            line[pos++] = '\n';
            fwrite(line, 1, (size_t)pos, stdout);
            fflush(stdout);
        }
    }
}

void app_main(void)
{
    esp_err_t ret = nvs_flash_init();
    if (ret == ESP_ERR_NVS_NO_FREE_PAGES || ret == ESP_ERR_NVS_NEW_VERSION_FOUND) {
        ESP_ERROR_CHECK(nvs_flash_erase());
        ret = nvs_flash_init();
    }
    ESP_ERROR_CHECK(ret);

    select_xiao_onboard_antenna();

    s_csi_queue = xQueueCreate(CSI_QUEUE_LEN, sizeof(csi_item_t));
    configASSERT(s_csi_queue != NULL);
    xTaskCreate(csi_printer_task, "csi_print", 6144, NULL, 5, NULL);

    ESP_ERROR_CHECK(esp_netif_init());
    ESP_ERROR_CHECK(esp_event_loop_create_default());

    wifi_init_config_t cfg = WIFI_INIT_CONFIG_DEFAULT();
    ESP_ERROR_CHECK(esp_wifi_init(&cfg));
    ESP_ERROR_CHECK(esp_wifi_set_storage(WIFI_STORAGE_RAM));
    ESP_ERROR_CHECK(esp_wifi_set_mode(WIFI_MODE_STA));
    ESP_ERROR_CHECK(esp_wifi_start());
    ESP_ERROR_CHECK(esp_wifi_set_ps(WIFI_PS_NONE));

    wifi_promiscuous_filter_t filt = {
        .filter_mask = WIFI_PROMIS_FILTER_MASK_MGMT | WIFI_PROMIS_FILTER_MASK_DATA,
    };
    ESP_ERROR_CHECK(esp_wifi_set_promiscuous_filter(&filt));
    ESP_ERROR_CHECK(esp_wifi_set_promiscuous_rx_cb(promiscuous_rx_cb));
    ESP_ERROR_CHECK(esp_wifi_set_promiscuous(true));
    ESP_ERROR_CHECK(esp_wifi_set_channel(s_channel, WIFI_SECOND_CHAN_NONE));

    wifi_csi_config_t csi_cfg = {0};
    csi_cfg.enable = 1;
    csi_cfg.acquire_csi_legacy = 1;
    csi_cfg.acquire_csi_ht20 = 1;
    csi_cfg.acquire_csi_ht40 = 0;
    csi_cfg.acquire_csi_su = 0;
    csi_cfg.acquire_csi_mu = 0;
    csi_cfg.acquire_csi_dcm = 0;
    csi_cfg.acquire_csi_beamformed = 0;
    csi_cfg.val_scale_cfg = 0;
    csi_cfg.dump_ack_en = 0;
    ESP_ERROR_CHECK(esp_wifi_set_csi_config(&csi_cfg));
    ESP_ERROR_CHECK(esp_wifi_set_csi_rx_cb(wifi_csi_rx_cb, NULL));
    ESP_ERROR_CHECK(esp_wifi_set_csi(true));

    printf("ESP_SIDEBAND_C6_CSI_READY ch=%u\n", (unsigned)s_channel);
    fflush(stdout);

    char cmd[64];
    while (true) {
        if (fgets(cmd, sizeof(cmd), stdin) != NULL) {
            int ch = 0;
            if (strncmp(cmd, "PING", 4) == 0) {
                printf("SB/CSI PONG ch=%u\n", (unsigned)s_channel);
                fflush(stdout);
            } else if (sscanf(cmd, "CH %d", &ch) == 1 && ch >= 1 && ch <= 13) {
                if (esp_wifi_set_channel((uint8_t)ch, WIFI_SECOND_CHAN_NONE) == ESP_OK) {
                    s_channel = (uint8_t)ch;
                    printf("OK CH %d\n", ch);
                    fflush(stdout);
                }
            }
        } else {
            clearerr(stdin);
            vTaskDelay(pdMS_TO_TICKS(50));
        }
    }
}
