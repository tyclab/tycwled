// GIF heap harness: WLED 16.0.1's Image effect, segment life cycle, service loop and heap guard on the host, with every
// allocation traced, driven through the theme cycle Home Assistant's squid_lamps script sends to an Exoy lamp.
//
// Verbatim WLED code (copied by fleet/check_image_heap.py into gen/): class Segment and the FX.h defines, the Segment copy/move/reset/
// transition/setter functions, WS2812FX::service/purgeSegments/resetSegments/setTransitionMode, mode_image, the heap
// guard of WLED::loop(), and image_loader.cpp (compiled as its own unit), on the real GifDecoder/AnimatedGIF sources.
// Fixtures (this file, labelled): the clock, the pixel writers, the three non-image effects (they allocate nothing in
// WLED either), the JSON driver (the setter calls deserializeState()/deserializeSegment() make for HA's bodies, in their
// order), the file system's allocation footprint and the heap probes.
//
// Heap probes: the classic ESP32 has no host equivalent, so getContiguousFreeHeap()/getFreeHeapSize() are a model:
// the device's own readings in the look without an image (TycDodecaLinks status line 2026-11-29 19:16:08 UTC, preset 6:
// heap=82536 blk=69620) minus what the traced 8-bit-heap allocations have grown since that state. Buffers WLED asks for
// with BFRALLOC_NOBYTEACCESS (segment pixels) go to the 32-bit-only region first on the classic ESP32
// (util.cpp allocate_buffer(), heap_caps_malloc_prefer(MALLOC_CAP_32BIT, ...)) and are traced apart.
#include "wled.h"
#include <AnimatedGIF.h>
#include <cassert>
#include <cinttypes>
#include <fstream>
#include <map>
#include <string>

// ----------------------------------------------------------------------------------------------------------- tracing
#ifndef HARNESS_TRACE
#define HARNESS_TRACE 1
#endif
static bool g_trace = false;
static bool g_enforceOom = false;  // lowload: an 8-bit-heap request larger than the model's largest block fails
static long modelLargest();
static int g_kind = 0;  // 0: 8-bit heap (DRAM), 1: 32-bit-only region
static long g_live[2] = {0, 0}, g_peak[2] = {0, 0}, g_count[2] = {0, 0};
static long g_gifLive = 0, g_gifAllocs = 0, g_gifFrees = 0;  // blocks of exactly sizeof(AnimatedGIF)

#if HARNESS_TRACE
extern "C" void *__libc_malloc(size_t);
extern "C" void __libc_free(void *);
extern "C" void *__libc_calloc(size_t, size_t);
extern "C" void *__libc_realloc(void *, size_t);
namespace {
struct Rec { void *p; size_t n; int kind; };
constexpr size_t kSlots = 1u << 16;
Rec g_tab[kSlots];
void *const kTomb = reinterpret_cast<void *>(1);
size_t slot(void *p) { return (reinterpret_cast<uintptr_t>(p) >> 4) * 2654435761u & (kSlots - 1); }
void track(void *p, size_t n) {
  size_t i = slot(p);
  while (g_tab[i].p && g_tab[i].p != kTomb) i = (i + 1) & (kSlots - 1);
  g_tab[i] = {p, n, g_kind};
  g_live[g_kind] += n; g_count[g_kind]++;
  if (g_live[g_kind] > g_peak[g_kind]) g_peak[g_kind] = g_live[g_kind];
  if (n == sizeof(AnimatedGIF)) { g_gifLive++; g_gifAllocs++; }
}
void untrack(void *p) {
  size_t i = slot(p);
  for (size_t k = 0; k < kSlots && g_tab[i].p; k++, i = (i + 1) & (kSlots - 1)) {
    if (g_tab[i].p == p) {
      g_live[g_tab[i].kind] -= g_tab[i].n; g_count[g_tab[i].kind]--;
      if (g_tab[i].n == sizeof(AnimatedGIF)) { g_gifLive--; g_gifFrees++; }
      g_tab[i].p = kTomb;
      return;
    }
  }
}
}  // namespace
extern "C" void *malloc(size_t n) {
  if (g_trace && g_enforceOom && g_kind == 0 && (long)n > modelLargest()) return nullptr;
  void *p = __libc_malloc(n);
  if (p && g_trace) track(p, n);
  return p;
}
extern "C" void free(void *p) { if (p && g_trace) untrack(p); __libc_free(p); }
extern "C" void *calloc(size_t a, size_t b) { void *p = __libc_calloc(a, b); if (p && g_trace) track(p, a * b); return p; }
extern "C" void *realloc(void *p, size_t n) {
  if (p && g_trace) untrack(p);
  void *q = __libc_realloc(p, n);
  if (q && g_trace) track(q, n);
  return q;
}
#endif

