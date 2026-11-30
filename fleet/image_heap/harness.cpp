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
// (util.cpp allocate_buffer(), heap_caps_malloc_prefer(MALLOC_CAP_32BIT, ...)) and are traced apart. With HEAP_PSRAM the
// chip is an ESP32-S3 whose PSRAM is in malloc()'s heap (CONFIG_SPIRAM_USE_MALLOC), a pool of its own with room for all,
// traced apart too. malloc() and new are heap_caps_malloc_default(): blocks above CONFIG_SPIRAM_MALLOC_ALWAYSINTERNAL
// (4,096 bytes) from PSRAM, smaller ones from internal RAM, and what fails there with MALLOC_CAP_DEFAULT, which tries
// the heaps in list order: PSRAM, added at its head (heap_caps_init.c), before internal RAM.
#include "wled.h"
#include <AnimatedGIF.h>
#include <cassert>
#include <cinttypes>
#include <cstdarg>
#include <fstream>
#include <map>
#include <string>
#include <initializer_list>
#include <utility>
#include <sys/wait.h>
#include <unistd.h>

// ----------------------------------------------------------------------------------------------------------- tracing
#ifndef HARNESS_TRACE
#define HARNESS_TRACE 1
#endif
static bool g_trace = false;
static bool g_model = false;  // from the reference state on, 8-bit-heap requests are placed in the heap model below
static long modelAlloc(size_t n, long *size);
static void modelRelease(long at, long size);
static int g_kind = -1;  // -1: where malloc() puts it; 0: 8-bit internal heap (DRAM); 1: 32-bit-only region; 2: PSRAM
#ifdef HEAP_PSRAM
constexpr bool kPsram = true;
#else
constexpr bool kPsram = false;
#endif
static bool g_probe = false;  // heap_caps_malloc(): imageFits()' probes, not decoders
static long g_probes = 0;
static long g_live[3] = {0, 0, 0}, g_peak[3] = {0, 0, 0}, g_count[3] = {0, 0, 0};
static long g_gifLive = 0, g_gifAllocs = 0, g_gifFrees = 0;  // blocks of exactly sizeof(AnimatedGIF)
// Another task's call, run once inside the delete of a decoder, before GifDecoder::dealloc() clears its pointer
static void (*g_insideDecoderFree)() = nullptr;
static void *g_freeing = nullptr;
static long g_doubleFrees = 0;

#if HARNESS_TRACE
extern "C" void *__libc_malloc(size_t);
extern "C" void __libc_free(void *);
extern "C" void *__libc_calloc(size_t, size_t);
extern "C" void *__libc_realloc(void *, size_t);
namespace {
struct Rec { void *p; size_t n; int kind; long at, size; bool probe; };
constexpr size_t kSlots = 1u << 16;
Rec g_tab[kSlots];
void *const kTomb = reinterpret_cast<void *>(1);
size_t slot(void *p) { return (reinterpret_cast<uintptr_t>(p) >> 4) * 2654435761u & (kSlots - 1); }
void track(void *p, size_t n, int kind, long at, long size) {
  size_t i = slot(p);
  while (g_tab[i].p && g_tab[i].p != kTomb) i = (i + 1) & (kSlots - 1);
  g_tab[i] = {p, n, kind, at, size, g_probe};
  g_live[kind] += n; g_count[kind]++;
  if (g_live[kind] > g_peak[kind]) g_peak[kind] = g_live[kind];
  if (n == sizeof(AnimatedGIF) && !g_probe) { g_gifLive++; g_gifAllocs++; }
}
Rec *find(const void *p) {
  size_t i = slot(const_cast<void *>(p));
  for (size_t k = 0; k < kSlots && g_tab[i].p; k++, i = (i + 1) & (kSlots - 1))
    if (g_tab[i].p == p) return &g_tab[i];
  return nullptr;
}
bool untrack(void *p) {  // true for a decoder
  Rec *r = find(p);
  if (!r) return false;
  const bool decoder = r->n == sizeof(AnimatedGIF) && !r->probe;
  g_live[r->kind] -= r->n; g_count[r->kind]--;
  if (decoder) { g_gifLive--; g_gifFrees++; }
  if (r->at >= 0) modelRelease(r->at, r->size);
  r->p = kTomb;
  return decoder;
}
}  // namespace
// A request the model cannot place fails, as on the lamp: malloc() returns null and new aborts.
static void *place(void *p, size_t n) {
  long at = -1, size = 0;
  int kind = g_kind >= 0 ? g_kind : kPsram && n > 4096 ? 2 : 0;
  if (p && g_trace && g_model && kind == 0 && (at = modelAlloc(n, &size)) < 0) {
    if (!kPsram || g_kind == 0) { __libc_free(p); return nullptr; }
    kind = 2;  // malloc()'s second try, MALLOC_CAP_DEFAULT: PSRAM first
  }
  if (p && g_trace) track(p, n, kind, at, size);
  return p;
}
extern "C" void *malloc(size_t n) { return place(__libc_malloc(n), n); }
extern "C" void free(void *p) {
  if (p && p == g_freeing) { g_doubleFrees++; return; }  // the block being freed, freed again
  if (p && g_trace && untrack(p) && g_insideDecoderFree) {
    void (*other)() = g_insideDecoderFree;
    g_insideDecoderFree = nullptr;
    g_freeing = p; other(); g_freeing = nullptr;
  }
  __libc_free(p);
}
extern "C" void *calloc(size_t a, size_t b) { return place(__libc_calloc(a, b), a * b); }
extern "C" void *realloc(void *p, size_t n) {
  if (p && g_trace) untrack(p);
  return place(__libc_realloc(p, n), n);
}
#endif

