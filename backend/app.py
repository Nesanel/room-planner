"""Room planner image server.
Receives a room photo + the chosen look, asks the image service for a redesigned photo, sends it back.
The secret key lives ONLY in the OPENAI_API_KEY environment variable on the host. Never put it in this file."""
import os, re, time, base64, io, json, collections
from fastapi import FastAPI, UploadFile, File, Form, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from openai import OpenAI
from PIL import Image

ALLOWED_ORIGIN = os.environ.get("ALLOWED_ORIGIN", "https://nesanel.github.io")
MODEL = os.environ.get("OPENAI_IMAGE_MODEL", "gpt-image-2.6-sunburst")  # confirm the current name in OpenAI's docs
QUALITY = os.environ.get("IMAGE_QUALITY", "medium")                      # low | medium | high
MAX_PER_IP = int(os.environ.get("MAX_PER_IP_PER_DAY", "6"))
MAX_PER_DAY = int(os.environ.get("MAX_PER_DAY", "100"))                  # hard cap for the whole app
VISION_MODEL = os.environ.get("OPENAI_VISION_MODEL", "gpt-4o-mini")        # looks at the photo and lists furniture; confirm the current name in OpenAI docs
MAX_ID_PER_IP = int(os.environ.get("MAX_ID_PER_IP_PER_DAY", "20"))
MAX_ID_PER_DAY = int(os.environ.get("MAX_ID_PER_DAY", "300"))
ACCESS_CODE = os.environ.get("ACCESS_CODE", "")                          # optional: only people who know it can use it

app = FastAPI()
app.add_middleware(CORSMiddleware, allow_origins=[ALLOWED_ORIGIN], allow_methods=["GET", "POST"], allow_headers=["*"])
client = OpenAI()  # reads OPENAI_API_KEY

state = {"day": time.strftime("%Y-%m-%d"), "total": 0, "ip": collections.defaultdict(int), "id_total": 0, "id_ip": collections.defaultdict(int)}

def clean(s, n=200):
    return re.sub(r"[^A-Za-z0-9 ,.$&'’\-+/]", "", s or "")[:n]

def new_day():
    today = time.strftime("%Y-%m-%d")
    if state["day"] != today:
        state.update(day=today, total=0, ip=collections.defaultdict(int), id_total=0, id_ip=collections.defaultdict(int))

def check_limits(ip):
    new_day()
    if state["ip"][ip] >= MAX_PER_IP:
        raise HTTPException(429, f"That’s your {MAX_PER_IP} free room pictures for today. Your plan and shopping list still work. Come back tomorrow for more pictures.")
    if state["total"] >= MAX_PER_DAY:
        raise HTTPException(429, "We’ve made all the room pictures we can for today. Your plan and shopping list still work. Please try again tomorrow.")

@app.get("/")
def health():
    return {"ok": True}

@app.post("/redesign")
async def redesign(request: Request, image: UploadFile = File(...), room: str = Form("room"), look: str = Form("makeover"),
                   style: str = Form(""), color: str = Form(""), items: str = Form("")):
    if ACCESS_CODE and request.headers.get("x-access-code", "") != ACCESS_CODE:
        raise HTTPException(403, "Access code needed.")
    ip = (request.headers.get("x-forwarded-for", "").split(",")[0].strip() or request.client.host)
    check_limits(ip)
    raw = await image.read()
    if len(raw) > 8_000_000:
        raise HTTPException(413, "Photo is too large.")
    try:
        im = Image.open(io.BytesIO(raw)).convert("RGB")
        w, h = im.size
        size = "1536x1024" if w > h * 1.15 else "1024x1536" if h > w * 1.15 else "1024x1024"  # match the photo's shape
        im.thumbnail((1536, 1536))
        buf = io.BytesIO(); im.save(buf, "JPEG", quality=88); photo = buf.getvalue()
    except Exception:
        raise HTTPException(400, "That file is not a usable photo.")
    prompt = (f"Redesign this {clean(room, 40)} as a {clean(look, 60)}. "
              + (f"Style: {clean(style, 80)}. " if style else "")
              + (f"Color scheme: {clean(color, 60)}. " if color else "")
              + (f"Include: {clean(items, 600)}. " if items else "")
              + "Keep the room's layout, walls, windows, doors and camera angle exactly the same. "
              "Keep the same time of day, the same daylight from the windows and the same overall brightness as the original photo. "
              "Do not brighten, filter or retouch the whole image. Any extra light must come only from new lamps or light fixtures "
              "from the list above, shown clearly in the room and switched on, with a natural warm glow around them. "
              "It must look like an ordinary, real phone photo of a lived-in home, not a glossy render or a magazine shoot: "
              "true-to-life colors, natural shadows, real textures and correct scale. Use furniture and decor a person could actually buy.")
    state["total"] += 1; state["ip"][ip] += 1
    try:
        r = client.images.edit(model=MODEL, image=("room.jpg", photo, "image/jpeg"), prompt=prompt, size=size, quality=QUALITY)
        return {"image": r.data[0].b64_json}
    except Exception as e:
        print(f"redesign failed (model={MODEL}): {type(e).__name__}: {e}", flush=True)  # shows in Render's Logs; never contains the key
        state["total"] -= 1; state["ip"][ip] -= 1
        raise HTTPException(502, "The image service had a problem. Please try again.")