// --------------------------------------------------------------------------------------------------------- heap model
constexpr long kDeviceFreeNoImage = 82536, kDeviceLargestNoImage = 69620;
static long g_base = 0;  // traced 8-bit-heap bytes in the reference state (look without an image)
static long g_minLargest = 1L << 30, g_minFree = 1L << 30;
static long modelLargest() { long v = kDeviceLargestNoImage - (g_live[0] - g_base); return v > 0 ? v : 0; }
static long modelFree() { long v = kDeviceFreeNoImage - (g_live[0] - g_base); return v > 0 ? v : 0; }
size_t getContiguousFreeHeap() { return (size_t)modelLargest(); }
size_t getFreeHeapSize() { return (size_t)modelFree(); }

// util.cpp allocate_buffer() for a classic ESP32 without PSRAM: 32-bit region for NOBYTEACCESS, else d_malloc() with
// validateFreeHeap() (an allocation that leaves less than MIN_HEAP_SIZE contiguous is given back).
void *allocate_buffer(size_t size, uint32_t type) {
  void *b;
  if (type & BFRALLOC_NOBYTEACCESS) { g_kind = 1; b = malloc(size); g_kind = 0; }
  else {
    b = malloc(size);
    if (b && getContiguousFreeHeap() < MIN_HEAP_SIZE) { free(b); b = nullptr; }
  }
  if (b && (type & BFRALLOC_CLEAR)) memset(b, 0, size);
  return b;
}
void p_free(void *p) { free(p); }
void d_free(void *p) { free(p); }

// ------------------------------------------------------------------------------------------------------ plain globals
static unsigned long g_ms = 1000;
unsigned long millis() { return g_ms; }
unsigned long micros() { return g_ms * 1000; }
void delay(unsigned long ms) { g_ms += ms; }
void yield() {}
byte errorFlag = 0, realtimeMode = 0;
bool realtimeRespectLedMaps = false, stateChanged = false, forceReconnect = false;
uint8_t blendingStyle = TRANSITION_FADE;
std::vector<int> customPalettes, usermodPalettes;
struct { bool isRunning() const { return false; } } Update;
uint32_t color_blend(uint32_t a, uint32_t b, uint8_t t) { return t > 127 ? b : a; }
uint32_t color_blend16(uint32_t a, uint32_t b, uint16_t t) { return t > 32767 ? b : a; }
uint32_t color_add(uint32_t a, uint32_t b, bool) { return a | b; }
uint32_t color_fade(uint32_t c, uint8_t, bool) { return c; }
int16_t extractModeDefaults(uint8_t, const char *) { return -1; }
uint32_t sqrt32_bw(uint32_t x) { return (uint32_t)std::sqrt((double)x); }
int getPinwheelLength(int w, int h) { return w + h; }  // HA sends no "fxdef"; only "pal" is read: none set

uint16_t Segment::maxWidth = 30, Segment::maxHeight = 16;  // one 30x16 matrix (fleet/overlays/exoy-links-domraem.json)
unsigned Segment::_usedSegmentData = 0;
unsigned Segment::_vLength = 0, Segment::_vWidth = 0, Segment::_vHeight = 0;
uint32_t Segment::_currentColors[NUM_COLORS] = {0, 0, 0};
CRGBPalette16 Segment::_currentPalette, Segment::_randomPalette, Segment::_newRandomPalette;
uint16_t Segment::_lastPaletteChange = 0, Segment::_nextPaletteBlend = 0;
bool Segment::_modeBlend = false;
uint16_t Segment::_clipStart = 0, Segment::_clipStop = 0;
uint8_t Segment::_clipStartY = 0, Segment::_clipStopY = 1;

