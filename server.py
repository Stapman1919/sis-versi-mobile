"""
Server lokal (Termux) untuk laporan Stock Opname — tanpa Supabase.
- Menyajikan index.html
- GET /report?storeId=...&dateSo=dd-MM-yyyy  -> meneruskan ke server pusat Alfastore

Jalankan:
  ALFA_API_KEY="isi_api_key" python server.py
Opsional:
  ALFA_INSECURE=1  (lewati verifikasi SSL, seperti aplikasi Android; pakai hanya jika perlu)
  PORT=8080
"""
import http.server, urllib.request, urllib.error, urllib.parse, json, os, ssl, sys, re
from concurrent.futures import ThreadPoolExecutor

BASE_DIR = "https://app.alfastore.co.id/prd/api/rpt/laporan_so/"
# Hanya laporan yang dikenal (ditemukan di aplikasi Android). Nama lain ditolak.
LAPORAN = [
    "prosentase_so",
    "csel_all_so_per_rak",
    "csel_last_so_per_subdept",
    "csel_all_so_all_per_subdept",
    "csel_last_so_all_per_subdept",
    "csel_all_so_absolute_desc",
    "csel_last_so_absolute_desc",
    "csel_all_so_limit_absolute_desc",
    "csel_last_so_limit_absolute_desc",
    "csel_all_so_all_index_subdept_plu",
    "csel_last_so_all_index_subdept_plu",
    "csel_all_so_limit_index_subdept_plu",
    "csel_last_so_limit_index_subdept_plu",
]
API_KEY = os.environ.get("ALFA_API_KEY", "")
# Menu Store Report (dari APK Store_Report): laporan rpt/laporan/<nama>?storeId=...
SIS_BASE = os.environ.get("SIS_BASE", "https://app.alfastore.co.id/prd/api/")
TOKO_LAPORAN = [
    "daily_report_online", "detail_sarana_promosi", "laporan_barang_hilang_per_item",
    "laporan_perform_per_rak_detail", "laporan_perform_per_rak_total", "laporan_plu_tak_main_toko",
    "new_setoran_kasir", "penjualan_per_kasir", "rekap_kerja_sama_tenant", "rekap_sarana_promosi",
    "rep_gabungan_23_24", "report_pps", "rpt_100_flop_item", "rpt_overstock", "rpt_plu_discontinue",
    "setoran_per_kasir_detail_EDC", "setoran_per_kasir_detail_NC_KIOSK", "setoran_per_kasir_detail_dompetku",
    "setoran_per_kasir_detail_feebase", "setoran_per_kasir_detail_kartu", "setoran_per_kasir_detail_non_commerce",
    "setoran_per_kasir_detail_tipe_kartu", "setoran_per_kasir_detail_voucher",
]
# Route di server  ->  path upstream (relatif terhadap SIS_BASE)
TOKO_MAP = {f"laporan/{n}": f"rpt/laporan/{n}" for n in TOKO_LAPORAN}
TOKO_MAP.update({
    "daily/perform": "jasper-rpt/laporan/daily_performance/download_report",
    "master/tags": "sis/master/tags",
    "master/cls_prod": "sis/laporan/filter_report/cls_prod",
    "master/tag": "sis/laporan/filter_report/tag",
    "master/rak": "sis/laporan/planogram_names/get_rak",
})
# Endpoint Planogram (dari APK Product Info Cloud). Base URL dan nama parameter
# rak perlu dicek; bisa diubah lewat environment variable.
# Beberapa kemungkinan base URL. Dicoba berurutan; yang tidak 404 dipakai.
PLANO_BASES = [b.strip() for b in os.environ.get("PLANO_BASES", "").split(",") if b.strip()] or [
    "https://app.alfastore.co.id/prd/api/mob",
    "https://app.alfastore.co.id/prd",
    "https://app.alfastore.co.id/prd/api",
]
PLANO_RAK_PARAM = os.environ.get("PLANO_RAK_PARAM", "rack")
PORT = int(os.environ.get("PORT", "8080"))
CTX = ssl._create_unverified_context() if os.environ.get("ALFA_INSECURE") == "1" else None

if not API_KEY:
    print("PERINGATAN: ALFA_API_KEY belum diisi.")

