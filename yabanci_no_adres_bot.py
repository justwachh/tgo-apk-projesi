from __future__ import annotations

import argparse
import base64
import json
import math
import random
import re
import secrets
import sys
import time
import unicodedata
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

try:
    from curl_cffi import requests as http_lib
    USE_CURL_CFFI = True
except ImportError:
    import requests as http_lib
    USE_CURL_CFFI = False

TGO_WEB_BASE = "https://tgoyemek.com"
TGO_SANTRAL_BASE = "https://api.tgoapis.com/web-user-apimemberaddress-santral"
TGO_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0.0.0 Safari/537.36"
)

DEFAULT_ADDRESS: Dict[str, Any] = {
    "firstName": "Ali",
    "lastName": "Kaya",
    "city": "İstanbul",
    "district": "Kadıköy",
    "neighborhood": "Caferağa",
    "street": "Moda Cad.",
    "building": "12",
    "floor": "3",
    "apartment": "7",
    "type": "Ev",
    "description": "Zil 7",
    "latitude": 40.987654,
    "longitude": 29.028123,
}


def sanitize_text(val: Any) -> str:
    s = unicodedata.normalize("NFC", str(val or ""))
    s = re.sub(r"[\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff\u00ad]", "", s)
    s = re.sub(r"[\u00a0\u1680\u2000-\u200a\u202f\u205f\u3000]", " ", s)
    s = re.sub(r"[\r\n\t]+", " ", s)
    s = re.sub(r"[\x00-\x1f\x7f-\x9f]", "", s)
    return re.sub(r" {2,}", " ", s).strip()


def sanitize_person_name(val: Any) -> str:
    s = unicodedata.normalize("NFKC", sanitize_text(val))
    s = re.sub(r"[^A-Za-zÇĞİÖŞÜçğıöşü ]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()[:29]


def inject_ascii_space(val: str, enabled: bool) -> str:
    cleaned = sanitize_text(val)
    if not cleaned or not enabled:
        return cleaned
    spaces = [i for i, ch in enumerate(cleaned) if ch == " "]
    modes = ["prefix", "suffix", "inner"] if spaces else ["prefix", "suffix"]
    mode = random.choice(modes)
    if mode == "prefix":
        return " " + cleaned
    if mode == "suffix":
        return cleaned + " "
    pick = random.choice(spaces)
    return cleaned[: pick + 1] + " " + cleaned[pick + 1 :]


def jitter_coords(lat: float, lng: float, radius_m: float = 5.0, enabled: bool = True) -> Tuple[float, float]:
    if not enabled or radius_m <= 0:
        return lat, lng
    m_lat = 111320.0
    m_lng = 111320.0 * max(0.1, math.cos(math.radians(lat)))
    angle = random.uniform(0.0, 2.0 * math.pi)
    dist = math.sqrt(random.random()) * radius_m
    return lat + (dist * math.cos(angle)) / m_lat, lng + (dist * math.sin(angle)) / m_lng


def normalize_country_code(val: str) -> str:
    cc = re.sub(r"[^0-9+]", "", str(val or "+44"))
    if not cc:
        return "+44"
    if not cc.startswith("+"):
        cc = "+" + cc.lstrip("0")
    return cc or "+44"


def normalize_phone_digits(phone: str, country_code: str) -> str:
    digits = re.sub(r"\D", "", str(phone or ""))
    cc_digits = normalize_country_code(country_code).lstrip("+")
    if cc_digits and digits.startswith("00" + cc_digits):
        digits = digits[2 + len(cc_digits) :]
    elif cc_digits and digits.startswith(cc_digits) and len(digits) >= 11:
        digits = digits[len(cc_digits) :]
    digits = digits.lstrip("0")
    if len(digits) < 6 or len(digits) > 15:
        raise ValueError("Geçerli bir telefon numarası giriniz (ülke kodu hariç 6-15 rakam).")
    return digits


def _norm_loc(name: str) -> str:
    s = str(name or "").replace("İ", "i").replace("I", "ı").lower()
    tr = str.maketrans("çğıöşü", "cgiosu")
    return re.sub(r"[^a-z0-9]", "", s.translate(tr))


def _strip_suffix(norm: str) -> str:
    return re.sub(r"(mahallesi|mahalle|mah|ilcesi|ilce|belediyesi|merkez|koyu|koy)$", "", norm)


def _levenshtein(a: str, b: str) -> int:
    if a == b:
        return 0
    if not a:
        return len(b)
    if not b:
        return len(a)
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(cur[j - 1] + 1, prev[j] + 1, prev[j - 1] + (0 if ca == cb else 1)))
        prev = cur
    return prev[-1]