// fixture Segment members (declared in the verbatim class, defined in FX_fcn.cpp/FX_2Dfcn.cpp with LED mapping that
// does not allocate): plain writes into the segment's own buffer
void Segment::beginDraw(uint16_t) { setDrawDimensions(); }
void Segment::refreshLightCapabilities() const { _capabilities = 0x01; }  // RGB
void Segment::loadPalette(CRGBPalette16 &, uint8_t) {}
void Segment::handleRandomPalette() {}
void Segment::setPixelColor(int n, uint32_t c) const { if (pixels && n >= 0 && n < (int)length()) pixels[n] = c; }
void Segment::setPixelColorXY(int x, int y, uint32_t c) const { setPixelColor(x + y * (int)width(), c); }
uint32_t Segment::getPixelColor(int n) const { return (pixels && n >= 0 && n < (int)length()) ? pixels[n] : 0; }
uint32_t Segment::getPixelColorXY(int x, int y) const { return getPixelColor(x + y * (int)width()); }
void Segment::fill(uint32_t c) const { for (int i = 0; i < (int)length(); i++) setPixelColor(i, c); }
void Segment::blur(uint8_t, bool) const {}
void Segment::blur2D(uint8_t, uint8_t, bool) const {}

#include "gen/fx_fcn_part.inc"
#include "gen/mode_image.inc"

static void fx_static() { SEGMENT.fill(SEGCOLOR(0)); }
static void fx_colorwaves() { SEGMENT.fill(0x203040u + (strip.now / 25 % 64)); }
static void fx_twinklefox() { SEGMENT.fill(0x402010u + (strip.now / 25 % 64)); }

WS2812FX::WS2812FX() {
  _mode[FX_MODE_STATIC] = fx_static;
  _mode[FX_MODE_IMAGE] = mode_image;
  _mode[FX_MODE_COLORWAVES] = fx_colorwaves;
  _mode[FX_MODE_TWINKLEFOX] = fx_twinklefox;
}
WS2812FX strip;

// WLED::loop()'s heap guard, verbatim, with its two statics
static int g_guardPurges = 0, g_guardResets = 0, g_guardPanics = 0;
static void heapGuard() {
  static uint16_t heapTime = 0;
  static uint8_t heapDanger = 0;
#include "gen/guard.inc"
  if (heapDanger == 15 && heapTime == (uint16_t)millis()) g_guardPurges++;
  if (heapDanger == 30 && heapTime == (uint16_t)millis()) g_guardResets++;
  if (heapDanger == 45 && heapTime == (uint16_t)millis()) g_guardPanics++;
}