// --------------------------------------------------------------------------------------------------------- heap model
// The 8-bit heap as address-ordered free regions (sizes with their block headers), 4-byte alignment and coalescing on
// free. Best fit with 8-byte headers by default; with HEAP_TLSF the lamps' allocator, ESP-IDF 4.4's TLSF (heap_tlsf.c)
// with CONFIG_HEAP_POISONING_LIGHT: a request costs its size plus 12 poisoning bytes, 4-byte aligned, plus a 4-byte
// header; good fit rounds it up to its size class (16 a power of two from 64 bytes: pools of 16 to 256 kB) and takes
// the newest block of the lowest non-empty class at or above it, split if 16 bytes or more remain; the largest-block
// reading is tlsf_fit_size() of the largest block less the poisoning (multi_heap_get_info()). The model starts in the
// state TycDodecaLinks reported in a look without an image (status 2026-11-29 19:16:08 UTC, heap=82536 blk=69620): one
// region read as 69,620 bytes and fragments of 12,908 bytes in all, among them one that takes the 4 kB file buffer
// (with the GIF loaded the lamp read heap=52852 blk=45044). The fragment sizes are a model, not a measurement; free and
// largest are independent, so the collapse's heap=7272 blk=1460 can be reached.
#ifdef HEAP_TLSF
constexpr long kHeader = 16, kRegions = 4096;
static long tlsfClass(long payload, bool search) {  // mapping_search() (search) or mapping_insert(), as one index
  auto fls = [](long v) { return 63 - __builtin_clzl(v); };
  if (payload < 64) return payload / 4;
  if (search) payload += (1L << (fls(payload) - 4)) - 1;
  const int fl = fls(payload);
  return (fl - 5) * 16 + ((payload >> (fl - 4)) ^ 16);
}
#else
constexpr long kHeader = 8, kRegions = 4096;
#endif
constexpr long kStart[] = {69620 + kHeader, 4608, 1400, 1300, 1200, 1100, 1000, 900, 800, 600};
struct Region { long at, size, seq; };  // seq: TLSF takes the block freed or split last
static Region g_free[kRegions];
static long g_nFree = 0, g_seq = 0;
static long g_base = 0;  // traced 8-bit-heap bytes in the reference state (look without an image)
static long g_minLargest = 1L << 30, g_minFree = 1L << 30;
static void modelAttach() {
  long at = 0;
  for (long s : kStart) { g_free[g_nFree++] = {at, s, 0}; at += s + 64; }  // 64-byte blocks in use between them
  g_model = true;
}
static long modelAlloc(size_t n, long *size) {
  long need = ((long)n + kHeader + 3) & ~3L, best = -1;
#ifdef HEAP_TLSF
  const long want = tlsfClass(need - 4, true);
  for (long i = 0; i < g_nFree; i++) {
    const long c = tlsfClass(g_free[i].size - 4, false), b = best < 0 ? 0 : tlsfClass(g_free[best].size - 4, false);
    if (c >= want && (best < 0 || c < b || (c == b && g_free[i].seq > g_free[best].seq))) best = i;
  }
  if (best >= 0 && g_free[best].size - need < 16) need = g_free[best].size;  // too little left to split off
#else
  for (long i = 0; i < g_nFree; i++)
    if (g_free[i].size >= need && (best < 0 || g_free[i].size < g_free[best].size)) best = i;
#endif
  if (best < 0) return -1;
  const long at = g_free[best].at;
  g_free[best].at += need; g_free[best].size -= need; g_free[best].seq = ++g_seq;
  if (!g_free[best].size) { memmove(&g_free[best], &g_free[best + 1], (g_nFree - best - 1) * sizeof(Region)); g_nFree--; }
  *size = need;
  return at;
}
static void modelRelease(long at, long size) {
  long i = 0;
  while (i < g_nFree && g_free[i].at < at) i++;
  memmove(&g_free[i + 1], &g_free[i], (g_nFree - i) * sizeof(Region));
  g_free[i] = {at, size, ++g_seq}; g_nFree++;
  if (i + 1 < g_nFree && g_free[i].at + g_free[i].size == g_free[i + 1].at) {
    g_free[i].size += g_free[i + 1].size;
    memmove(&g_free[i + 1], &g_free[i + 2], (g_nFree - i - 2) * sizeof(Region)); g_nFree--;
  }
  if (i > 0 && g_free[i - 1].at + g_free[i - 1].size == g_free[i].at) {
    g_free[i - 1].size += g_free[i].size; g_free[i - 1].seq = g_free[i].seq;
    memmove(&g_free[i], &g_free[i + 1], (g_nFree - i - 1) * sizeof(Region)); g_nFree--;
  }
}
static long modelLargest() {  // before the model is attached: the reference state's reading
  if (!g_model) return kStart[0] - kHeader;
  long m = 0;
#ifdef HEAP_TLSF
  for (long i = 0; i < g_nFree; i++) m = std::max(m, g_free[i].size - 4);
  const long interval = m ? (1L << (63 - __builtin_clzl(m))) / 16 : 0;  // tlsf_fit_size()
  m = interval ? m & ~(interval - 1) : 0;
  return m > 12 ? m - 12 : 0;
#else
  for (long i = 0; i < g_nFree; i++) m = std::max(m, g_free[i].size - kHeader);
  return m;
#endif
}
static long modelFree() {
  if (!g_model) return 82536;
  long s = 0;
  for (long i = 0; i < g_nFree; i++) s += g_free[i].size;
  return s;
}
size_t getContiguousFreeHeap() { return (size_t)modelLargest(); }
size_t getFreeHeapSize() { return (size_t)modelFree(); }

