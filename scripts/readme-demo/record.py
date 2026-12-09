# SPDX-License-Identifier: AGPL-3.0-only
"""Drives the real dashboard in a headless browser and renders docs/assets/ui-demo.gif. Runs INSIDE the Playwright
container started by record.sh (it needs Playwright and Pillow). Arguments: the dashboard URL and the installer log; /out is the target folder.

The flow is the first-run one of a fresh install: the welcome assistant, the interview «Get to know each other» and its
read-back (nothing is saved until a fact is marked Right), the Today page, «Try it now» in the chat panel (the answer to the
second question uses the memory the first one really saved), and the Memories tab. Only the model is scripted
(stub_llm.py); the saving and the recall are the server's own. If the second answer does not come from the saved memory the
script stops instead of recording a lie.
"""
import asyncio, io, os, re, sys, time
from PIL import Image, ImageDraw, ImageFont, ImageChops
from playwright.async_api import async_playwright

URL = sys.argv[1] if len(sys.argv) > 1 else "http://mem0-dashboard:8769"        # the dashboard, as seen from the container
INSTALL_LOG = sys.argv[2] if len(sys.argv) > 2 else ""                           # the installer output, for the opening card
W, H = 1280, 800
BAR = 56                                           # the caption strip under the UI
TH = H + BAR
OUT_W = 960
FPS = 10
OUT = "/out"
FONT_DIRS = ["/usr/share/fonts/truetype/dejavu", "/usr/share/fonts/truetype/liberation", "/usr/share/fonts/truetype/noto"]


def font(size, bold=False, mono=False):
    names = (["DejaVuSansMono-Bold.ttf"] if bold else ["DejaVuSansMono.ttf"]) if mono else \
            (["DejaVuSans-Bold.ttf"] if bold else ["DejaVuSans.ttf"])
    names += [("LiberationMono-Bold.ttf" if bold else "LiberationMono-Regular.ttf") if mono
              else ("LiberationSans-Bold.ttf" if bold else "LiberationSans-Regular.ttf")]
    for d in FONT_DIRS:
        for n in names:
            if os.path.exists(f"{d}/{n}"):
                return ImageFont.truetype(f"{d}/{n}", size)
    return ImageFont.load_default()


# ── the opening card: the real commands and the real last line of the installer ─────────────────────────────────────
def install_line():
    try:
        t = open(INSTALL_LOG).read()
        m = re.search(r"ERI is running\s+\((\d+) s\)", t)
        return f"ERI is running  ({m.group(1)} s)" if m else "ERI is running"
    except OSError:
        return "ERI is running"


def card(upto):
    im = Image.new("RGB", (W, TH), (13, 17, 23)); d = ImageDraw.Draw(im)
    lines = [("$ cp .env.essential .env", (201, 209, 217)),
             ("  # three model lines: LLM_BASE_URL, LLM_API_KEY, LLM_MODEL", (125, 133, 144)),
             ("$ ./install.sh", (201, 209, 217)),
             ("==> Checking the machine, generating the secrets, starting the stack", (88, 166, 255)),
             ("    ok  every port is loopback-only, REST auth is enforced", (63, 185, 80)),
             (install_line(), (63, 185, 80)),
             ("  Open  http://localhost:8769", (201, 209, 217))]
    f = font(26, mono=True)
    y = 250
    for i, (txt, col) in enumerate(lines[:upto]):
        d.text((90, y), txt, font=f, fill=col); y += 46
    d.text((90, 90), "ERI", font=font(54, bold=True), fill=(240, 246, 252))
    d.text((90, 160), "From nothing to a running brain, on your own machine", font=font(26), fill=(125, 133, 144))
    return im


# ── captions and the fake cursor ───────────────────────────────────────────────────────────────────────────────────
def with_caption(im, text):
    out = Image.new("RGB", (W, TH), (17, 24, 39)); out.paste(im, (0, 0))
    if text:
        d = ImageDraw.Draw(out)
        d.text((28, H + 12), text, font=font(26, bold=True), fill=(255, 255, 255))
    return out


