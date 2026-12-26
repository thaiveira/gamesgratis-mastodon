"""
Fonte de dados: GamerPower API (https://www.gamerpower.com/api-read)
"""
import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path

import requests

MASTODON_URL = os.environ.get("MASTODON_INSTANCE", "").rstrip("/")
MASTODON_TOKEN = os.environ.get("MASTODON_ACCESS_TOKEN", "")
VISIBILITY = os.environ.get("MASTODON_VISIBILITY", "unlisted")
PLATFORMS = [p.strip() for p in os.environ.get("PLATFORMS", "").split(",") if p.strip()]
FIRST_RUN_LIMIT = int(os.environ.get("FIRST_RUN_LIMIT", "5"))
POST_INTERVAL = int(os.environ.get("POST_INTERVAL_SECONDS", "600")) 
MAX_POSTS_PER_RUN = int(os.environ.get("MAX_POSTS_PER_RUN", "3"))
POST_INTERVAL_SECONDS = int(os.environ.get("POST_INTERVAL_SECONDS", "300"))
DRY_RUN = os.environ.get("DRY_RUN") == "1"

STATE_FILE = Path(__file__).parent / "sent.json"
API_URL = "https://www.gamerpower.com/api/giveaways"


def load_state():
    if STATE_FILE.exists():
        return set(json.loads(STATE_FILE.read_text())), False
    return set(), True


def save_state(ids):
    STATE_FILE.write_text(json.dumps(sorted(ids)[-500:]))


def fetch_giveaways():
    resp = requests.get(
        API_URL,
        params={"type": "game", "sort-by": "date"},
        timeout=30,
    )
    if resp.status_code == 201 or not resp.text.strip():
        return []  # A API responde 201 quando não há resultados.

    resp.raise_for_status()
    active = [g for g in resp.json() if g.get("status") == "Active"]

    if PLATFORMS:
        def match(g):
            plats = g.get("platforms", "").lower().replace(" ", "-")
            return any(p in plats for p in PLATFORMS)

        active = [g for g in active if match(g)]

    return sorted(active, key=lambda g: g["id"])


def format_end_date(raw):
    if not raw or raw == "N/A":
        return None

    try:
        return datetime.strptime(raw, "%Y-%m-%d %H:%M:%S").strftime("%d/%m/%Y")
    except ValueError:
        return raw


def build_toot(g):
    worth = g.get("worth", "N/A")
    end = format_end_date(g.get("end_date"))
    lines = [f"🎮 {g['title'][:120]}", ""]

    if worth and worth != "N/A":
        lines.append(f"💰 {worth} → GRÁTIS")
    else:
        lines.append("💰 GRÁTIS")

    lines.append(f"🖥 {g.get('platforms', '')}")

    if end:
        lines.append(f"⏳ Até {end}")

    lines += ["", g["open_giveaway_url"], "", "#JogosGrátis #FreeGames #GameDeals"]
    return "\n".join(lines)


def upload_image(headers, image_url, alt):
    img = requests.get(image_url, timeout=30)
    img.raise_for_status()

    files = {
        "file": (
            "capa.jpg",
            img.content,
            img.headers.get("Content-Type", "image/jpeg"),
        )
    }
    r = requests.post(
        f"{MASTODON_URL}/api/v2/media",
        headers=headers,
        files=files,
        data={"description": alt},
        timeout=60,
    )
    r.raise_for_status()
    media = r.json()

    if r.status_code == 202:
        for _ in range(10):
            time.sleep(2)
            check = requests.get(
                f"{MASTODON_URL}/api/v1/media/{media['id']}",
                headers=headers,
                timeout=30,
            )
            if check.status_code == 200:
                break

    return media["id"]


def post_game(g):
    text = build_toot(g)

    if DRY_RUN:
        print("-" * 40)
        print(text)
        return

    headers = {"Authorization": f"Bearer {MASTODON_TOKEN}"}
    data = {"status": text, "visibility": VISIBILITY, "language": "pt"}
    photo = g.get("image") or g.get("thumbnail")

    if photo:
        try:
            data["media_ids[]"] = [
                upload_image(headers, photo, f"Capa do jogo {g['title']}")
            ]
        except requests.RequestException as e:
            print(f"  upload da imagem falhou ({e}), postando só texto...")

    headers["Idempotency-Key"] = f"freestuff-{g['id']}"
    requests.post(
        f"{MASTODON_URL}/api/v1/statuses",
        headers=headers,
        data=data,
        timeout=30,
    ).raise_for_status()


def main():
    if not DRY_RUN and (not MASTODON_URL or not MASTODON_TOKEN):
        sys.exit("Defina MASTODON_INSTANCE e MASTODON_ACCESS_TOKEN (ou use DRY_RUN=1).")

    sent, first_run = load_state()
    giveaways = fetch_giveaways()
    new = [g for g in giveaways if g["id"] not in sent]

    if first_run and len(new) > FIRST_RUN_LIMIT:
        sent.update(g["id"] for g in new[:-FIRST_RUN_LIMIT])
        new = new[-FIRST_RUN_LIMIT:]

    # o que não couber agora fica para a próxima execução
    batch = new[:MAX_POSTS_PER_RUN]
    print(f"{len(giveaways)} ativos, {len(new)} novos, {len(batch)} serão postados agora.")

    for i, g in enumerate(batch):
        try:
            post_game(g)
            sent.add(g["id"])
            if not DRY_RUN:
                save_state(sent)  # salva a cada post
            print(f"  postado: {g['title']}")
        except requests.RequestException as e:
            print(f"  erro ao postar {g['title']}: {e}")
            status = e.response.status_code if e.response is not None else None
            if status in (401, 403, 429):
                print("  servidor recusou; parando até a próxima execução.")
                break

        if i < len(batch) - 1 and not DRY_RUN:
            time.sleep(POST_INTERVAL)

    if not DRY_RUN:
        save_state(sent)


if __name__ == "__main__":
    main()
