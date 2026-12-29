// 38.4 MHz crystal. The factory trim token, when present, replaces CTUNE.
#ifndef SL_DEVICE_INIT_HFXO_CONFIG_H
#define SL_DEVICE_INIT_HFXO_CONFIG_H
#define SL_DEVICE_INIT_HFXO_MODE           cmuOscMode_Crystal
#define SL_DEVICE_INIT_HFXO_FREQ           38400000
#define SL_DEVICE_INIT_HFXO_PRECISION      50
#define SL_DEVICE_INIT_HFXO_CTUNE          332
#define SL_DEVICE_INIT_HFXO_AUTOSTART      false
#define SL_DEVICE_INIT_HFXO_AUTOSELECT     false
#endif