CURSOR_JS = """
(() => {
  const c = document.createElement('div');
  c.id = 'demo-cursor';
  c.style.cssText = 'position:fixed;z-index:2147483647;left:-40px;top:-40px;width:22px;height:22px;margin:-11px 0 0 -11px;border-radius:50%;'
    + 'background:rgba(37,99,235,.35);border:2px solid #2563eb;pointer-events:none;transition:transform .12s,background .12s';
  const add = () => document.documentElement.appendChild(c);
  document.documentElement ? add() : document.addEventListener('DOMContentLoaded', add);
  addEventListener('mousemove', e => { c.style.left = e.clientX + 'px'; c.style.top = e.clientY + 'px'; }, true);
  addEventListener('mousedown', () => { c.style.transform = 'scale(.6)'; c.style.background = 'rgba(37,99,235,.7)'; }, true);
  addEventListener('mouseup', () => { c.style.transform = 'scale(1)'; c.style.background = 'rgba(37,99,235,.35)'; }, true);
})();
"""


class Rec:
    def __init__(self, page):
        self.page, self.frames, self.caption, self.speed, self.on = page, [], "", 1.0, True
        self.t0 = time.perf_counter()

    async def loop(self):
        while self.on:
            t = time.perf_counter() - self.t0
            try:
                b = await self.page.screenshot(type="jpeg", quality=88)
            except Exception:
                continue
            self.frames.append((t, b, self.caption, self.speed))

    def cap(self, text, speed=1.0):
        self.caption, self.speed = text, speed

    async def hold(self, s):
        await asyncio.sleep(s)

    async def click(self, loc, speed=None):
        box = await loc.bounding_box()
        await self.page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2, steps=14)
        await asyncio.sleep(0.15)
        await loc.click()

    async def type(self, loc, text, delay=22):
        await self.click(loc)
        await self.page.keyboard.type(text, delay=delay)


def build(rec, intro):
    """Frames -> a constant-FPS timeline. Each captured frame lasts (next t - t) / speed; the intro card has its own timing."""
    seq = []                                           # (image, seconds)
    for upto, secs in intro:
        seq.append((card(upto), secs))
    fr = rec.frames
    for i, (t, b, cap, sp) in enumerate(fr):
        dt = (fr[i + 1][0] - t) if i + 1 < len(fr) else 0.5
        seq.append((with_caption(Image.open(io.BytesIO(b)).convert("RGB"), cap), max(0.02, dt / sp)))
    out, tick, acc = [], 1.0 / FPS, 0.0                # resample: one output frame per tick
    j, t_end = 0, sum(s for _, s in seq)
    edges, run = [], 0.0
    for im, s in seq:
        run += s; edges.append(run)
    n = int(t_end * FPS)
    for k in range(n):
        tt = k * tick
        while j < len(edges) - 1 and edges[j] < tt:
            j += 1
        out.append(seq[j][0])
    return out, t_end, int(sum(sec for _, sec in intro) * FPS)


