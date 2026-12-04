"""Modos de estudio (versión PC): abre grupos de archivos, carpetas, links, programas e IAs
de escritorio con un clic. Captura lo que tenés abierto (con la posición de cada ventana),
guarda un historial de capturas por materia y puede guardar tus modos en OneDrive/Drive.

Instalar:     python -m pip install customtkinter psutil
Generar .exe: pyinstaller --onefile --noconsole --collect-all customtkinter modos.py"""

import copy
import json
import os
import re
import shutil
import subprocess
import sys
import time
import webbrowser
import tkinter as tk
from tkinter import filedialog, messagebox

try:
    import customtkinter as ctk
except ImportError:
    _r = tk.Tk()
    _r.withdraw()
    messagebox.showerror("Falta customtkinter", "Instalalo con:\n\npython -m pip install customtkinter psutil")
    sys.exit()

try:
    import psutil
except ImportError:
    psutil = None

BASE = (os.path.dirname(sys.executable) if getattr(sys, "frozen", False)
        else os.path.dirname(os.path.abspath(__file__)))
RUTA_POR_DEFECTO = os.path.join(BASE, "modos.json")
AJUSTES = os.path.join(BASE, "modos_config.json")  # ajustes de ESTA pc (no se sincronizan)
HOME = os.path.expanduser("~")
MAX_VERSIONES = 30

NAVEGADORES = {"chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "opera.exe", "vivaldi.exe"}
IGNORAR = {"explorer.exe", "applicationframehost.exe", "textinputhost.exe", "searchhost.exe",
           "startmenuexperiencehost.exe", "shellexperiencehost.exe", "systemsettings.exe",
           "lockapp.exe", "widgets.exe"}
# Palabras que identifican una IA de escritorio por el nombre con que aparece en el menú Inicio.
IAS = ("claude", "chatgpt", "openai", "copilot", "gemini", "perplexity", "grok", "deepseek",
       "lm studio", "ollama", "msty", "gpt4all", "anythingllm", "kimi", "qwen", "mistral",
       "cursor", "windsurf")
MAX_PESTANAS = 60
ESQUEMA = re.compile(r"^[a-z][a-z0-9+.-]+:", re.I)  # 2+ letras: "C:\" no cuenta como link

# Colores como (claro, oscuro)
BG = ("#f3f5f9", "#0e1117")
PANEL = ("#ffffff", "#161a22")
CARD = ("#eef1f6", "#1d232e")
LINE = ("#dde2ea", "#2a3240")
TEXT = ("#1b2230", "#e8ecf3")
MUTED = ("#6b7385", "#8c95a8")
ACCENT = ("#4f6df5", "#6c8cff")
ACCENT_H = ("#3d58d6", "#5576e8")
ON_ACCENT = ("#ffffff", "#0b1020")
GREEN = ("#1f9d6e", "#2fbf8a")
GREEN_H = ("#17835b", "#26a676")
ON_GREEN = ("#ffffff", "#06231a")
DANGER = ("#c93c3c", "#ef6a6a")
DANGER_BG = ("#fbe3e3", "#3a2226")
FUENTES = {}

ESTILOS = {
    "primario": dict(fg_color=ACCENT, hover_color=ACCENT_H, text_color=ON_ACCENT),
    "verde": dict(fg_color=GREEN, hover_color=GREEN_H, text_color=ON_GREEN),
    "contorno": dict(fg_color="transparent", hover_color=CARD, text_color=TEXT,
                     border_width=1.5, border_color=ACCENT),
    "suave": dict(fg_color=CARD, hover_color=LINE, text_color=TEXT),
    "peligro": dict(fg_color=CARD, hover_color=DANGER_BG, text_color=DANGER),
    "x": dict(fg_color="transparent", hover_color=DANGER_BG, text_color=MUTED),
}


def boton(master, texto, comando, estilo="suave", fuente="negrita", **kw):
    kw.setdefault("height", 38)
    return ctk.CTkButton(master, text=texto, command=comando, corner_radius=10,
                         font=FUENTES[fuente], **ESTILOS[estilo], **kw)


# ---------- datos: formato 2 {"formato": 2, "modos": {nombre: {items, nav, historial}}} ----------
def modo_vacio():
    return {"items": [], "nav": {}, "historial": []}


def migrar(raw):
    """Acepta el formato viejo {nombre: [items]} y el nuevo."""
    modos = raw.get("modos", {}) if isinstance(raw, dict) and raw.get("formato") == 2 else raw
    out = {}
    for n, v in (modos.items() if isinstance(modos, dict) else []):
        if isinstance(v, list):
            v = {"items": v}
        out[n] = {"items": v.get("items", []), "nav": v.get("nav", {}), "historial": v.get("historial", [])}
    return out


def cargar(ruta):
    """Devuelve los modos, {} si no hay archivo, o None si el archivo está dañado."""
    if not os.path.exists(ruta):
        return {}
    try:
        with open(ruta, "r", encoding="utf-8") as f:
            return migrar(json.load(f))
    except (OSError, ValueError, AttributeError):
        try:
            shutil.copy2(ruta, ruta + ".corrupto")
        except OSError:
            pass
        return None


def escribir(ruta, datos):
    tmp = ruta + ".tmp"  # se escribe aparte y se reemplaza: evita archivos a medias en la nube
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"formato": 2, "modos": datos}, f, ensure_ascii=False, indent=2)
    os.replace(tmp, ruta)


def mtime(ruta):
    try:
        return os.path.getmtime(ruta)
    except OSError:
        return 0


