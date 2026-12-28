// Host stand-in for wled00/wled.h, for the GIF heap harness (harness.cpp) and the verbatim image_loader.cpp.
// WLED code here is copied verbatim by fleet/check_image_heap.py (gen/); this header supplies only plumbing: the build flags the
// fleet's classic-ESP32 image has, the clock, the file system model, the heap probes and a WS2812FX fixture that holds
// the members the verbatim service()/purgeSegments()/resetSegments()/setTransitionMode() and the heap guard touch.
#pragma once
#define ARDUINO_ARCH_ESP32 1
#define CONFIG_IDF_TARGET_ESP32 1
#define WLED_ENABLE_GIF 1
#include "Arduino.h"
#include <vector>
#include <memory>
#include <string>

class String {  // Segment::setName(const String&) only
  std::string s;
 public:
  String(const char *c = "") : s(c) {}
  const char *c_str() const { return s.c_str(); }
};
struct CRGB { uint8_t r = 0, g = 0, b = 0; };
struct CRGBPalette16 { CRGB entries[16]; };

#define DEBUG_PRINT(x)
#define DEBUG_PRINTLN(x)
#define DEBUG_PRINTF_P(...)
#define DEBUGFX_PRINT(x)
#define DEBUGFX_PRINTLN(x)
#define DEBUGFX_PRINTF_P(...)

#include "gen/const_part.h"

extern byte errorFlag;
extern byte realtimeMode;
extern bool realtimeRespectLedMaps;
extern bool stateChanged;
extern uint8_t blendingStyle;
extern std::vector<int> customPalettes, usermodPalettes;  // only size() is read (Segment::setPalette)
void *allocate_buffer(size_t size, uint32_t type);
void p_free(void *p);
void d_free(void *p);
size_t getContiguousFreeHeap();  // model: harness.cpp
#define MALLOC_CAP_INTERNAL (1 << 11)
#define MALLOC_CAP_8BIT (1 << 2)
#define MALLOC_CAP_SPIRAM (1 << 10)
#define MALLOC_CAP_DEFAULT (1 << 12)
void *heap_caps_malloc(size_t size, uint32_t caps);  // esp_heap_caps.h; harness.cpp
void *heap_caps_malloc_prefer(size_t size, size_t num, ...);
void heap_caps_free(void *p);
bool esp_ptr_internal(const void *p);  // soc/soc_memory_types.h
size_t getFreeHeapSize();
uint32_t color_blend(uint32_t, uint32_t, uint8_t);
uint32_t color_blend16(uint32_t, uint32_t, uint16_t);
uint32_t color_add(uint32_t, uint32_t, bool);
uint32_t color_fade(uint32_t, uint8_t, bool);
int16_t extractModeDefaults(uint8_t mode, const char *segVar);
uint32_t sqrt32_bw(uint32_t x);       // used by Segment::virtualLength() for arc mapping only
int getPinwheelLength(int w, int h);  // ... and for pinwheel mapping only

class Segment;
byte renderImageToSegment(Segment &seg);  // fcn_declare.h
void endImagePlayback(Segment *seg);

#include "gen/fx_region.h"

// ---- file system model: Arduino-ESP32 2.0.18 File over esp_littlefs (allocation footprint, see harness.cpp) ----
struct FileModel;
class File {
  FileModel *p = nullptr;
 public:
  File() = default;
  explicit File(FileModel *m);
  File(const File &o);
  File &operator=(const File &o);
  ~File();
  explicit operator bool() const;
  int read();
  size_t read(uint8_t *buf, size_t n);
  bool seek(uint32_t pos);
  size_t position() const;
  size_t size() const;
  bool setBufferSize(size_t size);
  void close();
};
struct FSModel {
  File open(const char *path, const char *mode);
};
extern FSModel WLED_FS;

// ---- WS2812FX fixture: members of wled00/FX.h class WS2812FX that the verbatim functions use ----
class WS2812FX {
 public:
  typedef void (*mode_ptr)();
  typedef bool (*output_gamma_mode)(uint8_t);
  bool isMatrix = true;
  std::vector<Segment> _segments;
  std::vector<mode_ptr> _mode = std::vector<mode_ptr>(256, nullptr);
  output_gamma_mode _outputGammaBypassMode = nullptr;
  Segment *_currentSegment = nullptr;
  unsigned _segment_index = 0;
  unsigned long now = 0, timebase = 0, _lastServiceShow = 0;
  uint16_t _frametime = 25, _frametimeOverride = 0, _targetFps = 40, _transitionDur = 750, _length = 480;
  uint8_t _mainSegment = 0;
  bool _triggered = false, _suspend = false, _isServicing = false;
  unsigned shows = 0;

  WS2812FX();
  ~WS2812FX() { _segments.clear(); }
  void service();
  uint8_t getActiveSegmentsNum() const;
  void purgeSegments();
  void resetSegments();
  void setTransitionMode(bool t);
  void show() { shows++; }
  bool isServicing() const { return _isServicing; }
  bool isSuspended() const { return _suspend; }
  void suspend() { _suspend = true; }
  void resume() { _suspend = false; }
  void waitForIt() {}
  bool isUpdating() const { return false; }
  void setMainSegmentId(unsigned n) { _mainSegment = n; }
  unsigned getMainSegmentId() const { return _mainSegment; }
  uint16_t getTransition() const { return _transitionDur; }
  void setTransition(uint16_t t) { _transitionDur = t; }
  uint8_t getModeCount() const { return 255; }
  const char *getModeData(uint8_t) const { return "fx"; }
  size_t getSegmentsNum() const { return _segments.size(); }
  Segment *getSegments() { return _segments.data(); }
  Segment &getSegment(unsigned id) { return _segments[id]; }
  unsigned getLengthTotal() const { return _length; }
};
extern WS2812FX strip;
