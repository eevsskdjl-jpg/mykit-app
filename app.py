import base64
import datetime
import json
import os
import random
import sqlite3
import tempfile
from flask import Flask, jsonify, render_template, request, session
from PIL import Image
from werkzeug.security import check_password_hash, generate_password_hash

app = Flask(__name__, template_folder=".")
app.secret_key = os.environ.get("SECRET_KEY", "mykit-dev-secret-change-me")
DB_PATH = os.path.join(os.path.dirname(__file__), "mykit.db")


def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with get_db() as db:
        db.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                email TEXT UNIQUE NOT NULL,
                password_hash TEXT NOT NULL,
                hf_token TEXT DEFAULT '',
                model_photo TEXT DEFAULT '',
                daily_tryons INTEGER DEFAULT 0,
                last_tryon_date TEXT DEFAULT ''
            );
            CREATE TABLE IF NOT EXISTS items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                category TEXT NOT NULL,
                sub TEXT NOT NULL,
                name TEXT NOT NULL,
                hex TEXT DEFAULT '#e58972',
                img_data TEXT NOT NULL,
                meta_json TEXT DEFAULT '{}',
                created_at TEXT NOT NULL
            );
            """
        )


init_db()
with get_db() as db:
    try:
        db.execute("ALTER TABLE users ADD COLUMN reset_word TEXT DEFAULT ''")
    except Exception:
        pass


def current_user():
    uid = session.get("user_id")
    if not uid:
        return None
    with get_db() as db:
        return db.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()


def save_data_uri_to_temp(data_uri, suffix=".jpg"):
    header, b64 = data_uri.split(",", 1) if "," in data_uri else ("", data_uri)
    raw = base64.b64decode(b64)
    fd, path = tempfile.mkstemp(suffix=suffix)
    with os.fdopen(fd, "wb") as f:
        f.write(raw)
    return path


def combine_outfit_to_temp(top_uri=None, bottom_uri=None, dupatta_uri=None, footwear_uri=None, watch_uri=None):
    """Combine selected closet items (top, bottom, dupatta, footwear, watch) into one outfit reference image."""
    temp_files = []
    try:
        canvas = Image.new("RGB", (768, 1024), (255, 255, 255))

        def load_thumb(uri, max_w, max_h):
            p = save_data_uri_to_temp(uri)
            temp_files.append(p)
            im = Image.open(p).convert("RGB")
            im.thumbnail((max_w, max_h))
            return im

        if top_uri:
            im = load_thumb(top_uri, 460, 420)
            canvas.paste(im, (40 + (460 - im.width) // 2, 24 + (420 - im.height) // 2))

        if dupatta_uri:
            im = load_thumb(dupatta_uri, 230, 420)
            canvas.paste(im, (515 + (230 - im.width) // 2, 24 + (420 - im.height) // 2))

        if bottom_uri:
            im = load_thumb(bottom_uri, 460, 420)
            canvas.paste(im, (40 + (460 - im.width) // 2, 468 + (420 - im.height) // 2))

        if watch_uri:
            im = load_thumb(watch_uri, 210, 200)
            canvas.paste(im, (525 + (210 - im.width) // 2, 470 + (200 - im.height) // 2))

        if footwear_uri:
            im = load_thumb(footwear_uri, 220, 200)
            canvas.paste(im, (520 + (220 - im.width) // 2, 690 + (200 - im.height) // 2))

        fd, out_path = tempfile.mkstemp(suffix=".jpg")
        os.close(fd)
        canvas.save(out_path, "JPEG", quality=92)
        return out_path
    finally:
        for p in temp_files:
            if os.path.exists(p):
                os.remove(p)


def file_to_data_uri(path):
    ext = os.path.splitext(path)[1].lower().lstrip(".") or "png"
    if ext == "jpg":
        ext = "jpeg"
    with open(path, "rb") as f:
        b64 = base64.b64encode(f.read()).decode("utf-8")
    return f"data:image/{ext};base64,{b64}"


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/register", methods=["POST"])
def register():
    data = request.get_json(force=True)
    email = (data.get("email") or "").strip().lower()
    password = data.get("password") or ""
    if not email or "@" not in email or len(password) < 4:
        return jsonify({"error": "Enter a valid email and password (4+ characters)."}), 400
    with get_db() as db:
        if db.execute("SELECT id FROM users WHERE email = ?", (email,)).fetchone():
            return jsonify({"error": "Email already registered. Please log in."}), 400
        cur = db.execute(
            "INSERT INTO users (email, password_hash) VALUES (?, ?)",
            (email, generate_password_hash(password)),
        )
        session["user_id"] = cur.lastrowid
    return jsonify({"ok": True, "email": email})


@app.route("/api/forgot-password", methods=["POST"])
def forgot_password():
    data = request.get_json(force=True)
    email = (data.get("email") or "").strip().lower()
    new_password = data.get("new_password") or ""
    if not email or len(new_password) < 4:
        return jsonify({"error": "Enter your email and a new password (4+ chars)."}), 400
    with get_db() as db:
        user = db.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
        if not user:
            return jsonify({"error": "No account found with that email."}), 404
        db.execute(
            "UPDATE users SET password_hash = ? WHERE id = ?",
            (generate_password_hash(new_password), user["id"]),
        )
    return jsonify({"ok": True})


@app.route("/api/login", methods=["POST"])
def login():
    data = request.get_json(force=True)
    email = (data.get("email") or "").strip().lower()
    password = data.get("password") or ""
    with get_db() as db:
        user = db.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
    if not user or not check_password_hash(user["password_hash"], password):
        return jsonify({"error": "Wrong email or password."}), 401
    session["user_id"] = user["id"]
    return jsonify({"ok": True, "email": user["email"]})


@app.route("/api/logout", methods=["POST"])
def logout():
    session.clear()
    return jsonify({"ok": True})


@app.route("/api/me", methods=["GET"])
def me():
    user = current_user()
    if not user:
        return jsonify({"logged_in": False})
    today = datetime.date.today().isoformat()
    used_today = user["daily_tryons"] if user["last_tryon_date"] == today else 0
    return jsonify(
        {
            "logged_in": True,
            "email": user["email"],
            "has_hf_token": bool(user["hf_token"]),
            "model_photo": user["model_photo"],
            "used_today": used_today,
        }
    )


@app.route("/api/profile", methods=["POST"])
def update_profile():
    user = current_user()
    if not user:
        return jsonify({"error": "Please log in first."}), 401
    data = request.get_json(force=True)
    hf_token = data.get("hf_token")
    model_photo = data.get("model_photo")
    with get_db() as db:
        if hf_token is not None:
            db.execute("UPDATE users SET hf_token = ? WHERE id = ?", (hf_token.strip(), user["id"]))
        if model_photo is not None:
            db.execute("UPDATE users SET model_photo = ? WHERE id = ?", (model_photo, user["id"]))
    return jsonify({"ok": True})


@app.route("/api/items", methods=["GET"])
def list_items():
    user = current_user()
    if not user:
        return jsonify({"error": "Unauthorized"}), 401
    with get_db() as db:
        rows = db.execute(
            "SELECT * FROM items WHERE user_id = ? ORDER BY id DESC", (user["id"],)
        ).fetchall()
    out = []
    for r in rows:
        meta = json.loads(r["meta_json"] or "{}")
        out.append(
            {
                "id": r["id"],
                "category": r["category"],
                "sub": r["sub"],
                "name": r["name"],
                "hex": r["hex"],
                "img": r["img_data"],
                "shelf": meta.get("shelf", "To Read"),
                "stock": meta.get("stock", "Full"),
                "set": meta.get("set", "Study Set"),
            }
        )
    return jsonify({"items": out})


@app.route("/api/items", methods=["POST"])
def add_item():
    user = current_user()
    if not user:
        return jsonify({"error": "Unauthorized"}), 401
    data = request.get_json(force=True)
    meta = {
        "shelf": data.get("shelf", "To Read"),
        "stock": data.get("stock", "Full"),
        "set": data.get("set", "Study Set"),
    }
    now = datetime.datetime.utcnow().isoformat()
    with get_db() as db:
        cur = db.execute(
            """
            INSERT INTO items (user_id, category, sub, name, hex, img_data, meta_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                user["id"],
                data["category"],
                data["sub"],
                data["name"],
                data.get("hex", "#e58972"),
                data["img"],
                json.dumps(meta),
                now,
            ),
        )
    return jsonify({"ok": True, "id": cur.lastrowid})