def cargar_ajustes():
    try:
        with open(AJUSTES, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def guardar_ajustes(a):
    try:
        with open(AJUSTES, "w", encoding="utf-8") as f:
            json.dump(a, f, ensure_ascii=False, indent=2)
    except OSError:
        pass


def comprimir(ruta):
    """Rutas dentro de tu usuario se guardan como ~\\..., así sirven en otra PC."""
    n = os.path.normpath(ruta)
    return "~" + n[len(HOME):] if n.lower().startswith(HOME.lower() + os.sep) else n


def expandir(ruta):
    return os.path.expanduser(ruta) if ruta.startswith("~") else ruta


def clave(it):
    if isinstance(it, dict):
        return ("a", it.get("startapp") or it.get("app"), tuple(it.get("args", [])))
    return ("s", it)


def fusionar(modo, elegidos, nav):
    idx = {clave(x): i for i, x in enumerate(modo["items"])}
    for it in elegidos:
        k = clave(it)
        if k in idx:
            modo["items"][idx[k]] = it  # actualiza (incluye la posición nueva)
        else:
            modo["items"].append(it)
            idx[k] = len(modo["items"]) - 1
    modo["nav"].update(nav)


def resumen(items):
    c = {"Programas": 0, "IAs": 0, "Links": 0, "Archivos": 0}
    for it in items:
        if isinstance(it, dict):
            c["IAs" if it.get("ia") else "Programas"] += 1
        elif ESQUEMA.match(it):
            c["Links"] += 1
        else:
            c["Archivos"] += 1
    return "  ·  ".join(f"{k}: {v}" for k, v in c.items() if v) or "Vacía"


# ---------- abrir y mostrar elementos ----------
def normalizar_link(u):
    u = u.strip()
    if re.match(r"^(javascript|data|vbscript):", u, re.I):
        return ""
    return u if ESQUEMA.match(u) else "https://" + u


def abrir(ruta):
    if ruta.lower().startswith(("http://", "https://")):
        webbrowser.open(ruta)
    elif sys.platform.startswith("win"):
        os.startfile(ruta)  # también sirve para spotify:, zoommtg:, etc.
    elif sys.platform == "darwin":
        subprocess.Popen(["open", ruta])
    else:
        subprocess.Popen(["xdg-open", ruta])


def abrir_item(it):
    if isinstance(it, dict):
        if "startapp" in it:  # app del menú Inicio (incluye apps de la tienda)
            subprocess.Popen(["explorer.exe", "shell:AppsFolder\\" + it["startapp"]])
            return
        exe = expandir(it["app"])
        if not os.path.exists(exe):
            raise FileNotFoundError("no existe el programa")
        subprocess.Popen([exe] + it.get("args", []), cwd=os.path.dirname(exe))
    elif ESQUEMA.match(it):
        abrir(it)
    else:
        ruta = expandir(it)
        if not os.path.exists(ruta):
            raise FileNotFoundError("no existe")
        abrir(ruta)


def etiqueta(it):
    if isinstance(it, dict):
        return ("IA: " if it.get("ia") else "App: ") + it.get("name", "")
    return ("Link: " if ESQUEMA.match(it) else "") + it


def icono(it):
    if isinstance(it, dict):
        return "🤖" if it.get("ia") else "🖥️"
    if ESQUEMA.match(it):
        return "🌐"
    return "📁" if os.path.isdir(expandir(it)) else "📄"


def partes(it):
    """(texto principal, texto secundario) para mostrar en la tarjeta."""
    if isinstance(it, dict):
        nombre = os.path.splitext(it.get("name", ""))[0] or it.get("name", "")
        return nombre, it.get("title") or ("IA de escritorio" if it.get("ia") else "Programa")
    if ESQUEMA.match(it):
        return it, ""
    limpio = expandir(it).rstrip("\\/")
    return os.path.basename(limpio) or it, os.path.dirname(limpio)


def corto(s, n=95):
    return s if len(s) <= n else s[:n - 1] + "…"


# ---------- Windows: ventanas, posiciones, teclado y foco ----------
if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    class WINDOWPLACEMENT(ctypes.Structure):
        _fields_ = [("length", wintypes.UINT), ("flags", wintypes.UINT), ("showCmd", wintypes.UINT),
                    ("ptMinPosition", wintypes.POINT), ("ptMaxPosition", wintypes.POINT),
                    ("rcNormalPosition", wintypes.RECT)]

    user32 = ctypes.windll.user32
    dwm = ctypes.windll.dwmapi
    H = wintypes.HWND
    user32.IsWindowVisible.argtypes = [H]
    user32.GetWindow.argtypes = [H, wintypes.UINT]
    user32.GetWindow.restype = H
    user32.GetWindowLongW.argtypes = [H, ctypes.c_int]
    user32.GetWindowTextLengthW.argtypes = [H]
    user32.GetWindowTextW.argtypes = [H, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowThreadProcessId.argtypes = [H, ctypes.POINTER(wintypes.DWORD)]
    user32.IsIconic.argtypes = [H]
    user32.ShowWindow.argtypes = [H, ctypes.c_int]
    user32.SetForegroundWindow.argtypes = [H]
    user32.GetWindowPlacement.argtypes = [H, ctypes.POINTER(WINDOWPLACEMENT)]
    user32.SetWindowPlacement.argtypes = [H, ctypes.POINTER(WINDOWPLACEMENT)]
    dwm.DwmGetWindowAttribute.argtypes = [H, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
    CALLBACK = ctypes.WINFUNCTYPE(wintypes.BOOL, H, wintypes.LPARAM)
    CTRL, TAB, VK_L, VK_C, ALT = 0x11, 0x09, 0x4C, 0x43, 0x12

    def titulo_de(hwnd):
        n = user32.GetWindowTextLengthW(hwnd)
        buf = ctypes.create_unicode_buffer(n + 1)
        user32.GetWindowTextW(hwnd, buf, n + 1)
        return buf.value

    def ventanas_visibles():
        """Ventanas de nivel superior que el usuario ve: [(hwnd, título, pid)]."""
        res = []

        def cb(hwnd, _):
            if not user32.IsWindowVisible(hwnd) or user32.GetWindow(hwnd, 4):  # 4 = tiene dueño
                return True
            if user32.GetWindowLongW(hwnd, -20) & 0x80:  # ventana de herramientas
                return True
            oculta = wintypes.DWORD(0)
            dwm.DwmGetWindowAttribute(hwnd, 14, ctypes.byref(oculta), ctypes.sizeof(oculta))
            titulo = titulo_de(hwnd)
            if oculta.value or not titulo:
                return True
            pid = wintypes.DWORD(0)
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            res.append((hwnd, titulo, pid.value))
            return True

        user32.EnumWindows(CALLBACK(cb), 0)
        return res

    def leer_posicion(hwnd):
        """Posición 'normal' de la ventana (aunque esté minimizada) y si estaba maximizada."""
        wp = WINDOWPLACEMENT()
        wp.length = ctypes.sizeof(wp)
        if not user32.GetWindowPlacement(hwnd, ctypes.byref(wp)):
            return None
        r = wp.rcNormalPosition
        return {"x": r.left, "y": r.top, "w": r.right - r.left, "h": r.bottom - r.top,
                "max": wp.showCmd == 3}

    def poner_posicion(hwnd, p):
        wp = WINDOWPLACEMENT()
        wp.length = ctypes.sizeof(wp)
        user32.GetWindowPlacement(hwnd, ctypes.byref(wp))
        wp.showCmd = 3 if p.get("max") else 1
        wp.rcNormalPosition.left, wp.rcNormalPosition.top = p["x"], p["y"]
        wp.rcNormalPosition.right, wp.rcNormalPosition.bottom = p["x"] + p["w"], p["y"] + p["h"]
        user32.SetWindowPlacement(hwnd, ctypes.byref(wp))

    def tecla(*vks):
        for v in vks:
            user32.keybd_event(v, 0, 0, 0)
        for v in reversed(vks):
            user32.keybd_event(v, 0, 2, 0)

    def al_frente(hwnd):
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, 9)
        tecla(ALT)  # permite que Windows deje cambiar el foco
        user32.SetForegroundWindow(hwnd)
        time.sleep(0.5)

    def ias_instaladas():
        """IAs de escritorio instaladas, leídas del menú Inicio (incluye apps de la tienda)."""
        cmd = "[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-StartApps | ConvertTo-Json -Compress"
        try:
            r = subprocess.run(["powershell", "-NoProfile", "-Command", cmd], capture_output=True,
                               text=True, encoding="utf-8", timeout=30, creationflags=0x08000000)
            datos = json.loads(r.stdout)
        except Exception:
            return []
        if isinstance(datos, dict):
            datos = [datos]
        res, vistos = [], set()
        for d in datos:
            nombre, appid = d.get("Name") or "", d.get("AppID") or ""
            n = nombre.lower()
            if (appid and n not in vistos and any(k in n for k in IAS)
                    and "uninstall" not in n and "desinstal" not in n):
                vistos.add(n)
                res.append({"startapp": appid, "name": nombre, "ia": True})
        return res

    def ia_de(nl, titulo, ias):
        """Si la ventana pertenece a una de las IAs instaladas, devuelve esa IA."""
        stem = os.path.splitext(nl)[0]
        for a in ias:
            n = a["name"].lower()
            if stem == "applicationframehost":  # apps de la tienda: se reconocen por el título
                if titulo.lower().startswith(n):
                    return a
            elif n in stem or (len(stem) > 3 and stem in n):
                return a
        return None


class App(ctk.CTk):
    def __init__(self):
        super().__init__(fg_color=BG)
        self.title("Modos de estudio")
        self.geometry("1020x680")
        self.minsize(900, 560)
        for k, (tam, peso) in {"titulo": (28, "bold"), "h2": (18, "bold"), "cuerpo": (14, "normal"),
                               "negrita": (14, "bold"), "chico": (12, "normal"),
                               "cap": (11, "bold")}.items():
            FUENTES[k] = ctk.CTkFont(family="Segoe UI", size=tam, weight=peso)

        self.ajustes = cargar_ajustes()
        self.ruta = self.ajustes.get("ruta_datos") or RUTA_POR_DEFECTO
        if not os.path.isdir(os.path.dirname(self.ruta)):
            messagebox.showwarning("Carpeta no encontrada",
                                   f"No encuentro la carpeta de tus modos:\n{os.path.dirname(self.ruta)}\n\n"
                                   "Uso la carpeta del programa por ahora.")
            self.ruta = RUTA_POR_DEFECTO
        datos = cargar(self.ruta)
        if datos is None:
            messagebox.showwarning("Archivo dañado", "No pude leer tus modos. Dejé una copia como "
                                   "modos.json.corrupto y empiezo con la lista vacía.")
            datos = {}
        self.datos = datos
        self.mtime = mtime(self.ruta)
        self._ultimo_chequeo = 0
        self.actual = next(iter(self.datos), None)
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)

        # --- barra lateral ---
        side = ctk.CTkFrame(self, width=290, corner_radius=0, fg_color=PANEL)
        side.grid(row=0, column=0, sticky="nsew")
        side.pack_propagate(False)
        ctk.CTkLabel(side, text="Modos de estudio", font=FUENTES["h2"], text_color=TEXT,
                     anchor="w").pack(fill="x", padx=22, pady=(26, 0))
        ctk.CTkLabel(side, text="Tus materias, a un clic", font=FUENTES["chico"], text_color=MUTED,
                     anchor="w").pack(fill="x", padx=22, pady=(0, 20))
        ctk.CTkLabel(side, text="MODOS", font=FUENTES["cap"], text_color=MUTED,
                     anchor="w").pack(fill="x", padx=22)
        self.lista_modos = ctk.CTkScrollableFrame(side, fg_color="transparent")
        self.lista_modos.pack(fill="both", expand=True, padx=10, pady=(6, 8))
        boton(side, "+  Nuevo modo", self.nuevo_modo, "primario").pack(fill="x", padx=18, pady=(0, 8))
        boton(side, "Capturar lo abierto", self.capturar_sesion, "contorno").pack(fill="x", padx=18)
        inf = ctk.CTkFrame(side, fg_color="transparent")
        inf.pack(fill="x", padx=18, pady=(10, 16))
        self.btn_tema = boton(inf, "☀  Claro", self.cambiar_tema, "x", fuente="chico", height=32)
        self.btn_tema.pack(side="left", expand=True, fill="x")
        boton(inf, "⚙  Ajustes", self.abrir_ajustes, "x", fuente="chico", height=32).pack(
            side="left", expand=True, fill="x")

        # --- zona principal ---
        main = ctk.CTkFrame(self, fg_color="transparent")
        main.grid(row=0, column=1, sticky="nsew", padx=28, pady=24)
        cab = ctk.CTkFrame(main, fg_color="transparent")
        cab.pack(fill="x")
        textos = ctk.CTkFrame(cab, fg_color="transparent")
        textos.pack(side="left")
        self.lbl_titulo = ctk.CTkLabel(textos, text="", font=FUENTES["titulo"], text_color=TEXT, anchor="w")
        self.lbl_titulo.pack(anchor="w")
        self.lbl_sub = ctk.CTkLabel(textos, text="", font=FUENTES["cuerpo"], text_color=MUTED, anchor="w")
        self.lbl_sub.pack(anchor="w")
        self.btn_abrir = boton(cab, "▶   Abrir modo", self.abrir_modo, "verde", height=46, width=170)
        self.btn_abrir.pack(side="right")

        acciones = ctk.CTkFrame(main, fg_color="transparent")
        acciones.pack(fill="x", pady=(12, 10))
        self.btn_renombrar = boton(acciones, "Renombrar", self.renombrar_modo, "suave", fuente="chico", height=30, width=96)
        self.btn_eliminar = boton(acciones, "Eliminar", self.eliminar_modo, "peligro", fuente="chico", height=30, width=84)
        self.btn_historial = boton(acciones, "🕘  Historial", self.abrir_historial, "suave", fuente="chico", height=30, width=108)
        for b in (self.btn_renombrar, self.btn_eliminar, self.btn_historial):
            b.pack(side="left", padx=(0, 8))

        self.lista_items = ctk.CTkScrollableFrame(main, fg_color=PANEL, corner_radius=14)
        self.lista_items.pack(fill="both", expand=True)

        pie = ctk.CTkFrame(main, fg_color="transparent")
        pie.pack(fill="x", pady=(12, 0))
        self.btns_agregar = [
            boton(pie, "+  Archivos", self.agregar_archivos),
            boton(pie, "+  Carpeta", self.agregar_carpeta),
            boton(pie, "+  Link", self.agregar_link),
        ]
        for b in self.btns_agregar:
            b.pack(side="left", padx=(0, 8))
        self.refrescar_modos()
        self.bind("<FocusIn>", self.revisar_cambios)

    # --- guardado y sincronización ---
    def guardar(self):
        try:
            escribir(self.ruta, self.datos)
        except OSError as e:
            messagebox.showerror("No se pudo guardar", f"{self.ruta}\n\n{e}")
        self.mtime = mtime(self.ruta)

    def revisar_cambios(self, _e=None):
        """Si otra PC (por OneDrive/Drive) modificó el archivo, lo vuelve a leer."""
        ahora = time.time()
        if ahora - self._ultimo_chequeo < 1.5:
            return
        self._ultimo_chequeo = ahora
        m = mtime(self.ruta)
        if m and m != self.mtime:
            self.mtime = m
            datos = cargar(self.ruta)
            if datos is not None:
                self.datos = datos
                self.refrescar_modos()

    def cambiar_tema(self):
        oscuro = ctk.get_appearance_mode() == "Dark"
        ctk.set_appearance_mode("light" if oscuro else "dark")
        self.btn_tema.configure(text="🌙  Oscuro" if oscuro else "☀  Claro")

    def dialogo(self, titulo, ancho, alto):
        dlg = ctk.CTkToplevel(self, fg_color=BG)
        dlg.title(titulo)
        dlg.geometry(f"{ancho}x{alto}")
        dlg.transient(self)

        def al_frente():
            try:
                dlg.lift()
                dlg.focus_force()
                dlg.grab_set()
            except tk.TclError:
                pass

        dlg.after(250, al_frente)
        return dlg

    # --- utilidades ---
    def modo_actual(self):
        return self.actual if self.actual in self.datos else None

    def pedir(self, titulo, texto):
        r = ctk.CTkInputDialog(title=titulo, text=texto).get_input()
        return (r or "").strip()

    def seleccionar(self, nombre):
        self.actual = nombre
        self.refrescar_modos()

    def refrescar_modos(self):
        for w in self.lista_modos.winfo_children():
            w.destroy()
        for n in self.datos:
            sel = n == self.actual
            ctk.CTkButton(
                self.lista_modos, text=n, anchor="w", height=42, corner_radius=10,
                font=FUENTES["negrita" if sel else "cuerpo"],
                fg_color=ACCENT if sel else "transparent", hover_color=ACCENT_H if sel else CARD,
                text_color=ON_ACCENT if sel else TEXT, command=lambda n=n: self.seleccionar(n),
            ).pack(fill="x", padx=4, pady=2)
        self.refrescar_items()

    def refrescar_items(self):
        for w in self.lista_items.winfo_children():
            w.destroy()
        modo = self.modo_actual()
        items = self.datos[modo]["items"] if modo else []
        self.lbl_titulo.configure(text=modo or "Sin modo seleccionado")
        self.lbl_sub.configure(
            text=(f"{len(items)} elemento" + ("" if len(items) == 1 else "s")) if modo
            else "Creá un modo para empezar")
        estado = "normal" if modo else "disabled"
        for b in [self.btn_abrir, self.btn_renombrar, self.btn_eliminar, self.btn_historial] + self.btns_agregar:
            b.configure(state=estado)
        if modo and not items:
            ctk.CTkLabel(self.lista_items, font=FUENTES["cuerpo"], text_color=MUTED,
                         text="Este modo está vacío.\nAgregá archivos, carpetas o links,\n"
                              "o usá «Capturar lo abierto».").pack(pady=60)
        for i, it in enumerate(items):
            self.fila(i, it)

    def fila(self, i, it):
        f = ctk.CTkFrame(self.lista_items, fg_color=CARD, corner_radius=10)
        f.pack(fill="x", padx=6, pady=4)
        f.grid_columnconfigure(1, weight=1)
        principal, secundario = partes(it)
        ctk.CTkLabel(f, text=icono(it), font=FUENTES["h2"], width=48).grid(
            row=0, column=0, rowspan=2, padx=(8, 0), pady=8)
        ctk.CTkLabel(f, text=corto(principal, 80), font=FUENTES["negrita"], text_color=TEXT,
                     anchor="w").grid(row=0, column=1, sticky="w", padx=8, pady=(9, 0 if secundario else 9))
        if secundario:
            ctk.CTkLabel(f, text=corto(secundario, 90), font=FUENTES["chico"], text_color=MUTED,
                         anchor="w").grid(row=1, column=1, sticky="w", padx=8, pady=(0, 9))
        boton(f, "✕", lambda i=i: self.quitar(i), "x", width=34, height=34).grid(
            row=0, column=2, rowspan=2, padx=8)

    # --- modos ---
    def nuevo_modo(self):
        nombre = self.pedir("Nuevo modo", "Nombre del modo (ej: Física):")
        if not nombre:
            return
        if nombre in self.datos:
            messagebox.showwarning("Modos", "Ya existe un modo con ese nombre.")
            return
        self.datos[nombre] = modo_vacio()
        self.guardar()
        self.seleccionar(nombre)

    def renombrar_modo(self):
        modo = self.modo_actual()
        nuevo = self.pedir("Renombrar", f"Nuevo nombre para «{modo}»:") if modo else ""
        if not nuevo or nuevo in self.datos:
            return
        self.datos = {(nuevo if k == modo else k): v for k, v in self.datos.items()}
        self.guardar()
        self.seleccionar(nuevo)

    def eliminar_modo(self):
        modo = self.modo_actual()
        if modo and messagebox.askyesno("Eliminar", f"¿Eliminar el modo '{modo}' y su historial?"):
            del self.datos[modo]
            self.guardar()
            self.seleccionar(next(iter(self.datos), None))

    # --- contenido ---
    def agregar(self, elementos):
        items = self.datos[self.modo_actual()]["items"]
        for e in elementos:
            if e and e not in items:
                items.append(e)
        self.guardar()
        self.refrescar_items()

    def agregar_archivos(self):
        self.agregar([comprimir(r) for r in filedialog.askopenfilenames(title="Elegí archivos")])

    def agregar_carpeta(self):
        d = filedialog.askdirectory(title="Elegí una carpeta")
        if d:
            self.agregar([comprimir(d)])

    def agregar_link(self):
        url = self.pedir("Link", "Pegá la dirección (video, documento, página...):")
        if not url:
            return
        url = normalizar_link(url)
        if url:
            self.agregar([url])
        else:
            messagebox.showwarning("Link", "Esa dirección no es válida.")

    def quitar(self, i):
        modo = self.modo_actual()
        if modo:
            del self.datos[modo]["items"][i]
            self.guardar()
            self.refrescar_items()

    # --- abrir y recolocar ventanas ---
    def abrir_modo(self):
        modo = self.modo_actual()
        if not modo:
            return
        m = self.datos[modo]
        errores = []
        for it in m["items"]:
            try:
                abrir_item(it)
            except Exception as e:
                errores.append(f"{etiqueta(it)}: {e}")
        if sys.platform == "win32" and psutil and self.ajustes.get("recolocar", True):
            objetivos = [{"proc": it["ventana"]["proc"], "titulo": it["ventana"]["titulo"], "pos": it["ventana"]}
                         for it in m["items"] if isinstance(it, dict) and it.get("ventana")]
            if any(isinstance(it, str) and ESQUEMA.match(it) for it in m["items"]):
                objetivos += [{"proc": p, "titulo": "", "pos": pos} for p, pos in m["nav"].items()]
            if objetivos:
                self.after(1500, lambda: self._tick({"obj": objetivos, "n": 0, "fin": None}))
        if errores:
            messagebox.showwarning("Algunos no se abrieron", "\n".join(errores))

    def _nombre_proc(self, pid, cache):
        if pid not in cache:
            try:
                cache[pid] = psutil.Process(pid).name().lower()
            except Exception:
                cache[pid] = ""
        return cache[pid]

    def _tick(self, st):
        """Busca las ventanas que van apareciendo y las acomoda, sin trabar la interfaz."""
        st["n"] += 1
        ventanas, cache = ventanas_visibles(), {}
        usadas = {o["hwnd"] for o in st["obj"] if o.get("hwnd")}
        for o in st["obj"]:
            if o.get("hwnd"):
                continue
            cands = [(h, t) for h, t, pid in ventanas
                     if h not in usadas and self._nombre_proc(pid, cache) == o["proc"]]
            if o["proc"] == "applicationframehost.exe":  # apps de la tienda: solo por título
                cands = [c for c in cands if c[1] == o["titulo"]]
            elegida = next((h for h, t in cands if t == o["titulo"]), cands[0][0] if cands else None)
            if elegida:
                o["hwnd"] = elegida
                usadas.add(elegida)
                poner_posicion(elegida, o["pos"])
        if st["fin"] is None and all(o.get("hwnd") for o in st["obj"]):
            st["fin"] = st["n"] + 2  # una pasada extra: algunos programas se mueven al terminar de cargar
        if (st["fin"] is not None and st["n"] >= st["fin"]) or st["n"] >= 30:
            for o in st["obj"]:
                if o.get("hwnd"):
                    poner_posicion(o["hwnd"], o["pos"])
            return
        self.after(700, lambda: self._tick(st))

    # --- capturar lo que está abierto (Windows) ---
    def capturar_sesion(self):
        if sys.platform != "win32":
            return messagebox.showinfo("Capturar", "Capturar lo abierto solo funciona en Windows por ahora.")
        if psutil is None:
            return messagebox.showerror("Falta psutil", "Instalalo con:\n\npython -m pip install psutil")
        if not messagebox.askokcancel(
                "Capturar lo abierto",
                "Voy a buscar tus programas e IAs, anotar dónde está cada ventana y recorrer tus "
                "navegadores pestaña por pestaña para leer los links.\n\nNo toques el teclado ni el "
                "mouse hasta que esta ventana vuelva a aparecer."):
            return
        try:
            portapapeles = self.clipboard_get()
        except tk.TclError:
            portapapeles = ""
        ias = ias_instaladas()
        self.iconify()
        self.update()
        time.sleep(0.8)
        try:
            apps, navegadores, abiertas, nav_pos = self.escanear(ias)
            urls = []
            for hwnd in navegadores:
                urls += self.pestanas_de(hwnd)
        finally:
            self.clipboard_clear()
            self.clipboard_append(portapapeles)
            self.deiconify()
            self.lift()
        self.elegir_y_guardar(apps, list(dict.fromkeys(urls)), ias, abiertas, nav_pos)

    def escanear(self, ias):
        apps, navegadores, abiertas, nav_pos = {}, [], {}, {}
        for hwnd, titulo, pid in ventanas_visibles():
            if pid == os.getpid():
                continue
            try:
                p = psutil.Process(pid)
                nombre, exe, args = p.name(), p.exe(), p.cmdline()[1:]
            except (psutil.Error, OSError):
                continue  # sin permisos (programas como administrador)
            nl = nombre.lower()
            pos = leer_posicion(hwnd)
            ventana = {"proc": nl, "titulo": titulo, **pos} if pos else None
            if nl in NAVEGADORES:
                navegadores.append(hwnd)
                if pos:
                    nav_pos.setdefault(nl, pos)
                continue
            ia = ia_de(nl, titulo, ias)
            if ia:
                abiertas.setdefault(ia["startapp"], ventana)
            elif exe and nl not in IGNORAR and not any(a.startswith("--type=") for a in args):
                item = {"app": comprimir(exe), "args": args, "name": nombre, "title": titulo}
                if ventana:
                    item["ventana"] = ventana
                apps.setdefault((exe, tuple(args)), item)
        return list(apps.values()), navegadores, abiertas, nav_pos

    def leer_url(self):
        marca = "__sin_url__"
        tecla(CTRL, VK_L)
        time.sleep(0.2)
        self.clipboard_clear()
        self.clipboard_append(marca)
        self.update()
        tecla(CTRL, VK_C)
        time.sleep(0.2)
        try:
            txt = self.clipboard_get()
        except tk.TclError:
            txt = ""
        return "" if txt == marca else txt.strip()

    def pestanas_de(self, hwnd):
        al_frente(hwnd)
        urls, primera = [], None
        for i in range(MAX_PESTANAS):
            url = self.leer_url()
            par = (url, titulo_de(hwnd))
            if i and par == primera:  # dio la vuelta completa
                break
            primera = primera or par
            if url.lower().startswith(("http://", "https://")):
                urls.append(url)
            tecla(CTRL, TAB)
            time.sleep(0.4)
        return urls

    def guardar_version(self, n, items, nav, nota=""):
        h = self.datos[n]["historial"]
        h.append({"fecha": time.strftime("%Y-%m-%d %H:%M"), "nota": nota,
                  "items": copy.deepcopy(items), "nav": copy.deepcopy(nav)})
        del h[:-MAX_VERSIONES]

    def elegir_y_guardar(self, apps, urls, ias, abiertas, nav_pos):
        grupos = [
            ("IAs de escritorio", [
                ({**a, "ventana": abiertas[a["startapp"]]} if abiertas.get(a["startapp"]) else a,
                 f"{a['name']}   ·   " + ("abierta" if a["startapp"] in abiertas else "instalada"),
                 a["startapp"] in abiertas) for a in ias]),
            ("Programas abiertos", [
                (a, corto(f"{os.path.splitext(a['name'])[0]} — {a['title']}"), True) for a in apps]),
            ("Pestañas del navegador", [(u, corto(u), True) for u in urls]),
        ]
        if not any(g[1] for g in grupos):
            return messagebox.showinfo("Capturar", "No encontré nada para guardar.")

        dlg = self.dialogo("Guardar lo abierto", 760, 640)
        ctk.CTkLabel(dlg, text="Guardar como modo", font=FUENTES["h2"], text_color=TEXT,
                     anchor="w").pack(fill="x", padx=26, pady=(22, 0))
        ctk.CTkLabel(dlg, text="Se guarda lo tildado, con la posición de cada ventana. Las IAs instaladas "
                               "pero cerradas vienen sin tildar.", font=FUENTES["chico"], text_color=MUTED,
                     anchor="w").pack(fill="x", padx=26, pady=(0, 10))
        lista = ctk.CTkScrollableFrame(dlg, fg_color=PANEL, corner_radius=14)
        lista.pack(fill="both", expand=True, padx=22)

        seleccion = []
        for titulo, entradas in grupos:
            if not entradas:
                continue
            ctk.CTkLabel(lista, text=f"{titulo.upper()}  ·  {len(entradas)}", font=FUENTES["cap"],
                         text_color=MUTED, anchor="w").pack(fill="x", padx=12, pady=(14, 4))
            for item, texto, marcado in entradas:
                var = ctk.BooleanVar(value=marcado)
                ctk.CTkCheckBox(lista, text=texto, variable=var, font=FUENTES["cuerpo"], text_color=TEXT,
                                fg_color=ACCENT, hover_color=ACCENT_H, checkmark_color=ON_ACCENT,
                                border_color=MUTED).pack(anchor="w", padx=14, pady=5)
                seleccion.append((item, var))

        pie = ctk.CTkFrame(dlg, fg_color="transparent")
        pie.pack(fill="x", padx=22, pady=16)
        ctk.CTkLabel(pie, text="Nombre del modo", font=FUENTES["chico"], text_color=MUTED).pack(side="left")
        nombre = ctk.CTkEntry(pie, width=240, height=38, corner_radius=10, font=FUENTES["cuerpo"])
        nombre.insert(0, self.modo_actual() or time.strftime("Sesión %d-%m %H:%M"))
        nombre.pack(side="left", padx=10)

        def ok():
            n = nombre.get().strip()
            elegidos = [copy.deepcopy(it) for it, var in seleccion if var.get()]
            if not n or not elegidos:
                return messagebox.showwarning("Guardar", "Poné un nombre y dejá algo tildado.", parent=dlg)
            nav = nav_pos if any(isinstance(it, str) for it in elegidos) else {}
            if n in self.datos:
                r = messagebox.askyesnocancel(
                    "Modo existente",
                    f"'{n}' ya existe.\n\nSí = reemplazar su contenido\nNo = agregar a lo que ya tiene",
                    parent=dlg)
                if r is None:
                    return
                if r:
                    if self.datos[n]["items"]:
                        self.guardar_version(n, self.datos[n]["items"], self.datos[n]["nav"], "antes de reemplazar")
                    self.datos[n]["items"], self.datos[n]["nav"] = [], {}
            else:
                self.datos[n] = modo_vacio()
            fusionar(self.datos[n], elegidos, nav)
            self.guardar_version(n, elegidos, nav)
            self.guardar()
            dlg.destroy()
            self.seleccionar(n)

        boton(pie, "Guardar modo", ok, "verde", width=150, height=40).pack(side="right")

    # --- historial de capturas ---
    def abrir_historial(self):
        modo = self.modo_actual()
        if not modo:
            return
        dlg = self.dialogo(f"Historial · {modo}", 720, 580)
        ctk.CTkLabel(dlg, text=f"Historial de «{modo}»", font=FUENTES["h2"], text_color=TEXT,
                     anchor="w").pack(fill="x", padx=26, pady=(22, 0))
        ctk.CTkLabel(dlg, text=f"Cada captura queda guardada (hasta {MAX_VERSIONES}). "
                               "Restaurar reemplaza el contenido actual del modo.",
                     font=FUENTES["chico"], text_color=MUTED, anchor="w").pack(fill="x", padx=26, pady=(0, 10))
        lista = ctk.CTkScrollableFrame(dlg, fg_color=PANEL, corner_radius=14)
        lista.pack(fill="both", expand=True, padx=22, pady=(0, 18))

        def restaurar(i):
            v = self.datos[modo]["historial"][i]
            if not messagebox.askyesno("Restaurar", f"¿Reemplazar el contenido actual de «{modo}» por la "
                                       f"captura del {v['fecha']}?", parent=dlg):
                return
            self.datos[modo]["items"] = copy.deepcopy(v["items"])
            self.datos[modo]["nav"] = copy.deepcopy(v["nav"])
            self.guardar()
            dlg.destroy()
            self.refrescar_items()

        def borrar(i):
            del self.datos[modo]["historial"][i]
            self.guardar()
            pintar()

        def pintar():
            for w in lista.winfo_children():
                w.destroy()
            hist = self.datos[modo]["historial"]
            if not hist:
                ctk.CTkLabel(lista, font=FUENTES["cuerpo"], text_color=MUTED,
                             text="Todavía no hay capturas.\nCada vez que uses «Capturar lo abierto»\n"
                                  "se guardará una versión acá.").pack(pady=60)
            for i in range(len(hist) - 1, -1, -1):
                v = hist[i]
                f = ctk.CTkFrame(lista, fg_color=CARD, corner_radius=10)
                f.pack(fill="x", padx=6, pady=4)
                f.grid_columnconfigure(0, weight=1)
                titulo = v["fecha"] + (f"   ·   {v['nota']}" if v.get("nota") else "")
                ctk.CTkLabel(f, text=titulo, font=FUENTES["negrita"], text_color=TEXT, anchor="w").grid(
                    row=0, column=0, sticky="w", padx=14, pady=(10, 0))
                ctk.CTkLabel(f, text=resumen(v["items"]), font=FUENTES["chico"], text_color=MUTED,
                             anchor="w").grid(row=1, column=0, sticky="w", padx=14, pady=(0, 10))
                boton(f, "Restaurar", lambda i=i: restaurar(i), "primario", fuente="chico", height=32,
                      width=96).grid(row=0, column=1, rowspan=2, padx=4)
                boton(f, "✕", lambda i=i: borrar(i), "x", width=34, height=34).grid(
                    row=0, column=2, rowspan=2, padx=(0, 8))

        pintar()

    # --- ajustes ---
    def abrir_ajustes(self):
        dlg = self.dialogo("Ajustes", 660, 500)
        ctk.CTkLabel(dlg, text="Dónde se guardan tus modos", font=FUENTES["h2"], text_color=TEXT,
                     anchor="w").pack(fill="x", padx=26, pady=(22, 4))
        ctk.CTkLabel(dlg, text="Elegí una carpeta de OneDrive, Google Drive o Dropbox para tener los mismos "
                               "modos en varias PCs. La app detecta cuando el archivo cambia.",
                     font=FUENTES["chico"], text_color=MUTED, anchor="w", justify="left",
                     wraplength=600).pack(fill="x", padx=26)
        caja = ctk.CTkFrame(dlg, fg_color=PANEL, corner_radius=12)
        caja.pack(fill="x", padx=26, pady=14)
        lbl = ctk.CTkLabel(caja, text=self.ruta, font=FUENTES["cuerpo"], text_color=TEXT, anchor="w",
                           justify="left", wraplength=580)
        lbl.pack(fill="x", padx=16, pady=14)

        def cambiar(carpeta):
            nueva = os.path.join(carpeta, "modos.json")
            if os.path.abspath(nueva) == os.path.abspath(self.ruta):
                return
            try:
                if os.path.exists(nueva):
                    r = messagebox.askyesnocancel(
                        "Ya hay un archivo ahí",
                        "Esa carpeta ya tiene un modos.json.\n\nSí = usar ese archivo (reemplaza lo que "
                        "ves ahora)\nNo = guardar mis modos actuales ahí (el archivo viejo queda como "
                        "modos.json.bak)", parent=dlg)
                    if r is None:
                        return
                    if r:
                        datos = cargar(nueva)
                        if datos is None:
                            return messagebox.showerror("Ajustes", "No pude leer ese archivo.", parent=dlg)
                        self.datos = datos
                    else:
                        shutil.copy2(nueva, nueva + ".bak")
                        escribir(nueva, self.datos)
                else:
                    escribir(nueva, self.datos)
            except OSError as e:
                return messagebox.showerror("Ajustes", f"No pude usar esa carpeta:\n{e}", parent=dlg)
            self.ruta = nueva
            self.ajustes["ruta_datos"] = None if nueva == RUTA_POR_DEFECTO else nueva
            guardar_ajustes(self.ajustes)
            self.mtime = mtime(nueva)
            self.actual = next(iter(self.datos), None)
            lbl.configure(text=nueva)
            self.refrescar_modos()

        def elegir():
            c = filedialog.askdirectory(title="Carpeta para guardar modos.json", parent=dlg)
            if c:
                cambiar(c)

        fila = ctk.CTkFrame(dlg, fg_color="transparent")
        fila.pack(fill="x", padx=26)
        boton(fila, "Elegir carpeta…", elegir, "primario").pack(side="left")
        boton(fila, "Volver a la carpeta del programa", lambda: cambiar(BASE), "suave").pack(side="left", padx=8)

        var = ctk.BooleanVar(value=self.ajustes.get("recolocar", True))

        def guardar_switch():
            self.ajustes["recolocar"] = var.get()
            guardar_ajustes(self.ajustes)

        ctk.CTkSwitch(dlg, text="Recolocar las ventanas al abrir un modo", variable=var, command=guardar_switch,
                      font=FUENTES["cuerpo"], text_color=TEXT, progress_color=ACCENT).pack(
            anchor="w", padx=26, pady=(26, 6))
        ctk.CTkLabel(dlg, text="Las rutas dentro de tu usuario se guardan como «~\\...», así funcionan en otra "
                               "PC con distinto nombre de usuario. Este ajuste de carpeta es por PC: cada "
                               "una elige la suya.", font=FUENTES["chico"], text_color=MUTED, anchor="w",
                     justify="left", wraplength=600).pack(fill="x", padx=26, pady=(10, 0))


if __name__ == "__main__":
    ctk.set_appearance_mode("dark")
    App().mainloop()