def find_location(items: List[Dict[str, Any]], target_name: str) -> Optional[Dict[str, Any]]:
    raw_main = str(target_name or "").split("(")[0].strip()
    t_full = _norm_loc(target_name)
    t_core = _strip_suffix(_norm_loc(raw_main))
    best: Optional[Dict[str, Any]] = None
    best_dist = 9999
    for item in items:
        cand = str(item.get("name") or "")
        c_full = _norm_loc(cand)
        c_core = _strip_suffix(_norm_loc(cand.split("(")[0].strip()))
        if c_full == t_full or (t_core and c_core == t_core):
            return item
        if len(t_core) >= 4 and len(c_core) >= 4 and (c_core in t_core or t_core in c_core):
            d = abs(len(c_core) - len(t_core))
            if d < best_dist:
                best_dist = d
                best = item
            continue
        d = _levenshtein(c_core or c_full, t_core or t_full)
        if d < best_dist and d <= max(2, int(len(t_core or t_full) * 0.3)):
            best_dist = d
            best = item
    return best


def decode_jwt_payload(tok: str) -> Dict[str, Any]:
    clean = re.sub(r"^bearer\s+", "", str(tok or "").strip(), flags=re.IGNORECASE).strip()
    parts = clean.split(".")
    if len(parts) < 2:
        return {}
    b64 = parts[1].replace("-", "+").replace("_", "/")
    b64 += "=" * ((4 - len(b64) % 4) % 4)
    try:
        return json.loads(base64.b64decode(b64).decode("utf-8", errors="ignore"))
    except Exception:
        return {}


def extract_error(parsed: Any, fallback: str) -> str:
    if isinstance(parsed, list) and parsed:
        first = parsed[0]
        if isinstance(first, dict):
            return str(first.get("errorMessage") or first.get("message") or fallback)
        return str(first)
    if isinstance(parsed, dict):
        return str(parsed.get("errorMessage") or parsed.get("message") or parsed.get("error") or fallback)
    return fallback


