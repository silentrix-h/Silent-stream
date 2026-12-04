#!/usr/bin/env python
import os
import re
import sys
import glob
import json
import shutil
import base64
import random
import tempfile
import subprocess
from urllib.parse import urlparse, parse_qs, unquote, quote
import requests
from bs4 import BeautifulSoup
import http.server
import socketserver
import threading

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
}

ANDROID_VR_UA = "com.google.android.apps.youtube.vr.oculus/1.56.21 (Linux; U; Android 12L; eureka-user Build/SQ3A.220605.009.A1) gzip"

BASE_DIR = os.path.expanduser("~/silent-stream")
CONFIG_FILE = os.path.join(BASE_DIR, "session_config.json")
COOKIES_FILE = os.path.join(BASE_DIR, "cookies.txt")
YTDLP_CONFIG_DIR = os.path.expanduser("~/.config/yt-dlp")
YTDLP_CONFIG_FILE = os.path.join(YTDLP_CONFIG_DIR, "config")
YTDLP_CACHE_DIR = os.path.expanduser("~/.cache/yt-dlp")

FALLBACK_CLIENTS = [
    "android",
    "android_vr,tv",
    "web_embedded,mweb",
    "web_safari"
]

server_instance = None

def ensure_dirs():
    os.makedirs(BASE_DIR, exist_ok=True)
    os.makedirs(YTDLP_CONFIG_DIR, exist_ok=True)

def get_js_runtime():
    for rt in ["node", "deno", "qjs"]:
        if shutil.which(rt):
            return rt
    return None

def clean_cookies_file():
    if not os.path.exists(COOKIES_FILE):
        return False
    try:
        with open(COOKIES_FILE, "r", encoding="utf-8", errors="ignore") as f:
            raw_lines = f.read().replace("\r\n", "\n").replace("\r", "\n").split("\n")

        repaired_lines = []
        for line in raw_lines:
            stripped = line.strip()
            if not stripped:
                continue
            if stripped.startswith("#"):
                repaired_lines.append(stripped)
                continue

            if stripped.count("\t") >= 6:
                repaired_lines.append(stripped)
            else:
                if repaired_lines and not repaired_lines[-1].startswith("#"):
                    repaired_lines[-1] += stripped
                else:
                    parts = re.split(r'\s+', stripped, maxsplit=6)
                    if len(parts) == 7:
                        repaired_lines.append("\t".join(parts))

        valid_entries = [l for l in repaired_lines if not l.startswith("#") and l.count("\t") >= 6]
        if not valid_entries:
            return False

        header = "# Netscape HTTP Cookie File\n"
        body = "\n".join(repaired_lines) + "\n"
        if not body.startswith("# Netscape"):
            body = header + body

        with open(COOKIES_FILE, "w", encoding="utf-8") as f:
            f.write(body)
        os.chmod(COOKIES_FILE, 0o600)
        return True
    except Exception:
        return False

def load_session_config():
    if os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return None
    return None

