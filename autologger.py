import customtkinter as ctk
import threading
import time
import requests
import subprocess
import os
import sys
import json
import base64
import winreg
import psutil
import math
import pystray
from PIL import Image, ImageDraw
from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service

# ==========================================
# CONFIG & ASSETS
# ==========================================
CONFIG_FILE = "netflow_settings.json"
APP_NAME = "NetFlowAssistant"
TARGET_SSID = "WIFI-WIFI"  # <--- YOUR WIFI NAME

# Colors (Pro Palette)
C_BG = "#121212"        # Deepest Black
C_CARD = "#1e1e1e"      # Card Background
C_ACCENT = "#2962ff"    # Bright Blue
C_SUCCESS = "#00e676"   # Neon Green
C_WARN = "#ffea00"      # Neon Yellow
C_ERROR = "#ff1744"     # Neon Red
C_TEXT_Main = "#ffffff"
C_TEXT_SUB = "#b0bec5"

def get_resource_path(relative_path):
    try:
        base_path = sys._MEIPASS
    except Exception:
        base_path = os.path.abspath(".")
    return os.path.join(base_path, relative_path)

CHROMEDRIVER_PATH = get_resource_path("chromedriver.exe")

def create_tray_icon():
    image = Image.new('RGB', (64, 64), (30, 30, 30))
    dc = ImageDraw.Draw(image)
    dc.rectangle((16, 16, 48, 48), fill=C_SUCCESS)
    return image

# ==========================================
# CUSTOM WIDGET: GRAPHICAL SPEEDOMETER
# ==========================================
class GaugeWidget(ctk.CTkCanvas):
    def __init__(self, master, width=250, height=250, **kwargs):
        super().__init__(master, width=width, height=height, bg=C_CARD, highlightthickness=0, **kwargs)
        self.width = width
        self.height = height
        self.center_x = width // 2
        self.center_y = height // 2 + 30
        self.radius = 90
        self.draw_gauge()
        self.set_value(0) # Start at 0

    def draw_gauge(self):
        # Draw Background Arc (Grey)
        self.create_arc(self.center_x - self.radius, self.center_y - self.radius,
                        self.center_x + self.radius, self.center_y + self.radius,
                        start=180, extent=-180, style="arc", width=15, outline="#333333")
        
        # Draw Colored Sections (Simulating Gradient)
        # 0-60 degrees (Green)
        self.create_arc(self.center_x - self.radius, self.center_y - self.radius,
                        self.center_x + self.radius, self.center_y + self.radius,
                        start=180, extent=-60, style="arc", width=15, outline=C_SUCCESS)
        # 60-120 degrees (Yellow)
        self.create_arc(self.center_x - self.radius, self.center_y - self.radius,
                        self.center_x + self.radius, self.center_y + self.radius,
                        start=120, extent=-60, style="arc", width=15, outline=C_WARN)
        # 120-180 degrees (Red)
        self.create_arc(self.center_x - self.radius, self.center_y - self.radius,
                        self.center_x + self.radius, self.center_y + self.radius,
                        start=60, extent=-60, style="arc", width=15, outline=C_ERROR)

    def set_value(self, percent):
        """percent is 0.0 to 1.0"""
        # Delete old needle
        self.delete("needle")
        self.delete("center_cap")

        # Calculate angle (180 to 0 degrees)
        angle = 180 - (percent * 180)
        rad = math.radians(angle)
        
        # Needle length
        len_needle = self.radius - 20
        
        # Tip coordinates
        x2 = self.center_x + len_needle * math.cos(rad)
        y2 = self.center_y - len_needle * math.sin(rad) # Y is inverted in canvas

        # Draw Needle
        self.create_line(self.center_x, self.center_y, x2, y2, width=4, fill="white", tags="needle", capstyle="round")
        # Draw Center Cap
        self.create_oval(self.center_x-8, self.center_y-8, self.center_x+8, self.center_y+8, fill=C_ACCENT, outline=C_ACCENT, tags="center_cap")

# ==========================================
# CUSTOM ENGINE & LOGIC
# ==========================================
class CloudflareSpeedTester:
    def run(self):
        try:
            url_down = "https://speed.cloudflare.com/__down?bytes=10000000" 
            start = time.time()
            r = requests.get(url_down, stream=True, timeout=10)
            size = sum(len(chunk) for chunk in r.iter_content(1024) if chunk)
            down = (size * 8) / (1000000 * (time.time() - start))

            url_up = "https://speed.cloudflare.com/__up"
            start = time.time()
            requests.post(url_up, data=b'0'*2000000, timeout=10)
            up = (2000000 * 8) / (1000000 * (time.time() - start))
            return down, up
        except: return 0.0, 0.0