// --------------------------------------------------------------------------------------------------- file system model
// Arduino-ESP32 2.0.18 VFSImpl::open() -> make_shared<VFSFileImpl> -> stat() + fopen() (newlib FILE from the glue table
// that boot already filled) -> esp_littlefs open (vfs_littlefs_file_t + its path) -> lfs_file_opencfg() (cache buffer)
// -> setvbuf(DEFAULT_FILE_BUFFER_SIZE) because esp_littlefs's stat() leaves st_blksize 0. Sizes from the DWARF of the
// installed firmware.elf (VFSFileImpl 88, vfs_littlefs_file_t 96), sdkconfig.h (CONFIG_LITTLEFS_CACHE_SIZE 512) and
// vfs_api.cpp (DEFAULT_FILE_BUFFER_SIZE 4096).
struct Blob { std::string path; std::vector<uint8_t> data; };
static std::vector<Blob> g_blobs;
constexpr size_t kVfsObj = 88 + 12, kLfsFile = 96, kLfsCache = 512, kStdio = 4096;
struct FileModel {
  int refs = 1;
  const Blob *blob = nullptr;
  size_t pos = 0;
  char *path = nullptr, *lfsPath = nullptr;
  void *lfsFile = nullptr, *lfsCache = nullptr, *stdioBuf = nullptr;
  bool open = false;
};
static_assert(sizeof(FileModel) <= kVfsObj, "model object must fit the device object it stands for");
static long g_fileOpens = 0, g_fileCloses = 0;
static void release(FileModel *m) {
  if (!m || --m->refs) return;
  if (m->open) { free(m->stdioBuf); free(m->lfsCache); free(m->lfsPath); free(m->lfsFile); m->open = false; g_fileCloses++; }
  free(m->path);
  m->~FileModel();
  free(m);
}
File::File(FileModel *m) : p(m) {}
File::File(const File &o) : p(o.p) { if (p) p->refs++; }
File &File::operator=(const File &o) { if (o.p) o.p->refs++; release(p); p = o.p; return *this; }
File::~File() { release(p); }
File::operator bool() const { return p && p->open; }
int File::read() { uint8_t b; return read(&b, 1) == 1 ? b : -1; }
size_t File::read(uint8_t *buf, size_t n) {
  if (!*this) return 0;
  size_t k = std::min(n, p->blob->data.size() - p->pos);
  memcpy(buf, p->blob->data.data() + p->pos, k);
  p->pos += k;
  return k;
}
bool File::seek(uint32_t pos) { if (!*this) return false; p->pos = std::min<size_t>(pos, p->blob->data.size()); return true; }
size_t File::position() const { return *this ? p->pos : 0; }
size_t File::size() const { return *this ? p->blob->data.size() : 0; }
bool File::setBufferSize(size_t n) {  // VFSFileImpl::setBufferSize -> setvbuf(_IOFBF, n): frees the malloc'd buffer, mallocs n
  if (!*this) return false;
  free(p->stdioBuf);
  p->stdioBuf = malloc(n);
  return true;
}
void File::close() { release(p); p = nullptr; }
File FSModel::open(const char *path, const char *) {
  const Blob *b = nullptr;
  for (auto &x : g_blobs) if (x.path == path) b = &x;
  if (!b) return File();
  char *temp = static_cast<char *>(malloc(strlen(path) + strlen("/littlefs") + 1));
  FileModel *m = new (malloc(kVfsObj)) FileModel();
  m->blob = b;
  m->path = strdup(path);
  m->lfsFile = malloc(kLfsFile);
  m->lfsPath = strdup(path);
  m->lfsCache = malloc(kLfsCache);
  m->stdioBuf = malloc(kStdio);
  m->open = true;
  free(temp);
  g_fileOpens++;
  return File(m);
}
FSModel WLED_FS;

// --------------------------------------------------------------------------------------------------------- the driver
static bool g_on = true;
static unsigned long g_fadeUntil = 0;
static std::vector<void *> g_stall;
static long g_stallBytes = 0;

static uint32_t pixelHash() {
  if (strip._segments.empty()) return 0;
  Segment &s = strip._segments[0];
  uint32_t h = 2166136261u;
  for (int i = 0; i < (int)s.length(); i++) { h ^= s.getPixelColor(i); h *= 16777619u; }
  return h;
}

static void tick() {  // one 25 ms pass of WLED::loop(): strip.service() unless off (offMode), then the heap guard
  g_ms += 25;
  if (g_on || g_ms < g_fadeUntil) strip.service();
  heapGuard();
  g_minLargest = std::min(g_minLargest, modelLargest());
  g_minFree = std::min(g_minFree, modelFree());
}
static void run(unsigned long ms) { for (unsigned long t = 0; t < ms; t += 25) tick(); }

struct Look {  // one segment object of a JSON body, the fields HA's squid_lamps / the lamp's presets 6 and 7 set
  const char *name; uint8_t fx, sx, ix, pal, m12; uint32_t col0;
};
const Look kSquid = {"squid-arms-30x16.gif", FX_MODE_IMAGE, 128, 0, 0, 0, 0x000000};   // squid.yaml image + lamp seg
const Look kPs6 = {"Exoy", FX_MODE_TWINKLEFOX, 100, 128, 9, 1, 0xFFA000};                // live presets.json "6"
const Look kPs7 = {"Exoy", FX_MODE_COLORWAVES, 60, 128, 13, 1, 0xFFA000};                // live presets.json "7"
const Look kTycstation = {"tycstation-8x8.gif", FX_MODE_IMAGE, 128, 0, 0, 0, 0x000000};  // another GIF, same effect

