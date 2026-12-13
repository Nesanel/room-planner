# Room planner image server

Small private server that holds the secret OpenAI key and makes redesigned room photos.

## Set up (about 20 minutes)
1. OpenAI: platform.openai.com > create an account > Billing: add $5-10 and set a monthly spending limit (e.g. $10). Create an API key. **Never paste the key in chat, in GitHub, or in the web page.**
2. Host (example: Render.com, sign in with GitHub): New > Web Service > pick this repo.
   - Root directory: `backend`
   - Build command: `pip install -r requirements.txt`
   - Start command: `uvicorn app:app --host 0.0.0.0 --port $PORT`
3. In the host's Environment settings add: `OPENAI_API_KEY` = your key. Optional: `MAX_PER_DAY` (default 100), `MAX_PER_IP_PER_DAY` (default 15), `IMAGE_QUALITY` (low/medium/high), `OPENAI_IMAGE_MODEL`, `ALLOWED_ORIGIN`.
4. When it is running, copy its address (like https://something.onrender.com) and put it in `API_URL` near the top of the page script in `index.html`.
