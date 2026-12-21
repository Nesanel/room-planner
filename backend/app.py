"""Room planner image server.
Receives a room photo + the chosen look, asks the image service for a redesigned photo, sends it back.
The secret key lives ONLY in the OPENAI_API_KEY environment variable on the host. Never put it in this file."""
import os, re, time, base64, io, json, collections, hmac
from fastapi import FastAPI, UploadFile, File, Form, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from typing import Optional, List
from openai import OpenAI
from starlette.concurrency import run_in_threadpool  # AI calls run in the background so requests don't wait in one line
from PIL import Image

ALLOWED_ORIGIN = os.environ.get("ALLOWED_ORIGIN", "https://nesanel.github.io")
MODEL = os.environ.get("OPENAI_IMAGE_MODEL", "gpt-image-2.6-sunburst")  # confirm the current name in OpenAI's docs
QUALITY = os.environ.get("IMAGE_QUALITY", "medium")                      # low | medium | high
MAX_PER_IP = int(os.environ.get("MAX_PER_IP_PER_DAY", "15"))  # raised from 6 for corner pictures (Dec 13)
MAX_PER_DAY = int(os.environ.get("MAX_PER_DAY", "100"))                  # hard cap for the whole app
# Second picture maker (Dec 21): Cloudflare Workers AI. Free up to 10,000 "neurons" a day (about 80 klein-4b pictures), then about
# $0.0014 a picture. IMAGE_PROVIDER=cloudflare uses it first and falls back to OpenAI if it fails or the free allowance runs out.
# Needs CF_ACCOUNT_ID and CF_API_TOKEN (a token with "Workers AI" permission) set in Render, never in code.
IMAGE_PROVIDER = os.environ.get("IMAGE_PROVIDER", "openai").strip().lower()      # openai | cloudflare
CF_ACCOUNT_ID = os.environ.get("CF_ACCOUNT_ID", "").strip()
CF_API_TOKEN = os.environ.get("CF_API_TOKEN", "").strip()
CF_IMAGE_MODEL = os.environ.get("CF_IMAGE_MODEL", "@cf/black-forest-labs/flux-2-klein-4b")  # or @cf/black-forest-labs/flux-2-klein-9b (better, ~10x the cost)
VISION_MODEL = os.environ.get("OPENAI_VISION_MODEL", "gpt-4o-mini")        # looks at the photo and lists furniture; confirm the current name in OpenAI docs
MAX_ID_PER_IP = int(os.environ.get("MAX_ID_PER_IP_PER_DAY", "40"))
MAX_ID_PER_DAY = int(os.environ.get("MAX_ID_PER_DAY", "300"))
ACCESS_CODE = os.environ.get("ACCESS_CODE", "")                          # optional: only people who know it can use it
OWNER_CODE = os.environ.get("OWNER_CODE", "")  # the owner's testing pass (set only in Render, never in code): skips the per-person limits, not the whole-app caps

app = FastAPI()
app.add_middleware(CORSMiddleware, allow_origins=[ALLOWED_ORIGIN], allow_methods=["GET", "POST"], allow_headers=["*"])
client = OpenAI()  # reads OPENAI_API_KEY

state = {"day": time.strftime("%Y-%m-%d"), "total": 0, "ip": collections.defaultdict(int), "id_total": 0, "id_ip": collections.defaultdict(int), "chk_ip": collections.defaultdict(int)}

def clean(s, n=200):
    return re.sub(r"[^A-Za-z0-9 ,.$&'’\-+/]", "", s or "")[:n]

def new_day():
    today = time.strftime("%Y-%m-%d")
    if state["day"] != today:
        state.update(day=today, total=0, ip=collections.defaultdict(int), id_total=0, id_ip=collections.defaultdict(int), chk_ip=collections.defaultdict(int))

def is_owner(request):
    code = request.headers.get("x-owner", "").strip()
    real = OWNER_CODE.strip()
    return bool(real) and bool(code) and hmac.compare_digest(code.encode(), real.encode())

def check_limits(ip, owner=False):
    new_day()
    if not owner and state["ip"][ip] >= MAX_PER_IP:
        raise HTTPException(429, f"That’s your {MAX_PER_IP} free room pictures for today. Your plan and shopping list still work. Come back tomorrow for more pictures.")
    if state["total"] >= MAX_PER_DAY:
        raise HTTPException(429, "We’ve made all the room pictures we can for today. Your plan and shopping list still work. Please try again tomorrow.")

BUDGET_MSG = ("Room Planner has used up its AI budget for now, so it can't make new pictures or room advice. "
              "Your plan and shopping list still work. Please try again later.")
def out_of_budget(e):
    """True when OpenAI refused because the account's spend limit or credit ran out (trying again won't help)."""
    code = str(getattr(e, "code", "") or "")
    msg = str(e).lower()
    return code in ("insufficient_quota", "billing_hard_limit_reached", "billing_not_active") or any(
        k in msg for k in ("insufficient_quota", "billing_hard_limit_reached", "billing_not_active",
                           "no credits", "add credits", "credit balance", "exceeded your current quota"))