// deserializeState() then deserializeSegment() for segment 0, in their order; segments 1..31 ("stop": 0, absent on a
// one-segment lamp) return before touching anything. transitionDs: the body's "transition" (presets: 7), tt: "tt".
static void applyLook(const Look &l, int transitionDs, int tt) {
  if (!g_on) {  // "on": true on a lamp that is off: toggleOnOff(), stateUpdated() fades in over the transition
    g_on = true;
    strip.setTransitionMode(true);
  }
  if (transitionDs >= 0) strip.setTransition(transitionDs * 100);
  blendingStyle = 0;  // "bs": 0
  if (tt >= 0) strip.setTransition(tt * 100);
  strip.suspend();
  Segment &seg = strip.getSegment(0);
  seg.setName(l.name);
  if (seg.stop && l.m12 != seg.map1D2D) seg.clear();  // setGeometry() with unchanged bounds: clear on new m12, then
  seg.map1D2D = l.m12;                                 // set it and return before any reallocation
  seg.setOpacity(255);
  seg.setOption(SEG_OPTION_ON, true);
  seg.freeze = false;
  seg.setCCT(127);
  seg.setColor(0, l.col0);
  seg.setColor(1, BLACK);
  seg.setColor(2, BLACK);
  if (l.fx != seg.mode) seg.setMode(l.fx, false);
  seg.speed = l.sx;
  seg.intensity = l.ix;
  seg.setPalette(l.pal);
  seg.custom1 = 128; seg.custom2 = 128; seg.custom3 = 16;
  strip.resume();
  if (tt >= 0) strip.setTransition(700);  // jsonTransitionOnce: the lamp's own fade time (cfg "transition": 7) after
}
static void recallPreset(const Look &l) {  // {"ps": N}: handlePresets() reads the preset from presets.json first
  File f = WLED_FS.open("/presets.json", "r");
  uint8_t buf[64];
  while (f.read(buf, sizeof buf) == sizeof buf) {}
  f.close();
  applyLook(l, 7, -1);
}
static void turnOff() {  // {"on": false}: toggleOnOff(), stateUpdated() fades out over the transition, then offMode
  g_on = false;
  strip.setTransitionMode(true);
  g_fadeUntil = g_ms + strip.getTransition() + 50;
}

// ------------------------------------------------------------------------------------------------------------- report
// the report goes into a fixed buffer: a growing string would be traced as lamp heap
struct FixedBuf : std::streambuf {
  char b[1 << 20];
  FixedBuf() { setp(b, b + sizeof b); }
  size_t used() const { return pptr() - pbase(); }
};
static FixedBuf g_buf;
static std::ostream g_json(&g_buf);
static bool g_firstPhase = true;
static void phase(const char *name, int cycle) {
  const Segment *s = strip._segments.empty() ? nullptr : &strip._segments[0];
  g_json << (g_firstPhase ? "" : ",\n") << "    {\"phase\":\"" << name << "\",\"cycle\":" << cycle
         << ",\"t_s\":" << g_ms / 1000 << ",\"dram_delta\":" << (g_live[0] - g_base) << ",\"dram_blocks\":" << g_count[0]
         << ",\"iram_bytes\":" << g_live[1] << ",\"decoder_live\":" << g_gifLive << ",\"decoder_allocs\":" << g_gifAllocs
         << ",\"model_free\":" << modelFree() << ",\"model_largest\":" << modelLargest()
         << ",\"mode\":" << (s ? (int)s->mode : -1) << ",\"segments\":" << strip._segments.size()
         << ",\"in_transition\":" << (s && s->isInTransition() ? 1 : 0) << ",\"pixel_hash\":" << pixelHash()
         << ",\"error\":" << (int)errorFlag << "}";
  g_firstPhase = false;
}

