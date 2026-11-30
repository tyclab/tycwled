"""Check the GLORB build's WLED 0.14.4 transitions (fleet/patches/glorb-transition.patch) against 0.14.4.

Compiles the patched code on the host, from the configured firmware source (fleet_glorb's compile database, after the
CI build) or from the patch's own lines (tests/test_glorb_transition.py), against oracles written from the 0.14.4 source:
- service014() with startTransition014(), paint014(), swapEnv014(), resetIfRequired014() and the real setPixelColorRaw()
  and setPixelColorXY(): the new effect, then while currentMode() returns the old one the old effect with its own state
  over the same LEDs, every write at currentBri(), the call counter held, segment 0's next_time (FX_fcn.cpp:195,
  286-321, 354-433, 722-771, 1176-1215, FX_2Dfcn.cpp setPixelColorXY); the image effect keeps its own frame;
- the real Black Hole and Frizzles start from the previous composite after an effect change;
- color_blend014(), blendInTransition014() and paint014() each read their own progress() (colors.cpp:10-35);
- the brightness ramp: stateTransition014(), handleTransitions014(), applyFinalBri() (led.cpp:88-92,136-155,185-206);
- cfg light.tr.mode, fx and pal read and written with 0.14.4's types (cfg.cpp:360-365,832-835);
- realtime data on the main segment at its opacity (udp.cpp:605-607);
- where 16 calls into these: the setters, service(), resetIfRequired(), beginDraw(), currentBri(), setBrightness()
  (FX_fcn.cpp:1424), per-LED JSON (json.cpp:293), the "transition"/"tt" gates, the fade style and the boot
  (wled.cpp:509-531), which run as written there.
"""

import argparse
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_glorb_engine as engine  # noqa: E402

DEFINE = "WLED_TRANSITION_0_14"
GLORB_FX = Path(__file__).resolve().parents[1] / "glorb/usermod/glorb_fx/glorb_fx.cpp"
# what 16.0.1 expands the macros of the call sites to (FX.h, const.h), so the patch's lines read as the configured ones
MACROS = {"MIN_SHOW_DELAY": "(_frametime < 16 ? 8 : 15)", "TRANSITION_FADE": "0x00", "BLACK": "(uint32_t)0x000000",
          "CALL_MODE_INIT": "0"}


def with_define(lines):
    """What a build with the define compiles of a patch's new side, given as (added, text) lines: the define's #else
    branches and directive lines go. Only added lines open or close a block (context lines may close blocks the hunk
    does not show)."""
    out, stack = [], []
    for added, line in lines:
        s = line.strip()
        live = all(keep for _, keep in stack)
        if added and s.startswith("#if"):
            mine = DEFINE in s
            stack.append((mine, (not s.startswith("#ifndef")) if mine else True))
            if not mine and live:
                out.append(line)
        elif added and s.startswith("#else") and stack and stack[-1][0]:
            stack[-1] = (True, not stack[-1][1])
        elif added and s.startswith("#endif") and stack:
            mine, _ = stack.pop()
            if not mine and all(keep for _, keep in stack):
                out.append(line)
        elif live:
            out.append(line)
    return "\n".join(out)


def squeeze(text, raw):
    """Code without comments and whitespace; raw (unpreprocessed) code gets 16.0.1's macro expansions first."""
    text = re.sub(r"/\*.*?\*/", " ", text, flags=re.S)
    text = re.sub(r"//[^\n]*", "", text)
    if raw:
        for name, value in MACROS.items():
            text = re.sub(r"\b" + name + r"\b", value, text)
    return re.sub(r"\s+", "", text)


class Sources:
    """The code under test: preprocessed configured files (`files`), or one patch text for every file (`raw`)."""

    def __init__(self, files=None, raw=None):
        self.files, self.raw = files, raw

    def text(self, name):
        return self.raw if self.raw is not None else self.files[name]

    def function(self, name, file):
        return engine.function(self.text(file), name)

    def inline_raw_write(self):
        found = re.search(r"inline void\s+setPixelColorRaw\(unsigned i, uint32_t c\) const\s*\{[^{}]*\}", self.text("FX_fcn.cpp"))
        if not found:
            raise ValueError("Segment::setPixelColorRaw() missing")
        return found.group(0).replace("inline ", "", 1)

    def inline_handle(self):
        found = re.search(r"inline void handleTransition\(\)\s*\{[^{}]*\}", self.text("FX_fcn.cpp"))
        if not found:
            raise ValueError("Segment::handleTransition() missing")
        return found.group(0).replace("inline ", "", 1)

    def set_pixel_xy(self):
        """Segment::setPixelColorXY(); the patch carries its body, not its first line."""
        if self.raw is None:
            return self.function("Segment::setPixelColorXY", "FX_2Dfcn.cpp")
        body = re.search(r"\{\n[^{}]*?if \(\(unsigned\)x >= vWidth\(\)[^{}]*?\n\}", self.raw)
        if not body:
            raise ValueError("Segment::setPixelColorXY() body missing")
        return "void Segment::setPixelColorXY(int x, int y, uint32_t col) const " + body.group(0)

    def statements(self, file, *needles):
        """The statements of a file that name one of `needles`, comments removed."""
        text = re.sub(r"//[^\n]*", "", self.text(file))
        return [s.strip() + ";" for s in re.split(r";", text) if any(n in s for n in needles)
                and not s.strip().startswith("#")]


def glorb_fx(name):
    """A static function of the glorb_fx usermod, whose signature may span lines."""
    text = GLORB_FX.read_text()
    match = re.search(r"(?m)^static[^\n]*\b" + re.escape(name) + r"\(", text)
    if not match:
        raise ValueError(f"glorb_fx.cpp: {name} missing")
    depth, end = 0, match.end() - 1
    while True:
        depth += (text[end] == "(") - (text[end] == ")")
        end += 1
        if depth == 0:
            break
    open_ = text.index("{", end)
    depth, end = 1, open_ + 1
    while depth:
        depth += (text[end] == "{") - (text[end] == "}")
        end += 1
    return text[match.start():end]


PRELUDE = engine.COLOUR + r"""
#include <new>
#include <utility>
#include <vector>
#include <string>
#include <map>
#define NUM_COLORS 3
#define FX_MODE_STATIC 0
#define FX_MODE_IMAGE 53
#define BLACK (uint32_t)0x000000
#define WLED_ENABLE_GIF
#define CJSON(a,b) a = b | a
unsigned long fakeMillis = 0;
bool ticking = false;  // millis() advances at every call: each progress() is its own reading
unsigned long millis() { return ticking ? fakeMillis++ : fakeMillis; }
static unsigned seed = 1;
static unsigned rnd() { seed = seed * 1103515245u + 12345u; return seed >> 8; }
// WLED 0.14.4 colors.cpp:10-35 color_blend(c1, c2, blend, b16) and FastLED scale8 with FASTLED_SCALE8_FIXED
uint32_t blend014(uint32_t c1, uint32_t c2, uint16_t blend) {
  if (blend == 0) return c1;
  if (blend == 0xFFFF) return c2;
  uint32_t r = ((R(c2) * blend) + (R(c1) * (0xFFFFu - blend))) >> 16, g = ((G(c2) * blend) + (G(c1) * (0xFFFFu - blend))) >> 16;
  uint32_t b = ((B(c2) * blend) + (B(c1) * (0xFFFFu - blend))) >> 16, w = ((W(c2) * blend) + (W(c1) * (0xFFFFu - blend))) >> 16;
  return RGBW32(r, g, b, w);
}
uint8_t scale8(uint8_t i, uint8_t s) { return (uint16_t(i) * (1 + uint16_t(s))) >> 8; }
// WLED 16.0.1's 8-bit blend, which the 0.14.4 transitions must not take
uint32_t color_blend(uint32_t c1, uint32_t c2, uint8_t blend) {
  const unsigned inv = 256 - blend, b = blend + 1;
  return RGBW32((R(c1) * inv + R(c2) * b) >> 8, (G(c1) * inv + G(c2) * b) >> 8, (B(c1) * inv + B(c2) * b) >> 8,
                (W(c1) * inv + W(c2) * b) >> 8);
}
inline uint32_t color_blend16(uint32_t c1, uint32_t c2, uint16_t b) { return color_blend(c1, c2, b >> 8); }
"""