// util.cpp allocate_buffer() for a classic ESP32 without PSRAM: 32-bit region for NOBYTEACCESS, else d_malloc() with
// validateFreeHeap() (an allocation that leaves less than MIN_HEAP_SIZE contiguous is given back).
void *allocate_buffer(size_t size, uint32_t type) {
  void *b;
  if (type & BFRALLOC_NOBYTEACCESS) { g_kind = 1; b = malloc(size); g_kind = -1; }
  else {
    b = malloc(size);
    if (b && getContiguousFreeHeap() < MIN_HEAP_SIZE) { free(b); b = nullptr; }
  }
  if (b && (type & BFRALLOC_CLEAR)) memset(b, 0, size);
  return b;
}
void p_free(void *p) { free(p); }
void *heap_caps_malloc(size_t size, uint32_t caps) {  // MALLOC_CAP_INTERNAL: the model's heap; else PSRAM first, if any
  if ((caps & MALLOC_CAP_SPIRAM) && !kPsram) return nullptr;
  g_probe = true; g_probes++;
  g_kind = kPsram && !(caps & MALLOC_CAP_INTERNAL) ? 2 : 0;
  void *p = malloc(size);
  g_probe = false; g_kind = -1;
  return p;
}
void *heap_caps_malloc_prefer(size_t size, size_t num, ...) {
  va_list caps;
  va_start(caps, num);
  void *p = nullptr;
  while (!p && num--) p = heap_caps_malloc(size, va_arg(caps, uint32_t));
  va_end(caps);
  return p;
}
bool esp_ptr_internal(const void *p) {  // soc_memory_types.h: internal RAM, not PSRAM (nor null)
#if HARNESS_TRACE
  if (const Rec *r = p ? find(p) : nullptr) return r->kind != 2;
#endif
  return p != nullptr;
}
void heap_caps_free(void *p) { free(p); }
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
// Arduino-ESP32 2.0.18 VFSImpl::open() -> make_shared<VFSFileImpl> (a path copy) -> stat() + fopen(): newlib's __sfp()
// takes a FILE from the glue table that boot already filled and creates its lock (a FreeRTOS mutex), esp_littlefs's
// open callocs vfs_littlefs_file_t with the path inline, lfs_file_opencfg() mallocs its cache, then
// setvbuf(DEFAULT_FILE_BUFFER_SIZE) because esp_littlefs's stat() leaves st_blksize 0. Sizes from the installed
// firmware.elf (DWARF: VFSFileImpl 88 in a make_shared block of 100, vfs_littlefs_file_t 96, Queue_t 84;
// vfs_littlefs_open() callocs strlen(path) + 97), sdkconfig.h (CONFIG_LITTLEFS_CACHE_SIZE 512) and vfs_api.cpp
// (DEFAULT_FILE_BUFFER_SIZE 4096).
struct Blob { std::string path; std::vector<uint8_t> data; };
static std::vector<Blob> g_blobs;
constexpr size_t kVfsObj = 88 + 12, kLfsFile = 96, kLfsCache = 512, kStdio = 4096, kMutex = 84;
struct FileModel {
  int refs = 1;
  const Blob *blob = nullptr;
  size_t pos = 0;
  char *path = nullptr;
  void *lock = nullptr, *lfsFile = nullptr, *lfsCache = nullptr, *stdioBuf = nullptr;
  bool open = false;
};
static_assert(sizeof(FileModel) <= kVfsObj, "model object must fit the device object it stands for");
static long g_fileOpens = 0, g_fileCloses = 0, g_filesOpen = 0;
static void release(FileModel *m) {
  if (!m || --m->refs) return;
  if (m->open) { free(m->stdioBuf); free(m->lfsCache); free(m->lfsFile); free(m->lock); m->open = false; g_fileCloses++; g_filesOpen--; }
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
  FileModel *m = new (malloc(kVfsObj)) FileModel();
  char *temp = static_cast<char *>(malloc(strlen(path) + strlen("/littlefs") + 1));
  m->blob = b;
  m->path = strdup(path);
  m->lock = malloc(kMutex);
  m->lfsFile = calloc(1, kLfsFile + strlen(path) + 1);
  m->lfsCache = malloc(kLfsCache);
  m->stdioBuf = malloc(kStdio);
  m->open = true;
  free(temp);
  g_fileOpens++; g_filesOpen++;
  return File(m);
}
FSModel WLED_FS;

// --------------------------------------------------------------------------------------------------------- the driver
static bool g_on = true;
static unsigned long g_fadeUntil = 0;
static std::vector<void *> g_stall;
static long g_stallBytes = 0;
static void squeezeTo(long largest);

static uint32_t pixelHash() {
  if (strip._segments.empty()) return 0;
  Segment &s = strip._segments[0];
  uint32_t h = 2166136261u;
  for (int i = 0; i < (int)s.length(); i++) { h ^= s.getPixelColor(i); h *= 16777619u; }
  return h;
}

void releaseIdleImage() __attribute__((weak));  // image-heap-floor.patch, called by WLED::loop()
static bool g_realtime = false;                 // live data without override: WLED::loop() runs no service()
static unsigned long g_pass = 25;  // ms per pass of WLED::loop(): one a frame unless a scenario sets it
static void tick() {  // one pass of WLED::loop(): service() unless off or live, the idle release, the heap guard
  g_ms += g_pass;
  if ((g_on || g_ms < g_fadeUntil) && !g_realtime) strip.service();
  if (releaseIdleImage) releaseIdleImage();
  heapGuard();
  g_minLargest = std::min(g_minLargest, modelLargest());
  g_minFree = std::min(g_minFree, modelFree());
}
static void run(unsigned long ms) { for (unsigned long t = 0; t < ms; t += g_pass) tick(); }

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
#if HARNESS_TRACE
  if (getenv("HARNESS_DUMP")) {  // the live 8-bit-heap blocks, for a look at what a phase holds
    fprintf(stderr, "%s:", name);
    for (size_t i = 0; i < kSlots; i++) if (g_tab[i].p && g_tab[i].p != kTomb && !g_tab[i].kind) fprintf(stderr, " %zu", g_tab[i].n);
    fprintf(stderr, "\n");
  }