static void setupLamp() {
  strip._segments.reserve(1);
  strip._segments.emplace_back(0, 30, 0, 16);
  strip._segments[0].refreshLightCapabilities();
  applyLook(kPs7, 7, -1);
  run(2000);
}

static void scenarioCycle(int cycles, bool withOff) {
  for (int c = 1; c <= cycles; c++) {
    applyLook(kSquid, -1, 0);  // squid.yaml: {"on":true,"tt":0,"seg":[image..., {id:1..3, stop:0}]}
    run(5000); phase("squid+5s", c);
    run(24 * 60 * 1000 - 5000); phase("squid_end", c);
    if (withOff && c == 3) {  // theme none: {"on": false}; the lamp keeps the image segment while dark
      turnOff();
      run(10 * 60 * 1000); phase("off_after_squid", c);
    }
    recallPreset(kPs6);
    run(500); phase("ps6+0.5s", c);
    run(4 * 60 * 1000 - 500); phase("ps6_end", c);
    recallPreset(kPs7);
    run(4 * 60 * 1000); phase("ps7_end", c);
  }
}

// a 45,580-byte allocation burst (52,852 - 7,272: the free heap before and at TycDodecaLinks' collapse,
// 2026-11-29 18:52:13 UTC) in 1,460-byte blocks over 10 s, held 12 s, released over 2 s, while the image plays
struct StallReport { long freesStalled = 0, allocsStalled = 0, allocsAfter = 0, minLargest = 0, minFree = 0; unsigned resumedFrames = 0; int modeAfter = -1; };
static StallReport scenarioStall(long target) {
  applyLook(kSquid, -1, 0);
  run(60000); phase("squid_before_stall", 0);
  g_minLargest = 1L << 30; g_minFree = 1L << 30;
  const long chunk = 1460;
  const long allocs0 = g_gifAllocs, frees0 = g_gifFrees;
  for (int i = 0; g_stallBytes < target; i++) {
    long n = std::min(chunk, target - g_stallBytes);
    g_stall.push_back(malloc(n));
    g_stallBytes += n;
    run(320);
  }
  phase("stall_full", 0);
  run(12000); phase("stall_held", 0);
  StallReport r;
  r.freesStalled = g_gifFrees - frees0;    // from the first stall block to the end of the hold
  r.allocsStalled = g_gifAllocs - allocs0;
  const long allocs1 = g_gifAllocs;
  for (void *p : g_stall) { free(p); run(62); }
  g_stall.clear(); g_stallBytes = 0;
  r.minLargest = g_minLargest; r.minFree = g_minFree;
  phase("stall_released", 0);
  run(5000);
  r.allocsAfter = g_gifAllocs - allocs1;
  uint32_t h = pixelHash();
  for (int i = 0; i < 400; i++) { tick(); uint32_t k = pixelHash(); if (k != h) { r.resumedFrames++; h = k; } }
  r.modeAfter = strip._segments.empty() ? -1 : strip._segments[0].mode;
  phase("after_stall_15s", 0);
  return r;
}