# The WLED 16 Segment and strip around the patched functions, with the fields they and the effects use.
SEGMENT = r"""
struct CRGBPalette16 { uint32_t e[16]; int id = -1, blends = 0; uint32_t operator[](int i) const { return e[i & 15]; } };
void nblendPaletteTowardPalette(CRGBPalette16 &cur, CRGBPalette16 &, uint8_t) { cur.blends++; }
struct Segment;
typedef void (*mode_ptr)();
struct Strip {
  Segment *_currentSegment = nullptr; mode_ptr _mode[256] = {}; bool _triggered = false; uint16_t frametime = 23;
  bool offRefresh = false, isMatrix = true; unsigned long now = 0; unsigned W = 20, H = 6;
  uint16_t getFrameTime() const { return frametime; }
  bool isOffRefreshRequired() const { return offRefresh; }
  unsigned getMappedPixelIndex(unsigned i) const { return i; }
  unsigned getLengthTotal() const { return W * H; }
  Segment *mainSeg = nullptr; uint32_t global = 0; bool mso = false;
  Segment &getMainSegment() { return *mainSeg; }
  void setRealtimePixelColor(unsigned i, uint32_t c);
} strip;
#define SEGMENT (*strip._currentSegment)
#define SEGENV SEGMENT
#define SEGCOLOR(x) Segment::_currentColors[x]
struct Segment {
  uint32_t colors[NUM_COLORS] = {0, 0, 0};
  uint16_t start = 0, startY = 0;
  union {
    uint16_t options;
    struct { bool selected : 1; bool reverse : 1; bool on : 1; bool mirror : 1; bool freeze : 1; bool reset : 1;
             bool reverse_y : 1; bool mirror_y : 1; bool transpose : 1; uint8_t map1D2D : 3; uint8_t soundSim : 2; uint8_t set : 2; };
  };
  uint8_t opacity = 255, cct = 127, mode = 0, palette = 0, speed = 128, intensity = 128, custom1 = 128, custom2 = 128;
  struct { uint8_t custom3 : 5; bool check1 : 1; bool check2 : 1; bool check3 : 1; };
  uint32_t step = 0, call = 0; uint16_t aux0 = 0, aux1 = 0; uint8_t *data = nullptr; unsigned _dataLen = 0;
  uint32_t *pixels = nullptr; unsigned len = 0;
  unsigned long next014 = 0; bool imageOwn014 = false;
  struct Transition {
    Segment *_oldSegment = nullptr; unsigned long _start; uint32_t _colors[NUM_COLORS] = {0, 0, 0}; CRGBPalette16 _palT;
    uint16_t _dur; uint16_t _progress = 0; uint8_t _prevPaletteBlends = 0, _palette = 0, _bri = 0, _cct = 0;
    Transition(uint16_t dur = 750) : _start(millis()), _dur(dur) {}
    ~Transition();
  } *_t = nullptr;
  static const Segment *_paint014;
  static bool fadeTransition014, modeBlending014, _modeBlend;
  static uint8_t paletteFade014;
  static uint32_t _currentColors[NUM_COLORS];
  static CRGBPalette16 _currentPalette;
  static unsigned _vWidth, _vHeight, _vLength;
  static uint16_t maxWidth;
  static constexpr uint8_t TR014_ANY = 0, TR014_FADE = 1, TR014_FX = 2, TR014_PAL = 3;
  explicit Segment(unsigned n = 0) : options(0), custom3(16), check1(false), check2(false), check3(false) {
    on = true; len = n; pixels = n ? new uint32_t[n]() : nullptr;
  }
  Segment(const Segment &o) : options(0), custom3(0), check1(false), check2(false), check3(false) {  // WLED 16: a full copy
    std::memcpy((void *)this, (const void *)&o, sizeof(Segment));
    _t = nullptr;
    pixels = len ? new uint32_t[len] : nullptr;
    if (len) std::memcpy(pixels, o.pixels, len * sizeof(uint32_t));
    if (o.data) { data = new uint8_t[_dataLen]; std::memcpy(data, o.data, _dataLen); }
  }
  ~Segment() { delete _t; delete[] pixels; delete[] data; }
  bool isInTransition() const { return _t != nullptr; }
  unsigned length() const { return len; }
  bool isActive() const { return true; }
  bool is2D() const { return true; }
  bool hasRGB() const { return true; }
  static unsigned vWidth() { return _vWidth; }
  static unsigned vHeight() { return _vHeight; }
  static unsigned vLength() { return _vLength; }
  void setDrawDimensions() const { _vWidth = strip.W; _vHeight = len / strip.W; _vLength = len; }
  static void modeBlend(bool b) { _modeBlend = b; }
  void loadPalette(CRGBPalette16 &p, uint8_t pal) { p.id = pal; p.blends = 0; for (int i = 0; i < 16; i++) p.e[i] = (pal * 0x9E3779B9u + i * 0x45d9f3bu) & 0xFFFFFF; }
  void stopTransition() { delete _t; _t = nullptr; }
  void beginDraw(uint16_t) {  // WLED 16 FX_fcn.cpp beginDraw() as patched, without the gamma (check_glorb_engine.py's)
    setDrawDimensions();
    for (unsigned i = 0; i < NUM_COLORS; i++) _currentColors[i] = colors[i];
    loadPalette(_currentPalette, palette);
    if (isInTransition()) blendInTransition014();
  }
  bool allocateData(size_t n) { if (data && _dataLen >= n) return true; delete[] data; data = new uint8_t[n](); _dataLen = n; return true; }
  void deallocateData() { delete[] data; data = nullptr; _dataLen = 0; }
  uint32_t getPixelColorRaw(unsigned i) const { return pixels[i]; }
  uint32_t getPixelColorXY(int x, int y) const { return pixels[x + y * vWidth()]; }
  void fill(uint32_t c) { for (unsigned i = 0; i < len; i++) setPixelColorRaw(i, c); }
  uint32_t color_from_palette(uint16_t, bool, bool, uint8_t, uint8_t = 255) const { return 0; }
  uint16_t progress() const;
  static uint32_t paint014(uint32_t under, uint32_t c);
  void startTransition014(uint16_t dur, uint8_t kind);
  void blendInTransition014();
  void swapEnv014(Segment &o);
  void service014(unsigned long nowUp);
  void resetIfRequired014();
  void endTransition014();
  void setPixelColorXY(int x, int y, uint32_t col) const;
  @raw_write@
  @handle@
};
Segment::Transition::~Transition() { delete _oldSegment; }
const Segment *Segment::_paint014 = nullptr;
bool Segment::fadeTransition014 = true, Segment::modeBlending014 = true, Segment::_modeBlend = false;
uint8_t Segment::paletteFade014 = 0;
uint32_t Segment::_currentColors[NUM_COLORS];
CRGBPalette16 Segment::_currentPalette;
unsigned Segment::_vWidth = 0, Segment::_vHeight = 0, Segment::_vLength = 0;
uint16_t Segment::maxWidth = 20;
void Strip::setRealtimePixelColor(unsigned i, uint32_t c) { if (mso) mainSeg->setPixelColorRaw(i, c); else global = c; }
struct ImageState { unsigned long last = ~0ul; unsigned frame = 0; uint32_t canvas[256] = {}; };
ImageState gotImage, refImage;
void endImagePlayback(Segment *) { gotImage = ImageState(); }
"""