@app.post("/owner-check")
def owner_check(request: Request):
    """Lets the start page say whether the owner word matches. Wrong guesses are capped per person per day."""
    new_day()
    ip = (request.headers.get("x-forwarded-for", "").split(",")[0].strip() or request.client.host)
    if state["chk_ip"][ip] >= 20:
        raise HTTPException(429, "Too many checks today.")
    if not OWNER_CODE.strip():
        return {"owner": False, "set": False}
    ok = is_owner(request)
    if not ok:
        state["chk_ip"][ip] += 1
    return {"owner": ok, "set": True}

@app.api_route("/", methods=["GET", "HEAD"])  # HEAD too, for uptime checkers that keep the free server awake
def health():
    return {"ok": True}

def cf_ready():
    return bool(CF_ACCOUNT_ID and CF_API_TOKEN)

def cf_small(jpg, edge=511):
    """Cloudflare's FLUX models only take reference pictures smaller than 512x512."""
    im = Image.open(io.BytesIO(jpg)).convert("RGB"); im.thumbnail((edge, edge))
    b = io.BytesIO(); im.save(b, "JPEG", quality=90); return b.getvalue()

def cf_edit(prompt, imgs, outsize, same=False):
    """One picture from Cloudflare Workers AI (FLUX.2 klein). imgs: list of JPEG bytes, the person's room first."""
    import httpx, base64 as b64
    w, h = (int(x) for x in outsize.split("x"))
    sc = 1024 / max(w, h); w, h = int(w * sc) // 16 * 16, int(h * sc) // 16 * 16  # 1024 on the long side
    names = ["the person's room (redesign this one)", "a room whose look they like", "a second room whose look they like", "a fourth reference"]
    if same:
        names[1] = "the same room already redesigned (match it)"
    lead = "Reference images: " + "; ".join(f"image {k} is {names[k]}" for k in range(len(imgs))) + ". The FIRST image means image 0, the SECOND image means image 1, the THIRD image means image 2. "
    files = [(f"input_image_{k}", (f"in{k}.jpg", cf_small(j), "image/jpeg")) for k, j in enumerate(imgs[:4])]
    data = {"prompt": (lead + prompt)[:6000], "width": str(w), "height": str(h)}
    r = httpx.post(f"https://api.cloudflare.com/client/v4/accounts/{CF_ACCOUNT_ID}/ai/run/{CF_IMAGE_MODEL}",
                   headers={"Authorization": f"Bearer {CF_API_TOKEN}"}, data=data, files=files, timeout=120)
    if r.status_code != 200:
        raise RuntimeError(f"cloudflare {r.status_code}: {r.text[:300]}")
    j = r.json(); img = (j.get("result") or {}).get("image") if isinstance(j, dict) else None
    if not img:
        raise RuntimeError(f"cloudflare: no image in reply: {str(j)[:300]}")
    return img

