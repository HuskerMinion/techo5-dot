// Host link: USART0, TX PA0, RX PA1, no flow control (lines not connected).
#ifndef SL_UARTDRV_USART_VCOM_CONFIG_H
#define SL_UARTDRV_USART_VCOM_CONFIG_H
#include "em_usart.h"
#define SL_UARTDRV_USART_VCOM_BAUDRATE          115200
#define SL_UARTDRV_USART_VCOM_PARITY            usartNoParity
#define SL_UARTDRV_USART_VCOM_STOP_BITS         usartStopbits1
#define SL_UARTDRV_USART_VCOM_FLOW_CONTROL_TYPE uartdrvFlowControlNone
#define SL_UARTDRV_USART_VCOM_OVERSAMPLING      usartOVS4
#define SL_UARTDRV_USART_VCOM_MVDIS             false
#define SL_UARTDRV_USART_VCOM_RX_BUFFER_SIZE    6
#define SL_UARTDRV_USART_VCOM_TX_BUFFER_SIZE    6
#define SL_UARTDRV_USART_VCOM_PERIPHERAL        USART0
#define SL_UARTDRV_USART_VCOM_PERIPHERAL_NO     0
#define SL_UARTDRV_USART_VCOM_TX_PORT           gpioPortA
#define SL_UARTDRV_USART_VCOM_TX_PIN            0
#define SL_UARTDRV_USART_VCOM_TX_LOC            0
#define SL_UARTDRV_USART_VCOM_RX_PORT           gpioPortA
#define SL_UARTDRV_USART_VCOM_RX_PIN            1
#define SL_UARTDRV_USART_VCOM_RX_LOC            0
#endif