# WLED 0.14.4 FX_fcn.cpp's segment around service(), for one segment: its own LEDs stand for the strip's buffer.
REF = r"""
namespace ref {
bool fadeTransition = true, modeBlending = true, _modeBlend = false;
struct Env {  // Segment::tmpsegd_t, plus the options word it swaps whole
  union {
    uint16_t options;
    struct { bool selected : 1; bool reverse : 1; bool on : 1; bool mirror : 1; bool freeze : 1; bool reset : 1; };
  };
  uint32_t colors[NUM_COLORS]; uint8_t speed, intensity, custom1, custom2, custom3; bool check1, check2, check3;
  uint16_t aux0, aux1; uint32_t step, call; uint8_t *data; unsigned _dataLen;
};
uint32_t colors_t[NUM_COLORS];
struct Seg {
  Env e{}; uint8_t opacity = 255, cct = 127, mode = 0, palette = 0; bool reset = false;
  struct T { unsigned long _start; uint16_t _dur; uint8_t _briT, _cctT, _modeT; int _palT; Env _segT; } *_t = nullptr;
  uint32_t leds[256] = {}; unsigned len; unsigned long next_time = 0;
  explicit Seg(unsigned n) : len(n) { e.on = true; e.custom3 = 16; }
  bool isInTransition() const { return _t != nullptr; }
  uint16_t progress() {  // FX_fcn.cpp:345-351
    if (_t) { unsigned diff = millis() - _t->_start; if (_t->_dur > 0 && diff < _t->_dur) return diff * 0xFFFFU / _t->_dur; }
    return 0xFFFFU;
  }
  void startTransition(uint16_t dur) {  // FX_fcn.cpp:286-321
    if (dur == 0) { if (_t) _t->_dur = dur; return; }
    if (_t) return;
    _t = new T{}; _t->_start = millis(); _t->_dur = dur;
    _t->_palT = palette; _t->_briT = e.on ? opacity : 0; _t->_cctT = cct;
    if (modeBlending) {
      _t->_segT = e; _t->_modeT = mode; _t->_segT._dataLen = 0; _t->_segT.data = nullptr;
      if (e._dataLen > 0 && e.data) { _t->_segT.data = new uint8_t[e._dataLen]; std::memcpy(_t->_segT.data, e.data, e._dataLen); _t->_segT._dataLen = e._dataLen; }
    } else for (int i = 0; i < NUM_COLORS; i++) _t->_segT.colors[i] = e.colors[i];
  }
  void stopTransition() { if (_t) { delete[] _t->_segT.data; delete _t; _t = nullptr; } }
  void handleTransition() { if (progress() == 0xFFFFU) stopTransition(); }
  uint8_t currentBri() {  // FX_fcn.cpp:426-434
    uint32_t prog = progress();
    if (prog < 0xFFFFU) { uint32_t cur = (e.on ? opacity : 0) * prog; cur += _t->_briT * (0xFFFFU - prog); return cur / 0xFFFFU; }
    return e.on ? opacity : 0;
  }
  uint8_t currentMode() { uint16_t prog = progress(); if (modeBlending && prog < 0xFFFFU) return _t->_modeT; return mode; }
  uint32_t currentColor(uint8_t slot) { return _t ? blend014(_t->_segT.colors[slot], e.colors[slot], progress()) : e.colors[slot]; }
  void swapSegenv(Env &tmp) { tmp = e; if (_t && &tmp != &_t->_segT) e = _t->_segT; }
  void restoreSegenv(Env &tmp) {
    if (_t && &_t->_segT != &tmp) {
      _t->_segT.aux0 = e.aux0; _t->_segT.aux1 = e.aux1; _t->_segT.step = e.step; _t->_segT.call = e.call;
      _t->_segT.data = e.data; _t->_segT._dataLen = e._dataLen;
    }
    e = tmp;
  }
  void setPixelColor(unsigned i, uint32_t col) {  // FX_fcn.cpp:722-771, FX_2Dfcn.cpp setPixelColorXY
    uint8_t b = currentBri();
    if (b < 255) col = RGBW32(scale8(R(col), b), scale8(G(col), b), scale8(B(col), b), scale8(W(col), b));
    uint32_t tmpCol = col;
    if (_modeBlend) tmpCol = blend014(leds[i], col, 0xFFFFU - progress());
    leds[i] = tmpCol;
  }
  bool allocateData(size_t n) { if (e.data && e._dataLen >= n) return true; delete[] e.data; e.data = new uint8_t[n](); e._dataLen = n; return true; }
  void resetIfRequired() {  // FX_fcn.cpp:195-201: the LEDs stay
    if (!reset) return;
    delete[] e.data; e.data = nullptr; e._dataLen = 0;
    next_time = 0; e.step = 0; e.call = 0; e.aux0 = 0; e.aux1 = 0; reset = false;
    refImage = ImageState();
  }
  void service(unsigned long nowUp, bool triggered, mode_ptr *modes);
};
Seg *cur = nullptr;
void Seg::service(unsigned long nowUp, bool triggered, mode_ptr *modes) {  // FX_fcn.cpp:1157-1215
  handleTransition();
  resetIfRequired();
  const bool due = nowUp > next_time || triggered;
  for (int c = 0; c < NUM_COLORS; c++) colors_t[c] = currentColor(c);
  uint8_t tmpMode = currentMode();
  cur = this;
  modes[mode]();
  uint16_t delay = mode == FX_MODE_STATIC && !strip.offRefresh ? 350 : strip.frametime;
  if (modeBlending && mode != tmpMode) {
    Env tmp;
    _modeBlend = true;
    swapSegenv(tmp);
    modes[tmpMode]();
    restoreSegenv(tmp);
    uint16_t d2 = tmpMode == FX_MODE_STATIC && !strip.offRefresh ? 350 : strip.frametime;
    delay = delay < d2 ? delay : d2;
    _modeBlend = false;
  }
  e.call++;
  if (isInTransition() && delay > strip.frametime) delay = strip.frametime;
  if (due) next_time = nowUp + delay;
}
}  // namespace ref
"""