class NetworkManager:
    def __init__(self):
        self.stop = threading.Event()
        self.start_net = psutil.net_io_counters()
        self.cf = CloudflareSpeedTester()
        self.probes = [("msft", "http://www.msftconnecttest.com/connecttest.txt", "Microsoft Connect Test"), ("google", "http://clients3.google.com/generate_204", None)]

    def get_data(self):
        c = psutil.net_io_counters()
        return (c.bytes_sent - self.start_net.bytes_sent)/1048576, (c.bytes_recv - self.start_net.bytes_recv)/1048576

    def get_ssid(self):
        try:
            si = subprocess.STARTUPINFO(); si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            out = subprocess.check_output("netsh wlan show interfaces", shell=True, stderr=subprocess.DEVNULL, startupinfo=si).decode(errors="ignore")
            for l in out.splitlines():
                if "SSID" in l and "BSSID" not in l: return l.split(":")[1].strip()
        except: return None
        return None

    def check_portal(self):
        for n, u, e in self.probes:
            try:
                r = requests.get(u, timeout=3)
                if n=="google" and r.status_code==204: continue
                if e and e in r.text and r.status_code==200: continue
                return True, r.url
            except: continue
        return False, None

    def login(self, url, u, p, cb):
        o = Options(); o.add_argument("--headless=new"); o.add_argument("--no-sandbox")
        try:
            if not os.path.exists(CHROMEDRIVER_PATH): return False
            d = webdriver.Chrome(service=Service(CHROMEDRIVER_PATH), options=o)
            d.get(url if url else "http://1.1.1.1"); time.sleep(2)
            try:
                d.find_element(By.XPATH, "//input[@type='text' or contains(@name,'user')]").send_keys(u)
                d.find_element(By.XPATH, "//input[@type='password']").send_keys(p)
                try: d.find_element(By.XPATH, "//button[contains(translate(.,'LOGIN','login'),'login')]").click()
                except: d.find_element(By.XPATH, "//input[@type='submit']").click()
                time.sleep(5); locked, _ = self.check_portal(); d.quit(); return not locked
            except: d.quit(); return False
        except: return False

# ==========================================
# MAIN APP (The "Pro" Look)
# ==========================================
ctk.set_appearance_mode("Dark")
ctk.set_default_color_theme("dark-blue")

