idf_component_register(
    SRCS "main.c" "screen.c" "motion.c" "view.c" "../../ui/sideband_ui.c"
    INCLUDE_DIRS "."
    REQUIRES esp_wifi nvs_flash driver esp_timer esp_lcd
)