def sync_ytdlp_config():
    ensure_dirs()
    cfg = load_session_config() or {}
    has_valid_cookies = (
        cfg.get("mode") == "google_cookies"
        and os.path.exists(COOKIES_FILE)
        and os.path.getsize(COOKIES_FILE) > 0
    )

    lines = []
    js_rt = get_js_runtime()
    if js_rt:
        lines.append(f"--js-runtimes {js_rt}")

    if has_valid_cookies:
        lines.append('--extractor-args "youtube:player_client=tv,web_safari"')
        lines.append(f'--cookies "{COOKIES_FILE}"')
    else:
        lines.append('--extractor-args "youtube:player_client=android,android_vr,tv"')
        lines.append(f'--user-agent "{ANDROID_VR_UA}"')

    with open(YTDLP_CONFIG_FILE, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")

def save_session_config(mode, account_label="Default"):
    ensure_dirs()
    data = {
        "initialized": True,
        "mode": mode,
        "account_label": account_label
    }
    with open(CONFIG_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=4)
    sync_ytdlp_config()

def fresh_session_reset(auto_triggered=False):
    """Membersihkan cache, cookies, config sesi & membuat ulang konfigurasi seperti baru mulai."""
    if auto_triggered:
        print("\n[!] Terdeteksi indikasi verifikasi human / blokir sesi. Menjalankan pembersihan otomatis...")
    else:
        print("\n[*] Menjalankan pembersihan total sesi & cache...")

    try:
        subprocess.run(["yt-dlp", "--rm-cache-dir"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
    except Exception:
        pass

    for target_path in [YTDLP_CACHE_DIR, CONFIG_FILE, COOKIES_FILE, YTDLP_CONFIG_FILE]:
        try:
            if os.path.isdir(target_path):
                shutil.rmtree(target_path, ignore_errors=True)
            elif os.path.isfile(target_path):
                os.remove(target_path)
        except Exception:
            pass

    ensure_dirs()
    print("[✓] Cache, cookies & konfigurasi lama berhasil dibersihkan.")
    setup_google_session(force=True)

def edit_cookies_directly():
    ensure_dirs()
    if not os.path.exists(COOKIES_FILE):
        with open(COOKIES_FILE, "w", encoding="utf-8") as f:
            f.write("")

    print("\n--- EDITOR FILE COOKIES.TXT (MODE NO-WRAP) ---")
    print("1. Hapus isi lama jika ada (tahan Ctrl+K).")
    print("2. Tempel (Paste) hasil Copy (format Netscape) dari ekstensi browser.")
    print("3. Simpan & keluar: tekan Ctrl+O -> Enter -> Ctrl+X.")
    input("\nTekan Enter untuk membuka editor...")

    if shutil.which("nano"):
        subprocess.run(["nano", "-w", COOKIES_FILE])
    else:
        subprocess.run(["vi", COOKIES_FILE])

    if clean_cookies_file():
        save_session_config("google_cookies", "cookies.txt")
        print("\n[✓] Format Netscape valid! Cookies berhasil disimpan & Sesi Google aktif.")
    else:
        print("\n[!] Isi cookies kosong atau format kolom Netscape tidak valid.")
    input("Tekan Enter untuk kembali...")

def update_ytdlp_engine():
    print("\n[*] Membersihkan cache & memperbarui yt-dlp ke versi terbaru...")
    try:
        subprocess.run(["yt-dlp", "--rm-cache-dir"], check=False)
        subprocess.run([sys.executable, "-m", "pip", "install", "-U", "--pre", "yt-dlp"], check=False)
        print("\n[✓] Proses update yt-dlp selesai!")
    except Exception as e:
        print(f"\n[!] Gagal menjalankan update: {e}")
    input("Tekan Enter untuk kembali...")

def test_youtube_connection():
    sync_ytdlp_config()
    print("\n[*] Menguji ekstraksi stream YouTube dengan konfigurasi aktif...")
    if not get_js_runtime():
        print("[!] Peringatan: 'nodejs' belum terpasang di Termux. Jalankan: pkg install nodejs -y")

    test_url = "https://www.youtube.com/watch?v=jNQXAC9IVRw"
    try:
        res = subprocess.run(
            ["yt-dlp", "-f", "bestaudio/best", "-g", "--no-warnings", test_url],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=20
        )
        if res.returncode == 0 and res.stdout.strip().startswith("http"):
            print("[✓] SUKSES! YouTube stream berhasil ditarik tanpa error.")
        else:
            print("[!] GAGAL menarik stream. Detail error dari yt-dlp:")
            print(res.stderr.strip() or "Tidak ada output.")
    except Exception as e:
        print(f"[!] Error saat pengujian: {e}")
    input("\nTekan Enter untuk kembali...")

def find_downloaded_cookies():
    search_dirs = [
        "/sdcard/Download",
        os.path.expanduser("~/storage/downloads"),
        os.path.expanduser("~/downloads")
    ]
    candidates = []
    for d in search_dirs:
        if os.path.isdir(d):
            for fpath in glob.glob(os.path.join(d, "*cookie*.txt")):
                if os.path.isfile(fpath) and os.path.getsize(fpath) > 0:
                    candidates.append(fpath)
    if candidates:
        candidates.sort(key=os.path.getmtime, reverse=True)
        return candidates[0]
    return None

def setup_google_session(force=False):
    ensure_dirs()
    cfg = load_session_config()

    if cfg and cfg.get("initialized") and not force:
        sync_ytdlp_config()
        return

    os.system('clear' if os.name == 'posix' else 'cls')
    print("==================================================")
    print("       SETUP SESI AKUN GOOGLE (SEKALI SAJA)       ")
    print("==================================================")
    print("Pilih metode sesi untuk memutar YouTube / YT Music:\n")
    print("1. Tempel Isi Cookies Langsung via Editor (No-Wrap)")
    print("2. Impor dari File cookies.txt di Penyimpanan")
    print("3. Lanjut Tanpa Login (Pakai jalur klien Android / TV)")
    
    choice = input("\nPilihan [1/2/3]: ").strip()

    if choice == "1":
        edit_cookies_directly()
        if not load_session_config():
            save_session_config("guest_no_cookies", "Guest (Android/TV)")

    elif choice == "2":
        if os.path.exists(COOKIES_FILE) and os.path.getsize(COOKIES_FILE) > 0:
            print(f"\n[✓] Terdeteksi file cookies lokal: {COOKIES_FILE}")
            use_local = input("Gunakan file cookies ini sekarang? [Y/n]: ").strip().lower()
            if use_local != 'n' and clean_cookies_file():
                save_session_config("google_cookies", "cookies.txt")
                print("\n[✓] Akun Google berhasil tertaut!")
                input("Tekan Enter untuk masuk ke Menu Utama...")
                return

        auto_file = find_downloaded_cookies()
        if auto_file:
            print(f"\n[✓] Terdeteksi file cookies di HP: {auto_file}")
            use_auto = input("Gunakan file ini sekarang? [Y/n]: ").strip().lower()
            if use_auto != 'n':
                if os.path.abspath(auto_file) != os.path.abspath(COOKIES_FILE):
                    shutil.copy2(auto_file, COOKIES_FILE)
                if clean_cookies_file():
                    save_session_config("google_cookies", os.path.basename(auto_file))
                    print("\n[✓] Akun Google berhasil tertaut!")
                    input("Tekan Enter untuk masuk ke Menu Utama...")
                    return

        manual_path = input("\nTempel path file cookies.txt: ").strip().strip('"').strip("'")
        if manual_path:
            manual_path = os.path.expanduser(manual_path)

        if manual_path and os.path.exists(manual_path) and os.path.getsize(manual_path) > 0:
            if os.path.abspath(manual_path) != os.path.abspath(COOKIES_FILE):
                shutil.copy2(manual_path, COOKIES_FILE)
            if clean_cookies_file():
                save_session_config("google_cookies", os.path.basename(manual_path))
                print("\n[✓] Akun Google berhasil tertaut!")
            else:
                print("\n[!] Format cookies tidak valid. Beralih ke Mode Tanpa Login.")
                save_session_config("guest_no_cookies", "Guest (Android/TV)")
        else:
            print("\n[!] File tidak ditemukan. Beralih ke Mode Tanpa Login.")
            save_session_config("guest_no_cookies", "Guest (Android/TV)")
        input("Tekan Enter untuk masuk ke Menu Utama...")

    else:
        save_session_config("guest_no_cookies", "Guest (Android/TV)")
        print("\n[✓] Mode Tanpa Login (Android/TV) disimpan!")
        input("Tekan Enter untuk masuk ke Menu Utama...")

def start_local_proxy(remote_url, referer_url, port=8888):
    global server_instance
    if server_instance:
        try:
            server_instance.shutdown()
        except Exception:
            pass

    class ProxyHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            req_headers = {
                "User-Agent": HEADERS["User-Agent"],
                "Referer": referer_url if referer_url else remote_url
            }
            if "Range" in self.headers:
                req_headers["Range"] = self.headers["Range"]

            try:
                resp = requests.get(remote_url, headers=req_headers, stream=True, timeout=15)
                self.send_response(resp.status_code)
                for k, v in resp.headers.items():
                    if k.lower() in ["content-type", "content-length", "accept-ranges", "content-range"]:
                        self.send_header(k, v)
                self.end_headers()

                for chunk in resp.iter_content(chunk_size=64 * 1024):
                    if chunk:
                        self.wfile.write(chunk)
            except Exception:
                pass

        def log_message(self, format, *args):
            return

    try:
        class ThreadedTCPServer(socketserver.ThreadingMixIn, socketserver.TCPServer):
            daemon_threads = True
            allow_reuse_address = True

        server_instance = ThreadedTCPServer(('127.0.0.1', port), ProxyHandler)
        t = threading.Thread(target=server_instance.serve_forever)
        t.daemon = True
        t.start()
        return f"http://127.0.0.1:{port}"
    except Exception:
        return remote_url

def is_youtube(url):
    parsed = urlparse(url)
    domain = parsed.netloc.lower()
    return any(yt in domain for yt in ["youtube.com", "youtu.be", "music.youtube.com"])

def is_spotify(url):
    parsed = urlparse(url)
    return "spotify.com" in parsed.netloc.lower()

def extract_yt_video_id(url):
    parsed = urlparse(url)
    if "youtu.be" in parsed.netloc.lower():
        return parsed.path.lstrip('/').split('/')[0]
    qs = parse_qs(parsed.query)
    if "v" in qs:
        return qs["v"][0]
    return None

def search_yt_video_id(query):
    """Mencari Video ID lewat klien web."""
    try:
        cmd = [
            "yt-dlp",
            "--ignore-config",
            "--extractor-args", "youtube:player_client=web",
            "--flat-playlist",
            f"ytsearch1:{query}",
            "--print", "id",
            "--no-warnings"
        ]
        res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=15)
        if res.returncode == 0 and res.stdout.strip():
            return res.stdout.strip().split('\n')[0]
    except Exception:
        pass
    return None

def fetch_playlist_video_ids(playlist_url, limit=20):
    ids = []
    try:
        cmd = [
            "yt-dlp",
            "--extractor-args", "youtube:player_client=web",
            "--flat-playlist",
            "--playlist-end", str(limit),
            "--print", "id",
            "--no-warnings",
            playlist_url
        ]
        res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=20)
        if res.returncode == 0 and res.stdout.strip():
            for line in res.stdout.strip().splitlines():
                vid = line.strip()
                if vid and vid not in ids:
                    ids.append(vid)
    except Exception:
        pass
    return ids

def fetch_auto_radio_items(vid_id, query_label="", limit=12, seen_ids=None, seen_titles=None, avoid_song_title=""):
    """Mengambil daftar lagu berbeda untuk Auto-Radio secara berkelanjutan."""
    if seen_ids is None:
        seen_ids = set()
    if seen_titles is None:
        seen_titles = set()

    seen_ids.add(vid_id)
    items = []

    song_title = avoid_song_title.strip().lower()
    artist_name = ""
    if " - " in query_label:
        parts = query_label.split(" - ", 1)
        if not song_title:
            song_title = parts[0].strip().lower()
        artist_name = parts[1].strip().lower()
        seen_titles.add(song_title)
    elif query_label and not song_title:
        song_title = query_label.strip().lower()
        seen_titles.add(song_title)

    def is_same_song_title(title_text):
        t_low = title_text.lower()
        if song_title and len(song_title) >= 2:
            if re.search(r'\b' + re.escape(song_title) + r'\b', t_low):
                return True
        if t_low in seen_titles:
            return True
        return False

    radio_url = f"https://www.youtube.com/watch?v={vid_id}&list=RD{vid_id}"
    for r_id in fetch_playlist_video_ids(radio_url, limit=limit + 5):
        if r_id not in seen_ids:
            seen_ids.add(r_id)
            items.append((f"https://www.youtube.com/watch?v={r_id}", f"Radio ({r_id})"))
            if len(items) >= limit:
                return items

    search_terms = []
    if artist_name:
        search_terms.append(f"{artist_name} songs")
        search_terms.append(f"{artist_name} music")
    if song_title and not artist_name:
        search_terms.append(f"{song_title} playlist music")
    search_terms.append("popular music songs")
    search_terms.append("top hits music playlist")

    for term in search_terms:
        try:
            cmd = [
                "yt-dlp",
                "--ignore-config",
                "--extractor-args", "youtube:player_client=web",
                "--flat-playlist",
                "--playlist-end", str(limit + 10),
                f"ytsearch{limit + 10}:{term}",
                "--print", "%(id)s\t%(title)s",
                "--no-warnings"
            ]
            res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=18)
            if res.returncode == 0 and res.stdout.strip():
                for line in res.stdout.strip().splitlines():
                    parts = line.split("\t", 1)
                    r_id = parts[0].strip()
                    r_title = parts[1].strip() if len(parts) > 1 and parts[1].strip() else f"Radio ({r_id})"
                    if not r_id or r_id in seen_ids:
                        continue
                    if is_same_song_title(r_title):
                        continue
                    seen_ids.add(r_id)
                    seen_titles.add(r_title.lower())
                    items.append((f"https://www.youtube.com/watch?v={r_id}", r_title))
                    if len(items) >= limit:
                        return items
        except Exception:
            continue

    return items