class NetFlowUltimate(ctk.CTk):
    def __init__(self):
        super().__init__()
        self.net = NetworkManager()
        self.monitoring = False
        self.u = ""; self.p = ""; self.s_var = ctk.BooleanVar(value=False)
        
        # Window
        self.title(APP_NAME)
        self.geometry("950x600")
        self.configure(fg_color=C_BG)
        self.protocol("WM_DELETE_WINDOW", self.hide_tray)

        # Layout
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)

        # 1. SIDEBAR
        self.sidebar = ctk.CTkFrame(self, width=240, corner_radius=0, fg_color="#000000") # Pure Black sidebar
        self.sidebar.grid(row=0, column=0, sticky="nsew")
        
        ctk.CTkLabel(self.sidebar, text="NETFLOW", font=("Arial", 24, "bold"), text_color=C_ACCENT).pack(pady=(30, 0))
        ctk.CTkLabel(self.sidebar, text="ASSISTANT PRO", font=("Arial", 12, "bold"), text_color="gray").pack(pady=(0, 40))

        self.btn_nav("DASHBOARD", self.view_dash)
        self.btn_nav("SETTINGS", self.view_settings)

        # Session Data (Bottom Sidebar)
        self.f_data = ctk.CTkFrame(self.sidebar, fg_color="#111", corner_radius=10)
        self.f_data.pack(side="bottom", fill="x", padx=15, pady=30)
        ctk.CTkLabel(self.f_data, text="LIVE DATA USAGE", font=("Arial", 10, "bold"), text_color="gray").pack(pady=5)
        self.l_up = ctk.CTkLabel(self.f_data, text="▲ 0.0 MB", font=("Consolas", 14), text_color=C_SUCCESS)
        self.l_up.pack(pady=2)
        self.l_down = ctk.CTkLabel(self.f_data, text="▼ 0.0 MB", font=("Consolas", 14), text_color=C_WARN)
        self.l_down.pack(pady=(0, 10))

        # 2. MAIN CONTENT
        self.main = ctk.CTkFrame(self, corner_radius=0, fg_color="transparent")
        self.main.grid(row=0, column=1, sticky="nsew", padx=20, pady=20)
        
        self.setup_tray()
        if self.load(): 
            self.view_dash()
            if "--minimized" in sys.argv or self.s_var.get(): self.start_mon()
            if "--minimized" in sys.argv: self.withdraw()
        else: self.view_settings()
        
        self.loop_data()

    def btn_nav(self, txt, cmd):
        b = ctk.CTkButton(self.sidebar, text=txt, command=cmd, fg_color="transparent", hover_color="#222", anchor="w", font=("Arial", 13, "bold"), height=45)
        b.pack(fill="x", padx=10, pady=2)

    # --- VIEWS ---
    def view_dash(self):
        for w in self.main.winfo_children(): w.destroy()
        
        # Grid: 2 Columns
        self.main.grid_columnconfigure(0, weight=3) # Speedometer is wider
        self.main.grid_columnconfigure(1, weight=2)
        self.main.grid_rowconfigure(0, weight=1)

        # CARD 1: Speedometer (Left, Big)
        c_speed = ctk.CTkFrame(self.main, fg_color=C_CARD, corner_radius=20, border_width=1, border_color="#333")
        c_speed.grid(row=0, column=0, sticky="nsew", padx=10, pady=10)
        
        ctk.CTkLabel(c_speed, text="SPEED MONITOR", font=("Arial", 14, "bold"), text_color="gray").pack(pady=20)
        
        # Insert Custom Gauge
        self.gauge = GaugeWidget(c_speed, width=300, height=200)
        self.gauge.pack(pady=10)
        
        self.l_spd_res = ctk.CTkLabel(c_speed, text="READY", font=("Arial", 28, "bold"), text_color="white")
        self.l_spd_res.pack(pady=5)
        
        self.b_spd = ctk.CTkButton(c_speed, text="RUN CLOUDFLARE TEST", command=self.run_spd, height=50, corner_radius=25, fg_color=C_ACCENT, hover_color="#004ecb", font=("Arial", 14, "bold"))
        self.b_spd.pack(pady=30, padx=40, fill="x")

        # RIGHT COLUMN CONTAINER
        c_right = ctk.CTkFrame(self.main, fg_color="transparent")
        c_right.grid(row=0, column=1, sticky="nsew", padx=0, pady=0)
        c_right.grid_rowconfigure(0, weight=1)
        c_right.grid_rowconfigure(1, weight=1)

        # CARD 2: Network Status (Top Right)
        c_stat = ctk.CTkFrame(c_right, fg_color=C_CARD, corner_radius=20, border_width=1, border_color="#333")
        c_stat.grid(row=0, column=0, sticky="nsew", padx=10, pady=10)
        
        ctk.CTkLabel(c_stat, text="NETWORK STATUS", font=("Arial", 12, "bold"), text_color="gray").pack(pady=15)
        self.l_ssid = ctk.CTkLabel(c_stat, text="Scanning...", font=("Arial", 20, "bold"), text_color=C_SUCCESS)
        self.l_ssid.pack(pady=10)
        # Visual Indicator Dot
        self.canvas_ind = ctk.CTkCanvas(c_stat, width=20, height=20, bg=C_CARD, highlightthickness=0)
        self.canvas_ind.pack(pady=5)
        self.dot = self.canvas_ind.create_oval(2,2,18,18, fill="grey", outline="")

        # CARD 3: Auto Login (Bottom Right)
        c_login = ctk.CTkFrame(c_right, fg_color=C_CARD, corner_radius=20, border_width=1, border_color="#333")
        c_login.grid(row=1, column=0, sticky="nsew", padx=10, pady=10)
        
        ctk.CTkLabel(c_login, text="AUTO-LOGIN SERVICE", font=("Arial", 12, "bold"), text_color="gray").pack(pady=15)
        self.l_mon = ctk.CTkLabel(c_login, text="INACTIVE", font=("Arial", 16, "bold"), text_color="gray")
        self.l_mon.pack(pady=10)
        
        self.b_start = ctk.CTkButton(c_login, text="ACTIVATE", command=self.start_mon, fg_color=C_SUCCESS, text_color="black", hover_color="#00b359", height=40)
        self.b_start.pack(padx=20, pady=5, fill="x")
        self.b_stop = ctk.CTkButton(c_login, text="STOP", command=self.stop_mon, fg_color=C_CARD, border_width=1, border_color=C_ERROR, text_color=C_ERROR, hover_color="#330000", state="disabled", height=40)
        self.b_stop.pack(padx=20, pady=5, fill="x")

        self.loop_ssid()

    def view_settings(self):
        for w in self.main.winfo_children(): w.destroy()
        f = ctk.CTkFrame(self.main, fg_color=C_CARD, corner_radius=20)
        f.place(relx=0.5, rely=0.5, anchor="center", relwidth=0.6)
        ctk.CTkLabel(f, text="CREDENTIALS", font=("Arial", 20, "bold")).pack(pady=30)
        self.e_u = ctk.CTkEntry(f, placeholder_text="User ID", width=250, height=40); self.e_u.pack(pady=10)
        if self.u: self.e_u.insert(0, self.u)
        self.e_p = ctk.CTkEntry(f, placeholder_text="Password", show="●", width=250, height=40); self.e_p.pack(pady=10)
        if self.p: self.e_p.insert(0, self.p)
        self.c_s = ctk.CTkCheckBox(f, text="Run in Background on Startup", variable=self.s_var); self.c_s.pack(pady=20)
        ctk.CTkButton(f, text="SAVE CONFIGURATION", command=self.save, width=250, height=50, fg_color=C_ACCENT).pack(pady=10)

    # --- LOGIC ---
    def loop_data(self):
        u, d = self.net.get_data()
        self.l_up.configure(text=f"▲ {u:.1f} MB"); self.l_down.configure(text=f"▼ {d:.1f} MB")
        self.after(1000, self.loop_data)

    def loop_ssid(self):
        if not hasattr(self, 'l_ssid'): return
        ssid = self.net.get_ssid()
        if ssid:
            self.l_ssid.configure(text=ssid, text_color=C_SUCCESS)
            self.canvas_ind.itemconfig(self.dot, fill=C_SUCCESS)
        else:
            self.l_ssid.configure(text="Disconnected", text_color=C_ERROR)
            self.canvas_ind.itemconfig(self.dot, fill=C_ERROR)
        self.after(3000, self.loop_ssid)

    def run_spd(self):
        self.b_spd.configure(state="disabled", text="TESTING...")
        self.gauge.set_value(0.5) # Move needle to middle
        threading.Thread(target=self._spd_thread, daemon=True).start()

    def _spd_thread(self):
        d, u = self.net.cf.run()
        self.after(0, lambda: self.finish_spd(d, u))

    def finish_spd(self, d, u):
        self.l_spd_res.configure(text=f"↓{d:.1f}  ↑{u:.1f}")
        val = min(d / 100, 1.0) # Cap at 100mbps for gauge visual
        self.gauge.set_value(val) 
        self.b_spd.configure(state="normal", text="RUN CLOUDFLARE TEST")

    def start_mon(self):
        self.monitoring = True; self.net.stop.clear()
        self.b_start.configure(state="disabled"); self.b_stop.configure(state="normal")
        self.l_mon.configure(text="SCANNING...", text_color=C_WARN)
        threading.Thread(target=self._mon_thread, daemon=True).start()

    def stop_mon(self):
        self.monitoring = False; self.net.stop.set()
        self.b_start.configure(state="normal"); self.b_stop.configure(state="disabled")
        self.l_mon.configure(text="INACTIVE", text_color="gray")

    def _mon_thread(self):
        while not self.net.stop.is_set():
            if self.net.get_ssid() != TARGET_SSID: time.sleep(5); continue
            locked, url = self.net.check_portal()
            if locked:
                self.after(0, lambda: self.l_mon.configure(text="LOGGING IN...", text_color=C_WARN))
                if self.net.login(url, self.u, self.p, None):
                    self.after(0, lambda: self.l_mon.configure(text="SUCCESS", text_color=C_SUCCESS))
                    time.sleep(10)
            else:
                self.after(0, lambda: self.l_mon.configure(text="MONITORING", text_color=C_SUCCESS))
            time.sleep(5)

    def setup_tray(self):
        i = create_tray_icon()
        self.tray = pystray.Icon("NF", i, "NetFlow", (pystray.MenuItem('Open', self.show_win), pystray.MenuItem('Exit', self.quit_app)))
        threading.Thread(target=self.tray.run, daemon=True).start()

    def hide_tray(self): self.withdraw()
    def show_win(self, i, item): self.deiconify(); self.lift()
    def quit_app(self, i, item): self.tray.stop(); self.quit(); sys.exit()

    def load(self):
        if os.path.exists(CONFIG_FILE):
            try:
                with open(CONFIG_FILE) as f: d=json.load(f); self.u=base64.b64decode(d["u"]).decode(); self.p=base64.b64decode(d["p"]).decode(); self.s_var.set(d.get("s",0)); return True
            except: pass
        return False

    def save(self):
        u, p, s = self.e_u.get(), self.e_p.get(), self.s_var.get()
        with open(CONFIG_FILE,"w") as f: json.dump({"u":base64.b64encode(u.encode()).decode(),"p":base64.b64encode(p.encode()).decode(),"s":s},f)
        self.u=u; self.p=p
        k=r"Software\Microsoft\Windows\CurrentVersion\Run"
        try:
            rk=winreg.OpenKey(winreg.HKEY_CURRENT_USER,k,0,winreg.KEY_ALL_ACCESS)
            if s: winreg.SetValueEx(rk,APP_NAME,0,winreg.REG_SZ,f'"{sys.executable}" --minimized')
            else: winreg.DeleteValue(rk,APP_NAME)
        except: pass
        self.view_dash()

if __name__ == "__main__":
    app = NetFlowUltimate()
    app.mainloop()