def save(frames, ncard):
    small = [f.resize((OUT_W, int(TH * OUT_W / W)), Image.LANCZOS) for f in frames]
    # a global palette from a sample of frames (per-frame palettes flicker)
    sample = small[:: max(1, len(small) // 24)]
    mosaic = Image.new("RGB", (OUT_W, int(TH * OUT_W / W) * len(sample)))
    for i, s in enumerate(sample):
        mosaic.paste(s, (0, i * s.height))
    pal = mosaic.quantize(colors=128, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE)
    cpal = small[ncard - 1].quantize(colors=24, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE)   # the card: own palette
    q = [s.quantize(palette=(cpal if i < ncard else pal), dither=Image.Dither.NONE) for i, s in enumerate(small)]
    # merge runs of identical frames into one longer frame
    merged, durs = [q[0]], [1000 // FPS]
    for im in q[1:]:
        if ImageChops.difference(im.convert("RGB"), merged[-1].convert("RGB")).getbbox() is None:
            durs[-1] += 1000 // FPS
        else:
            merged.append(im); durs.append(1000 // FPS)
    merged[0].save(f"{OUT}/ui-demo.gif", save_all=True, append_images=merged[1:], duration=durs, loop=0, optimize=True, disposal=1)
    return len(merged), sum(durs) / 1000


async def main():
    async with async_playwright() as p:
        b = await p.chromium.launch()
        ctx = await b.new_context(viewport={"width": W, "height": H}, color_scheme="light", locale="en-US")
        await ctx.add_init_script(CURSOR_JS)
        pg = await ctx.new_page()
        await pg.goto(URL + "/", wait_until="networkidle")
        await pg.wait_for_selector("text=Nice to meet you")
        rec = Rec(pg); task = asyncio.create_task(rec.loop())

        rec.cap("1  First run: the welcome assistant")
        await rec.hold(1.6)
        rec.cap("2  It gets to know you: a few questions, skip any", 1.0)
        await rec.click(pg.get_by_role("button", name="Start", exact=True))
        await pg.wait_for_selector("text=Which language do you prefer")
        rec.speed = 2.2
        await rec.type(pg.locator("textarea:visible").first, "English, please. Short and direct.")
        await rec.click(pg.get_by_role("button", name="Send"))
        await pg.wait_for_selector("text=normal weekday")
        await rec.type(pg.locator("textarea:visible").first, "I get up at 6:30, cycle to the office in Lyon, and have dinner with my partner Sam.", delay=14)
        await rec.click(pg.get_by_role("button", name="Send"))
        await pg.wait_for_selector("text=Here is what I understood")
        rec.cap("3  Nothing is saved until you mark it Right", 1.0)
        await rec.hold(1.4)
        for i in range(4):
            await rec.click(pg.get_by_role("button", name="Right", exact=True).nth(i))
            await asyncio.sleep(0.25)
        await rec.hold(0.6)
        await rec.click(pg.get_by_role("button", name="Save what I marked"))
        rec.speed = 2.5
        await asyncio.sleep(3.0)
        await rec.click(pg.get_by_role("button", name="Later", exact=True).first)
        await pg.wait_for_selector("text=Try it now")
        rec.cap("4  Your day in one place; try it right away", 1.0)
        await rec.hold(1.8)
        await rec.click(pg.get_by_role("button", name=re.compile("Remember that I prefer green tea")))
        rec.speed = 2.0
        await pg.wait_for_selector("text=I will remember that you prefer green tea", timeout=60000)
        await asyncio.sleep(5.0)                         # the memory is saved in the background
        rec.cap("5  Ask it back: the answer comes from the saved memory", 1.0)
        await rec.click(pg.get_by_role("button", name=re.compile("What do I prefer to drink")))
        rec.speed = 2.0
        try:
            await pg.wait_for_selector("text=you told me a moment ago", timeout=40000)   # the scripted reply when recall worked
        except Exception:
            await pg.screenshot(path="/frames/fail.png")
            print("PAGE TEXT (tail):", (await pg.inner_text("body"))[-600:].replace("\n", " | "))
            raise
        if await pg.locator("text=I don't know that yet").count():
            raise SystemExit("the recall did not find the saved memory: not recording a made-up answer")
        rec.speed = 1.0
        await rec.hold(2.2)
        await pg.keyboard.press("Escape")                # close the chat panel: the list needs the width
        await asyncio.sleep(0.6)
        if await pg.locator("text=Ready · sees the page").first.is_visible():
            await rec.click(pg.locator("button:visible:has-text('close')").last)
        rec.cap("6  See, edit or delete everything it remembers", 1.0)
        await rec.click(pg.locator("nav >> text=Memories").first if await pg.locator("nav >> text=Memories").count() else pg.get_by_role("button", name=re.compile("Memories")).first)
        await pg.wait_for_selector("text=green tea", timeout=20000)
        await rec.hold(1.2)
        await pg.mouse.move(520, 520)
        for _ in range(8):                               # scroll the list into view
            await pg.mouse.wheel(0, 70); await asyncio.sleep(0.05)
        await rec.hold(3.2)
        rec.on = False; await task
        await b.close()
    frames, total, ncard = build(rec, intro=[(1, 0.5), (3, 0.9), (4, 0.7), (5, 0.7), (6, 1.0), (7, 1.6)])
    n, secs = save(frames, ncard)
    print(f"ui-demo: {n} distinct frames, {secs:.1f} s")


asyncio.run(main())