def is_episode_url(url):
    url_lower = url.lower()
    patterns = [r'/episode/', r'-episode-', r'-ep-\d+', r'/ep-\d+', r'episode-\d+', r'eps-\d+']
    for p in patterns:
        if re.search(p, url_lower):
            return True
    return False

def normalize_spotify_url(url):
    clean = url.split('?')[0]
    clean = re.sub(r'/intl-[a-zA-Z-]+/', '/', clean)
    return clean

def parse_spotify_url(spotify_url):
    print("[*] Membaca informasi lagu dari Spotify...")
    tracks = []
    clean_url = normalize_spotify_url(spotify_url)

    try:
        embed_url = clean_url.replace("open.spotify.com/", "open.spotify.com/embed/")
        res = requests.get(embed_url, headers=HEADERS, timeout=12)
        soup = BeautifulSoup(res.text, 'html.parser')

        next_data = soup.find('script', id='__NEXT_DATA__')
        if next_data and next_data.string:
            data = json.loads(next_data.string)
            entity = data.get('props', {}).get('pageProps', {}).get('state', {}).get('data', {}).get('entity', {})
            
            track_list = entity.get('trackList', [])
            for item in track_list:
                title = item.get('title', '').strip()
                subtitle = item.get('subtitle', '').strip()
                if title:
                    tracks.append(f"{title} - {subtitle}" if subtitle else title)

            if not tracks and entity.get('name'):
                t_name = entity.get('name', '').strip()
                artists = [a.get('name', '') for a in entity.get('artists', []) if a.get('name')]
                artist_str = ", ".join(artists)
                tracks.append(f"{t_name} - {artist_str}" if artist_str else t_name)

        if not tracks:
            oembed_url = f"https://open.spotify.com/oembed?url={quote(clean_url)}"
            ores = requests.get(oembed_url, headers=HEADERS, timeout=10)
            if ores.status_code == 200:
                odata = ores.json()
                title = odata.get('title', '').strip()
                if title:
                    tracks.append(title)

        if not tracks:
            res_main = requests.get(clean_url, headers=HEADERS, timeout=12)
            soup_main = BeautifulSoup(res_main.text, 'html.parser')
            if soup_main.title and soup_main.title.string:
                raw_title = soup_main.title.string.replace("| Spotify", "").strip()
                raw_title = re.sub(r'\s*-\s*song and lyrics by\s*', ' - ', raw_title, flags=re.IGNORECASE)
                raw_title = re.sub(r'\s*-\s*Single by\s*', ' - ', raw_title, flags=re.IGNORECASE)
                if raw_title and raw_title.lower() != "spotify":
                    tracks.append(raw_title)

    except Exception as e:
        print(f"[!] Gagal membaca data Spotify: {e}")

    return tracks