@app.post("/redesign")
async def redesign(request: Request, image: UploadFile = File(...), room: str = Form("room"), look: str = Form("makeover"),
                   style: str = Form(""), color: str = Form(""), items: str = Form(""), remove: str = Form(""), issues: str = Form(""), swap: str = Form(""), size: str = Form(""), wish: str = Form(""),
                   keep: str = Form(""), gone: str = Form(""), move: str = Form(""), skip: str = Form(""),
                   ref: Optional[UploadFile] = File(None), inspo: Optional[UploadFile] = File(None), inspo2: Optional[UploadFile] = File(None), provider: str = Form("")):
    """Makes the new picture. With `ref` (the finished main picture), redesigns another corner so it matches the same room.
    With `inspo` (an example photo of another room the person picked because they like its look), brings that look into their room."""
    if ACCESS_CODE and request.headers.get("x-access-code", "") != ACCESS_CODE:
        raise HTTPException(403, "Access code needed.")
    ip = (request.headers.get("x-forwarded-for", "").split(",")[0].strip() or request.client.host)
    check_limits(ip, is_owner(request))
    raw = await image.read()
    if len(raw) > 8_000_000:
        raise HTTPException(413, "Photo is too large.")
    try:
        im = Image.open(io.BytesIO(raw)).convert("RGB")
        w, h = im.size
        outsize = "1536x1024" if w > h * 1.15 else "1024x1536" if h > w * 1.15 else "1024x1024"  # match the photo's shape
        im.thumbnail((1536, 1536))
        buf = io.BytesIO(); im.save(buf, "JPEG", quality=88); photo = buf.getvalue()
    except Exception:
        raise HTTPException(400, "That file is not a usable photo.")
    refjpg = None
    if ref is not None:
        try:
            rraw = await ref.read()
            if rraw and len(rraw) <= 12_000_000:
                rim = Image.open(io.BytesIO(rraw)).convert("RGB"); rim.thumbnail((1536, 1536))
                rb = io.BytesIO(); rim.save(rb, "JPEG", quality=88); refjpg = rb.getvalue()
        except Exception:
            refjpg = None  # a bad reference just means an unmatched picture, not an error
    async def small_jpg(f):
        try:
            raw2 = await f.read()
            if raw2 and len(raw2) <= 4_000_000:
                im2 = Image.open(io.BytesIO(raw2)).convert("RGB"); im2.thumbnail((1024, 1024))
                b2 = io.BytesIO(); im2.save(b2, "JPEG", quality=88); return b2.getvalue()
        except Exception:
            pass
        return None  # a bad example photo just means the picture follows the written style
    insjpg = await small_jpg(inspo) if inspo is not None and refjpg is None else None  # corners match the main picture instead
    insjpg2 = await small_jpg(inspo2) if inspo2 is not None and insjpg else None
    match = ("You get two images. The FIRST image is a real photo of one corner or angle of a room: redesign THAT image and keep its camera angle. "
             "The SECOND image is the same room, already redesigned, seen from a different angle. Keep the room consistent with it: the same wall color, "
             "flooring, rug, curtains, wood tones and the same big furniture pieces wherever they would really be visible from this angle, so both pictures "
             "clearly show the same room. But this angle shows different walls and corners, so give them their OWN art, decor and accessories in the same "
             "style and colors, the way a real decorated room varies from wall to wall. Never repeat a painting, picture, mirror, shelf display or plant "
             "arrangement from the second image on another wall, and do not copy its layout or viewpoint. ") if refjpg else (
             "You get two images. The FIRST image is a real photo of the person's own room: redesign THAT room and keep its camera angle. "
             "The SECOND image is a photo of a different room that the person picked because they like its look. Bring that look into their room: "
             "the same kind of furniture style, materials, wood tones, textures, lighting mood and decor feel. Do not copy the second room's layout, "
             "walls, windows, floor plan, size or camera angle, and do not paste in its exact objects; their room keeps its own shape. "
             "Where the written color scheme below differs from the second photo, follow the written color scheme. ") if insjpg and not insjpg2 else (
             "You get three images. The FIRST image is a real photo of the person's own room: redesign THAT room and keep its camera angle. "
             "The SECOND and THIRD images are photos of two other rooms that the person picked because they want to MIX the two looks. "
             "Blend them into one look for their room: take furniture style, materials, wood tones, textures, lighting mood and decor from both, "
             "so both are clearly present and it still feels like one calm, coherent room. Do not copy either room's layout, walls, windows, floor plan, "
             "size or camera angle, and do not paste in their exact objects; their room keeps its own shape. "
             "Where the written color scheme below differs from the photos, follow the written color scheme. ") if insjpg2 else ""
    prompt = (match + f"Redesign this {clean(room, 40)} as a {clean(look, 60)}. "
              + (f"The room is {clean(size, 80)}. " if size else "")
              + (f"In their own words, they also want: {clean(wish, 120)}. " if wish else "")
              + "Keep it livable: leave clear walkways (about 3 feet) and do not crowd the room. "
              "Never place furniture or plants at the top or bottom of stairs, on a landing, in front of or beside a doorway or open passage to another room, or in the path people walk between stairs, doors and openings; an empty-looking spot there is a walkway, not free space. "
              "Only place a new piece of furniture where the photo shows real empty floor or wall space for it; if a listed piece has no room, leave it out instead of squeezing it in. "
              + (f"Style: {clean(style, 80)}. " if style else "")
              + (f"Color scheme: {clean(color, 60)}. " if color else "")
              + (f"Include: {clean(items, 600)}. Those are the only new pieces: do not add any other new furniture, lamps, rugs, art or decor that is not on this list. " if items else "")
              + (f"The owner decided NOT to get these, so none of them may appear as new pieces: {clean(skip, 300)}. " if skip else "")
              + (f"Most important, do not skip: swap these, putting each new piece in the same spot as the old one it replaces: {clean(swap, 300)}. " if swap else "")
              + (f"Take these out of the room completely: {clean(remove, 300)}. " if remove else "")
              + (f"The owner is getting rid of these, so take them out (a new piece from the list may go in their place): {clean(gone, 300)}. " if gone else "")
              + (f"The owner is keeping these same pieces, so keep them in the room as they are (not new versions): {clean(keep, 300)}. " if keep else "")
              + (f"Move these pieces to a better spot in the room, as described (piece - where): {clean(move, 300)}. " if move else "")
              + (f"The owner said these bother them, so fix them visibly: {clean(issues, 300)}. " if issues else "")
              + "Keep the room's walls, windows, doors, built-ins and camera angle exactly the same. "
              "Keep the same time of day, the same daylight from the windows and the same overall brightness as the original photo. "
              "Do not brighten, filter or retouch the whole image. Any extra light must come only from new lamps or light fixtures "
              "from the list above, shown clearly in the room and switched on, with a natural warm glow around them. "
              "Ceiling lights, chandeliers, pendants and ceiling fans can only go where the photo already has a ceiling fixture, because that is where the wiring is: "
              "a new one REPLACES the existing ceiling fixture in exactly the same spot, and the old one is gone. Never add a second ceiling fixture, and never add one to a "
              "ceiling that has none (unless the list says recessed lights). If the list keeps the existing ceiling fixture, do not add another one. "
              "Every other new light must be a plug-in lamp or a plug-in wall sconce with a visible cord. "
              "It must look like an ordinary, real phone photo of a lived-in home, not a glossy render or a magazine shoot: "
              "true-to-life colors, natural shadows, real textures and correct scale. Use furniture and decor a person could actually buy.")
    state["total"] += 1; state["ip"][ip] += 1
    try:
        imgs = ([("room.jpg", photo, "image/jpeg"), ("same-room-redesigned.jpg", refjpg, "image/jpeg")] if refjpg else
                [("room.jpg", photo, "image/jpeg"), ("look-they-like.jpg", insjpg, "image/jpeg"), ("second-look-they-like.jpg", insjpg2, "image/jpeg")] if insjpg2 else
                [("room.jpg", photo, "image/jpeg"), ("look-they-like.jpg", insjpg, "image/jpeg")] if insjpg else ("room.jpg", photo, "image/jpeg"))
        want = IMAGE_PROVIDER
        if provider in ("openai", "cloudflare"):
            want = provider  # Dec 21: the page asks for the quick picture (cloudflare) first, then "detailed" (openai) on request
        if want == "cloudflare" and cf_ready():
            try:
                lst = [x[1] for x in imgs] if isinstance(imgs, list) else [imgs[1]]
                return {"image": await run_in_threadpool(cf_edit, prompt, lst, outsize, bool(refjpg)), "provider": "cloudflare"}
            except Exception as ce:
                print(f"cloudflare redesign failed, trying OpenAI ({CF_IMAGE_MODEL}): {type(ce).__name__}: {ce}", flush=True)
        r = await run_in_threadpool(client.images.edit, model=MODEL, image=imgs, prompt=prompt, size=outsize, quality=QUALITY)
        return {"image": r.data[0].b64_json, "provider": "openai"}
    except Exception as e:
        print(f"redesign failed (model={MODEL}): {type(e).__name__}: {e}", flush=True)  # shows in Render's Logs; never contains the key
        state["total"] -= 1; state["ip"][ip] -= 1
        if out_of_budget(e): raise HTTPException(503, BUDGET_MSG)
        raise HTTPException(502, "The image service had a problem. Please try again.")


