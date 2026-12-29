// 2.4 GHz high-power PA supplied from 3.3 V, 10 us ramp.
#ifndef SL_RAIL_UTIL_PA_CONFIG_H
#define SL_RAIL_UTIL_PA_CONFIG_H
#include "rail_types.h"
#define SL_RAIL_UTIL_PA_POWER_DECI_DBM      100
#define SL_RAIL_UTIL_PA_RAMP_TIME_US        10
#define SL_RAIL_UTIL_PA_VOLTAGE_MV          3300
#define SL_RAIL_UTIL_PA_SELECTION_2P4GHZ    RAIL_TX_POWER_MODE_2P4GIG_HP
#define SL_RAIL_UTIL_PA_SELECTION_SUBGHZ    RAIL_TX_POWER_MODE_NONE
#define SL_RAIL_UTIL_PA_CURVE_HEADER        "pa_curves_efr32.h"
#define SL_RAIL_UTIL_PA_CURVE_TYPES         "pa_curve_types_efr32.h"
#define SL_RAIL_UTIL_PA_CALIBRATION_ENABLE  1
#endif