# Effects that show what the engine does: Paint draws from its state (call, aux0, step, data, sliders, raw colours,
# options), Reader fades the LEDs it finds and adds a dot (as Black Hole and Frizzles), Image draws at its frame ticks.
EFFECTS = r"""
static uint32_t frameColour(unsigned frame, unsigned i) { return ((frame * 0x2f1d3u) ^ (i * 0x9e3779u)) & 0xFFFFFF; }
static void fxSolid() { for (unsigned i = 0; i < NPX; i++) SET(i, COL(0)); }
static void fxPaint() {
  if (ENV.call == 0) ENV.aux0 = ENV.speed;
  ALLOC(4);
  ENV.data[0] += 3 + ENV.intensity % 7;
  for (unsigned i = 0; i < NPX; i++) {
    const unsigned k = ENV.reverse ? NPX - 1 - i : i;
    const uint32_t h = (k * 2654435761u) ^ (ENV.aux0 * 40503u) ^ (ENV.step << 3) ^ (ENV.call * 977u) ^ ENV.data[0] ^
                       (ENV.custom1 << 8) ^ (ENV.custom3 << 16) ^ (ENV.check1 ? 0x5a5a5au : 0u);
    SET(i, (h & 0xFFFFFF) ^ (COL(0) & 0x0F0F0F) ^ (ENV.colors[1] & 0x010101));
  }
  ENV.aux0 += ENV.speed + 1; ENV.step += 3;
}
static void fxReader() {
  for (unsigned i = 0; i < NPX; i++) { const uint32_t c = GET(i); SET(i, RGBW32(R(c) * 7 / 8, G(c) * 7 / 8, B(c) * 7 / 8, 0)); }
  SET((ENV.call * 5 + ENV.aux0) % NPX, COL(0) | 0x202020);
  ENV.aux0 += ENV.intensity & 3;
}
"""
IMAGE_TICKS = r"""
static void fxImage() {  // WLED 16 renderImageToSegment(): a frame at its ticks, nothing in between; a frame may draw part
  if (IMG.last == ~0ul || millis() - IMG.last >= 80) {
    IMG.last = millis(); IMG.frame++;
    for (unsigned i = 0; i < NPX; i++) if ((i + IMG.frame) % 3) SET(i, frameColour(IMG.frame, i));
  }
}
"""
IMAGE_EVERY_FRAME = r"""
static void fxImage() {  // an effect that draws every frame, as every 0.14.4 effect: its canvas, which starts as the LEDs
  if (IMG.last == ~0ul) for (unsigned i = 0; i < NPX; i++) IMG.canvas[i] = GET(i);
  if (IMG.last == ~0ul || millis() - IMG.last >= 80) {
    IMG.last = millis(); IMG.frame++;
    for (unsigned i = 0; i < NPX; i++) if ((i + IMG.frame) % 3) IMG.canvas[i] = frameColour(IMG.frame, i);
  }
  for (unsigned i = 0; i < NPX; i++) SET(i, IMG.canvas[i]);
}
"""

SERVICE_DRIVER = r"""
static bool twoD = false;
namespace got {
#define NPX SEGMENT.length()
#define SET(i, c) (twoD ? SEGMENT.setPixelColorXY((i) % strip.W, (i) / strip.W, c) : SEGMENT.setPixelColorRaw(i, c))
#define GET(i) SEGMENT.getPixelColorRaw(i)
#define COL(k) SEGCOLOR(k)
#define ENV SEGENV
#define ALLOC(n) SEGENV.allocateData(n)
#define IMG gotImage
@effects@
@image_ticks@
#undef NPX
#undef SET
#undef GET
#undef COL
#undef ENV
#undef ALLOC
#undef IMG
}
namespace refx {
#define NPX ref::cur->len
#define SET(i, c) ref::cur->setPixelColor(i, c)
#define GET(i) ref::cur->leds[i]
#define COL(k) ref::colors_t[k]
#define ENV ref::cur->e
#define ALLOC(n) ref::cur->allocateData(n)
#define IMG refImage
@effects@
@image_every@
}
static mode_ptr refModes[256];
static void same(const char *what, unsigned long got, unsigned long want, unsigned run, unsigned frame) {
  if (got != want) FAIL("run %u frame %u: %s %lx, WLED 0.14.4 %lx\n", run, frame, what, got, want);
}
static void scenario(unsigned run, bool image) {
  seed = run * 7919 + 1;
  const unsigned n = 120;
  Segment *seg = new Segment(n); ref::Seg *rs = new ref::Seg(n);
  Segment::fadeTransition014 = ref::fadeTransition = image || rnd() % 4;
  Segment::modeBlending014 = ref::modeBlending = image || rnd() % 4;
  Segment::paletteFade014 = rnd() & 1;
  uint16_t dur = 200 + rnd() % 1300;
  const uint8_t modes[] = {FX_MODE_STATIC, 1, 2};
  seg->mode = rs->mode = image ? 1 + rnd() % 2 : modes[rnd() % 3];
  for (int i = 0; i < 3; i++) seg->colors[i] = rs->e.colors[i] = rnd() & 0xFFFFFF;
  seg->speed = rs->e.speed = rnd(); seg->intensity = rs->e.intensity = rnd(); seg->custom1 = rs->e.custom1 = rnd();
  seg->opacity = rs->opacity = image ? 255 : rnd();
  const unsigned imageAt = image ? 20 + rnd() % 60 : ~0u;
  unsigned long t = 1000 + rnd() % 5000;
  gotImage = refImage = ImageState();
  for (unsigned frame = 0; frame < 260; frame++) {
    t += strip.frametime + 1 + rnd() % 17;  // the frame gate starts a frame once more than the frame time passed
    fakeMillis = t;
    unsigned events = rnd() % 9 == 0 ? 1 + rnd() % 3 : 0;
    if (frame + 4 == imageAt && rnd() % 2) events = 1;  // a transition the image effect's switch meets
    for (unsigned k = 0; k < events || frame == imageAt; k++) {
      unsigned what = rnd() % (image ? 4 : 7);
      if (frame == imageAt) what = 7;
      const uint8_t kinds[] = {Segment::TR014_FADE, Segment::TR014_FX, Segment::TR014_PAL};
      auto start = [&](int kind) {  // the setter: transition first, then the change (FX_fcn.cpp setColor() ... setPalette())
        seg->startTransition014(dur, kinds[kind]);
        if ((kind == 0 && ref::fadeTransition) || (kind == 1 && ref::modeBlending) || (kind == 2 && Segment::paletteFade014)) rs->startTransition(dur);
      };
      if (what == 0) { const unsigned s = rnd() % 3; const uint32_t c = rnd() & 0xFFFFFF;
        if (c != seg->colors[s]) { start(0); seg->colors[s] = rs->e.colors[s] = c; } }
      else if (what == 1 || what == 7) { uint8_t m = what == 7 ? FX_MODE_IMAGE : modes[rnd() % 3];
        if (image && (seg->mode == FX_MODE_IMAGE || m == FX_MODE_STATIC)) m = seg->mode;
        if (m != seg->mode) { start(1); seg->mode = rs->mode = m; seg->reset = rs->reset = true; } }
      else if (what == 2) { const uint8_t p = 1 + rnd() % 60; if (p != seg->palette) { start(2); seg->palette = rs->palette = p; } }
      else if (what == 3) { seg->speed = rs->e.speed = rnd(); seg->custom3 = rs->e.custom3 = rnd() & 31; seg->check1 = rs->e.check1 = rnd() & 1; }
      else if (what == 4) { const uint8_t o = rnd(); if (o != seg->opacity) { start(0); seg->opacity = rs->opacity = o; } }
      else if (what == 5) { const bool v = rnd() & 1; if (v != seg->on) { start(0); seg->on = rs->e.on = v; } }
      else if (what == 6) { if (rnd() & 1) dur = rnd() % 4 ? 200 + rnd() % 1300 : 0;
        else { seg->startTransition014(0, Segment::TR014_ANY); rs->startTransition(0); } }  // setTransitionMode(false)
      if (frame == imageAt) break;
      same("in a transition", seg->isInTransition(), rs->isInTransition(), run, frame);
      if (seg->isInTransition()) {
        same("transition start", seg->_t->_start, rs->_t->_start, run, frame);
        same("transition time", seg->_t->_dur, rs->_t->_dur, run, frame);
        same("brightness it starts from", seg->_t->_bri, rs->_t->_briT, run, frame);
        same("palette it starts from", seg->_t->_palette, rs->_t->_palT, run, frame);
        for (int i = 0; i < 3; i++) same("colour it starts from", seg->_t->_colors[i], rs->_t->_segT.colors[i], run, frame);
        same("old effect stored", seg->_t->_oldSegment != nullptr, ref::modeBlending, run, frame);
        if (seg->_t->_oldSegment) same("old effect", seg->_t->_oldSegment->mode, rs->_t->_modeT, run, frame);
      }
    }
    const bool triggered = rnd() % 11 == 0;
    strip._triggered = triggered;
    seg->handleTransition();           // WLED 16 service() as patched: handleTransition(), resetIfRequired(), the hook
    if (seg->reset) seg->resetIfRequired014();
    seg->service014(t);
    rs->service(t, triggered, refModes);
    strip._triggered = false;
    for (unsigned i = 0; i < n; i++) same("LED", seg->pixels[i], rs->leds[i], run, frame);
    same("call counter", seg->call, rs->e.call, run, frame);
    same("aux0", seg->aux0, rs->e.aux0, run, frame);
    same("next_time", seg->next014, rs->next_time, run, frame);
    if (Segment::_paint014 || Segment::_modeBlend) FAIL("run %u: service014() leaves a write state behind\n", run);
  }
  delete seg; delete rs;
}
int main() {
  strip._mode[0] = got::fxSolid; strip._mode[1] = got::fxPaint; strip._mode[2] = got::fxReader; strip._mode[FX_MODE_IMAGE] = got::fxImage;
  refModes[0] = refx::fxSolid; refModes[1] = refx::fxPaint; refModes[2] = refx::fxReader; refModes[FX_MODE_IMAGE] = refx::fxImage;
  for (unsigned run = 0; run < 160; run++) { twoD = run & 1; scenario(run, false); }
  for (unsigned run = 160; run < 220; run++) { twoD = run & 1; scenario(run, true); }
  std::puts("service014: every LED, the call counter, aux0, next_time and each transition's stored state equal WLED 0.14.4 "
            "(220 runs, 1D and 2D writes, the image effect held between its ticks)");
}
"""