@app.post("/identify")
async def identify(request: Request, image: UploadFile = File(...), room: str = Form("room")):
    """Looks at a room photo and returns a short list of furniture and decor it can see."""
    if ACCESS_CODE and request.headers.get("x-access-code", "") != ACCESS_CODE:
        raise HTTPException(403, "Access code needed.")
    ip = (request.headers.get("x-forwarded-for", "").split(",")[0].strip() or request.client.host)
    new_day()
    if state["id_total"] >= MAX_ID_PER_DAY or state["id_ip"][ip] >= MAX_ID_PER_IP:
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
        r = client.chat.completions.create(model=VISION_MODEL, messages=[{"role": "user", "content": [
            {"type": "text", "text": f"This is a photo of a {clean(room, 40) or 'room'}. List only the furniture, fixtures and decor you can clearly see "
             "in this photo that a person might want to keep or replace. Never guess and never list anything that is not visible. "
             "Leave out walls, floors, windows, doors and built-in plumbing. Use short plain names (1 to 3 words), at most 12, most prominent first. "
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
        raise HTTPException(502, "Could not look at the photo. Please try again.")


LOCATE_MODEL = os.environ.get("OPENAI_LOCATE_MODEL", "gpt-4.1-mini")  # finds where each item is in the new picture; falls back to VISION_MODEL

@app.post("/locate")
async def locate(request: Request, image: UploadFile = File(...), items: str = Form("[]")):
    """Finds each shopping-list item in the redesigned picture so the app can show a close-up next to it."""
    if ACCESS_CODE and request.headers.get("x-access-code", "") != ACCESS_CODE:
        raise HTTPException(403, "Access code needed.")
    ip = (request.headers.get("x-forwarded-for", "").split(",")[0].strip() or request.client.host)
    new_day()
    if state["id_total"] >= MAX_ID_PER_DAY or state["id_ip"][ip] >= MAX_ID_PER_IP:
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
    prompt = ("Here is a photo of a room and a numbered shopping list:\n" + listing + "\n\n"
              "For each list item you can clearly see in the photo, give a tight bounding box around it. "
              "Skip items you cannot see (like paint you can only see as wall color, bulbs, or services). Never guess. "
              "Boxes use [ymin, xmin, ymax, xmax], each from 0 to 1000 relative to the image height and width. "
              'Reply ONLY with JSON like [{"i": 0, "box": [ymin, xmin, ymax, xmax]}].')
    state["id_total"] += 1; state["id_ip"][ip] += 1
    for model in dict.fromkeys([LOCATE_MODEL, VISION_MODEL]):
        try:
            r = client.chat.completions.create(model=model, messages=[{"role": "user", "content": [
                {"type": "text", "text": prompt}, {"type": "image_url", "image_url": {"url": url, "detail": "high"}}]}])
            txt = r.choices[0].message.content or ""
            m = re.search(r"\[.*\]", txt, re.S)
            out = []
            for o in (json.loads(m.group(0)) if m else []):
                i, b = int(o.get("i", -1)), [float(v) for v in o.get("box", [])]
                if 0 <= i < len(names) and len(b) == 4:
                    y0, x0, y1, x1 = [max(0.0, min(1000.0, v)) for v in b]
                    if y1 - y0 > 15 and x1 - x0 > 15:
                        out.append({"i": i, "box": [y0, x0, y1, x1]})
            return {"boxes": out, "model": model}
        except Exception as e:
            print(f"locate failed (model={model}): {type(e).__name__}: {e}", flush=True)
    state["id_total"] -= 1; state["id_ip"][ip] -= 1
    raise HTTPException(502, "Could not look at the picture. Please try again.")