#endif
  const Segment *s = strip._segments.empty() ? nullptr : &strip._segments[0];
  g_json << (g_firstPhase ? "" : ",\n") << "    {\"phase\":\"" << name << "\",\"cycle\":" << cycle
         << ",\"t_s\":" << g_ms / 1000 << ",\"dram_delta\":" << (g_live[0] - g_base) << ",\"dram_blocks\":" << g_count[0]
         << ",\"iram_bytes\":" << g_live[1] << ",\"psram_bytes\":" << g_live[2] << ",\"decoder_live\":" << g_gifLive
         << ",\"decoder_allocs\":" << g_gifAllocs
         << ",\"model_free\":" << modelFree() << ",\"model_largest\":" << modelLargest()
         << ",\"mode\":" << (s ? (int)s->mode : -1) << ",\"segments\":" << strip._segments.size()
         << ",\"in_transition\":" << (s && s->isInTransition() ? 1 : 0) << ",\"pixel_hash\":" << pixelHash()
         << ",\"files_open\":" << g_filesOpen << ",\"error\":" << (int)errorFlag << "}";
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
// Squid body lands (the decoder alone is 23,988 bytes on the ESP32). Requests that do not fit fail (heap model); the
// image code is built with -fno-exceptions as on the lamp, so a failing new ends the process (SIGABRT), as it restarts
// the controller.
struct LowloadReport { long allocsWhileLow = 0, opensWhileLow = 0, allocsAfter = 0; unsigned framesAfter = 0; int modeAfter = -1; };
static LowloadReport scenarioLowload() {
  LowloadReport r;
  squeezeTo(20000);
  phase("low_before_squid", 0);
  const long a0 = g_gifAllocs, opens0 = g_fileOpens;
  applyLook(kSquid, -1, 0);
  run(5000);
  phase("squid_while_low", 0);
  r.allocsWhileLow = g_gifAllocs - a0;
  r.opensWhileLow = g_fileOpens - opens0;
  for (void *p : g_stall) { free(p); run(62); }
  g_stall.clear();
  run(3000);
  r.allocsAfter = g_gifAllocs - a0 - r.allocsWhileLow;
  uint32_t h = pixelHash();
  for (int i = 0; i < 400; i++) { tick(); uint32_t k = pixelHash(); if (k != h) { r.framesAfter++; h = k; } }
  r.modeAfter = strip._segments[0].mode;
  phase("after_low", 0);
  return r;
}