@app.post("/identify")
async def identify(request: Request, image: UploadFile = File(...), room: str = Form("room")):
    """Looks at a room photo and returns a short list of furniture and decor it can see."""
    if ACCESS_CODE and request.headers.get("x-access-code", "") != ACCESS_CODE:
        raise HTTPException(403, "Access code needed.")
    ip = (request.headers.get("x-forwarded-for", "").split(",")[0].strip() or request.client.host)
    new_day()
    if state["id_total"] >= MAX_ID_PER_DAY or (state["id_ip"][ip] >= MAX_ID_PER_IP and not is_owner(request)):
        raise HTTPException(429, "Daily limit reached. Please try again tomorrow.")
    raw = await image.read()
    if len(raw) > 8_000_000:
        raise HTTPException(413, "Photo is too large.")
    try:
        im = Image.open(io.BytesIO(raw)).convert("RGB")
        im.thumbnail((768, 768))
        buf = io.BytesIO(); im.save(buf, "JPEG", quality=85)
        url = "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()
    except Exception:
        raise HTTPException(400, "That file is not a usable photo.")
    state["id_total"] += 1; state["id_ip"][ip] += 1
    try:
        r = await run_in_threadpool(client.chat.completions.create, model=VISION_MODEL, messages=[{"role": "user", "content": [
            {"type": "text", "text": f"This is a photo of a {clean(room, 40) or 'room'}. List only the furniture, lights, rugs, curtains, mirrors, wall art and larger decor "
             "you can clearly see in this photo that a person might want to keep or replace when redecorating. Never guess and never list anything that is not visible. "
             "Leave out walls, floors, windows, doors and built-in plumbing. Also leave out small loose things: papers, books, boxes, tools, toys, clothes, bags, cables, "
             "dishes and small electronics like printers, laptops and monitors (a TV is fine). Name each kind of thing once. Count before you name it: use the singular "
             "when you can see exactly one (\"Chair\", \"Desk\", \"Lamp\") and the plural only when you can clearly see two or more (\"Chairs\"). Never list both \"Chair\" and \"Chairs\". Give each thing one plain name only, never the same thing twice under different names (for example list a ceiling light once as \"Light fixture\", not also \"Light\" or \"Lighting fixtures\"). Use short plain names (1 to 3 words), at most 12, most prominent first. "
             "If you see nothing worth listing, reply []. Reply ONLY with a JSON array of strings."},
            {"type": "image_url", "image_url": {"url": url}}]}])
        txt = r.choices[0].message.content or ""
        m = re.search(r"\[.*\]", txt, re.S)
        names = json.loads(m.group(0)) if m else []
        items = []
        for n in names:
            n = clean(str(n), 30).strip().capitalize()
            if n and n not in items:
                items.append(n)
        return {"items": items[:12]}
    except Exception as e:
        print(f"identify failed (model={VISION_MODEL}): {type(e).__name__}: {e}", flush=True)
        state["id_total"] -= 1; state["id_ip"][ip] -= 1
        if out_of_budget(e): raise HTTPException(503, BUDGET_MSG)
        raise HTTPException(502, "Could not look at the photo. Please try again.")