# The real Black Hole and Frizzles after an effect change: their first frame reads the previous composite.
GLORB_DRIVER = r"""
static uint32_t cAdd(uint32_t a, uint32_t b) {
  return RGBW32(std::min(255, R(a) + R(b)), std::min(255, G(a) + G(b)), std::min(255, B(a) + B(b)), std::min(255, W(a) + W(b)));
}
uint32_t color_add(uint32_t a, uint32_t b, bool) { return cAdd(a, b); }
static void paint() { for (unsigned i = 0; i < SEGMENT.length(); i++) SEGMENT.setPixelColorXY(i % 20, i / 20, (i * 0x6b43a9u) & 0xFFFFFF); }
static void firstFrame(Segment &s, uint8_t fx) { strip._currentSegment = &s; s.beginDraw(0xFFFF); Segment::_paint014 = &s; strip._mode[fx](); Segment::_paint014 = nullptr; }
int main() {
  strip._mode[1] = paint; strip._mode[192] = glorb_mode_blackhole; strip._mode[191] = glorb_mode_frizzles;
  Segment::modeBlending014 = false; fakeMillis = strip.now = 73000;
  for (uint8_t fx : {uint8_t(192), uint8_t(191)}) {
    Segment seg(120); seg.mode = 1; seg.palette = 13; seg.custom1 = 200; seg.custom2 = 40; seg.speed = 90; seg.intensity = 170;
    seg.service014(fakeMillis);
    std::vector<uint32_t> before(seg.pixels, seg.pixels + 120);
    seg.mode = fx; seg.reset = true; seg.allocateData(16);
    seg.handleTransition(); seg.resetIfRequired014(); seg.service014(fakeMillis);
    Segment from(120), black(120);
    for (Segment *s : {&from, &black}) { s->mode = fx; s->palette = 13; s->custom1 = 200; s->custom2 = 40; s->speed = 90; s->intensity = 170; }
    std::copy(before.begin(), before.end(), from.pixels);
    firstFrame(from, fx); firstFrame(black, fx);
    if (!std::equal(seg.pixels, seg.pixels + 120, from.pixels)) FAIL("fx %u: the first frame after the change does not start from the previous composite\n", fx);
    if (std::equal(seg.pixels, seg.pixels + 120, black.pixels)) FAIL("fx %u: the first frame does not tell the composite from black\n", fx);
  }
  std::puts("Black Hole and Frizzles start from the previous composite after an effect change, as on 0.14.4's LEDs");
}
"""

GLORB_HELPERS = ("glorb_mode_static_fallback", "glorb_sin8", "glorb_scale8", "glorb_palette_color", "glorb_color_from_palette",
                 "glorb_beat88", "glorb_beat16", "glorb_beatsin8", "glorb_nscale8", "glorb_cellMapped", "glorb_getPixelColorXY",
                 "glorb_setPixelColorXY", "glorb_color_add", "glorb_addPixelColorXY", "glorb_fadeToBlackBy", "glorb_blur2d",
                 "glorb_mode_blackhole", "glorb_mode_frizzles")
GLORB_MOCK = r"""
#define SEG_W Segment::vWidth()
#define SEG_H Segment::vHeight()
#define SEGLEN Segment::vLength()
#define SEGPALETTE Segment::_currentPalette
enum TBlendType { NOBLEND, LINEARBLEND, LINEARBLEND_NOWRAP };
uint8_t paletteBlend = 0;
#define PALETTE_SOLID_WRAP (paletteBlend == 1 || paletteBlend == 3)
#define GLORB_FALLBACK { glorb_mode_static_fallback(); return; }
"""

# The ramp of the global brightness: WLED 0.14.4 led.cpp:79-92, 136-155, 185-206 against the patched functions.
LED_MOCK = r"""
struct StripB {
  unsigned transition = 700; unsigned triggers = 0, briCalls = 0, modeCalls = 0; int lastBri = -1, lastMode = -1;
  unsigned getTransition() const { return transition; } void setTransition(unsigned t) { transition = t; }
  void trigger() { triggers++; } void setBrightness(uint8_t b) { briCalls++; lastBri = b; }
  void setTransitionMode(bool t) { modeCalls++; lastMode = t; }
};
#define GLOBALS byte bri = 0, briOld = 0, briT = 0; bool transitionActive = false, jsonTransitionOnce = false; \
  unsigned long transitionStartTime = 0; uint16_t transitionDelay = 700; StripB strip; \
  void applyBri() { strip.setBrightness(briT); }
namespace got { GLOBALS struct Segment { static bool fadeTransition014; }; bool Segment::fadeTransition014 = true;
@led@
}
namespace ref { GLOBALS bool fadeTransition = true; float tperLast = 0;
void applyFinalBri() { briOld = bri; briT = bri; applyBri(); }
void stateUpdatedEnd() {
  if (fadeTransition) {
    if (strip.getTransition() == 0) { jsonTransitionOnce = false; transitionActive = false; applyFinalBri(); strip.trigger(); return; }
    if (transitionActive) { briOld = briT; tperLast = 0; } else strip.setTransitionMode(true);
    transitionActive = true;
    transitionStartTime = millis();
  } else { applyFinalBri(); strip.trigger(); }
}
void handleTransitions() {
  if (transitionActive && strip.getTransition() > 0) {
    float tper = (millis() - transitionStartTime)/(float)strip.getTransition();
    if (tper >= 1.0f) {
      strip.setTransitionMode(false);
      if (jsonTransitionOnce) strip.setTransition(transitionDelay);
      transitionActive = false; jsonTransitionOnce = false; tperLast = 0;
      applyFinalBri();
      return;
    }
    if (tper - tperLast < 0.004f) return;
    tperLast = tper;
    briT = briOld + ((bri - briOld) * tper);
    applyBri();
  }
}
}
int main() {
  for (unsigned run = 0; run < 60; run++) {
    seed = run + 11;
    got::Segment::fadeTransition014 = ref::fadeTransition = run % 5 != 4;
    got::strip = ref::strip = StripB(); got::strip.transition = ref::strip.transition = 300 + rnd() % 1500;
    got::bri = got::briOld = got::briT = ref::bri = ref::briOld = ref::briT = 0;
    got::transitionActive = ref::transitionActive = got::jsonTransitionOnce = ref::jsonTransitionOnce = false;
    fakeMillis = 5000 + rnd() % 9000;
    for (unsigned step = 0; step < 12000; step++) {
      fakeMillis += 1 + (rnd() % 7 == 0);
      if (rnd() % 120 == 0) {  // a state update: colorUpdated() -> stateUpdated()
        got::bri = ref::bri = rnd() % 4 ? rnd() : 0;
        if (rnd() % 5 == 0) {  // "tt": a transition for this change only
          const unsigned tt = rnd() % 3 ? rnd() % 2000 : 0;
          got::strip.setTransition(tt); ref::strip.setTransition(tt); got::jsonTransitionOnce = ref::jsonTransitionOnce = true;
        }
        got::stateTransition014(); ref::stateUpdatedEnd();
      }
      got::handleTransitions014(); ref::handleTransitions();
      if (got::briT != ref::briT || got::briOld != ref::briOld || got::transitionActive != ref::transitionActive ||
          got::jsonTransitionOnce != ref::jsonTransitionOnce || got::transitionStartTime != ref::transitionStartTime ||
          got::strip.transition != ref::strip.transition || got::strip.triggers != ref::strip.triggers ||
          got::strip.briCalls != ref::strip.briCalls || got::strip.lastBri != ref::strip.lastBri ||
          got::strip.modeCalls != ref::strip.modeCalls || got::strip.lastMode != ref::strip.lastMode)
        FAIL("run %u at %lu ms: briT %u/%u briOld %u/%u active %d/%d start %lu/%lu triggers %u/%u brightness calls %u/%u "
             "(patched/0.14.4)\n", run, fakeMillis, got::briT, ref::briT, got::briOld, ref::briOld, got::transitionActive,
             ref::transitionActive, got::transitionStartTime, ref::transitionStartTime, got::strip.triggers, ref::strip.triggers,
             got::strip.briCalls, ref::strip.briCalls);
    }
  }
  std::puts("the brightness ramp equals WLED 0.14.4: briT, its refresh step, restarts, the end and every frame request");
}
"""