// Squeezes in 1,460-byte blocks (one TCP segment each), one every `every` ms; a block the model cannot place is not taken.
static void *take(size_t n) {  // another task's block, in internal RAM
  g_kind = 0;
  void *p = malloc(n);
  g_kind = -1;
  return p;
}
static void squeezeBy(long bytes, unsigned every = 320) {
  for (long done = 0; done < bytes;) {
    long n = std::min(1460L, bytes - done);
    void *p = take(n);
    if (!p) break;
    g_stall.push_back(p); done += n; g_stallBytes += n;
    run(every);
  }
}
static void squeezeTo(long largest) {
  while (modelLargest() > largest) { void *p = take(1460); if (!p) break; g_stall.push_back(p); g_stallBytes += 1460; run(100); }
}
static void unsqueeze() { for (void *p : g_stall) { free(p); run(62); } g_stall.clear(); g_stallBytes = 0; }
static unsigned framesIn(unsigned ms) {
  unsigned n = 0;
  uint32_t h = pixelHash();
  for (unsigned t = 0; t < ms; t += g_pass) { tick(); uint32_t k = pixelHash(); if (k != h) { n++; h = k; } }
  return n;
}
static void report(const char *name, std::initializer_list<std::pair<const char *, long>> values) {
  g_json << "\n  ],\n  \"" << name << "\":{";
  bool first = true;
  for (auto &v : values) { g_json << (first ? "" : ",") << "\"" << v.first << "\":" << v.second; first = false; }
  g_json << "}";
}
// The lamp is switched off with the GIF look; a 45,580-byte squeeze arrives while it is dark; then {"on": true} alone.
static void scenarioOffStall() {
  applyLook(kSquid, -1, 0);
  run(60000);
  turnOff();
  run(10000); phase("off", 0);
  const long liveOff = g_gifLive;
  squeezeBy(45580);
  run(20000); phase("off_squeezed", 0);
  const long purges = g_guardPurges, liveSqueezed = g_gifLive;
  unsqueeze();
  run(5000);
  g_on = true;
  strip.setTransitionMode(true);
  run(2000);
  const unsigned frames = framesIn(10000);
  phase("on_again", 0);
  report("offstall", {{"decoder_live_off", liveOff}, {"decoder_live_squeezed", liveSqueezed}, {"purges_while_off", purges},
                      {"mode_after_on", strip._segments[0].mode}, {"decoder_live_on", g_gifLive}, {"frames_after_on", frames}});
}
// Live data takes the lamp (WLED::loop() runs no service()) for about 40 s with a 45,580-byte squeeze; then it ends.
static void scenarioRealtime() {
  applyLook(kSquid, -1, 0);
  run(60000);
  g_realtime = true;
  run(5000);
  const long liveLive = g_gifLive;
  squeezeBy(45580);
  run(20000); phase("live_squeezed", 0);
  const long purges = g_guardPurges, liveSqueezed = g_gifLive;
  unsqueeze();
  g_realtime = false;
  run(1000);
  const unsigned frames = framesIn(10000);
  phase("after_live", 0);
  report("realtime", {{"decoder_live_during", liveLive}, {"decoder_live_squeezed", liveSqueezed}, {"purges_during", purges},
                      {"mode_after", strip._segments[0].mode},
                      {"frames_after", frames}});
}
// The GIF segment is frozen ("frz": true), a 45,580-byte squeeze comes and goes; then it is unfrozen.
static void scenarioFrozen() {
  applyLook(kSquid, -1, 0);
  run(60000);
  strip._segments[0].freeze = true;
  const uint32_t still = pixelHash();
  run(5000);
  const long liveFrozen = g_gifLive;
  squeezeBy(45580);
  run(20000);
  const long purges = g_guardPurges, liveSqueezed = g_gifLive, kept = pixelHash() == still;
  unsqueeze();
  run(2000);
  strip._segments[0].freeze = false;
  run(500);
  const unsigned frames = framesIn(10000);
  phase("after_frozen", 0);
  report("frozen", {{"decoder_live_frozen", liveFrozen}, {"decoder_live_squeezed", liveSqueezed}, {"purges", purges},
                    {"pixels_kept", kept}, {"frames_after", frames}, {"mode_after", strip._segments[0].mode}});
}
// The heap falls under the floor and, inside one 200 ms heap sample, HA sends the GIF look again: Segment::setName()
// frees the name and validateFreeHeap() refuses the new one, so the segment has no name while the squeeze grows.
static void scenarioNoNameStall() {
  applyLook(kSquid, -1, 0);
  run(60000);
  const long f0 = g_gifFrees;
  while (modelLargest() >= MIN_HEAP_SIZE - 200) { void *p = malloc(1460); if (!p) break; g_stall.push_back(p); g_stallBytes += 1460; }
  applyLook(kSquid, -1, 0);
  const long nameNull = strip._segments[0].name == nullptr;
  run(1000);
  squeezeBy(8000);
  run(20000); phase("held", 0);
  const long frees = g_gifFrees - f0, purges = g_guardPurges;
  unsqueeze();
  run(5000);
  report("nonamestall", {{"name_null_after_resend", nameNull}, {"decoder_frees_while_held", frees}, {"purges", purges},
                         {"mode_after", strip._segments[0].mode}});
}
// Given back in a 35,000-byte squeeze, then HA sends another GIF look while still squeezed; then the squeeze ends.
static void scenarioParkedNew() {
  applyLook(kSquid, -1, 0);
  run(60000);
  squeezeBy(35000);
  run(5000);
  const long a0 = g_gifAllocs, opens0 = g_fileOpens;
  applyLook(kTycstation, -1, 0);
  run(5000); phase("new_gif_squeezed", 0);
  const long allocsSqueezed = g_gifAllocs - a0, opensSqueezed = g_fileOpens - opens0, openNow = g_filesOpen;
  unsqueeze();
  run(2000);
  const unsigned frames = framesIn(10000);
  report("parkednew", {{"decoder_allocs_squeezed", allocsSqueezed}, {"file_opens_squeezed", opensSqueezed},
                       {"files_open_squeezed", openNow}, {"decoder_allocs_after", g_gifAllocs - a0 - allocsSqueezed},
                       {"frames_after", frames}, {"mode_after", strip._segments[0].mode}});
}
// The collapse as the lamp logged it: with the GIF look, something takes 45,580 bytes in TCP-segment blocks; the
// model's free and largest at the squeeze's height, and what the heap guard does.
static void scenarioIncident() {
  applyLook(kSquid, -1, 0);
  run(60000);
  const long free0 = modelFree(), largest0 = modelLargest();
  g_minLargest = 1L << 30;
  squeezeBy(45580);
  const long freeAt = modelFree(), largestAt = modelLargest();
  run(15000); phase("incident_held", 0);
  unsqueeze();
  report("incident", {{"free_before", free0}, {"largest_before", largest0}, {"free_at_height", freeAt},
                      {"largest_at_height", largestAt}, {"min_largest", g_minLargest}, {"purges", g_guardPurges},
                      {"mode_after", strip._segments[0].mode}});
}

// The curtain's case: the largest block (33.6 kB) is under MIN_HEAP_SIZE plus a load, a second one (26 kB) takes the
// decoder, so a load leaves the largest block free and is allowed.
static void scenarioTwoBlocks() {
  void *a = malloc(26000), *b = malloc(1000), *c = malloc(9000);
  free(a);
  const long largest0 = modelLargest(), a0 = g_gifAllocs;
  applyLook(kSquid, -1, 0);
  run(2000);
  const unsigned frames = framesIn(5000);
  report("twoblocks", {{"largest_before", largest0}, {"decoder_allocs", g_gifAllocs - a0}, {"largest_after", modelLargest()},
                       {"frames", frames}, {"purges", g_guardPurges}});
  free(b); free(c);
}

// One GIF replaces another where only the old decoder's block, given back, makes room: something holds the heap's
// front, the squid GIF loads behind it into a 50,000-byte block (about 25 kB stay free), then another GIF look comes.
struct SwapReport { long allocs = 0, largestBefore = 0; unsigned frames = 0; int mode = -1; };
static SwapReport scenarioSwap() {
  SwapReport r;
  squeezeTo(50000);
  applyLook(kSquid, -1, 0);
  run(5000);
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
  return r;
}