def stream_single_yt_piped(yt_url, label=""):
    """Mengalirkan audio YouTube lewat pipa yt-dlp -> mpv dengan deteksi bot-check & fallback klien."""
    if label:
        print(f"[▶] Memutar: {label}")

    bot_check_detected = False

    for idx, client_arg in enumerate(FALLBACK_CLIENTS):
        if idx > 0:
            print(f"[*] Mencoba jalur klien alternatif: {client_arg}...")

        ytdlp_cmd = [
            "yt-dlp",
            "-f", "bestaudio/best",
            "--no-playlist",
            "--no-warnings",
            "--extractor-args", f"youtube:player_client={client_arg}",
            "-o", "-",
            yt_url
        ]
        ytdlp_proc = subprocess.Popen(
            ytdlp_cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=False
        )
        mpv_proc = subprocess.Popen(
            [
                "mpv",
                "--no-video",
                "--term-osd-bar",
                "-"
            ],
            stdin=ytdlp_proc.stdout
        )
        if ytdlp_proc.stdout:
            ytdlp_proc.stdout.close()

        err_output = ""
        try:
            mpv_proc.wait()
            if ytdlp_proc.stderr:
                err_output = ytdlp_proc.stderr.read().decode("utf-8", errors="ignore")
            ytdlp_proc.wait()

            lower_err = err_output.lower()
            if any(k in lower_err for k in ["sign in to confirm", "not a bot", "bot", "login required", "captcha"]):
                bot_check_detected = True

            if ytdlp_proc.returncode == 0:
                return "ok"
        except KeyboardInterrupt:
            mpv_proc.terminate()
            if ytdlp_proc.poll() is None:
                ytdlp_proc.terminate()
            raise
        finally:
            if ytdlp_proc.poll() is None:
                ytdlp_proc.terminate()

    if bot_check_detected:
        return "bot_check"

    print("[!] Semua jalur klien gagal pada video ini, lanjut ke antrean berikutnya...")
    return "skip"

