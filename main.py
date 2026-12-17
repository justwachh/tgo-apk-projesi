import json
import os
import threading
from kivy.app import App
from kivy.clock import Clock
from kivy.core.window import Window
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.button import Button
from kivy.uix.checkbox import CheckBox
from kivy.uix.label import Label
from kivy.uix.scrollview import ScrollView
from kivy.uix.textinput import TextInput

from yabanci_no_adres_bot import (
    ForeignPhoneAddressBot,
    extract_error,
    load_address_config,
    normalize_country_code,
)

Window.clearcolor = (0.10, 0.11, 0.13, 1)


class TgoApkLayout(BoxLayout):
    def __init__(self, **kwargs):
        super().__init__(orientation="vertical", padding=12, spacing=8, **kwargs)

        self.bot = None
        self.payload = None
        self.delete_old = False

        self.add_widget(
            Label(
                text="TGO Adres & SMS Onay",
                size_hint_y=None,
                height=36,
                bold=True,
                font_size="18sp",
            )
        )

        self.email_in = self._add_field("E-posta (boşsa Token kullanılır):", "")
        self.pass_in = self._add_field("Şifre:", "", password=True)
        self.token_in = self._add_field("tgo-token JWT (opsiyonel):", "")

        row_phone = BoxLayout(size_hint_y=None, height=42, spacing=6)
        self.cc_in = TextInput(
            text="+90",
            hint_text="+90",
            multiline=False,
            size_hint_x=0.3,
        )
        self.phone_in = TextInput(
            text="",
            hint_text="Telefon (başında 0 olmadan)",
            multiline=False,
            input_filter="int",
            size_hint_x=0.7,
        )
        row_phone.add_widget(self.cc_in)
        row_phone.add_widget(self.phone_in)
        self.add_widget(row_phone)

        row_opt = BoxLayout(size_hint_y=None, height=34, spacing=6)
        self.del_chk = CheckBox(active=False, size_hint_x=None, width=36)
        row_opt.add_widget(self.del_chk)
        row_opt.add_widget(Label(text="Başarılı olunca diğer adresleri sil", halign="left", valign="middle"))
        self.add_widget(row_opt)

        self.send_btn = Button(
            text="SMS Gönder / Adresi Ekle",
            size_hint_y=None,
            height=44,
            background_color=(0.16, 0.55, 0.35, 1),
        )
        self.send_btn.bind(on_press=self.on_send_pressed)
        self.add_widget(self.send_btn)

        row_otp = BoxLayout(size_hint_y=None, height=42, spacing=6)
        self.otp_in = TextInput(
            text="",
            hint_text="SMS Kodu",
            multiline=False,
            input_filter="int",
            size_hint_x=0.45,
        )
        self.verify_btn = Button(
            text="Onayla",
            size_hint_x=0.3,
            background_color=(0.20, 0.45, 0.78, 1),
        )
        self.verify_btn.bind(on_press=self.on_verify_pressed)

        self.resend_btn = Button(
            text="Tekrar",
            size_hint_x=0.25,
            background_color=(0.55, 0.40, 0.15, 1),
        )
        self.resend_btn.bind(on_press=self.on_resend_pressed)

        row_otp.add_widget(self.otp_in)
        row_otp.add_widget(self.verify_btn)
        row_otp.add_widget(self.resend_btn)
        self.add_widget(row_otp)

        self.log_label = Label(
            text="Hazır. adres.json okunuyor...",
            size_hint_y=None,
            halign="left",
            valign="top",
            text_size=(Window.width - 24, None),
        )
        self.log_label.bind(texture_size=self._update_log_height)
        Window.bind(width=self._update_text_width)

        scroll = ScrollView(size_hint=(1, 1))
        scroll.add_widget(self.log_label)
        self.add_widget(scroll)

        self._load_saved_prefs()

    def _add_field(self, hint, default_text="", password=False):
        ti = TextInput(
            text=default_text,
            hint_text=hint,
            multiline=False,
            password=password,
            size_hint_y=None,
            height=40,
        )
        self.add_widget(ti)
        return ti

    def _update_text_width(self, instance, value):
        self.log_label.text_size = (max(100, value - 24), None)

    def _update_log_height(self, instance, value):
        instance.height = max(120, value[1] + 10)

    def _prefs_path(self):
        app = App.get_running_app()
        base = app.user_data_dir if app else "."
        os.makedirs(base, exist_ok=True)
        return os.path.join(base, "last_inputs.json")

    def _load_saved_prefs(self):
        p = self._prefs_path()
        if os.path.exists(p):
            try:
                with open(p, "r", encoding="utf-8") as f:
                    d = json.load(f)
                self.email_in.text = d.get("email", "")
                self.cc_in.text = d.get("cc", "+90")
                self.phone_in.text = d.get("phone", "")
            except Exception:
                pass

    def _save_prefs(self):
        try:
            with open(self._prefs_path(), "w", encoding="utf-8") as f:
                json.dump(
                    {
                        "email": self.email_in.text.strip(),
                        "cc": self.cc_in.text.strip() or "+90",
                        "phone": self.phone_in.text.strip(),
                    },
                    f,
                    ensure_ascii=False,
                )
        except Exception:
            pass

    def log(self, msg):
        Clock.schedule_once(lambda dt: self._append_log(str(msg)), 0)

    def _append_log(self, msg):
        current = self.log_label.text
        self.log_label.text = f"{current}\n{msg}".strip()

    def _set_busy(self, busy):
        def _apply(dt):
            self.send_btn.disabled = busy
            self.verify_btn.disabled = busy
            self.resend_btn.disabled = busy

        Clock.schedule_once(_apply, 0)

    def on_send_pressed(self, instance):
        self._save_prefs()
        email = self.email_in.text.strip()
        password = self.pass_in.text.strip()
        token = self.token_in.text.strip()
        cc_raw = self.cc_in.text.strip()
        phone = self.phone_in.text.strip()
        self.delete_old = bool(self.del_chk.active)

        if not token and (not email or not password):
            self.log("[!] E-posta ve şifre girin (veya JWT token yazın).")
            return
        if not phone:
            self.log("[!] Telefon numarası girin.")
            return

        self._set_busy(True)
        threading.Thread(
            target=self._worker_send,
            args=(email, password, token, cc_raw, phone),
            daemon=True,
        ).start()

    def _worker_send(self, email, password, token, cc_raw, phone):
        try:
            bot = ForeignPhoneAddressBot()
            if token:
                claims = bot.set_token(token)
                self.log(f"[+] Token yüklendi | UserID: {claims.get('userId', '-')}")
            else:
                claims = bot.login(email, password)
                self.log(f"[+] Giriş başarılı | UserID: {claims.get('userId', '-')}")

            json_file = "adres.json" if os.path.exists("adres.json") else None
            address = load_address_config(json_file)
            cc = normalize_country_code(cc_raw)

            self.log(
                f"[*] Konum eşleştiriliyor: {address['city']} / {address['district']} / {address['neighborhood']}"
            )
            city_id, dist_id, neigh_id, matched_neigh = bot.resolve_location_ids(
                address["city"], address["district"], address["neighborhood"]
            )
            self.log(
                f"[+] Eşleşti -> cityId={city_id}, districtId={dist_id}, neighborhoodId={neigh_id} ({matched_neigh})"
            )

            payload = bot.build_payload(
                address=address,
                country_code=cc,
                phone=phone,
                city_id=city_id,
                district_id=dist_id,
                neighborhood_id=neigh_id,
                matched_neighborhood=matched_neigh,
            )

            self.log(f"[*] Adres gönderiliyor ({payload['countryPhoneCode']} {payload['phone']})...")
            status, parsed = bot.post_address(payload)
            first = parsed[0] if isinstance(parsed, list) and parsed else (parsed if isinstance(parsed, dict) else {})

            if status in (200, 201):
                aid = int((parsed.get("id") if isinstance(parsed, dict) else first.get("id")) or 0)
                self.log(f"[+] SMS gerekmeden eklendi! Address ID: {aid}")
                self._maybe_delete_old(bot, aid)
                return

            if status == 429:
                wait_s = int(first.get("resendRemainingSeconds") or first.get("expiryTime") or 60)
                self.log(f"[!] Hız sınırı (429): {extract_error(parsed, f'{wait_s} sn bekleyin.')}")
                return

            if status not in (428, 412):
                self.log(f"[!] Hata (HTTP {status}): {extract_error(parsed, str(parsed))}")
                return

            self.bot = bot
            self.payload = payload
            masked = first.get("phoneNumberMasked") or f"{payload['countryPhoneCode']} {payload['phone']}"
            expiry = first.get("expiryTime") or 299
            retries = first.get("retryCount") or 5
            self.log(f"[+] SMS gönderildi -> {masked} | Süre: {expiry} sn | Hak: {retries}")
            self.log("[*] SMS kodunu girip 'Onayla' butonuna bas.")
        except Exception as e:
            self.log(f"[!] İstisna: {e}")
        finally:
            self._set_busy(False)

    def on_resend_pressed(self, instance):
        if not self.bot or not self.payload:
            self.log("[!] Önce 'SMS Gönder / Adresi Ekle' ile istek başlat.")
            return
        self._set_busy(True)
        threading.Thread(target=self._worker_resend, daemon=True).start()

    def _worker_resend(self):
        try:
            st_r, pr_r = self.bot.post_address(self.payload)
            self.log(f"[*] Tekrar SMS yanıtı: HTTP {st_r} - {extract_error(pr_r, 'Gönderildi')}")
        except Exception as e:
            self.log(f"[!] Tekrar SMS hatası: {e}")
        finally:
            self._set_busy(False)

    def on_verify_pressed(self, instance):
        code = self.otp_in.text.strip()
        if not self.bot or not self.payload:
            self.log("[!] Önce 'SMS Gönder / Adresi Ekle' ile istek başlat.")
            return
        if not code:
            self.log("[!] SMS kodunu gir.")
            return
        self._set_busy(True)
        threading.Thread(target=self._worker_verify, args=(code,), daemon=True).start()

    def _worker_verify(self, code):
        try:
            st2, pr2 = self.bot.post_address(self.payload, phone_otp=code)
            f2 = pr2[0] if isinstance(pr2, list) and pr2 else (pr2 if isinstance(pr2, dict) else {})
            if st2 in (200, 201):
                aid = int((pr2.get("id") if isinstance(pr2, dict) else f2.get("id")) or 0)
                self.log(f"[+] BAŞARILI! Adres eklendi. Address ID: {aid}")
                self._maybe_delete_old(self.bot, aid)
                return
            if st2 in (412, 428):
                rem = f2.get("retryCount", "?")
                self.log(f"[!] Kod hatalı (Kalan Hak: {rem}): {extract_error(pr2, 'Tekrar dene.')}")
                return
            self.log(f"[!] Doğrulama hatası (HTTP {st2}): {extract_error(pr2, str(pr2))}")
        except Exception as e:
            self.log(f"[!] Doğrulama istisnası: {e}")
        finally:
            self._set_busy(False)

    def _maybe_delete_old(self, bot, aid):
        if self.delete_old and aid:
            deleted = bot.delete_other_addresses(aid)
            self.log(f"[+] {deleted} eski adres silindi.")


class TgoApkApp(App):
    def build(self):
        return TgoApkLayout()


if __name__ == "__main__":
    TgoApkApp().run()