// The curtain's heap while it plays a GIF (largest free block 23,540 bytes, the decoder in a block of its own with
// 1,024 bytes free behind it: one TLSF class above its request, so that a freed decoder block takes the next decoder in
// either model), squeezed to at most its heap-low lines' 19,444 bytes, where a playlist step loads another GIF.
static void scenarioCurtain() {
  const long decoder = (long)((sizeof(AnimatedGIF) + kHeader + 3) & ~3UL) + 1024;
  void *hole = malloc(decoder - kHeader);
  void *rest = malloc(kStart[0] - decoder - (23540 + kHeader) - kHeader);
  free(hole);
  applyLook(kSquid, -1, 0);
  run(5000);
  const long largestPlaying = modelLargest();
  applyLook(kTycstation, -1, 0);  // a playlist step at the usual heap
  run(3000);
  const long largestAfterStep = modelLargest(), purges0 = g_guardPurges;
  squeezeTo(19444);
  const long largestLow = modelLargest(), a0 = g_gifAllocs, o0 = g_fileOpens;
  g_minLargest = 1L << 30;
  applyLook(kSquid, -1, 0);       // a playlist step at the heap low
  run(5000);
  const unsigned frames = framesIn(5000);
  report("curtain", {{"largest_playing", largestPlaying}, {"largest_after_step", largestAfterStep}, {"largest_low", largestLow},
                     {"low_decoder_allocs", g_gifAllocs - a0}, {"low_file_opens", g_fileOpens - o0},
                     {"low_min_largest", g_minLargest}, {"low_frames", frames}, {"purges", g_guardPurges - purges0}});
  unsqueeze();
  free(rest);
}
// Another task holds strip.suspend() for 3 s (service() skips every segment) while a 45,580-byte squeeze takes the
// heap in 1,460-byte blocks every 25 ms; WLED::loop() runs on. Then a draw gives the GIF back and the squeeze ends.
static void scenarioSuspendLong() {
  applyLook(kSquid, -1, 0);
  run(5000);
  const long f0 = g_gifFrees;
  const unsigned long t0 = g_ms;
  strip.suspend();
  squeezeBy(45580, 25);
  run(3000 - (g_ms - t0));
  const long frees = g_gifFrees - f0;
  strip.resume();
  run(500);
  unsqueeze();
  run(2000);
  const unsigned frames = framesIn(5000);
  report("suspendlong", {{"decoder_frees_suspended", frees}, {"decoder_live_after", g_gifLive}, {"frames_after", frames}});
}
// Two 45,580-byte squeezes in a row: the second comes after the GIF was given back and loaded again.
static void scenarioTwoSqueeze() {
  applyLook(kSquid, -1, 0);
  run(60000);
  const long f0 = g_gifFrees;
  squeezeBy(45580); run(12000); unsqueeze(); run(5000);
  const long frees1 = g_gifFrees - f0, live1 = g_gifLive, f1 = g_gifFrees;
  squeezeBy(45580); run(12000); unsqueeze(); run(5000);
  report("twosqueeze", {{"decoder_frees_first", frees1}, {"decoder_live_between", live1},
                        {"decoder_frees_second", g_gifFrees - f1}, {"purges", g_guardPurges}, {"mode_after", strip._segments[0].mode}});
}
// Switched off, a squeeze makes WLED::loop()'s idle check free the decoder while the web task ends the image too:
// suspend(), waitForIt() (which does not wait for the release, it is outside service()), then ~Segment's
// endImagePlayback(this).
static void webTaskEndsImage() {
  strip.suspend();
  strip.waitForIt();
  endImagePlayback(&strip._segments[0]);
  strip.resume();
}
static void scenarioRaceEnd() {
  applyLook(kSquid, -1, 0);
  run(60000);
  turnOff();
  run(5000);
  const long f0 = g_gifFrees, c0 = g_fileCloses;
  g_insideDecoderFree = webTaskEndsImage;
  squeezeBy(45580);
  run(5000);
  const long raced = g_insideDecoderFree == nullptr;
  g_insideDecoderFree = nullptr;
  unsqueeze();
  report("raceend", {{"raced", raced}, {"decoder_frees", g_gifFrees - f0}, {"double_frees", g_doubleFrees},
                     {"file_closes", g_fileCloses - c0}, {"decoder_live", g_gifLive}});
}

// Like TycDodecaRechts (blk 26,612 with the GIF loaded): a second decoder-sized block free, the decoder in a block one
// TLSF class above its request, the rest behind it taken. Switched off, eight long-lived 1,400-byte blocks arrive in
// the dark; then switched on. A decoder given back while off leaves its block to them (a smaller block, a lower class
// than the second one), and the next decoder fits only the second block, which then leaves less than the floor.
static void scenarioOffBand() {
  g_nFree = 0;  // nothing of the model is in use yet
  g_free[g_nFree++] = {0, 24580, 0};
  g_free[g_nFree++] = {30000, 26716, 0};
  g_free[g_nFree++] = {90000, 4608, 0};  // the fragment the file's stdio buffer and small requests use
  for (long i = 0; i < 6; i++) g_free[g_nFree++] = {100000 + i * 1000, 160, 0};
  applyLook(kSquid, -1, 0);
  run(3000);
  const long largestPlaying = modelLargest();
  void *behind = malloc(500);
  const long a0 = g_gifAllocs;
  turnOff();
  run(5000);
  for (int i = 0; i < 8; i++) { g_stall.push_back(malloc(1400)); run(500); }
  g_on = true;
  strip.setTransitionMode(true);
  run(5000);
  const unsigned frames = framesIn(5000);
  report("offband", {{"largest_playing", largestPlaying}, {"decoder_allocs_after_off", g_gifAllocs - a0},
                     {"decoder_live_on", g_gifLive}, {"frames_after_on", frames}, {"purges", g_guardPurges},
                     {"largest_on", modelLargest()}});
  for (void *q : g_stall) free(q);
  g_stall.clear();
  free(behind);
}