// Hypothesis check: does an image segment that WLED moves inside its vector (growth, erase of an inactive segment in
// front of it) leave the decoder behind (activeSeg pointing at a dead slot)? Run under ASan as well.
struct MoveReport { long decoderLiveMax = 0, decoderLiveAfterMove = 0, decoderLiveAfterErase = 0; long framesAfter = 0; };
static MoveReport scenarioMoves() {
  MoveReport r;
  strip._segments.clear();
  strip._segments.reserve(1);
  strip._segments.emplace_back(0, 30, 0, 8);   // rows 0-7, solid
  strip._segments[0].refreshLightCapabilities();
  run(200);
  strip._segments.emplace_back(0, 30, 8, 16);  // grows the vector: segment 0 moves
  strip._segments.back().refreshLightCapabilities();
  strip._segments.emplace_back(0, 30, 8, 16);  // third segment, will play the image; grows (and moves) again
  strip._segments.back().refreshLightCapabilities();
  Segment &img = strip._segments[2];
  img.setName("squid-arms-30x16.gif");
  img.setMode(FX_MODE_IMAGE);
  run(2000);
  r.decoderLiveMax = g_gifLive;
  strip._segments.reserve(8);                   // reallocation: every segment is move-constructed elsewhere
  run(2000);
  r.decoderLiveAfterMove = g_gifLive;
  r.decoderLiveMax = std::max(r.decoderLiveMax, g_gifLive);
  strip._segments[1].stop = 0;                  // segment 1 inactive: purgeSegments() erases it, the image moves down
  strip.purgeSegments();
  uint32_t h = pixelHash();
  for (int i = 0; i < 200; i++) { tick(); if (strip._segments.size() > 1) { uint32_t k = 0; Segment &s = strip._segments[1];
      for (int j = 0; j < (int)s.length(); j++) k = k * 31 + s.getPixelColor(j); if (k != h) { r.framesAfter++; h = k; } } }
  r.decoderLiveAfterErase = g_gifLive;
  r.decoderLiveMax = std::max(r.decoderLiveMax, g_gifLive);
  return r;
}

// A new image look arrives while something else holds the heap: the model's largest block is 20,000 bytes when HA's
// Squid body lands (the decoder alone is 23,988 bytes on the ESP32). Requests that do not fit fail (g_enforceOom); the
// image code is built with -fno-exceptions as on the lamp, so a failing new ends the process (SIGABRT), as it restarts
// the controller.
struct LowloadReport { long allocsWhileLow = 0, allocsAfter = 0; unsigned framesAfter = 0; int modeAfter = -1; };
static LowloadReport scenarioLowload() {
  LowloadReport r;
  g_enforceOom = true;
  long stall = 0;
  while (stall < kDeviceLargestNoImage - 20000) {
    long n = std::min(1460L, kDeviceLargestNoImage - 20000 - stall);
    void *p = malloc(n);
    if (!p) break;
    g_stall.push_back(p); stall += n;
    run(100);
  }
  phase("low_before_squid", 0);
  const long a0 = g_gifAllocs;
  applyLook(kSquid, -1, 0);
  run(5000);
  phase("squid_while_low", 0);
  r.allocsWhileLow = g_gifAllocs - a0;
  for (void *p : g_stall) { free(p); run(62); }
  g_stall.clear();
  run(3000);
  r.allocsAfter = g_gifAllocs - a0 - r.allocsWhileLow;
  uint32_t h = pixelHash();
  for (int i = 0; i < 400; i++) { tick(); uint32_t k = pixelHash(); if (k != h) { r.framesAfter++; h = k; } }
  r.modeAfter = strip._segments[0].mode;
  phase("after_low", 0);
  g_enforceOom = false;
  return r;
}

// One GIF replaces another while the heap is tight but above the floor: 20,000 bytes left in the largest block
// beside the playing GIF. The old decoder's block is what the new one fits; requests that do not fit fail.
struct SwapReport { long allocs = 0, largestBefore = 0; unsigned frames = 0; int mode = -1; };
static SwapReport scenarioSwap() {
  SwapReport r;
  g_enforceOom = true;
  applyLook(kSquid, -1, 0);
  run(5000);
  const long squeeze = modelLargest() - 20000;
  for (long done = 0; done < squeeze;) {
    long n = std::min(1460L, squeeze - done);
    void *p = malloc(n);
    if (!p) break;
    g_stall.push_back(p); done += n;
    run(100);
  }
  r.largestBefore = modelLargest();
  phase("squid_squeezed", 0);
  const long a0 = g_gifAllocs;
  applyLook(kTycstation, -1, 0);
  run(2000);
  r.allocs = g_gifAllocs - a0;
  uint32_t h = pixelHash();
  for (int i = 0; i < 400; i++) { tick(); uint32_t k = pixelHash(); if (k != h) { r.frames++; h = k; } }
  r.mode = strip._segments[0].mode;
  phase("tycstation_squeezed", 0);
  for (void *p : g_stall) free(p);
  g_stall.clear();
  g_enforceOom = false;
  return r;
}