class ForeignPhoneAddressBot:
    def __init__(self, timeout: int = 20) -> None:
        self.timeout = timeout
        self.session = http_lib.Session(impersonate="chrome124") if USE_CURL_CFFI else http_lib.Session()
        self.token: str = ""

    def set_token(self, token: str) -> Dict[str, Any]:
        clean = re.sub(r"^bearer\s+", "", str(token or "").strip(), flags=re.IGNORECASE).strip()
        claims = decode_jwt_payload(clean)
        exp = int(claims.get("exp") or 0)
        if exp and time.time() >= exp:
            raise RuntimeError("Verilen token süresi dolmuş görünüyor.")
        self.token = clean
        return claims

    def _api_headers(self) -> Dict[str, str]:
        if not self.token:
            raise RuntimeError("Önce giriş yapın veya token verin.")
        return {
            "Authorization": f"Bearer {self.token}",
            "Content-Type": "application/json",
            "Accept": "application/json, text/plain, */*",
            "Origin": TGO_WEB_BASE,
            "Referer": f"{TGO_WEB_BASE}/",
            "User-Agent": TGO_USER_AGENT,
        }

    def login(self, email: str, password: str, otp_code: str = "") -> Dict[str, Any]:
        clean_email = sanitize_text(email).replace("İ", "i").lower()
        self.session.get(
            f"{TGO_WEB_BASE}/giris",
            headers={"User-Agent": TGO_USER_AGENT, "Accept": "text/html,application/xhtml+xml"},
            timeout=self.timeout,
        )
        r_csrf = self.session.get(
            f"{TGO_WEB_BASE}/api/auth/csrf",
            headers={"User-Agent": TGO_USER_AGENT, "Accept": "application/json", "Referer": f"{TGO_WEB_BASE}/giris"},
            timeout=self.timeout,
        )
        csrf_token = ""
        try:
            csrf_token = (r_csrf.json() or {}).get("csrfToken", "")
        except Exception:
            pass
        if csrf_token:
            self.session.cookies.set("tgo-csrf-token", csrf_token, domain="tgoyemek.com")

        body: Dict[str, Any] = {"username": clean_email, "password": password, "csrfToken": csrf_token}
        if otp_code:
            body["otpCode"] = re.sub(r"\D", "", otp_code)

        r_login = self.session.post(
            f"{TGO_WEB_BASE}/api/auth/login",
            headers={
                "User-Agent": TGO_USER_AGENT,
                "Content-Type": "text/plain;charset=UTF-8",
                "Accept": "*/*",
                "Origin": TGO_WEB_BASE,
                "Referer": f"{TGO_WEB_BASE}/giris?callbackUrl=%2F",
            },
            data=json.dumps(body),
            timeout=self.timeout,
        )
        data: Any = {}
        try:
            data = r_login.json()
        except Exception:
            pass

        if r_login.status_code not in (200, 201) or (isinstance(data, dict) and data.get("ok") is False):
            if isinstance(data, dict) and (data.get("requires2FA") or data.get("type") == "TWO_FACTOR"):
                if not otp_code:
                    code = input("2FA doğrulama kodu gerekli, kodu girin: ").strip()
                    return self.login(email, password, otp_code=code)
            raise RuntimeError(extract_error(data, f"Giriş başarısız (HTTP {r_login.status_code})"))

        tok = self.session.cookies.get("tgo-token") or self.session.cookies.get("token")
        if not tok and r_login.headers.get("set-cookie"):
            m = re.search(r"tgo-token=([^;]+)", r_login.headers.get("set-cookie", ""))
            if m:
                tok = m.group(1).strip()
        if not tok and isinstance(data, dict):
            for key in ("token", "accessToken", "jwt", "tgoToken"):
                if data.get(key):
                    tok = str(data[key]).strip()
                    break
        if not tok:
            raise RuntimeError("Giriş başarılı ancak tgo-token alınamadı.")
        return self.set_token(tok)

    def resolve_location_ids(self, city: str, district: str, neighborhood: str) -> Tuple[int, int, int, str]:
        h = self._api_headers()
        rc = self.session.get(f"{TGO_SANTRAL_BASE}/cities", headers=h, timeout=self.timeout)
        if rc.status_code != 200:
            raise RuntimeError(f"İl listesi alınamadı (HTTP {rc.status_code})")
        c_raw = rc.json()
        cities = c_raw if isinstance(c_raw, list) else (c_raw.get("cities") or [])
        m_city = find_location(cities, city)
        if not m_city:
            raise RuntimeError(f"TGO Santral'da '{city}' ili bulunamadı.")
        city_id = int(m_city.get("id") or m_city.get("cityCode") or m_city.get("code"))

        rd = self.session.get(f"{TGO_SANTRAL_BASE}/cities/{city_id}/districts", headers=h, timeout=self.timeout)
        if rd.status_code != 200:
            raise RuntimeError(f"İlçe listesi alınamadı (HTTP {rd.status_code})")
        d_raw = rd.json()
        districts = d_raw if isinstance(d_raw, list) else (d_raw.get("districts") or [])
        m_dist = find_location(districts, district)
        if not m_dist:
            raise RuntimeError(f"'{city}' altında '{district}' ilçesi bulunamadı.")
        dist_id = int(m_dist.get("id") or m_dist.get("districtId"))

        rn = self.session.get(f"{TGO_SANTRAL_BASE}/districts/{dist_id}/neighborhoods", headers=h, timeout=self.timeout)
        if rn.status_code != 200:
            raise RuntimeError(f"Mahalle listesi alınamadı (HTTP {rn.status_code})")
        n_raw = rn.json()
        neighs = n_raw if isinstance(n_raw, list) else (n_raw.get("neighborhoods") or [])
        m_neigh = find_location(neighs, neighborhood)
        if not m_neigh:
            raise RuntimeError(f"'{district}' altında '{neighborhood}' mahallesi bulunamadı.")
        neigh_id = int(m_neigh.get("id") or m_neigh.get("neighborhoodId"))
        return city_id, dist_id, neigh_id, str(m_neigh.get("name") or neighborhood)

    def build_payload(
        self,
        address: Dict[str, Any],
        country_code: str,
        phone: str,
        city_id: int,
        district_id: int,
        neighborhood_id: int,
        matched_neighborhood: str,
        random_spaces: bool = True,
        gps_jitter: bool = True,
        random_title: bool = False,
    ) -> Dict[str, Any]:
        cc = normalize_country_code(country_code)
        norm_phone = normalize_phone_digits(phone, cc)
        lat, lng = jitter_coords(float(address["latitude"]), float(address["longitude"]), 5.0, gps_jitter)

        first = sanitize_person_name(address.get("firstName")) or "Ali"
        last = sanitize_person_name(address.get("lastName")) or "Kaya"
        building = sanitize_text(address.get("building"))
        floor = sanitize_text(address.get("floor")) or "1"
        apartment = sanitize_text(address.get("apartment")) or "1"
        street = sanitize_text(address.get("street"))
        raw_type = sanitize_text(address.get("type") or "Ev") or "Ev"
        raw_desc = sanitize_text(address.get("description") or raw_type)[:200] or raw_type
        raw_line = f"{sanitize_text(matched_neighborhood)}, {street} No:{building}".strip()
        title = secrets.token_hex(3) if random_title else raw_type

        return {
            "name": inject_ascii_space(first, random_spaces),
            "surname": inject_ascii_space(last, random_spaces),
            "apartmentNumber": inject_ascii_space(building, random_spaces),
            "floor": inject_ascii_space(floor, random_spaces),
            "doorNumber": inject_ascii_space(apartment, random_spaces),
            "addressName": inject_ascii_space(title, random_spaces),
            "addressDescription": inject_ascii_space(raw_desc, random_spaces),
            "addressLine": inject_ascii_space(raw_line, random_spaces),
            "phone": norm_phone,
            "countryPhoneCode": cc,
            "cityId": city_id,
            "districtId": district_id,
            "neighborhoodId": neighborhood_id,
            "latitude": f"{lat:.6f}",
            "longitude": f"{lng:.6f}",
            "countryCode": "TR",
            "elevatorAvailable": True,
        }

    def post_address(self, payload: Dict[str, Any], phone_otp: Optional[str] = None) -> Tuple[int, Any]:
        body = dict(payload)
        if phone_otp:
            body["phoneOtp"] = re.sub(r"\D", "", phone_otp)
        else:
            body.pop("phoneOtp", None)
        r = self.session.post(
            f"{TGO_SANTRAL_BASE}/addresses",
            headers=self._api_headers(),
            json=body,
            timeout=self.timeout,
        )
        try:
            parsed = r.json() if r.text else None
        except Exception:
            parsed = r.text
        return r.status_code, parsed

    def delete_other_addresses(self, keep_id: int) -> int:
        h = self._api_headers()
        r = self.session.get(f"{TGO_SANTRAL_BASE}/addresses", headers=h, timeout=self.timeout)
        if r.status_code != 200:
            return 0
        raw = r.json()
        items = raw if isinstance(raw, list) else (raw.get("addresses") or [])
        deleted = 0
        for item in items:
            aid = int(item.get("id") or item.get("addressId") or 0)
            if aid > 0 and aid != keep_id:
                dr = self.session.delete(f"{TGO_SANTRAL_BASE}/addresses/{aid}", headers=h, timeout=self.timeout)
                if dr.status_code in (200, 204):
                    deleted += 1
                time.sleep(0.3)
        return deleted