// One free block when the GIF look comes, from 40,000 to 42,000 bytes (with its header) in 8-byte steps: from no room
// for decoder, file and floor to room for all. Each size runs 11 s in a child of this process (the heap as setupLamp()
// left it). A load whose probe leaves out part of the file loads, falls under the floor once the file is open, is given
// back and loads again, every 200 ms.
static void scenarioBand() {
  long sizes = 0, refused = 0, once = 0, reloading = 0, firstReloading = -1, crashed = 0;
  for (long s = 40000; s <= 42000; s += 8, sizes++) {
    const pid_t child = fork();
    if (child == 0) {
      g_nFree = 0;  // nothing of the model is in use yet
      g_free[g_nFree++] = {0, s, 0};
      const long a0 = g_gifAllocs;
      applyLook(kSquid, -1, 0);
      run(11000);
      _exit((int)std::min(g_gifAllocs - a0, 255L));
    }
    int status = 0;
    if (child < 0 || waitpid(child, &status, 0) != child || !WIFEXITED(status)) { crashed++; continue; }
    const int loads = WEXITSTATUS(status);
    if (loads == 0) refused++;
    else if (loads == 1) once++;
    else if (reloading++ == 0) firstReloading = s;
  }
  report("band", {{"sizes", sizes}, {"refused", refused}, {"loaded_once", once}, {"reloading", reloading},
                  {"first_reloading", firstReloading}, {"crashed", crashed}});
}

// The largest block falls just under the floor and stays above the heap guard's line (MIN_HEAP_SIZE - 1,024): 1,460-byte
// blocks to 2 kB above the floor, then blocks cut to leave the largest region 240 bytes under it (TLSF reads 14,836,
// best fit 15,104).
static void squeezeUnderFloor() {
  squeezeTo(MIN_HEAP_SIZE + 2048);
  while (modelLargest() >= MIN_HEAP_SIZE) {
    long region = 0;
    for (long i = 0; i < g_nFree; i++) region = std::max(region, g_free[i].size);
    void *p = take(region - (MIN_HEAP_SIZE - 256) - 2 * kHeader);
    if (!p) break;
    g_stall.push_back(p);
  }
}
// While the GIF plays the heap falls just under the floor for 10 s, then recovers.
static void scenarioNearFloor() {
  applyLook(kSquid, -1, 0);
  run(60000);
  const long f0 = g_gifFrees;
  squeezeUnderFloor();
  const long largestUnder = modelLargest(), a0 = g_gifAllocs;
  run(10000);
  const long frees = g_gifFrees - f0, allocsHeld = g_gifAllocs - a0;
  unsqueeze();
  run(2000);
  const unsigned frames = framesIn(5000);
  report("nearfloor", {{"largest_under", largestUnder}, {"decoder_frees", frees}, {"decoder_allocs_held", allocsHeld},
                       {"decoder_allocs_after", g_gifAllocs - a0 - allocsHeld}, {"frames_after", frames},
                       {"purges", g_guardPurges}});
}

static void untilShown() {  // loop passes up to the next frame service() shows
  const unsigned shown = strip.shows;
  for (const unsigned long t0 = g_ms; strip.shows == shown && g_ms - t0 < 1000;) tick();
}
// Given back in a 45,580-byte squeeze, the segment changes effect (without a transition) in the frame after a refused
// load, which ends the image; the squeeze ends and the GIF look comes back at once, inside that load's 200 ms.
static void scenarioEndWaiting() {
  applyLook(kSquid, -1, 0);
  run(60000);
  squeezeBy(45580);
  run(2000);
  const long liveWaiting = g_gifLive, p0 = g_probes;
  for (const unsigned long t0 = g_ms; g_probes == p0 && g_ms - t0 < 10000;) tick();
  const long refused = g_probes != p0 && g_gifLive == 0;
  applyLook(kPs6, 0, -1);
  untilShown();
  for (void *p : g_stall) free(p);
  g_stall.clear(); g_stallBytes = 0;
  const long a0 = g_gifAllocs;
  applyLook(kSquid, -1, 0);
  untilShown();
  const long allocsFirst = g_gifAllocs - a0;
  const unsigned frames = framesIn(5000);
  report("endwaiting", {{"decoder_live_waiting", liveWaiting}, {"refused_load", refused},
                        {"decoder_allocs_first_draw", allocsFirst}, {"frames_after", frames},
                        {"mode_after", strip._segments[0].mode}});
}

// HEAP_PSRAM, an ESP32-S3 such as a GLORB: new puts the decoder in PSRAM, the internal heap holds the file's blocks. The
// GIF look comes with a largest internal block of about 20,000 bytes (room for the file and the floor, none for the
// decoder beside them); then, while it plays and while it is off, the internal heap falls just under the floor.
static void scenarioPsram() {
  squeezeTo(20000);
  const long largestLoad = modelLargest(), a0 = g_gifAllocs;
  applyLook(kSquid, -1, 0);
  run(2000);
  const long allocsLoad = g_gifAllocs - a0, inPsram = g_live[2] >= (long)sizeof(AnimatedGIF);
  const unsigned framesLoad = framesIn(5000);
  squeezeUnderFloor();
  const long largestUnder = modelLargest(), f0 = g_gifFrees;
  const unsigned framesUnder = framesIn(5000);
  turnOff();
  run(5000);
  g_on = true;
  strip.setTransitionMode(true);
  run(1000);
  const unsigned framesOn = framesIn(5000);
  report("psram", {{"largest_load", largestLoad}, {"decoder_allocs_load", allocsLoad}, {"decoder_in_psram", inPsram},
                   {"frames_load", framesLoad}, {"largest_under", largestUnder}, {"frames_under", framesUnder},
                   {"decoder_frees_under", g_gifFrees - f0}, {"decoder_allocs_later", g_gifAllocs - a0 - allocsLoad},
                   {"frames_on", framesOn}, {"purges", g_guardPurges}});
  unsqueeze();
}