# color_blend014, paint014 and blendInTransition014 on a clock that ticks at every millis() call.
HELPER_DRIVER = r"""
static uint16_t prog014(const Segment &s) {  // FX_fcn.cpp:345-351, one reading of millis()
  if (s.isInTransition()) { unsigned diff = millis() - s._t->_start; if (s._t->_dur > 0 && diff < s._t->_dur) return diff * 0xFFFFU / s._t->_dur; }
  return 0xFFFFU;
}
int main() {
  for (uint32_t c1 : {0x00000000u, 0x00FF00FFu, 0x12345678u, 0xFFFFFFFFu, 0x000000D2u})
    for (uint32_t c2 : {0x00000000u, 0x000000FFu, 0x87654321u, 0xFFFFFFFFu})
      for (unsigned b = 0; b < 65536; b += 7) {
        const uint16_t bb = b == 65534 ? 65535 : b;
        if (color_blend014(c1, c2, bb) != blend014(c1, c2, bb)) FAIL("color_blend014 %08x %08x %u\n", c1, c2, bb);
      }
  if (color_blend014(0x0000FFu, 0x0000FFu, 1000) != 0x0000FEu) FAIL("0.14.4 loses one step blending a colour with itself\n");
  ticking = true;
  Segment s;
  for (int k = 0; k < 300000; ++k) {
    s._t = k % 5 ? new Segment::Transition(k % 17 ? rnd() % 2000 : 0) : nullptr;
    if (s._t) { s._t->_start = fakeMillis - rnd() % 2500; s._t->_bri = rnd(); }
    s.opacity = rnd(); s.on = rnd() & 1;
    Segment::_paint014 = &s; Segment::_modeBlend = rnd() & 1;
    const uint32_t under = rnd() ^ (rnd() << 8), c = rnd() ^ (rnd() << 8);
    const unsigned long at = fakeMillis;
    const uint32_t got = Segment::paint014(under, c);
    const unsigned long gotReads = fakeMillis - at;
    fakeMillis = at;  // 0.14.4's readings on the same clock: currentBri()'s, then the mode blend's
    const uint16_t p1 = prog014(s);
    uint8_t bri = s.on ? s.opacity : 0;
    if (p1 < 0xFFFFU) bri = ((s.on ? s.opacity : 0) * (uint32_t)p1 + s._t->_bri * (uint32_t)(0xFFFFU - p1)) / 0xFFFFU;
    uint32_t want = c;
    if (bri < 255) want = RGBW32(scale8(R(c), bri), scale8(G(c), bri), scale8(B(c), bri), scale8(W(c), bri));
    if (Segment::_modeBlend) want = blend014(under, want, 0xFFFFU - prog014(s));
    if (got != want || gotReads != fakeMillis - at)
      FAIL("paint014 %08x over %08x: %08x, 0.14.4 %08x (%lu readings, 0.14.4 %lu)\n", c, under, got, want, gotReads, fakeMillis - at);
    if (s._t) {  // the colours and the palette in a transition: Segment::currentColor() x3, then setCurrentPalette()
      for (int i = 0; i < 3; i++) { s.colors[i] = rnd(); s._t->_colors[i] = rnd(); }
      Segment::paletteFade014 = rnd() & 1;
      const unsigned long at2 = fakeMillis;
      fakeMillis = at2 + 3;
      const unsigned p4 = prog014(s), most = p4 < 0xFFFFU ? (255U * p4) / 0xFFFFU : 0;
      fakeMillis = at2;
      s._t->_prevPaletteBlends = rnd() % (most + 1);
      const unsigned prevBlends = s._t->_prevPaletteBlends;
      s._t->_palT.blends = 0;
      s.blendInTransition014();
      const unsigned long gotReads2 = fakeMillis - at2;
      fakeMillis = at2;
      for (int i = 0; i < 3; i++) {
        const uint32_t wantC = blend014(s._t->_colors[i], s.colors[i], prog014(s));
        if (Segment::_currentColors[i] != wantC) FAIL("transition colour %d: %08x, 0.14.4 %08x\n", i, Segment::_currentColors[i], wantC);
      }
      const unsigned p = prog014(s);
      const unsigned blends = Segment::paletteFade014 && p < 0xFFFFU ? (255U * p) / 0xFFFFU - prevBlends : 0;
      if ((unsigned)s._t->_palT.blends != blends) FAIL("palette blends %d, 0.14.4 %u (light.tr.pal %u)\n", s._t->_palT.blends, blends, Segment::paletteFade014);
      if (gotReads2 != fakeMillis - at2) FAIL("blendInTransition014() reads millis() %lu times, 0.14.4 %lu\n", gotReads2, fakeMillis - at2);
    }
    delete s._t; s._t = nullptr;
  }
  Segment::_paint014 = nullptr;
  std::puts("color_blend014, paint014 and the transition colours and palette equal WLED 0.14.4, each from its own progress()");
}
"""