int main(int argc, char **argv) {
  if (argc < 4) { fprintf(stderr, "usage: harness <gif> <presets.json> <scenario: cycle|stall|stall35|lowload|swap|moves> [second gif]\n"); return 2; }
  auto load = [](const char *src, const char *as) {
    std::ifstream in(src, std::ios::binary);
    if (!in) { fprintf(stderr, "cannot read %s\n", src); exit(2); }
    g_blobs.push_back({as, std::vector<uint8_t>((std::istreambuf_iterator<char>(in)), std::istreambuf_iterator<char>())});
  };
  g_blobs.reserve(3);
  load(argv[1], "/squid-arms-30x16.gif");
  load(argv[2], "/presets.json");
  if (argc > 4) load(argv[4], "/tycstation-8x8.gif");
  g_stall.reserve(64);  // harness storage stays out of the traced lamp heap
  const std::string sc = argv[3];
  g_json << "{\n  \"scenario\":\"" << sc << "\",\n  \"sizeof_AnimatedGIF_host\":" << sizeof(AnimatedGIF)
         << ",\n  \"phases\":[\n";
  g_trace = true;
  setupLamp();
  g_base = g_live[0];
  phase("reference_ps7", 0);
  if (sc == "cycle") {
    scenarioCycle(6, true);
    g_json << "\n  ]";
  } else if (sc == "stall" || sc == "stall35") {
    StallReport r = scenarioStall(sc == "stall" ? 45580 : 35000);
    g_json << "\n  ],\n  \"stall\":{\"decoder_frees_stalled\":" << r.freesStalled << ",\"decoder_allocs_stalled\":"
           << r.allocsStalled << ",\"decoder_allocs_after\":" << r.allocsAfter << ",\"min_model_largest\":" << r.minLargest << ",\"min_model_free\":" << r.minFree
           << ",\"frames_changed_10s_after\":" << r.resumedFrames << ",\"mode_after\":" << r.modeAfter << "}";
  } else if (sc == "swap") {
    SwapReport r = scenarioSwap();
    g_json << "\n  ],\n  \"swap\":{\"decoder_allocs\":" << r.allocs << ",\"largest_before\":" << r.largestBefore
           << ",\"frames_changed_10s_after\":" << r.frames << ",\"mode_after\":" << r.mode << "}";
  } else if (sc == "lowload") {
    LowloadReport r = scenarioLowload();
    g_json << "\n  ],\n  \"lowload\":{\"decoder_allocs_while_low\":" << r.allocsWhileLow << ",\"decoder_allocs_after\":"
           << r.allocsAfter << ",\"frames_changed_10s_after\":" << r.framesAfter << ",\"mode_after\":" << r.modeAfter << "}";
  } else if (sc == "moves") {
    MoveReport r = scenarioMoves();
    g_json << "\n  ],\n  \"moves\":{\"decoder_live_max\":" << r.decoderLiveMax << ",\"decoder_live_after_realloc\":"
           << r.decoderLiveAfterMove << ",\"decoder_live_after_erase\":" << r.decoderLiveAfterErase
           << ",\"frames_after_erase\":" << r.framesAfter << "}";
  } else {
    fprintf(stderr, "unknown scenario\n"); return 2;
  }
  g_json << ",\n  \"guard\":{\"purges\":" << g_guardPurges << ",\"resets\":" << g_guardResets << ",\"panics\":"
         << g_guardPanics << "},\n  \"file_opens\":" << g_fileOpens << ",\"file_closes\":" << g_fileCloses
         << ",\n  \"decoder_allocs_total\":" << g_gifAllocs << ",\"decoder_frees_total\":" << g_gifFrees
         << ",\"peak_dram_delta\":" << (g_peak[0] - g_base) << "\n}\n";
  g_trace = false;
  fwrite(g_buf.b, 1, g_buf.used(), stdout);
  fflush(stdout);
  // the lamp never exits; on the host the segments go before image_loader.cpp's static File is destroyed
  strip._segments.clear();
  return 0;
}