def play_audio_playlist(url, shuffle=False, auto_radio=True):
    sync_ytdlp_config()
    if not get_js_runtime():
        print("[!] Info: 'nodejs' belum terpasang. Jika muncul error YouTube, jalankan: pkg install nodejs -y")

    queue = []
    seen_ids = set()
    seen_titles = set()
    seed_vid_id = ""
    seed_label = ""
    seed_song_title = ""

    if is_spotify(url):
        tracks = parse_spotify_url(url)
        if not tracks:
            print("[!] Lagu tidak ditemukan. Pastikan link Spotify valid & publik.\n")
            return

        if len(tracks) == 1:
            print(f"[✓] Lagu ditemukan: '{tracks[0]}'")
            vid_id = search_yt_video_id(tracks[0])
            if not vid_id:
                print("[!] Gagal menemukan video YouTube untuk lagu tersebut.\n")
                return
            seed_vid_id = vid_id
            seed_label = tracks[0]
            seed_song_title = tracks[0].split(" - ", 1)[0].strip().lower() if " - " in tracks[0] else tracks[0].strip().lower()
            seen_ids.add(vid_id)
            queue.append((f"https://www.youtube.com/watch?v={vid_id}", tracks[0]))
            if auto_radio:
                print(f"[✓] Video ID ditemukan ({vid_id}) -> Mengambil antrean Auto-Radio...")
                radio_items = fetch_auto_radio_items(
                    vid_id,
                    query_label=tracks[0],
                    limit=12,
                    seen_ids=seen_ids,
                    seen_titles=seen_titles,
                    avoid_song_title=seed_song_title
                )
                print(f"[✓] Antrean Auto-Radio siap: +{len(radio_items)} lagu lanjutan (auto-refill aktif).")
                queue.extend(radio_items)
        else:
            print(f"[✓] Berhasil memuat {len(tracks)} lagu dari Spotify! Mengonversi ke antrean...")
            for query in tracks:
                vid_id = search_yt_video_id(query)
                if vid_id and vid_id not in seen_ids:
                    seen_ids.add(vid_id)
                    queue.append((f"https://www.youtube.com/watch?v={vid_id}", query))

    elif is_youtube(url):
        vid_id = extract_yt_video_id(url)
        if "list=" in url:
            print("[*] Terdeteksi Playlist YouTube / YT Music! Mengambil daftar lagu...")
            pl_ids = fetch_playlist_video_ids(url, limit=25)
            for pid in pl_ids:
                if pid not in seen_ids:
                    seen_ids.add(pid)
                    queue.append((f"https://www.youtube.com/watch?v={pid}", f"YT ({pid})"))
            if not queue and vid_id:
                seen_ids.add(vid_id)
                queue.append((f"https://www.youtube.com/watch?v={vid_id}", f"YT ({vid_id})"))
        elif vid_id:
            seed_vid_id = vid_id
            seed_label = f"YT ({vid_id})"
            seen_ids.add(vid_id)
            queue.append((f"https://www.youtube.com/watch?v={vid_id}", f"YT ({vid_id})"))
            if auto_radio:
                print("[*] Lagu tunggal terdeteksi -> Mengambil antrean Auto-Radio...")
                radio_items = fetch_auto_radio_items(
                    vid_id,
                    query_label="",
                    limit=12,
                    seen_ids=seen_ids,
                    seen_titles=seen_titles
                )
                print(f"[✓] Antrean Auto-Radio siap: +{len(radio_items)} lagu lanjutan (auto-refill aktif).")
                queue.extend(radio_items)
        else:
            queue.append((url, url))
    else:
        queue.append((url, url))

    if not queue:
        print("[!] Antrean kosong.\n")
        return

    if shuffle and len(queue) > 1:
        first_item = queue[0]
        rest_items = queue[1:]
        random.shuffle(rest_items)
        queue = [first_item] + rest_items

    print("\n--- KONTROL PLAYER DI TERMINAL ---")
    print(" [q] di mpv : Lanjut ke lagu berikutnya   |   [Ctrl+C] : Hentikan antrean\n")

    try:
        idx = 0
        while idx < len(queue):
            item_url, item_label = queue[idx]
            print(f"[{idx + 1}/{len(queue)}] ", end="")
            status = stream_single_yt_piped(item_url, label=item_label)
            if status == "bot_check":
                fresh_session_reset(auto_triggered=True)
                break

            idx += 1
            remaining = len(queue) - idx
            if auto_radio and remaining <= 2:
                refill_vid = extract_yt_video_id(item_url) or seed_vid_id
                refill_label = item_label if item_label and not item_label.startswith("Radio (") else seed_label
                if refill_vid:
                    print("\n[*] Mengisi otomatis antrean Auto-Radio berikutnya...")
                    more_items = fetch_auto_radio_items(
                        refill_vid,
                        query_label=refill_label,
                        limit=12,
                        seen_ids=seen_ids,
                        seen_titles=seen_titles,
                        avoid_song_title=seed_song_title
                    )
                    if more_items:
                        if shuffle:
                            random.shuffle(more_items)
                        queue.extend(more_items)
                        print(f"[✓] +{len(more_items)} lagu baru ditambahkan ke antrean!\n")
    except KeyboardInterrupt:
        print("\n[*] Pemutaran dihentikan.\n")
    except FileNotFoundError:
        print("[!] 'mpv' belum terpasang. Jalankan: pkg install mpv")