@app.route("/api/items/<int:item_id>", methods=["PATCH"])
def update_item(item_id):
    user = current_user()
    if not user:
        return jsonify({"error": "Unauthorized"}), 401
    data = request.get_json(force=True)
    with get_db() as db:
        row = db.execute(
            "SELECT * FROM items WHERE id = ? AND user_id = ?", (item_id, user["id"])
        ).fetchone()
        if not row:
            return jsonify({"error": "Not found"}), 404
        meta = json.loads(row["meta_json"] or "{}")
        for k in ("shelf", "stock", "set"):
            if k in data:
                meta[k] = data[k]
        db.execute("UPDATE items SET meta_json = ? WHERE id = ?", (json.dumps(meta), item_id))
    return jsonify({"ok": True})


@app.route("/api/items/<int:item_id>", methods=["DELETE"])
def delete_item(item_id):
    user = current_user()
    if not user:
        return jsonify({"error": "Unauthorized"}), 401
    with get_db() as db:
        db.execute("DELETE FROM items WHERE id = ? AND user_id = ?", (item_id, user["id"]))
    return jsonify({"ok": True})



@app.route("/api/remove-bg", methods=["POST"])
def remove_bg():
    user = current_user()
    if not user:
        return jsonify({"error": "Please log in first."}), 401
    data = request.get_json(force=True)
    img_uri = data.get("img")
    if not img_uri:
        return jsonify({"error": "No image provided."}), 400

    in_path = None
    try:
        from gradio_client import Client, handle_file

        in_path = save_data_uri_to_temp(img_uri)
        hf_tok = user["hf_token"] or None
        client = Client("not-lain/background-removal", hf_token=hf_tok)
        result = client.predict(handle_file(in_path), api_name="/image")
        out_path = result[0] if isinstance(result, (list, tuple)) else result

        # Composite transparent cutout onto clean soft studio background
        fg = Image.open(out_path).convert("RGBA")
        bg = Image.new("RGBA", fg.size, (247, 245, 243, 255))
        bg.paste(fg, (0, 0), fg)
        out_rgb = bg.convert("RGB")
        fd, clean_path = tempfile.mkstemp(suffix=".jpg")
        os.close(fd)
        out_rgb.save(clean_path, "JPEG", quality=92)
        out_uri = file_to_data_uri(clean_path)
        os.remove(clean_path)
        return jsonify({"ok": True, "image": out_uri, "cleaned": True})
    except Exception:
        return jsonify({"ok": True, "image": img_uri, "cleaned": False})
    finally:
        if in_path and os.path.exists(in_path):
            os.remove(in_path)