// On the lamp WLED::loop() runs several passes per frame (run as retry@2: one every 2 ms between the Exoys' 25 ms frames,
// fps 40). The GIF is given back in a 45,580-byte squeeze, refused loads follow every 200 ms, then the squeeze ends at
// once: the next retry loads it, unless the loop's floor check, sharing the 200 ms clock, keeps moving that retry.
static void scenarioRetry() {
  applyLook(kSquid, -1, 0);
  run(10000);
  squeezeBy(45580);
  run(3000);
  const long liveHeld = g_gifLive;
  for (void *p : g_stall) free(p);
  g_stall.clear(); g_stallBytes = 0;
  const unsigned long t0 = g_ms;
  const long a0 = g_gifAllocs;
  while (g_gifAllocs == a0 && g_ms - t0 < 10000) tick();
  const long reload = g_gifAllocs > a0 ? (long)(g_ms - t0) : -1;
  const unsigned frames = framesIn(2000);
  report("retry", {{"decoder_live_held", liveHeld}, {"reload_ms", reload}, {"frames_after", frames},
                   {"purges", g_guardPurges}});
}

int main(int argc, char **argv) {
  if (argc < 4) { fprintf(stderr, "usage: harness <gif> <presets.json> <scenario> [second gif]\n"); return 2; }
  auto load = [](const char *src, const char *as) {
    std::ifstream in(src, std::ios::binary);
    if (!in) { fprintf(stderr, "cannot read %s\n", src); exit(2); }
    g_blobs.push_back({as, std::vector<uint8_t>((std::istreambuf_iterator<char>(in)), std::istreambuf_iterator<char>())});
  };
  g_blobs.reserve(3);
  load(argv[1], "/squid-arms-30x16.gif");
  load(argv[2], "/presets.json");
  if (argc > 4) load(argv[4], "/tycstation-8x8.gif");
  g_stall.reserve(1024);  // harness storage stays out of the traced lamp heap
  std::string sc = argv[3];  // <scenario>[@<ms per loop pass>]
  const unsigned long pass = sc.find('@') == std::string::npos ? 0 : atol(sc.c_str() + sc.find('@') + 1);
  if (pass) sc.resize(sc.find('@'));
  g_json << "{\n  \"scenario\":\"" << sc << "\",\n  \"sizeof_AnimatedGIF_host\":" << sizeof(AnimatedGIF)
         << ",\n  \"phases\":[\n";
  g_trace = true;
  setupLamp();
  g_base = g_live[0];
  modelAttach();
  phase("reference_ps7", 0);
  if (pass) g_pass = pass;
  if (sc == "cycle") {
    scenarioCycle(6, true);
    g_json << "\n  ]";
  } else if (sc == "stall" || sc == "stall35") {
    StallReport r = scenarioStall(sc == "stall" ? 45580 : 35000);
    g_json << "\n  ],\n  \"stall\":{\"decoder_frees_stalled\":" << r.freesStalled << ",\"decoder_allocs_stalled\":"
           << r.allocsStalled << ",\"decoder_allocs_after\":" << r.allocsAfter << ",\"min_model_largest\":" << r.minLargest << ",\"min_model_free\":" << r.minFree
           << ",\"frames_changed_10s_after\":" << r.resumedFrames << ",\"mode_after\":" << r.modeAfter << "}";
  } else if (sc == "offstall") { scenarioOffStall();
  } else if (sc == "realtime") { scenarioRealtime();
  } else if (sc == "frozen") { scenarioFrozen();
  } else if (sc == "nonamestall") { scenarioNoNameStall();
  } else if (sc == "parkednew") { scenarioParkedNew();
  } else if (sc == "incident") { scenarioIncident();
  } else if (sc == "twoblocks") { scenarioTwoBlocks();
  } else if (sc == "curtain") { scenarioCurtain();
  } else if (sc == "suspendlong") { scenarioSuspendLong();
  } else if (sc == "twosqueeze") { scenarioTwoSqueeze();
  } else if (sc == "raceend") { scenarioRaceEnd();
  } else if (sc == "offband") { scenarioOffBand();
  } else if (sc == "band") { scenarioBand();
  } else if (sc == "nearfloor") { scenarioNearFloor();
  } else if (sc == "endwaiting") { scenarioEndWaiting();
  } else if (sc == "psram") { scenarioPsram();
  } else if (sc == "retry") { scenarioRetry();
  } else if (sc == "swap") {
    SwapReport r = scenarioSwap();
    g_json << "\n  ],\n  \"swap\":{\"decoder_allocs\":" << r.allocs << ",\"largest_before\":" << r.largestBefore
           << ",\"frames_changed_10s_after\":" << r.frames << ",\"mode_after\":" << r.mode << "}";
  } else if (sc == "lowload") {
    LowloadReport r = scenarioLowload();
    g_json << "\n  ],\n  \"lowload\":{\"decoder_allocs_while_low\":" << r.allocsWhileLow << ",\"decoder_allocs_after\":"
           << r.allocsAfter << ",\"file_opens_while_low\":" << r.opensWhileLow << ",\"frames_changed_10s_after\":" << r.framesAfter
           << ",\"mode_after\":" << r.modeAfter << "}";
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
