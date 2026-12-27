# Karaoke app backend

Flask API with MongoDB. The website is in [Karaoke-App](https://github.com/NathanRazaf/Karaoke-App).

## Run locally

Needs Python and a MongoDB server.

    python -m venv .venv
    .venv\Scripts\activate          # Windows; on Mac or Linux: source .venv/bin/activate
    pip install -r requirements.txt
    copy .env.example .env          # Windows; on Mac or Linux: cp. Then fill it in
    python init_db.py
    flask run

Tests need MongoDB on this computer. They use their own database and never call YouTube:

    python -m unittest discover -s tests -p "*_tests.py"

## Host on Render (free plan)

New > Web Service, then connect this repository.

| Setting | Value |
| --- | --- |
| Language | Docker |
| Root Directory | leave empty |
| Compute | Free |
| Health check path (Advanced) | `/health` |
| Docker Command (Advanced) | leave empty, the Dockerfile has it |

Environment variables:

| Name | Value |
| --- | --- |
| `MONGO_URI` | `mongodb+srv://USER:PASSWORD@CLUSTER.mongodb.net/karaoke_app` (keep the database name at the end) |
| `API_KEY_1` | YouTube Data API v3 key |
| `ALLOWED_ORIGINS` | `https://YOUR-SITE.netlify.app` (no slash at the end; separate several with commas) |

Render sets `PORT` and `RENDER` itself. In Netlify, set `VITE_API_BASE_URL` to
`https://YOUR-APP.onrender.com/api` and build again.

Good to know:

- Keep it at one worker process: the rate limits live in memory. They reset when the server restarts or sleeps.
- The free server sleeps after 15 minutes without requests. An open session page sends one about every 5 seconds.
- The limits identify visitors by the `True-Client-IP` header, which is only trusted on Render. Check it after the
  first deploy: `python scripts/check_address_limits.py https://YOUR-APP.onrender.com`