# cfg light.tr: ArduinoJson's `value | default` takes the value only when it has the default's type.
CFG_DRIVER = r"""
struct Var { int type = 0; long v = 0; };  // 0 absent, 1 bool, 2 integer
struct Ref {
  Var &var;
  template <class T> T operator|(T def) const {
    if (std::is_same<T, bool>::value) return var.type == 1 ? (T)var.v : def;
    return var.type == 2 && var.v >= 0 && var.v <= 255 ? (T)var.v : def;
  }
  void operator=(bool b) { var.type = 1; var.v = b; }
  void operator=(uint8_t i) { var.type = 2; var.v = i; }
};
struct Obj { std::map<std::string, Var> m; Ref operator[](const char *k) { return Ref{m[k]}; } };
struct StripC { unsigned transition = 1; void setTransition(unsigned t) { transition = t; } } strip;
uint16_t transitionDelayDefault = 700;
struct Segment { static @mode_t@ fadeTransition014; static @fx_t@ modeBlending014; static @pal_t@ paletteFade014; };
@mode_t@ Segment::fadeTransition014 = true; @fx_t@ Segment::modeBlending014 = true; @pal_t@ Segment::paletteFade014 = 0;
void readTr(Obj &light_tr) { @read@ }
void writeTr(Obj &light_tr) { @write@ }
int main() {
  struct Case { Var mode, fx, pal; bool wantMode, wantFx; unsigned wantPal; };
  const Case cases[] = {
    {{1, 1}, {1, 1}, {2, 0}, true, true, 0},      // the factory cfg.json: "mode": true, "fx": true, "pal": 0
    {{1, 0}, {1, 0}, {2, 1}, false, false, 1},
    {{1, 1}, {1, 0}, {2, 1}, true, false, 1},
    {{0, 0}, {0, 0}, {0, 0}, true, true, 0},      // absent: 0.14.4's defaults
    {{2, 0}, {2, 1}, {1, 1}, true, true, 0},      // other types: the defaults stay, as 0.14.4's | reads them
  };
  for (const Case &c : cases) {
    Segment::fadeTransition014 = Segment::modeBlending014 = true; Segment::paletteFade014 = 0; strip.transition = 1;
    Obj in; in.m["mode"] = c.mode; in.m["fx"] = c.fx; in.m["pal"] = c.pal;
    readTr(in);
    if (Segment::fadeTransition014 != c.wantMode || Segment::modeBlending014 != c.wantFx || Segment::paletteFade014 != c.wantPal)
      FAIL("cfg read: mode %d fx %d pal %u, 0.14.4 %d %d %u\n", Segment::fadeTransition014, Segment::modeBlending014,
           Segment::paletteFade014, c.wantMode, c.wantFx, c.wantPal);
    if (strip.transition != (c.wantMode ? transitionDelayDefault : 0u)) FAIL("cfg: transition %u with light.tr.mode %d\n", strip.transition, c.wantMode);
    Obj out; writeTr(out);
    if (out.m["mode"].type != 1 || out.m["mode"].v != c.wantMode || out.m["fx"].type != 1 || out.m["fx"].v != c.wantFx ||
        out.m["pal"].type != 2 || out.m["pal"].v != (long)c.wantPal)
      FAIL("cfg written: mode %d:%ld fx %d:%ld pal %d:%ld (type:value), 0.14.4 bool %d, bool %d, integer %u\n", out.m["mode"].type,
           out.m["mode"].v, out.m["fx"].type, out.m["fx"].v, out.m["pal"].type, out.m["pal"].v, c.wantMode, c.wantFx, c.wantPal);
    Obj again; again.m = out.m; Segment::fadeTransition014 = !c.wantMode; Segment::modeBlending014 = !c.wantFx; Segment::paletteFade014 = 7;
    readTr(again);
    if (Segment::fadeTransition014 != c.wantMode || Segment::modeBlending014 != c.wantFx || Segment::paletteFade014 != c.wantPal)
      FAIL("cfg: what is written does not read back\n");
  }
  std::puts("cfg light.tr.mode, fx and pal: read and written as 0.14.4 (pal an integer), and they read back");
}
"""

# Realtime data on the main segment takes its currentBri() as 0.14.4's seg.setPixelColor() does (udp.cpp:595-612).
UDP_DRIVER = r"""
uint16_t arlsOffset = 0; bool arlsDisableGammaCorrection = true, gammaCorrectCol = false;
#define useMainSegmentOnly strip.mso
struct NeoGammaWLEDMethod { static uint8_t rawGamma8(uint8_t v) { return v; } };
uint8_t gamma8(uint8_t v) { return v; }
@udp@
int main() {
  Segment main(8); strip.mainSeg = &main;
  for (int k = 0; k < 20000; k++) {
    strip.mso = rnd() & 1; main.opacity = rnd(); main.on = rnd() % 4;
    main._t = rnd() % 3 ? nullptr : new Segment::Transition(500);
    if (main._t) { main._t->_start = fakeMillis - rnd() % 600; main._t->_bri = rnd(); }
    const uint8_t r = rnd(), g = rnd(), b = rnd(), w = rnd();
    main.pixels[3] = 0x12345678; strip.global = 0;
    setRealtimePixel(3, r, g, b, w);
    if (Segment::_paint014) FAIL("setRealtimePixel() leaves the segment's writes at its opacity\n");
    const uint32_t c = RGBW32(r, g, b, w);
    unsigned bri = main.on ? main.opacity : 0;
    if (main._t) { unsigned p = (unsigned)(fakeMillis - main._t->_start) < 500 ? (fakeMillis - main._t->_start) * 0xFFFFU / 500 : 0xFFFF;
      if (p < 0xFFFF) bri = (bri * p + main._t->_bri * (0xFFFFU - p)) / 0xFFFFU; }
    const uint32_t want = bri < 255 ? RGBW32(scale8(r, bri), scale8(g, bri), scale8(b, bri), scale8(w, bri)) : c;
    if (strip.mso ? main.pixels[3] != want : (strip.global != c || main.pixels[3] != 0x12345678))
      FAIL("realtime pixel %08x with mso %d at opacity %u: segment %08x global %08x, 0.14.4 %08x\n", c, strip.mso, bri,
           main.pixels[3], strip.global, strip.mso ? want : c);
    delete main._t; main._t = nullptr;
  }
  std::puts("realtime data: on the main segment (mso) at its currentBri(), as 0.14.4's seg.setPixelColor(); else as sent");
}
"""

FX_FUNCTIONS = ("Segment::progress", "Segment::startTransition014", "Segment::blendInTransition014", "Segment::paint014",
                "Segment::swapEnv014", "Segment::service014", "Segment::resetIfRequired014", "Segment::endTransition014")


def fill(template, **parts):
    for name, part in parts.items():
        template = template.replace(f"@{name}@", part)
    return template


def segment_code(src):
    return (fill(SEGMENT, raw_write=src.inline_raw_write(), handle=src.inline_handle()) + src.function("color_blend014", "colors.cpp") + "\n"
            + "\n".join(src.function(name, "FX_fcn.cpp") for name in FX_FUNCTIONS) + "\n" + src.set_pixel_xy() + "\n")


def service_program(src):
    return PRELUDE + segment_code(src) + REF + fill(SERVICE_DRIVER, effects=EFFECTS, image_ticks=IMAGE_TICKS, image_every=IMAGE_EVERY_FRAME)


def glorb_program(src):
    return (PRELUDE + segment_code(src) + GLORB_MOCK + GLORB_DRIVER.split("static void paint()")[0]
            + "\n".join(glorb_fx(name) for name in GLORB_HELPERS) + "\nstatic void paint()"
            + GLORB_DRIVER.split("static void paint()")[1])


def helper_program(src):
    return PRELUDE + segment_code(src) + HELPER_DRIVER


def led_program(src):
    text = src.text("led.cpp")
    led = "\n".join([re.search(r"static float tperLast014[^;]*;", text).group(0), engine.function(text, "applyFinalBri"),
                     engine.function(text, "stateTransition014"), engine.function(text, "handleTransitions014")])
    return PRELUDE + fill(LED_MOCK, led=led)