def extract_blogger_stream(url):
    try:
        res = requests.get(url, headers=HEADERS, timeout=10)
        text = res.text.replace('\\/', '/').replace('\\u003d', '=').replace('\\u0026', '&')
        matches = re.findall(r'https?://[^\s\'"\\]*googlevideo\.com/videoplayback[^\s\'"\\]*', text)
        if matches:
            return matches[0]
    except Exception:
        pass
    return None

def scan_anime_episodes(anime_url):
    print("\n[*] Menganalisis halaman anime & memindai daftar episode...")
    try:
        res = requests.get(anime_url, headers=HEADERS, timeout=10)
        soup = BeautifulSoup(res.text, 'html.parser')
        
        episodes = []
        seen_urls = set()

        links = soup.select('.episodelist ul li span a, .lister ul li a, .listeps ul li a, .episode_list a, .eplister ul li a')
        if not links:
            links = soup.find_all('a', href=True)

        for a in links:
            href = a.get('href', '')
            text = a.get_text(strip=True)
            text_lower = text.lower()
            
            if any(nav in text_lower for nav in ["next", "prev", "sebelumnya", "selanjutnya", "berikutnya", "batch", "lengkap", "pdf", "zip"]):
                continue

            if is_episode_url(href) and href not in seen_urls:
                if text and len(text) < 100:
                    seen_urls.add(href)
                    episodes.append({'title': text, 'url': href})

        if len(episodes) > 1:
            episodes.reverse()
        return episodes
    except Exception as e:
        print(f"[!] Gagal memindai episode: {e}")
        return []

def unpack_general_stream(html_text):
    direct_links = re.findall(r'https?://[^\s\'"]+\.(?:m3u8|mp4)[^\s\'"]*', html_text)
    if direct_links:
        return direct_links[0]

    js_patterns = [
        r'file\s*:\s*["\'](https?://[^"\'\s]+)["\']',
        r'src\s*:\s*["\'](https?://[^"\'\s]+)["\']',
        r'sources\s*:\s*\[\{\s*file\s*:\s*["\'](https?://[^"\'\s]+)["\']',
        r'source\s*src\s*=\s*["\'](https?://[^"\'\s]+)["\']'
    ]
    for p in js_patterns:
        found = re.findall(p, html_text, re.IGNORECASE)
        for link in found:
            if ".m3u8" in link or ".mp4" in link or "googlevideo" in link:
                return link
    return None

def resolve_otakudesu_ajax(page_url, data_content):
    if not data_content:
        return None
    try:
        raw_decoded = data_content
        try:
            missing_padding = len(data_content) % 4
            if missing_padding:
                data_content += '=' * (4 - missing_padding)
            raw_decoded = base64.b64decode(data_content).decode('utf-8', errors='ignore')
            raw_decoded = raw_decoded.replace('\\/', '/')
        except Exception:
            pass

        if raw_decoded.startswith('http'):
            return raw_decoded

        payload = {}
        if raw_decoded.startswith('{'):
            payload = json.loads(raw_decoded)
        else:
            for pair in raw_decoded.split('&'):
                if '=' in pair:
                    k, v = pair.split('=', 1)
                    payload[k] = unquote(v)

        if not payload:
            return None

        parsed_base = urlparse(page_url)
        ajax_url = f"{parsed_base.scheme}://{parsed_base.netloc}/wp-admin/admin-ajax.php"

        ajax_headers = HEADERS.copy()
        ajax_headers.update({
            "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
            "X-Requested-With": "XMLHttpRequest",
            "Referer": page_url,
            "Origin": f"{parsed_base.scheme}://{parsed_base.netloc}"
        })

        resp = requests.post(ajax_url, data=payload, headers=ajax_headers, timeout=10)
        resp_text = resp.text.replace('\\/', '/')

        iframe_match = re.search(r'src=["\'](https?://[^"\'\s]+)["\']', resp_text)
        if iframe_match:
            return iframe_match.group(1)

        b64_matches = re.findall(r'aHR0c[A-Za-z0-9+/=]+', resp_text)
        for b_str in b64_matches:
            missing = len(b_str) % 4
            if missing:
                b_str += '=' * (4 - missing)
            try:
                dec_resp = base64.b64decode(b_str).decode('utf-8', errors='ignore')
                m = re.search(r'https?://[^\s\'"<>\\]+', dec_resp)
                if m:
                    return m.group(0).replace('\\/', '/')
            except Exception:
                continue

    except Exception:
        pass
    return None

def extract_via_ytdlp(url):
    try:
        cmd = ["yt-dlp", "-g", "--no-warnings", url]
        res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=12)
        if res.returncode == 0 and res.stdout.strip():
            return res.stdout.strip().split('\n')[0]
    except Exception:
        pass
    return None