class Handler(http.server.SimpleHTTPRequestHandler):
    def do_GET(self):
        url = urllib.parse.urlsplit(self.path)
        if url.path == "/onhand":
            return self._onhand(url.query)
        if url.path == "/produk":
            return self._produk(url.query)
        if url.path == "/status":
            return self._status(url.query)
        if url.path.startswith("/toko/"):
            return self._toko(url.path[len("/toko/"):], url.query)
        if url.path == "/planogram/racks":
            return self._planogram_racks(url.query)
        if url.path == "/planogram/rak":
            return self._planogram_rak(url.query)
        if url.path != "/report":
            return super().do_GET()          # selain /report: sajikan file (index.html)

        q = urllib.parse.parse_qs(url.query)
        store = q.get("storeId", [""])[0]
        date = q.get("dateSo", [""])[0]
        laporan = q.get("laporan", ["prosentase_so"])[0]
        if not store or not date:
            return self._send(400, {"message": "storeId dan dateSo wajib diisi"})
        if laporan not in LAPORAN:
            return self._send(400, {"message": f"Laporan '{laporan}' tidak dikenal"})

        upstream = BASE_DIR + laporan + "?" + urllib.parse.urlencode({"storeId": store, "dateSo": date})
        headers = {
            "Accept": "application/json",
            "App-Name": "SO-PDA",
            "Api-Key": API_KEY,
            "Version-App": "-Pro",
            "Store-Id": store,
            "Shard-Id": "",
        }
        req = urllib.request.Request(upstream, headers=headers, method="GET")
        try:
            with urllib.request.urlopen(req, timeout=60, context=CTX) as r:
                status, data = r.status, r.read()
        except urllib.error.HTTPError as e:
            status, data = e.code, e.read()
        except Exception as e:
            status, data = 502, json.dumps({"message": f"Gagal menghubungi Alfastore: {e}"}).encode()

        print(f"[report] {laporan} {store} {date} -> HTTP {status}", file=sys.stderr)
        self._send(status, data, raw=True)

    def _onhand(self, query):
        q = urllib.parse.parse_qs(query)
        store = q.get("storeId", [""])[0]
        plus = [p for p in q.get("plu", [""])[0].split(",") if p.strip()]
        if not store or not plus:
            return self._send(400, {"message": "storeId dan plu wajib diisi"})

        def fetch_one(plu):
            u = ("https://app.alfastore.co.id/to/api/cex/get_product_detail/?"
                 + urllib.parse.urlencode({"storeId": store, "plu": plu}))
            hdr = {"Accept": "application/json", "App-Name": "CheckExpired",
                   "Api-Key": API_KEY, "Version-App": "-Pro", "Store-Id": store}
            try:
                with urllib.request.urlopen(urllib.request.Request(u, headers=hdr), timeout=30, context=CTX) as r:
                    data = json.loads(r.read().decode("utf-8", "replace"))
                row = data[0] if isinstance(data, list) and data else None
                return plu, (row.get("onhand") if row else None)
            except Exception:
                return plu, None

        with ThreadPoolExecutor(max_workers=8) as ex:
            result = dict(ex.map(fetch_one, plus))
        print(f"[onhand] {store} {len(plus)} PLU -> terisi {sum(v is not None for v in result.values())}", file=sys.stderr)
        self._send(200, result)

    def _produk(self, query):
        q = urllib.parse.parse_qs(query)
        store = q.get("storeId", [""])[0]
        plus = [p for p in q.get("plu", [""])[0].split(",") if p.strip()]
        if not store or not plus:
            return self._send(400, {"message": "storeId dan plu wajib diisi"})

        def fetch_one(plu):
            u = ("https://app.alfastore.co.id/to/api/cex/get_product_detail/?"
                 + urllib.parse.urlencode({"storeId": store, "plu": plu}))
            hdr = {"Accept": "application/json", "App-Name": "CheckExpired",
                   "Api-Key": API_KEY, "Version-App": "-Pro", "Store-Id": store}
            try:
                with urllib.request.urlopen(urllib.request.Request(u, headers=hdr), timeout=30, context=CTX) as r:
                    data = json.loads(r.read().decode("utf-8", "replace"))
                row = data[0] if isinstance(data, list) and data else None
                return plu, row
            except Exception:
                return plu, None

        with ThreadPoolExecutor(max_workers=8) as ex:
            result = dict(ex.map(fetch_one, plus))
        print(f"[produk] {store} {len(plus)} PLU -> terisi {sum(v is not None for v in result.values())}", file=sys.stderr)
        self._send(200, result)

    def _status(self, query):
        q = urllib.parse.parse_qs(query)
        store = q.get("storeId", [""])[0]
        if not store:
            return self._send(400, {"message": "storeId wajib diisi"})
        u = ("https://app.alfastore.co.id/prd/api/sis/master/status_toko/?"
             + urllib.parse.urlencode({"storeId": store}))
        hdr = {"Accept": "application/json", "App-Name": "SO-PDA",
               "Api-Key": API_KEY, "Version-App": "-Pro", "Store-Id": store, "Shard-Id": ""}
        try:
            with urllib.request.urlopen(urllib.request.Request(u, headers=hdr), timeout=30, context=CTX) as r:
                status, data = r.status, r.read()
        except urllib.error.HTTPError as e:
            status, data = e.code, e.read()
        except Exception as e:
            status, data = 502, json.dumps({"message": f"Gagal menghubungi Alfastore: {e}"}).encode()
        print(f"[status] {store} -> HTTP {status}", file=sys.stderr)
        self._send(status, data, raw=True)

    def _plano_fetch(self, path, params, store):
        """Coba setiap base URL. Kembalikan (status, data, url) dari base pertama yang tidak 404."""
        hdr = {"Accept": "application/json", "App-Name": "ProductInfo",
               "Api-Key": API_KEY, "Version-App": "-Pro", "Store-Id": store}
        query = urllib.parse.urlencode(params)
        status, data, url = 404, json.dumps({"message": "Tidak ada base URL yang cocok"}).encode(), ""
        for base in PLANO_BASES:
            u = f"{base}{path}?{query}"
            try:
                with urllib.request.urlopen(urllib.request.Request(u, headers=hdr), timeout=60, context=CTX) as r:
                    status, data = r.status, r.read()
            except urllib.error.HTTPError as e:
                status, data = e.code, e.read()
            except Exception as e:
                status, data = 502, json.dumps({"message": f"Gagal menghubungi Alfastore: {e}"}).encode()
            url = u
            print(f"[planogram] {u} -> HTTP {status}", file=sys.stderr)
            if status != 404:
                break
        return status, data, url

    def _plano_proxy(self, path, params, store):
        status, data, _ = self._plano_fetch(path, params, store)
        self._send(status, data, raw=True)

    def _planogram_racks(self, query):
        q = urllib.parse.parse_qs(query)
        store = q.get("storeId", [""])[0]
        tipe = q.get("tipe", ["Reguler"])[0]
        if not store:
            return self._send(400, {"message": "storeId wajib diisi"})
        if tipe not in ("Reguler", "NonReguler"):
            return self._send(400, {"message": "tipe harus Reguler atau NonReguler"})
        return self._plano_proxy(f"/tablet/productinfo/GetRack/{tipe}/", {"storeId": store}, store)

    def _planogram_rak(self, query):
        q = urllib.parse.parse_qs(query)
        store = q.get("storeId", [""])[0]
        rak = q.get("rak", [""])[0]
        if not store or not rak:
            return self._send(400, {"message": "storeId dan rak wajib diisi"})
        # Nama parameter rak belum pasti. Coba beberapa nama; pakai yang mengembalikan data.
        names = [PLANO_RAK_PARAM] + [n for n in ("rak", "rack", "kode_rak", "kodeRak", "norak", "no_rak") if n != PLANO_RAK_PARAM]
        last = None
        for name in names:
            status, data, url = self._plano_fetch("/tablet/productinfo/CheckPerRack/",
                                                  {"storeId": store, name: rak}, store)
            last = (status, data)
            if status == 200:
                try:
                    j = json.loads(data.decode("utf-8", "replace"))
                    rows = j if isinstance(j, list) else (j.get("data") if isinstance(j, dict) else None)
                    if rows:
                        print(f"[planogram] parameter rak = '{name}' berhasil", file=sys.stderr)
                        return self._send(200, data, raw=True)
                except Exception:
                    pass
        print(f"[planogram] tidak ada data untuk rak {rak} pada parameter {names}", file=sys.stderr)
        status, data = last
        self._send(status, data, raw=True)

    def _toko(self, key, query):
        q = urllib.parse.parse_qs(query)
        store = q.get("storeId", [""])[0]
        if not store:
            return self._send(400, {"message": "storeId wajib diisi"})
        upstream = TOKO_MAP.get(key)
        if not upstream:
            return self._send(404, {"message": f"Menu '{key}' tidak dikenal"})
        if key == "daily/perform":
            return self._daily_perform(q, store)
        params = {"storeId": store}
        for k, vals in q.items():
            if k != "storeId" and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", k):
                params[k] = vals[0]
        hdr = {"Accept": "application/json", "App-Name": "SO-PDA",
               "Api-Key": API_KEY, "Version-App": "-Pro", "Store-Id": store, "Shard-Id": ""}
        u = SIS_BASE + upstream + "?" + urllib.parse.urlencode(params)
        try:
            with urllib.request.urlopen(urllib.request.Request(u, headers=hdr), timeout=60, context=CTX) as r:
                status, data = r.status, r.read()
        except urllib.error.HTTPError as e:
            status, data = e.code, e.read()
        except Exception as e:
            status, data = 502, json.dumps({"message": f"Gagal menghubungi Alfastore: {e}"}).encode()
        print(f"[toko] {key} {store} -> HTTP {status}", file=sys.stderr)
        self._send(status, data, raw=True)

    def _daily_perform(self, q, store):
        """Daily Perform: laporan PDF dari jasper-rpt. Butuh userId, periode dd-mm-yyyy, App-Name STR-PDA."""
        from datetime import date
        user_id = q.get("userId", [""])[0].strip()
        dari = q.get("dari", [""])[0]
        sampai = q.get("sampai", [""])[0]
        if not dari or not sampai:
            return self._send(400, {"message": "dari dan sampai wajib diisi (YYYY-MM-DD)"})
        try:
            d1, d2 = date.fromisoformat(dari), date.fromisoformat(sampai)
        except ValueError:
            return self._send(400, {"message": "format tanggal harus YYYY-MM-DD"})
        params = {"storeId": store,
                  "periode1": d1.strftime("%d-%m-%Y"), "periode2": d2.strftime("%d-%m-%Y")}
        if user_id:
            params["userId"] = user_id   # opsional: dicoba tanpa dulu
        hdr = {"Accept": "application/pdf", "App-Name": "STR-PDA", "Api-Key": API_KEY}
        u = SIS_BASE + TOKO_MAP["daily/perform"] + "?" + urllib.parse.urlencode(params)
        try:
            with urllib.request.urlopen(urllib.request.Request(u, headers=hdr), timeout=90, context=CTX) as r:
                status, data = r.status, r.read()
        except urllib.error.HTTPError as e:
            status, data = e.code, e.read()
        except Exception as e:
            status, data = 502, json.dumps({"message": f"Gagal menghubungi Alfastore: {e}"}).encode()
        is_pdf = data[:4] == b"%PDF"
        print(f"[daily] {store} {params['periode1']}..{params['periode2']} -> HTTP {status}, "
              f"{'PDF' if is_pdf else 'bukan PDF'}, {len(data)} byte", file=sys.stderr)
        if status == 200 and is_pdf:
            self.send_response(200)
            self.send_header("Content-Type", "application/pdf")
            self.send_header("Content-Disposition", f'inline; filename="Daily_Perform_{store}_{dari}_{sampai}.pdf"')
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        if status == 200 and not is_pdf:
            status = 502
            data = json.dumps({"message": "Respons dari Alfastore bukan PDF"}).encode()
        self._send(status, data, raw=True)

    def _send(self, status, payload, raw=False):
        data = payload if raw else json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

if __name__ == "__main__":
    print(f"Buka http://localhost:{PORT} di browser")
    http.server.ThreadingHTTPServer((os.environ.get("HOST", "127.0.0.1"), PORT), Handler).serve_forever()