def cfg_program(src):
    statements = src.statements("cfg.cpp", 'light_tr["mode"]', 'light_tr["fx"]', 'light_tr["pal"]', "fadeTransition014 ?")
    write = [s for s in statements if re.match(r'light_tr\["\w+"\]\s*=', s)]
    read = [s for s in statements if s not in write]
    if len(read) != 4 or len(write) != 3:
        raise ValueError(f"cfg light.tr: {len(read)} reads (with setTransition) and {len(write)} writes, expected 4 and 3")
    types = {}
    for name in ("fadeTransition014", "modeBlending014", "paletteFade014"):  # as FX.h declares them
        found = re.search(r"static\s+(bool|uint8_t)\s+(?:\w+\s*,\s*)*" + name + r"\b", src.text("FX_fcn.cpp"))
        if not found:
            raise ValueError(f"Segment::{name} is not declared")
        types[name] = found.group(1)
    return PRELUDE + "#include <type_traits>\n" + fill(CFG_DRIVER, read="\n".join(read), write="\n".join(write),
                                                       mode_t=types["fadeTransition014"], fx_t=types["modeBlending014"],
                                                       pal_t=types["paletteFade014"])


def udp_program(src):
    return PRELUDE + segment_code(src) + fill(UDP_DRIVER, udp=src.function("setRealtimePixel", "udp.cpp"))


# The call sites in WLED 16, as the define compiles them (code without whitespace; macros as 16.0.1 expands them).
HOOKS = {
    "FX_fcn.cpp": [
        ("resetIfRequired() runs 0.14.4's reset", "voidSegment::resetIfRequired(){if(!reset||!isActive())return;resetIfRequired014();return;"),
        ("startTransition() is 0.14.4's", "voidSegment::startTransition(uint16_tdur,boolsegmentCopy){startTransition014(dur,TR014_ANY);return;"),
        ("blendSegment() layers at full strength", "uint8_tSegment::currentBri()const{return255;"),
        ("beginDraw() blends as 0.14.4 before the gamma",
         "loadPalette(Segment::_currentPalette,palette);if(isInTransition())blendInTransition014();if(false){"),
        ("setColor() needs light.tr.mode", "startTransition014(strip.getTransition(),TR014_FADE);colors[slot]=c;"),
        ("setCCT() needs light.tr.mode", "startTransition014(strip.getTransition(),TR014_FADE);cct=k;"),
        ("setOpacity() needs light.tr.mode", "startTransition014(strip.getTransition(),TR014_FADE);opacity=o;"),
        ("setOption(on) needs light.tr.mode", "startTransition014(strip.getTransition(),TR014_FADE);if(val)options|="),
        ("setMode() needs light.tr.fx", "startTransition014(strip.getTransition(),TR014_FX);mode=fx;"),
        ("setPalette() needs light.tr.pal", "startTransition014(strip.getTransition(),TR014_PAL);palette=pal;"),
        ("service() runs service014()", "if(!frozen){seg.service014(nowUp);continue;"),
        ("setBrightness() asks for a frame on 0.14.4's next_time",
         "if(_segments[0].next014>t+22&&t-_lastShow>(_frametime<16?8:15))trigger();"),
    ],
    "FX_2Dfcn.cpp": [("setPixelColorXY() writes through setPixelColorRaw()",
                      "return;setPixelColorRaw(x+y*vWidth(),col);}")],
    "json.cpp": [
        ("per-LED JSON at the segment's opacity", "Segment::_paint014=&seg;for(size_ti=0;i<iarr.size();i++){"),
        ("per-LED JSON ends there", "Segment::_paint014=nullptr;strip.trigger();"),
        ('"transition" needs light.tr.mode', "transitionDelay=tr*100;if(Segment::fadeTransition014)strip.setTransition(transitionDelay);"),
        ('"tt" needs light.tr.mode', "jsonTransitionOnce=true;if(Segment::fadeTransition014)strip.setTransition(tr*100);"),
        ("the fade is the only style", "blendingStyle&=0x1F;blendingStyle=0x00;"),
    ],
    "set.cpp": [("TT= needs light.tr.mode", "transitionDelay=getNumVal(req,pos);if(Segment::fadeTransition014)strip.setTransition(transitionDelay);")],
    "udp.cpp": [("realtime data on the main segment at its opacity",
                 "if(useMainSegmentOnly)Segment::_paint014=&strip.getMainSegment();strip.setRealtimePixelColor(pix,"),
                ("realtime data ends there", ");Segment::_paint014=nullptr;}")],
    "led.cpp": [("stateUpdated() ends in 0.14.4's transition start", "UsermodManager::onStateChange(callMode);stateTransition014();stateChanged=false;}"),
                ("handleTransitions() is 0.14.4's", "updateInterfaces(interfaceUpdateCallMode);handleTransitions014();}")],
    "wled.cpp": [("beginStrip() is 0.14.4's (wled.cpp:509-531) with 16's relay and bus start",
                  "voidWLED::beginStrip(){strip.finalizeInit();strip.makeAutoSegments();strip.setBrightness(0);"
                  "strip.setShowCallback(handleOverlayDraw);doInitBusses=false;offMode=false;handleOnOff(true);"
                  "if(turnOnAtBoot){if(briS>0)bri=briS;elseif(bri==0)bri=128;}else{briLast=briS;bri=0;"
                  "strip.fill((uint32_t)0x000000);strip.show();}if(bootPreset>0)applyPreset(bootPreset,0);colorUpdated(0);return;")],
}


def check_hooks(src):
    for file, hooks in HOOKS.items():
        text = squeeze(src.text(file), src.raw is not None)
        for what, code in hooks:
            if text.count(code) != 1:
                raise ValueError(f"{file}: {what}: {code!r} found {text.count(code)} times")
    if src.raw is not None:
        colpri = "WLED_GLOBAL byte colPri[] _INIT_N(({ 255, 160, 0, 0 }));" in src.raw
    else:
        colpri = re.search(r"\bcolPri\s*\[\s*\]\s*=?\s*\{\s*255\s*,\s*160\s*,\s*0\s*,\s*0\s*\}", src.text("wled.cpp"))
    if not colpri:
        raise ValueError("wled.h: colPri does not start as 0.14.4's col[] (255, 160, 0)")


def run_programs(src, udp=True):
    """Every compiled check; `udp` False where the source does not carry setRealtimePixel() whole (the patch)."""
    check_hooks(src)
    for program in (helper_program, service_program, glorb_program, led_program, cfg_program) + ((udp_program,) if udp else ()):
        engine.compile_and_run(program(src))


FILES = ("FX_fcn.cpp", "FX_2Dfcn.cpp", "colors.cpp", "led.cpp", "cfg.cpp", "json.cpp", "udp.cpp", "set.cpp", "wled.cpp")


def verify(database):
    src = Sources(files={name: engine.preprocess(database, name) for name in FILES})
    run_programs(src)
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import wledlab  # noqa: E402 -- stdlib only
    info = engine.function(src.text("json.cpp"), "serializeInfo")
    if f'"{wledlab.TRANSITION_014}"' not in info or '"transition"' not in info:
        raise ValueError(f"/json/info does not report transition {wledlab.TRANSITION_014!r}, which wledlab flash reads")
    fx = src.text("FX_fcn.cpp")
    defaults = {"mode": r"Segment::fadeTransition014\s*=\s*(true|false)", "fx": r"Segment::modeBlending014\s*=\s*(true|false)",
                "pal": r"Segment::paletteFade014\s*=\s*(\d+)"}
    found = {k: json_value(re.search(r"(?m)^\s*(?:bool|uint8_t)\s+" + v + r"\s*;", fx)) for k, v in defaults.items()}
    if found != wledlab.TRANSITION_014_DEFAULTS:
        raise ValueError(f"the image starts light.tr at {found}, wledlab flash expects {wledlab.TRANSITION_014_DEFAULTS}")
    print(f"/json/info reports transition {wledlab.TRANSITION_014!r} and light.tr starts at {found}, as wledlab flash "
          "expects", flush=True)


def json_value(match):
    if not match:
        return None
    value = match.group(1)
    return {"true": True, "false": False}.get(value, int(value) if value.isdigit() else value)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compile_database", type=Path)
    verify(parser.parse_args().compile_database)