def extract_video_link(page_url):
    print("[*] Menganalisis player video & mirror server Otakudesu...")
    try:
        res = requests.get(page_url, headers=HEADERS, timeout=10)
        soup = BeautifulSoup(res.text, 'html.parser')

        mirrors = []
        seen_urls = set()

        elements = soup.select('[data-content]')
        for el in elements:
            data_content = el.get('data-content', '')
            name = el.get_text(strip=True)

            if not name or 'episode' in name.lower() or name.lower() in ["next", "prev", "home"]:
                continue

            if data_content:
                target_url = resolve_otakudesu_ajax(page_url, data_content)
                if target_url and target_url not in seen_urls:
                    seen_urls.add(target_url)

                    res_prefix = ""
                    parent_ul = el.find_parent('ul')
                    if parent_ul and parent_ul.get('class'):
                        classes = [c.upper() for c in parent_ul.get('class') if 'm' in c.lower()]
                        if classes:
                            res_prefix = f"[{classes[0]}] "

                    label = f"{res_prefix}{name}"
                    
                    if any(fav in name.lower() or fav in target_url.lower() for fav in ['ondesuhd', 'desustream', 'odstream']):
                        mirrors.insert(0, {'name': label, 'url': target_url})
                    else:
                        mirrors.append({'name': label, 'url': target_url})

        for iframe in soup.find_all('iframe'):
            src = iframe.get('src') or iframe.get('data-src') or ''
            if src.startswith('//'):
                src = 'https:' + src
            if src.startswith('http') and src not in seen_urls:
                if not any(ign in src.lower() for ign in ['facebook.com', 'discord.com', 'disqus.com']):
                    seen_urls.add(src)
                    domain = urlparse(src).netloc
                    mirrors.append({'name': f"Default Player ({domain})", 'url': src})

        if mirrors:
            print(f"\n[✓] Ditemukan {len(mirrors)} Mirror Server Player:")
            for idx, m in enumerate(mirrors, 1):
                print(f"  {idx}. {m['name']}")

            target_mirror = mirrors[0]['url']
            if len(mirrors) > 1:
                try:
                    m_choice = input(f"\nPilih Player [1-{len(mirrors)}] (default 1): ").strip() or "1"
                    selected_m = int(m_choice) - 1
                    if 0 <= selected_m < len(mirrors):
                        target_mirror = mirrors[selected_m]['url']
                except Exception:
                    pass

            print(f"\n[*] Menguraikan stream dari player: {target_mirror[:60]}...")

            if 'blogger.com' in target_mirror:
                print("[*] Membedah stream googlevideo (.mp4) dari Blogger...")
                b_direct = extract_blogger_stream(target_mirror)
                if b_direct:
                    print(f"[✓] Direct Stream Google Video berhasil diekstrak!")
                    return b_direct, target_mirror

            try:
                m_headers = HEADERS.copy()
                m_headers["Referer"] = page_url
                m_res = requests.get(target_mirror, headers=m_headers, timeout=10)

                if 'blogger.com' in m_res.text:
                    b_match = re.search(r'src=["\'](https?://www\.blogger\.com/[^"\'\s]+)["\']', m_res.text)
                    if b_match:
                        b_direct = extract_blogger_stream(b_match.group(1))
                        if b_direct:
                            print(f"[✓] Direct Stream Google Video berhasil diekstrak!")
                            return b_direct, target_mirror

                unpacked = unpack_general_stream(m_res.text)
                if unpacked:
                    print(f"[✓] Direct Stream (.m3u8/.mp4) berhasil diekstrak!")
                    return unpacked, target_mirror
            except Exception:
                pass

            ytdlp_url = extract_via_ytdlp(target_mirror)
            if ytdlp_url:
                print(f"[✓] Direct Stream berhasil diekstrak via yt-dlp!")
                return ytdlp_url, target_mirror

            return target_mirror, page_url

    except Exception as e:
        print(f"[!] Gagal ekstraksi web: {e}")

    return None, page_url

def get_youtube_direct_stream(url, mode="1"):
    sync_ytdlp_config()
    if mode == "2":
        print("[*] Mengambil format single-stream 360p (Audio + Video)...")
        cmd = ["yt-dlp", "-g", "-f", "18", url]
        try:
            res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=True)
            return res.stdout.strip().split('\n')[0]
        except Exception:
            return url
    return url