@app.route("/api/tryon", methods=["POST"])
def virtual_tryon():
    user = current_user()
    if not user:
        return jsonify({"error": "Please log in first."}), 401
    if not user["model_photo"]:
        return jsonify({"error": "Upload your full-body model photo in Settings first."}), 400
    if not user["hf_token"]:
        return jsonify({"error": "Add your free Hugging Face token in Settings first."}), 400

    today = datetime.date.today().isoformat()
    used_today = user["daily_tryons"] if user["last_tryon_date"] == today else 0
    if used_today >= 10:
        return jsonify({"error": "Daily limit (10 try-ons) reached for today."}), 429

    data = request.get_json(force=True)
    garment_id = data.get("garment_id")

    with get_db() as db:
        all_items = db.execute(
            "SELECT * FROM items WHERE user_id = ?", (user["id"],)
        ).fetchall()

    clothes = [i for i in all_items if i["category"] == "clothes"]
    if not clothes:
        return jsonify({"error": "Upload clothes to your Closet first."}), 404

    tops = [c for c in clothes if c["sub"] in ("top", "layer")]
    bottoms = [c for c in clothes if c["sub"] == "bottom"]
    dupattas = [c for c in clothes if c["sub"] == "dupatta"]
    footwears = [i for i in all_items if i["category"] == "footwear" or i["sub"] == "footwear"]
    watches = [i for i in all_items if i["category"] == "watches"]

    anchor = next((c for c in all_items if c["id"] == garment_id), None)

    chosen_top = random.choice(tops) if tops else None
    chosen_bottom = random.choice(bottoms) if bottoms else None
    chosen_dupatta = random.choice(dupattas) if dupattas else None
    chosen_footwear = random.choice(footwears) if footwears else None
    chosen_watch = random.choice(watches) if watches else None

    if anchor:
        if anchor["sub"] in ("top", "layer"):
            chosen_top = anchor
        elif anchor["sub"] == "bottom":
            chosen_bottom = anchor
        elif anchor["sub"] == "dupatta":
            chosen_dupatta = anchor
        elif anchor["category"] == "footwear" or anchor["sub"] == "footwear":
            chosen_footwear = anchor
        elif anchor["category"] == "watches":
            chosen_watch = anchor

    picked = [x for x in (chosen_top, chosen_bottom, chosen_dupatta, chosen_footwear, chosen_watch) if x]
    if not picked:
        return jsonify({"error": "Upload at least one clothing item first."}), 404

    model_path = None
    garment_path = None
    try:
        from gradio_client import Client, handle_file

        model_path = save_data_uri_to_temp(user["model_photo"])
        garment_path = combine_outfit_to_temp(
            top_uri=chosen_top["img_data"] if chosen_top else None,
            bottom_uri=chosen_bottom["img_data"] if chosen_bottom else None,
            dupatta_uri=chosen_dupatta["img_data"] if chosen_dupatta else None,
            footwear_uri=chosen_footwear["img_data"] if chosen_footwear else None,
            watch_uri=chosen_watch["img_data"] if chosen_watch else None,
        )

        names = [x["name"] for x in picked]
        label = " + ".join(names)
        desc = "complete styled outfit wearing " + ", ".join(names)

        client = Client("yisol/IDM-VTON", hf_token=user["hf_token"])
        result = client.predict(
            dict={"background": handle_file(model_path), "layers": [], "composite": None},
            garm_img=handle_file(garment_path),
            garment_des=desc,
            is_checked=True,
            is_checked_crop=False,
            denoise_steps=30,
            seed=random.randint(1, 99999),
            api_name="/tryon",
        )
        out_path = result[0] if isinstance(result, (list, tuple)) else result
        out_uri = file_to_data_uri(out_path)

        with get_db() as db:
            db.execute(
                "UPDATE users SET daily_tryons = ?, last_tryon_date = ? WHERE id = ?",
                (used_today + 1, today, user["id"]),
            )
        return jsonify({"ok": True, "image": out_uri, "label": label, "used_today": used_today + 1})
    except Exception as exc:
        return jsonify({"error": f"Try-on service busy or token invalid: {exc}"}), 502
    finally:
        for p in (model_path, garment_path):
            if p and os.path.exists(p):
                os.remove(p)


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port)