def load_address_config(json_path: Optional[str]) -> Dict[str, Any]:
    if not json_path:
        return dict(DEFAULT_ADDRESS)
    p = Path(json_path)
    if not p.is_file():
        raise FileNotFoundError(f"Adres dosyası bulunamadı: {p}")
    data = json.loads(p.read_text(encoding="utf-8"))
    merged = dict(DEFAULT_ADDRESS)
    merged.update(data)
    return merged


def run_cli() -> int:
    parser = argparse.ArgumentParser(description="Trendyol Go mevcut hesaba yabancı numara ile adres ekleme botu")
    parser.add_argument("--token", help="Aktif tgo-token JWT")
    parser.add_argument("--email", help="Hesap e-posta adresi")
    parser.add_argument("--password", help="Hesap şifresi")
    parser.add_argument("--country-code", help="Yabancı ülke kodu (örn. +44, +49, +31, +1)")
    parser.add_argument("--phone", help="Ülke kodu ve baştaki 0 olmadan telefon numarası")
    parser.add_argument("--address-json", help="Adres bilgilerinin bulunduğu JSON dosyası (isteğe bağlı)")
    parser.add_argument("--delete-old", action="store_true", help="Yeni adres eklendikten sonra eski adresleri sil")
    parser.add_argument("--no-spaces", action="store_true", help="Rastgele görünmez boşluk eklemeyi kapat")
    parser.add_argument("--no-jitter", action="store_true", help="±5m GPS kaydırmayı kapat")
    parser.add_argument("--random-title", action="store_true", help="Rastgele 6 haneli adres başlığı kullan")
    args = parser.parse_args()

    bot = ForeignPhoneAddressBot()

    if args.token:
        claims = bot.set_token(args.token)
        print(f"[+] Token yüklendi | UserID: {claims.get('userId', '-')} | E-posta: {claims.get('email', '-')}")
    else:
        email = args.email or input("E-posta (veya direkt JWT token için boş bırakın): ").strip()
        if not email:
            tok = input("tgo-token JWT yapıştırın: ").strip()
            claims = bot.set_token(tok)
            print(f"[+] Token yüklendi | UserID: {claims.get('userId', '-')}")
        else:
            pw = args.password or input("Şifre: ").strip()
            claims = bot.login(email, pw)
            print(f"[+] Giriş başarılı | UserID: {claims.get('userId', '-')} | E-posta: {claims.get('email', email)}")

    address = load_address_config(args.address_json)
    cc = normalize_country_code(args.country_code or input("Yabancı ülke kodu (örn. +44, +49, +31, +1): ").strip())
    phone = args.phone or input(f"Telefon numarası ({cc} hariç): ").strip()

    print(f"[*] TGO Santral konum eşleştiriliyor: {address['city']} / {address['district']} / {address['neighborhood']}")
    city_id, dist_id, neigh_id, matched_neigh = bot.resolve_location_ids(
        address["city"], address["district"], address["neighborhood"]
    )
    print(f"[+] Eşleşti -> cityId={city_id}, districtId={dist_id}, neighborhoodId={neigh_id} ({matched_neigh})")

    payload = bot.build_payload(
        address=address,
        country_code=cc,
        phone=phone,
        city_id=city_id,
        district_id=dist_id,
        neighborhood_id=neigh_id,
        matched_neighborhood=matched_neigh,
        random_spaces=not args.no_spaces,
        gps_jitter=not args.no_jitter,
        random_title=args.random_title,
    )

    print(f"[*] Adres gönderiliyor ({payload['countryPhoneCode']} {payload['phone']})...")
    status, parsed = bot.post_address(payload)
    first = parsed[0] if isinstance(parsed, list) and parsed else (parsed if isinstance(parsed, dict) else {})

    if status in (200, 201):
        aid = int((parsed.get("id") if isinstance(parsed, dict) else first.get("id")) or 0)
        print(f"[+] Adres SMS gerekmeden eklendi! Address ID: {aid}")
        if args.delete_old and aid:
            deleted = bot.delete_other_addresses(aid)
            print(f"[+] {deleted} eski adres silindi.")
        return 0

    if status == 429:
        wait_s = int(first.get("resendRemainingSeconds") or first.get("expiryTime") or 60)
        print(f"[!] Hız sınırı (429): {extract_error(parsed, f'{wait_s} saniye bekleyin.')}")
        return 1

    if status not in (428, 412):
        print(f"[!] Adres eklenemedi (HTTP {status}): {extract_error(parsed, str(parsed))}")
        return 1

    masked = first.get("phoneNumberMasked") or f"{payload['countryPhoneCode']} {payload['phone']}"
    expiry = first.get("expiryTime") or 299
    retries = first.get("retryCount") or 5
    print(f"[+] SMS kodu gönderildi -> {masked} | Süre: {expiry} sn | Kalan Hak: {retries}")

    while True:
        code = input("SMS kodunu girin (tekrar istemek için 'r', çıkmak için 'q'): ").strip()
        if code.lower() == "q":
            print("[-] İptal edildi.")
            return 1
        if code.lower() == "r":
            st_r, pr_r = bot.post_address(payload)
            print(f"[*] Tekrar SMS yanıtı: HTTP {st_r} - {extract_error(pr_r, 'Gönderildi')}")
            continue

        st2, pr2 = bot.post_address(payload, phone_otp=code)
        f2 = pr2[0] if isinstance(pr2, list) and pr2 else (pr2 if isinstance(pr2, dict) else {})
        if st2 in (200, 201):
            aid = int((pr2.get("id") if isinstance(pr2, dict) else f2.get("id")) or 0)
            print(f"[+] BAŞARILI! Adres yabancı numara ile onaylandı ve eklendi. Address ID: {aid}")
            if args.delete_old and aid:
                deleted = bot.delete_other_addresses(aid)
                print(f"[+] {deleted} eski adres silindi.")
            return 0
        if st2 in (412, 428):
            rem = f2.get("retryCount", "?")
            print(f"[!] Kod hatalı (Kalan Hak: {rem}): {extract_error(pr2, 'Tekrar deneyin.')}")
            continue
        print(f"[!] Doğrulama hatası (HTTP {st2}): {extract_error(pr2, str(pr2))}")
        return 1


if __name__ == "__main__":
    try:
        sys.exit(run_cli())
    except KeyboardInterrupt:
        print("\n[-] İşlem kullanıcı tarafından durduruldu.")
        sys.exit(130)
    except Exception as exc:
        print(f"[!] Hata: {exc}")
        sys.exit(1)
