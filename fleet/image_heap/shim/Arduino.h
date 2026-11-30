// Host stand-in for the parts of Arduino.h that AnimatedGIF, GifDecoder and the extracted WLED code use.
// The clock is the harness's fixture clock (harness.cpp); nothing here allocates.
#pragma once
#include <cstdint>
#include <cstring>
#include <cstdlib>
#include <cstdio>
#include <cmath>
#include <algorithm>
#include <new>

typedef uint8_t byte;
typedef bool boolean;

unsigned long millis();
unsigned long micros();
void delay(unsigned long ms);
void yield();

#define PROGMEM
#ifndef memcpy_P
#define memcpy_P memcpy
#endif
#define PSTR(s) (s)
#define F(s) (s)
#define FPSTR(s) (s)
#define pgm_read_byte(p) (*(const uint8_t *)(p))
#define pgm_read_word(p) (*(const uint16_t *)(p))
#define pgm_read_dword(p) (*(const uint32_t *)(p))
#define strncmp_P strncmp
#define strcmp_P strcmp
#define strlen_P strlen
#define strcpy_P strcpy
#define strncpy_P strncpy
#define strcat_P strcat
#define IRAM_ATTR
#define WLED_O2_ATTR
using std::max;
using std::min;
#define constrain(amt, low, high) ((amt) < (low) ? (low) : ((amt) > (high) ? (high) : (amt)))