def stream_media(url, yt_mode="1"):
    target_url = url
    
    if not is_youtube(url) and not url.endswith(('.mp4', '.m3u8', '.mkv')):
        if is_episode_url(url):
            print("[*] Terdeteksi halaman episode langsung.")
            target_url = url
        else:
            episodes = scan_anime_episodes(url)
            if episodes:
                print(f"\n[✓] Ditemukan {len(episodes)} Episode:")
                for idx, ep in enumerate(episodes, 1):
                    print(f"  {idx}. {ep['title']}")
                
                try:
                    ep_choice = input(f"\nPilih Episode [1-{len(episodes)}] (atau 'q' batal): ").strip()
                    if ep_choice.lower() in ['q', 'exit']:
                        return
                    selected_idx = int(ep_choice) - 1
                    if 0 <= selected_idx < len(episodes):
                        target_url = episodes[selected_idx]['url']
                        print(f"\n[+] Memilih: {episodes[selected_idx]['title']}")
                    else:
                        print("[!] Pilihan tidak valid.")
                        return
                except ValueError:
                    print("[!] Input harus angka.")
                    return

    referer = target_url

    if is_youtube(target_url):
        target_url = get_youtube_direct_stream(target_url, yt_mode)
        play_url = target_url
    elif not target_url.endswith(('.mp4', '.m3u8', '.mkv')):
        extracted, referer = extract_video_link(target_url)
        if not extracted:
            print("\n[!] Gagal menemukan stream video murni (.m3u8 / .mp4) dari web ini.\n")
            return
        
        if extracted.endswith(('.mp4', '.m3u8')) or 'googlevideo.com' in extracted:
            play_url = extracted
        else:
            print("[*] Menjalankan Local Relay Streamer...")
            play_url = start_local_proxy(extracted, referer)
    else:
        play_url = target_url

    print(f"\n[+] Membuka Video Player HP: {play_url}\n")
    
    cmd = ["am", "start", "-a", "android.intent.action.VIEW", "-d", play_url, "-t", "video/*"]
    try:
        subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        print("[✓] Pemutar Video berhasil dibuka!\n")
    except Exception as e:
        print(f"[!] Gagal membuka player: {e}")

def main():
    setup_google_session(force=False)

    while True:
        os.system('clear' if os.name == 'posix' else 'cls')
        cfg = load_session_config() or {}
        has_cookies = cfg.get("mode") == "google_cookies" and os.path.exists(COOKIES_FILE) and os.path.getsize(COOKIES_FILE) > 0
        status_sesi = "Aktif (Google Cookies)" if has_cookies else "Aktif (Android/TV)"
        js_status = get_js_runtime() or "Tidak Ada (Install nodejs!)"

        print("==================================================")
        print("     SILENT-STREAM (ONE-TIME SESSION v37)         ")
        print("==================================================")
        print(f" Status Sesi : {status_sesi}")
        print(f" JS Runtime  : {js_status}")
        print("--------------------------------------------------")
        print(" 1. Stream Video (Otakudesu / Episode / YT)")
        print(" 2. Stream Audio & Auto-Radio (YT Music / Spotify)")
        print(" 3. Tempel / Edit File cookies.txt (Editor No-Wrap)")
        print(" 4. Pengaturan Sesi, Tes YouTube & Update yt-dlp")
        print(" 0. Keluar")
        
        try:
            choice = input("\nPilihan [1/2/3/4/0]: ").strip()
        except KeyboardInterrupt:
            print("\n")
            break

        if choice in ["0", "exit", "q"]:
            break

        elif choice == "1":
            print("\n--- OPSI YOUTUBE ---")
            print("1. Kualitas HD (Disarankan pakai MPV / VLC App di HP)")
            print("2. Single Stream 360p (Cocok untuk semua player HP)")
            yt_mode = input("Pilih Opsi [1-2] (default 1): ").strip() or "1"
            
            while True:
                print("\n--------------------------------------------------")
                try:
                    url = input("Tempel Link (atau ketik 'q' untuk ke Menu Utama): ").strip()
                except KeyboardInterrupt:
                    print()
                    break
                if url.lower() in ["q", "exit", "menu"]:
                    break
                if url:
                    stream_media(url, yt_mode=yt_mode)

        elif choice == "2":
            print("\n--- MODE STREAM AUDIO & AUTO-RADIO ---")
            try:
                radio_ans = input("Aktifkan Auto-Radio (lanjut lagu otomatis jika link tunggal)? [Y/n]: ").strip().lower()
                is_radio = (radio_ans != 'n')

                shuffle_ans = input("Aktifkan mode Shuffle / Acak? [y/N]: ").strip().lower()
                is_shuffle = (shuffle_ans == 'y')
            except KeyboardInterrupt:
                print()
                continue

            while True:
                print("\n--------------------------------------------------")
                try:
                    url = input("Tempel Link Lagu/Playlist YT Music atau Spotify ('q' kembali): ").strip()
                except KeyboardInterrupt:
                    print()
                    break
                if url.lower() in ["q", "exit", "menu"]:
                    break
                if url:
                    play_audio_playlist(url, shuffle=is_shuffle, auto_radio=is_radio)

        elif choice == "3":
            edit_cookies_directly()

        elif choice == "4":
            print("\n--- PENGATURAN SESI & MAINTENANCE ---")
            print("1. Tes Koneksi YouTube (Cek apakah konfigurasi valid)")
            print("2. Reset ke Mode Tanpa Cookies (Android/TV)")
            print("3. Ganti / Atur Ulang Mode Sesi")
            print("4. Update yt-dlp Nightly")
            print("5. Pembersihan Total / Mulai Ulang Sesi dari Awal")
            try:
                sub = input("Pilihan [1/2/3/4/5]: ").strip()
            except KeyboardInterrupt:
                print()
                continue
            if sub == "1":
                test_youtube_connection()
            elif sub == "2":
                save_session_config("guest_no_cookies", "Guest (Android/TV)")
                print("\n[✓] Beralih ke Mode Tanpa Cookies (Android/TV)!")
                input("Tekan Enter untuk kembali...")
            elif sub == "3":
                setup_google_session(force=True)
            elif sub == "4":
                update_ytdlp_engine()
            elif sub == "5":
                fresh_session_reset(auto_triggered=False)

if __name__ == "__main__":
    main()