LOCATE_MODEL = os.environ.get("OPENAI_LOCATE_MODEL", "gpt-4.1-mini")  # finds where each item is in the new picture; falls back to VISION_MODEL

@app.post("/locate")
async def locate(request: Request, image: UploadFile = File(...), items: str = Form("[]")):
    """Finds each shopping-list item in the redesigned picture so the app can show a close-up next to it."""
    if ACCESS_CODE and request.headers.get("x-access-code", "") != ACCESS_CODE:
        raise HTTPException(403, "Access code needed.")
    ip = (request.headers.get("x-forwarded-for", "").split(",")[0].strip() or request.client.host)
    new_day()
    if state["id_total"] >= MAX_ID_PER_DAY or (state["id_ip"][ip] >= MAX_ID_PER_IP and not is_owner(request)):
        raise HTTPException(429, "Daily limit reached. Please try again tomorrow.")
    try:
        names = [clean(str(n), 60) for n in json.loads(items)][:20]
    except Exception:
        raise HTTPException(400, "Bad item list.")
    if not names:
        return {"boxes": []}
    raw = await image.read()
    if len(raw) > 8_000_000:
        raise HTTPException(413, "Photo is too large.")
    try:
        im = Image.open(io.BytesIO(raw)).convert("RGB")
        im.thumbnail((1024, 1024))
        buf = io.BytesIO(); im.save(buf, "JPEG", quality=85)
        url = "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()
    except Exception:
        raise HTTPException(400, "That file is not a usable photo.")
    listing = "\n".join(f"{i}: {n}" for i, n in enumerate(names))
    # Draw a labeled grid on the picture: models are much better at naming a cell than at giving pixel boxes.
    from PIL import ImageDraw, ImageFont
    W, H = im.size
    COLS, ROWS = (8, 6) if W > H * 1.15 else (6, 8) if H > W * 1.15 else (7, 7)
    g = im.copy(); d = ImageDraw.Draw(g)
    try: font = ImageFont.truetype("DejaVuSans-Bold.ttf", max(14, W // 40))
    except Exception:
        try: font = ImageFont.load_default(size=max(14, W // 40))
        except Exception: font = ImageFont.load_default()
    for c in range(1, COLS): d.line([(c * W / COLS, 0), (c * W / COLS, H)], fill=(255, 255, 0), width=2)
    for r in range(1, ROWS): d.line([(0, r * H / ROWS), (W, r * H / ROWS)], fill=(255, 255, 0), width=2)
    for r in range(ROWS):
        for c in range(COLS):
            lab = f"{chr(65 + r)}{c + 1}"; x, y = c * W / COLS + 4, r * H / ROWS + 3
            d.text((x, y), lab, fill=(255, 255, 0), font=font, stroke_width=2, stroke_fill=(0, 0, 0))
    gb = io.BytesIO(); g.save(gb, "JPEG", quality=85)
    gurl = "data:image/jpeg;base64," + base64.b64encode(gb.getvalue()).decode()
    prompt = ("This photo of a room has a yellow grid drawn on it. Rows are letters A, B, C... from the top; columns are numbers 1, 2, 3... from the left. "
              "Here is a numbered shopping list:\n" + listing + "\n\n"
              "For each list item you can clearly see in the photo, name the grid cells it covers: the top-left cell and the bottom-right cell of the item. "
              "Also say in 1 to 4 words what is actually in those cells, and whether you are sure. Only answer for items you are sure about: a wrong spot is "
              "worse than none. Each item must be a different object in a different spot; never give two items the same spot. "
              "Skip items you cannot see as an object (like paint, bulbs, or services). Never guess. If there are several, pick the clearest one. "
              'Reply ONLY with JSON like [{"i": 0, "from": "B2", "to": "C4", "what": "white bookshelf", "sure": true}].')
    state["id_total"] += 1; state["id_ip"][ip] += 1
    def cell(s):
        m = re.match(r"\s*([A-Za-z])\s*(\d+)", str(s or ""))
        if not m: return None
        r, c = ord(m.group(1).upper()) - 65, int(m.group(2)) - 1
        return (r, c) if 0 <= r < ROWS and 0 <= c < COLS else None
    broke = False
    for model in dict.fromkeys([LOCATE_MODEL, VISION_MODEL]):
        try:
            r = await run_in_threadpool(client.chat.completions.create, model=model, messages=[{"role": "user", "content": [
                {"type": "text", "text": prompt}, {"type": "image_url", "image_url": {"url": gurl, "detail": "high"}}]}])
            txt = r.choices[0].message.content or ""
            m = re.search(r"\[.*\]", txt, re.S)
            out = []
            for o in (json.loads(m.group(0)) if m else []):
                if not isinstance(o, dict): continue
                try: i = int(o.get("i", -1))
                except Exception: continue
                a, b = cell(o.get("from")), cell(o.get("to"))
                if not (0 <= i < len(names) and a and b): continue
                if o.get("sure") is False or str(o.get("sure")).lower() == "false": continue  # the model itself isn't sure
                if o.get("what") and not same_thing(names[i], str(o.get("what"))): continue  # it marked something else
                r0, r1 = sorted((a[0], b[0])); c0, c1 = sorted((a[1], b[1]))
                bx = [r0 * 1000 / ROWS, c0 * 1000 / COLS, (r1 + 1) * 1000 / ROWS, (c1 + 1) * 1000 / COLS]
                if (bx[2] - bx[0]) * (bx[3] - bx[1]) > 450_000: continue  # covers almost half the picture: not a real close-up
                out.append({"i": i, "box": bx})
            out = [x for x in out if not any(y is not x and y["i"] != x["i"] and overlap(x["box"], y["box"]) > 0.6 for y in out)]  # two items, one spot: show neither
            return {"boxes": out, "model": model}
        except Exception as e:
            print(f"locate failed (model={model}): {type(e).__name__}: {e}", flush=True)
            if out_of_budget(e): broke = True; break
    state["id_total"] -= 1; state["id_ip"][ip] -= 1
    if broke: raise HTTPException(503, BUDGET_MSG)
    raise HTTPException(502, "Could not look at the picture. Please try again.")


SAME = [{"shelf", "shelve", "bookshelf", "bookcase", "shelving", "shelves"}, {"lamp", "light", "lighting", "fixture", "chandelier", "pendant", "sconce"},
        {"sofa", "couch", "loveseat", "sectional"}, {"rug", "carpet"}, {"curtain", "drape", "drapes", "curtains", "panel"}, {"plant", "plants", "greenery", "planter"},
        {"art", "print", "painting", "artwork", "picture", "frame", "framed", "poster"}, {"chair", "armchair", "seat", "stool"}, {"pillow", "cushion", "throw"},
        {"table", "desk", "nightstand"}, {"blind", "shade", "shades", "blinds"}, {"basket", "bin", "bins", "baskets", "storage"}, {"mirror"}, {"bed", "headboard", "bunk"}]
def _words(t):
    out = set()
    for w in re.findall(r"[a-z]+", (t or "").lower()):
        if len(w) < 3 or w in {"and", "the", "with", "for", "set", "new", "small", "large", "big", "white", "black", "wood", "wooden"}: continue
        out.add(w[:-1] if w.endswith("s") and len(w) > 4 else w)
    return out
def same_thing(name, what):
    """True if what the AI says it marked plausibly is the list item (shared word or a known synonym)."""
    a, b = _words(name), _words(what)
    if a & b: return True
    return any(a & g and b & g for g in SAME)
def overlap(p, q):
    """Share of the smaller box covered by the other one."""
    h = max(0, min(p[2], q[2]) - max(p[0], q[0])); w = max(0, min(p[3], q[3]) - max(p[1], q[1]))
    small = min((p[2] - p[0]) * (p[3] - p[1]), (q[2] - q[0]) * (q[3] - q[1])) or 1
    return h * w / small

def grid_photo(im):
    """Draws a labeled yellow grid (rows A, B, C... columns 1, 2, 3...) so the model can name where things are."""
    from PIL import ImageDraw, ImageFont
    W, H = im.size
    COLS, ROWS = (8, 6) if W > H * 1.15 else (6, 8) if H > W * 1.15 else (7, 7)
    g = im.copy(); d = ImageDraw.Draw(g)
    try: font = ImageFont.truetype("DejaVuSans-Bold.ttf", max(14, W // 40))
    except Exception:
        try: font = ImageFont.load_default(size=max(14, W // 40))
        except Exception: font = ImageFont.load_default()
    for c in range(1, COLS): d.line([(c * W / COLS, 0), (c * W / COLS, H)], fill=(255, 255, 0), width=2)
    for r in range(1, ROWS): d.line([(0, r * H / ROWS), (W, r * H / ROWS)], fill=(255, 255, 0), width=2)
    for r in range(ROWS):
        for c in range(COLS):
            d.text((c * W / COLS + 4, r * H / ROWS + 3), f"{chr(65 + r)}{c + 1}", fill=(255, 255, 0), font=font, stroke_width=2, stroke_fill=(0, 0, 0))
    gb = io.BytesIO(); g.save(gb, "JPEG", quality=85)
    def box(a, b):
        def cell(s):
            m = re.match(r"\s*([A-Za-z])\s*(\d+)", str(s or ""))
            if not m: return None
            r, c = ord(m.group(1).upper()) - 65, int(m.group(2)) - 1
            return (r, c) if 0 <= r < ROWS and 0 <= c < COLS else None
        a, b = cell(a), cell(b)
        if not (a and b): return None
        r0, r1 = sorted((a[0], b[0])); c0, c1 = sorted((a[1], b[1]))
        return [r0 * 1000 / ROWS, c0 * 1000 / COLS, (r1 + 1) * 1000 / ROWS, (c1 + 1) * 1000 / COLS]
    return "data:image/jpeg;base64," + base64.b64encode(gb.getvalue()).decode(), box


# Everyday loose things the advice must never tell people to remove or replace (backup for the prompt; the page has the same list).
LOOSE = re.compile(r"\b(laundry(?! (basket|hamper))|clothes|clothing|shoes|socks|towels on|bags?(?! chair)|backpacks?|dishes|plates|cups|mugs|bottles|papers?|mail|documents?|"
                   r"books|magazines?|toys|cables|cords|wires|chargers?|trash|garbage|cardboard|moving boxes|clutter|cluttered|mess|messy|piles?( of)?|stuff|items on)\b", re.I)

_SKIP = {"and", "the", "with", "small", "large", "big", "old", "new", "white", "black", "wood", "wooden", "light", "lights"}
def _stem(w): return re.sub(r"(es|s)$", "", w) if len(w) > 4 and w.endswith("s") else w
def _kw(t): return {_stem(w) for w in re.findall(r"[a-z]{3,}", (t or "").lower())}
def gone_words(gone): return {w for w in _kw(gone) if w not in _SKIP}
def gone_hit(kind, thing, why, gw):
    """Tip about something they are getting rid of: replacing/removing/moving it, or an add that builds on it ("pillows for the beanbag"). Same rule as the page's goneHit()."""
    if not gw: return False
    return bool(_kw(why if kind == "add" else thing) & gw)

# A "remove" tip about something sitting on furniture or the floor ("Basket on chair"), or whose reason is tidying ("clutter on chair"),
# is about loose stuff, not the room. Same rule as the page's tidyTip().
ON_THING = re.compile(r"\b(on|atop|under) (the |a |top of (the |a )?)?(?!wall|walls|ceiling|window|windows|door|mantel)[a-z]+", re.I)
TIDY_WHY = re.compile(r"\b(clutter on|mess|messy|tidy|tidying|declutter|put away|lying|loose|pile|piled)\b", re.I)

@app.post("/advise")
async def advise(request: Request, image: UploadFile = File(...), room: str = Form("room"), style: str = Form(""),
                 color: str = Form(""), keep: str = Form(""), issues: str = Form(""), size: str = Form(""), wish: str = Form(""),
                 gone: str = Form(""), unsure: str = Form(""), more: Optional[List[UploadFile]] = File(None)):
    """Looks at the person's real room photo and suggests what to replace, remove or add, each with a short reason."""
    if ACCESS_CODE and request.headers.get("x-access-code", "") != ACCESS_CODE:
        raise HTTPException(403, "Access code needed.")
    ip = (request.headers.get("x-forwarded-for", "").split(",")[0].strip() or request.client.host)
    new_day()
    if state["id_total"] >= MAX_ID_PER_DAY or (state["id_ip"][ip] >= MAX_ID_PER_IP and not is_owner(request)):
        raise HTTPException(429, "That’s all the room advice we can give today. Your plan and shopping list still work. Please try again tomorrow.")
    raw = await image.read()
    if len(raw) > 8_000_000:
        raise HTTPException(413, "Photo is too large.")
    try:
        im = Image.open(io.BytesIO(raw)).convert("RGB")
        im.thumbnail((1024, 1024))
    except Exception:
        raise HTTPException(400, "That file is not a usable photo.")
    gurl, box = grid_photo(im)
    extra = []  # other angles of the same room, only to judge space (no grid, no close-ups)
    for f in (more or [])[:3]:
        try:
            xr = await f.read()
            if xr and len(xr) <= 8_000_000:
                xi = Image.open(io.BytesIO(xr)).convert("RGB"); xi.thumbnail((768, 768))
                xb = io.BytesIO(); xi.save(xb, "JPEG", quality=80)
                extra.append("data:image/jpeg;base64," + base64.b64encode(xb.getvalue()).decode())
        except Exception:
            pass
    prompt = (f"You are a kind, practical interior designer. This is a real phone photo of someone's {clean(room, 40) or 'room'}, with a yellow grid drawn on it "
              "(rows A, B, C... from the top; columns 1, 2, 3... from the left). "
              + (f"They want this style: {clean(style, 80)}. " if style else "")
              + (f"Their color scheme: {clean(color, 60)}. " if color else "")
              + (f"They are not sure what to do with: {clean(unsure, 300)}. Give your advice on those pieces first: suggest moving, replacing or removing one "
                 "only if it really helps the room; if one is fine as it is, say nothing about it. " if unsure else "")
              + (f"They plan to keep: {clean(keep, 300)}. Do not suggest replacing or removing those. " if keep else "")
              + (f"They are already getting rid of: {clean(gone, 300)}. Those are leaving: never mention them, never suggest anything that goes with, decorates or builds on them, "
                 "and don't suggest removing or replacing them. You may suggest adding something to fill the space they leave. " if gone else "")
              + (f"They said these bother them: {clean(issues, 300)}. Where you can see them, give practical advice on those first. " if issues else "")
              + "Only suggest replacing or removing furniture, lights, rugs, curtains, blinds, mirrors, wall art, plants and larger decor. "
              "Never suggest removing, moving or tidying everyday loose things that just happen to be lying around (laundry, clothes, shoes, bags, baskets or boxes sitting on "
              "chairs, tables or the floor, dishes, papers, mail, books, toys, cables, trash, general clutter or mess): anything a person would simply pick up and put away "
              "is not part of the room. That is tidying up, not a makeover, so ignore those things completely, as if they were not in the photo. "
              "A remove suggestion is only for a real piece of furniture, a light, a rug, curtains or larger decor that the room would be better without. "
              + "Give at most 6 suggestions, most helpful first. Each is one of: "
              "\"replace\" (a visible item that doesn't fit, with what to get instead), \"remove\" (a visible item that crowds, clutters or clashes), "
              "\"move\" (a visible piece that is staying but would make better use of the space somewhere else in this room, for example to open up a walkway, "
              "use an empty corner or face the window; only where the new spot clearly has room for it), "
              "or \"add\" (something missing that would help). Base every replace and remove ONLY on what you can clearly see in the FIRST (gridded) photo; never guess. "
              + (f"The room is {clean(size, 80)}. " if size else "")
              + (f"In their own words, they also want: {clean(wish, 120)}. " if wish else "")
              + (f"The {len(extra)} photo(s) after the first show other angles of the same room: use them only to judge how much space there is. " if extra else "")
              + "Think about space: only suggest adding furniture where there is clearly room for it with walkways of about 3 feet. Never place furniture or plants at the top or bottom of stairs, on a landing, in front of or beside a doorway or open passage to another room, or in the path people walk between stairs, doors and openings; an empty-looking spot there is a walkway, not free space. "
              "In a tight room, prefer removing or replacing with something smaller. "
              "Give a concrete design reason: size or scale, fit with the style or colors, crowding, walkways, balance, light. "
              "Be kind and plain: no jargon, no insults about the person's taste. Never comment on people, pets, photos of people, or religious or personal items. "
              "Fields: kind; thing (what you see, 1 to 3 words); why (one short sentence, at most 14 words); "
              "instead (for replace and add: what to buy, 2 to 5 plain words; for move: where to put it, 3 to 8 plain words like \"Against the back wall, facing the TV\"; else empty); "
              "price (always 0; the app prices pieces itself); "
              "from and to (for replace, remove and move: top-left and bottom-right grid cells of the item; else empty). "
              'Reply ONLY with a JSON array like [{"kind":"replace","thing":"Small framed art","why":"Too small for this wall; one big piece fills it better.","instead":"Large framed print","price":0,"from":"B3","to":"C4"}]. '
              "If the room already looks good, reply with fewer suggestions or [].")
    gw = gone_words(gone)
    state["id_total"] += 1; state["id_ip"][ip] += 1
    broke = False
    for model in dict.fromkeys([LOCATE_MODEL, VISION_MODEL]):
        try:
            r = await run_in_threadpool(client.chat.completions.create, model=model, messages=[{"role": "user", "content": [
                {"type": "text", "text": prompt}, {"type": "image_url", "image_url": {"url": gurl, "detail": "high"}}]
                + [{"type": "image_url", "image_url": {"url": u, "detail": "low"}} for u in extra]}])
            txt = r.choices[0].message.content or ""
            m = re.search(r"\[.*\]", txt, re.S)
            out = []
            for o in (json.loads(m.group(0)) if m else []):
                if not isinstance(o, dict): continue
                kind = str(o.get("kind", "")).lower().strip()
                thing, why, inst = clean(str(o.get("thing", "")), 40).strip(), clean(str(o.get("why", "")), 140).strip(), clean(str(o.get("instead", "")), 50).strip()
                if kind not in ("replace", "remove", "add", "move") or not thing or not why: continue
                if kind in ("replace", "add", "move") and not inst: continue
                if gone_hit(kind, thing, why, gw): continue  # about something they're getting rid of
                if kind in ("replace", "remove") and LOOSE.search(re.sub(r"(?i)bean bag", "beanbag", thing)): continue
                if kind == "remove" and (ON_THING.search(thing) or TIDY_WHY.search(why)): continue  # loose stuff on a chair, table or floor  # laundry, dishes, clutter...: tidying, not a makeover
                try: price = max(0, min(5000, int(float(o.get("price") or 0)))) if kind in ("replace", "add") else 0
                except Exception: price = 0
                b = box(o.get("from"), o.get("to")) if kind != "add" else None
                out.append({"kind": kind, "thing": thing[:1].upper() + thing[1:], "why": why, "instead": inst[:1].upper() + inst[1:] if inst else "",
                            "price": price, "box": b})
            return {"tips": out[:6], "model": model}
        except Exception as e:
            print(f"advise failed (model={model}): {type(e).__name__}: {e}", flush=True)
            if out_of_budget(e): broke = True; break
    state["id_total"] -= 1; state["id_ip"][ip] -= 1
    if broke: raise HTTPException(503, BUDGET_MSG)
    raise HTTPException(502, "Could not look at your room. Please try again.")
