# Room planner: project notes

Read this first in a new chat. It captures decisions and current state. The code is the source of truth.

## What this is
A room-makeover website being built by Nesanel (builds; knows Python, PowerShell, KQL; uses AI help) and his daughter (designs). Goal: reduce renovation overwhelm. A person answers a few tap questions, adds a photo of their room, and gets a redesigned picture of their own room plus a shopping list with a total, reasons, and where to buy. Possible later business: affiliate links first, maybe freemium. Realistic affiliate income is side income, not a main income.

## How the owner wants it
- Pictures matter a lot. No walls of text. Keep it simple.
- Must work for non-technical people (his parents): no accounts, no copy/paste.
- Honest wording. Do not claim things are "ready" when they are samples.
- Website first, not a native app. Low spend.
- Never ask for or paste API keys in chat. The OpenAI key lives only in Render's environment settings.

## Where things are
- Site (GitHub Pages): https://nesanel.github.io/room-planner/  (repo Nesanel/room-planner, branch main, file index.html). Pages updates a few minutes after each push. Browsers cache; test with ?v=N on the URL or a private tab.
- `index.html`: the whole app. Vanilla JS, no framework, one file. Questions are the array `S`; answers are in `a`.
- `backend/app.py`: FastAPI image server on Render (https://room-planner-mhrb.onrender.com). Endpoints: `GET /` health, `POST /redesign` (photo + look -> redesigned photo), `POST /identify` (photo -> list of furniture). Limits per person and per day are environment settings. Free Render sleeps, so the first call can take up to a minute.
- Render environment variables: `OPENAI_API_KEY` (required, secret). Optional: `OPENAI_IMAGE_MODEL`, `OPENAI_VISION_MODEL`, `IMAGE_QUALITY`, `MAX_PER_DAY`, `MAX_PER_IP_PER_DAY`, `MAX_ID_PER_DAY`, `MAX_ID_PER_IP_PER_DAY`, `ALLOWED_ORIGIN`, `ACCESS_CODE`. Model names were not confirmed against OpenAI's docs at the time; if image or photo reading fails, check these first.
- `API_URL` near the top of the page script points at the Render server.

## How the page works (important parts of index.html)
- Plans page (`resDemo`) has three modes: no photo (add-photo card with a before/after icon), own photo (user's photo, button "Show my room in this look", then a drag slider), and sample (living room and office examples, only if the user taps "See a sample instead").
- Plan engine: `ROOMS` rules (living, office), plus shared `LIGHTS` rules turn answers into items with a price per look (Refresh, Upgrade, Full redo; names set once in `LOOKS`) and a "Because" reason. The total is the sum of listed items. Things the user keeps (from the "keep" page, detected from the photo) are left out with a note. 
- `CATALOG` block: color schemes and style choices (lighting, rugs, art, curtains, plants, desk, storage). Picking a color or style changes the shopping search and the generated picture. Add new ideas there.
- "Get it" on each item opens: buy (Amazon, IKEA, Wayfair search links), do it yourself (YouTube how-to search), hire someone (TaskRabbit, Thumbtack). All links go through `aff()`, which is the one place to add affiliate tags later.
- Feedback form: sends through formsubmit.co to the owner's email (already activated). If sending fails, a mailto button appears. No phone number is in the public site.
- Progress saves in localStorage; "Continue" resumes at the summary.

## Costs (checked Dec 2026, third-party source, verify before relying)
About 2 to 4 cents per redesigned picture at low or medium quality, a little more for edits. Reading a photo is a fraction of a cent. Server limits cap daily spend.

## Tester feedback fixed (Dec 11, 2026)
- People didn't understand the end result: the start page now shows 📷 your photo → ✨ your room redesigned → 🛒 what to buy. The photo step says the photo is what gets redesigned.
- Zalman: "couldn't see my own room more than once, examples kept popping up". Cause: pictures were stored per look + color, and "See a sample instead" stuck. Now the latest picture of your room stays on screen with a "Redo my room in the X look" button, look tiles show your own pictures, samples hide once you have one (with a "Back to my own room" button), and the photo plus last picture survive a refresh ("Continue").
- The plans page makes the first picture automatically when you arrive with a photo (owner OK'd the 2 to 4 cent cost). Other looks still need a tap.
- Zalman: lighting looked like plain brightening. The server prompt now keeps the original daylight and brightness, and allows extra light only from visible lamps on the list. Living-room lighting items are now specific plug-in lights in every look.
- Zalman: "how do I buy?" "Get it" became a clear "🛒 Buy" button, and a "Your next steps" box sits under the total.
- Plans page order (iPhone-first): the 3 look tiles at the top, then the ✨ button, then the picture (max 40% of screen height). The before/after frame is sized by the user's photo so both line up. Hint text: "Tap one of the 3 looks below to switch." Picking a color shows a ✨ button right there.
- Colors are a required choice, shown as one swipeable row right under the look tiles. The first color is picked from the style answer (`STYLECOLOR`); tapping another switches it. Each CATALOG color has a `paint` name, and the paint item follows the colors. The ✨ button reads "Show my room: <look>, <colors>".
- Lighting (daughter's idea): two questions after style, "How do you want the room lit?" (soft and dimmable / regular / bright) and "Which kinds of lights do you like?" (floor lamp, table lamps, plug-in sconces, ceiling light or chandelier, pendants, LED strips). The `LIGHTS` rules turn them into items: bulbs matched to the brightness (2700K dimmable / 3000K / 4000K), plus each picked fixture. Hardwired ones say "plan on an electrician". With no fixtures picked, the living room gets a default lamp set.
- Start page: with saved progress, a small "Welcome back. Your <room> plan is saved. [Continue]" card sits at the very top (a bare "Continue" in the bottom bar was confusing; the old link at the bottom was hidden behind the bar on iPhones).
- Keep page bug (bathroom photo showed "Sofa" etc.): it fell back to a fixed living-room list whenever photo reading failed or found nothing. Now, with a photo, it shows only what was found, or "We didn’t spot furniture to keep," or "Couldn’t look at your photo" with a Try again button. Without a photo, the list matches the room (`KEEPS`). The server gets the room type and is told never to guess.
- Bathroom (Dec 11): a bathroom-only question "What do you want to change in the bathroom?" (decor, shower, bathtub, toilet, sink and vanity, tile and floors). `ROOMS.bath`: Refresh gets do-it-yourself versions (rainfall shower head, shower curtain, tub refinishing kit, soft-close seat, new faucet, peel-and-stick tile). Upgrade and Full redo get glass shower door, new tub, toilet, vanity, tile, plus a plumber or installer. Bathroom light choices (`FIXB`): vanity bar, sconces by the mirror, ceiling light, lighted mirror, night light. Bathroom styles in `CATALOG` (shower curtain, shower head, shower door, tub, toilet, vanity, tile, faucet, hardware, mirror, window). "Your additions" uses `BCAT` in bathrooms. Style picks under Buy now go into the picture; service items (🙋) never do.
- Looks renamed (Dec 11) from Lighter touch / Best fit / Stretch, because "Best fit" sounded like it fit the budget when it was only the middle price level. Each look tile says "✓ Fits your budget" or "$X over budget". When none fits, a line says so and points to Refresh. The budget only picks which look shows first; it does not build the looks.
- Removed the "Built from your answers" line above the shopping list (Dec 11): it repeated the summary page as a wall of small text. Each item still has its own "Because" reason. `inputsLine()` is still in the code, unused.
- Style now shapes the plan (Dec 11). Before this, the style answer only reached the picture (first style only) and the starting colors. Now (`STYLEX` in index.html): each style adds one signature piece with its own reason (Spanish: terracotta pots and wrought-iron mirror; Coastal: rattan accent chair; bathroom versions too). Store searches include the style word (e.g. "spanish style") unless the item has its own style pick. The picture gets up to two picked styles ("Spanish mixed with Coastal").
- Style question shows real example photos from `img/styles/` (listed in `STYLEPHOTOS`). Since Dec 12 these are real stock photos from Unsplash and Pexels (free commercial use, no credit needed); sources in `img/styles/SOURCES.md`. Claude's workspace can download from images.unsplash.com and images.pexels.com (allowed in Claude settings). The first versions were AI pictures made with our own /redesign.
- Starting fresh (Dec 11): with a saved plan, the start page shows "Welcome back, your <room> plan is saved [Continue]" and the bottom button says "Start a new room" (clears the save). Every page from question 2 on has a small "Start over" link next to "Progress saved" (asks first). Changing the room clears what belonged to the old room (photo, keep list, bathroom work, light types, item style picks, pictures) and keeps style, colors, light, budget and who. `resetAll()` and `roomChanged()` in index.html.
- All rooms (Dec 11). New room choice: Dining room.
  - Kitchen: questions "Does your kitchen have an island?" (yes / room for one / too narrow / not sure; replaced the confusing galley-L-U shape question on Dec 12) and "What do you want to change?" (decor and lighting, cabinets, countertops, backsplash, island, seating, sink, appliances, floors). Refresh = do-it-yourself (cabinet paint kit, counter refinishing kit, peel-and-stick backsplash and floor, rolling cart, faucet). Upgrade = refacing, stone counters, tile backsplash, island, new sink, appliances, flooring, plus a contractor. Full redo = new cabinets. Kitchens too narrow for an island get a cart, never an island; stools only when there is an island, otherwise table and chairs. Light choices `FIXK`: pendants, under-cabinet, ceiling, recessed. Cost warning.
  - Dining room: table and chairs sized by "How many people" (4 or 6), light over the table, rug, sideboard, wall art or mirror, curtains, centerpiece.
  - Bedroom: bedding, bed frame (by bed setup), headboard, mattress (start fresh), nightstands, dresser, closet organizer, rug, blackout curtains, art, mirror, bedside lamps.
  - Kids' room: by age and bed setup: crib (baby), twin, two twins or bunk bed, toy storage, desk (child or teen), book ledges, washable rug, blackout curtains, decals, wall anchors.
  - Basement: question "What will you use it for?" (TV, play, guests, gym, storage and laundry). Always a dehumidifier and a damp warning; floor by look (carpet tiles, then waterproof vinyl plank); lights by look (plug-in, flush, recessed).
  - Each room has its own keep list, "Your additions" list, and style choices under Buy (countertop, cabinets, pulls, stools, island, bed, dining table and chairs, sofa, floor). Each style has a kitchen signature piece too (`STYLEX.k`).
- Renovation tier (Dec 11): contractor-level items carry `reno:1` (kitchen cabinets refacing/new, countertops, tile backsplash, new sink, appliances, new flooring, recessed lights, contractor; bathroom shower door, tub, toilet, vanity, tile, plumber; basement vinyl plank floor, flush/recessed lights, contractor). They show in a separate "🏗️ Renovation projects · Contractor level" section with its own estimate, and are NOT in the main total or the "Fits your budget" check. Look tiles say "+ $X renovation". The picture still includes them. Idea for later: renovation planning as a paid tier, or contractor referrals.
- Server prompt asks for an ordinary real phone-photo look (true colors, natural shadows), not a glossy render.
- Question order (Dec 12): the photo and keep pages come right after "Which room?". The photo is read as soon as it is added, so the keep page is usually ready. If the kitchen photo shows an island, "Does your kitchen have an island?" is pre-answered Yes with a note ("We spotted an island in your photo"); the person can change it.
- Style photos match the room (Dec 12): kitchen, bathroom and bedroom have their own 8 photos (`img/styles/kitchen/` etc., chosen by `STYLEDIRS`); kids' room uses bedroom; dining room, basement, office and other use the living-room set. Kitchen option "Cabinets" renamed "Cabinet look (paint or new doors)" so it isn't mistaken for storage.
- Light choices (Dec 12) have real photos (`img/lights/`, `LIGHTPHOTOS`) and fuller lists. Most rooms (`FIXL`): floor lamp, table lamps, plug-in sconces, chandelier, ceiling light, ceiling fan with light, pendants, recessed, LED strips, string lights. Kitchen (`FIXK`): pendants, under-cabinet, recessed, ceiling light, chandelier over the table, track lighting. Bathroom (`FIXB`): vanity bar, sconces by the mirror, lighted mirror, ceiling light, recessed, night light. Each has a shopping item; recessed lights are renovation items.
- Answer photos (Dec 12): questions where you choose something you can picture show real photos, set per question in `OPTPHOTOS` (room, kitchen island, kitchen work, bathroom work, basement use, bed setup). New photos in `img/options/` (sources in its SOURCES.md); others reuse style and light photos. Questions about things you can't picture (goal, budget, who, work, people, age) keep simple icons, and "Not sure" keeps its 💡 everywhere.
- Stores (Dec 12): three store links per item, picked by what the item is (`STORES`, `storesFor()` in index.html). Home improvement (paint, lights, faucets, tile, flooring, cabinets, hardware): Home Depot, Lowe's, Amazon. Art and handmade decor: Etsy, Amazon, Wayfair. Everything else: Amazon, Wayfair, Target. IKEA removed (it likely has no US affiliate program). Service items (plumber, painter, contractor) get a "🙋 Find help" button with Home Depot installation, TaskRabbit and Thumbtack; home-improvement items also list Home Depot installation. All links still pass through `aff()` for affiliate tags later. Affiliate programs to look at: Amazon Associates, Wayfair (CJ), Home Depot (Impact, plus its installation lead program), Lowe's, Target Partners (check it's still open), Etsy (Awin).
- Full-screen picture (Dec 12): a ⤢ button in the corner of every before/after picture opens it full screen (`fsOpen`), with After / Before buttons, tap to zoom in and drag around, and Close (or Esc). The drag slider covers the picture, so the button is the way to enlarge it.
- Fixed: summary chips showed full-size style and light photos, which made the page wider than a phone and covered the "Make my plan" button. Chips now show small thumbnails. Bottom bar has z-index 20.
- Real server tested Dec 11 from Claude's workspace (owner allowed room-planner-mhrb.onrender.com): /identify ~3 s, /redesign ~30 s, tall and wide sizes both work, lighting comes from visible lamps.
- Server: output size now matches the photo's shape (wide, tall or square). Real errors are printed to Render's Logs (the key is never printed). Furniture you add is sent to the picture step.

## Current state
Early testing with family and friends (siblings, parents, a cousin). Feedback arrives by email. Prices and product links are placeholders. Living room, office and bathroom have real rule sets.

## Privacy
- The repo and site are public. The living-room "before" sample has personal items blurred. The office "before" sample shows framed certificates.
- Uploaded photos are sent to the image server and OpenAI to make results. There is no database; nothing is stored by the app.

## Ideas and next steps
2. Real products and prices with affiliate links (sign up: Amazon Associates first; check IKEA, Wayfair).
3. Rule sets for more rooms (bedroom, kitchen, bathroom, kids room, basement).
4. More colors, styles, and item categories in `CATALOG` (owner and daughter will keep adding).
5. Daughter's design pass on the look.
6. Later: room scanning, style subcategories, freemium limits.
