"""Room planner image server.
Receives a room photo + the chosen look, asks the image service for a redesigned photo, sends it back.
The secret key lives ONLY in the OPENAI_API_KEY environment variable on the host. Never put it in this file."""
import os, re, time, base64, io, collections
from fastapi import FastAPI, UploadFile, File, Form, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from openai import OpenAI
from PIL import Image

ALLOWED_ORIGIN = os.environ.get("ALLOWED_ORIGIN", "https://nesanel.github.io")
MODEL = os.environ.get("OPENAI_IMAGE_MODEL", "gpt-image-2.6-sunburst")  # confirm the current name in OpenAI's docs
QUALITY = os.environ.get("IMAGE_QUALITY", "medium")                      # low | medium | high
MAX_PER_IP = int(os.environ.get("MAX_PER_IP_PER_DAY", "6"))
MAX_PER_DAY = int(os.environ.get("MAX_PER_DAY", "100"))                  # hard cap for the whole app
ACCESS_CODE = os.environ.get("ACCESS_CODE", "")                          # optional: only people who know it can use it

app = FastAPI()
app.add_middleware(CORSMiddleware, allow_origins=[ALLOWED_ORIGIN], allow_methods=["GET", "POST"], allow_headers=["*"])
client = OpenAI()  # reads OPENAI_API_KEY

state = {"day": time.strftime("%Y-%m-%d"), "total": 0, "ip": collections.defaultdict(int)}

def clean(s, n=200):
    return re.sub(r"[^A-Za-z0-9 ,.$&'’\-+/]", "", s or "")[:n]

def check_limits(ip):
    today = time.strftime("%Y-%m-%d")
    if state["day"] != today:
        state.update(day=today, total=0, ip=collections.defaultdict(int))
    if state["total"] >= MAX_PER_DAY or state["ip"][ip] >= MAX_PER_IP:
        raise HTTPException(429, "Daily limit reached. Please try again tomorrow.")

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
        im.thumbnail((1024, 1536))
        buf = io.BytesIO(); im.save(buf, "JPEG", quality=88); photo = buf.getvalue()
    except Exception:
        raise HTTPException(400, "That file is not a usable photo.")
    prompt = (f"Redesign this {clean(room, 40)} as a {clean(look, 60)}. "
              + (f"Style: {clean(style, 80)}. " if style else "")
              + (f"Color scheme: {clean(color, 60)}. " if color else "")
              + (f"Include: {clean(items, 300)}. " if items else "")
              + "Keep the room's layout, walls, windows, doors and camera angle exactly the same. "
              "Photorealistic interior photo, natural lighting, realistic furniture.")
    state["total"] += 1; state["ip"][ip] += 1
    try:
        r = client.images.edit(model=MODEL, image=("room.jpg", photo, "image/jpeg"), prompt=prompt, size="1024x1536", quality=QUALITY)
        return {"image": r.data[0].b64_json}
    except Exception as e:
        state["total"] -= 1; state["ip"][ip] -= 1
        raise HTTPException(502, "The image service had a problem. Please try again.")
