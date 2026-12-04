"""Modos de estudio (versión PC): abre grupos de archivos, carpetas, links y programas
con un clic, y puede capturar lo que tenés abierto ahora (solo Windows).
Para capturar hace falta:  pip install psutil"""

import json
import os
import re
import subprocess
import sys
import time
import webbrowser
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog

BASE = (os.path.dirname(sys.executable) if getattr(sys, "frozen", False)
        else os.path.dirname(os.path.abspath(__file__)))
CONFIG = os.path.join(BASE, "modos.json")

NAVEGADORES = {"chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "opera.exe", "vivaldi.exe"}
IGNORAR = {"explorer.exe", "applicationframehost.exe", "textinputhost.exe", "searchhost.exe",
           "startmenuexperiencehost.exe", "shellexperiencehost.exe", "systemsettings.exe",
           "lockapp.exe", "widgets.exe"}
MAX_PESTANAS = 60
ESQUEMA = re.compile(r"^[a-z][a-z0-9+.-]+:", re.I)  # 2+ letras: "C:\" no cuenta como link


def cargar():
    try:
        with open(CONFIG, "r", encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def guardar(datos):
    with open(CONFIG, "w", encoding="utf-8") as f:
        json.dump(datos, f, ensure_ascii=False, indent=2)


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
    if isinstance(it, dict):  # programa capturado: {"app", "args", "name", "title"}
        if not os.path.exists(it["app"]):
            raise FileNotFoundError("no existe el programa")
        subprocess.Popen([it["app"]] + it.get("args", []), cwd=os.path.dirname(it["app"]))
    else:
        if not ESQUEMA.match(it) and not os.path.exists(it):
            raise FileNotFoundError("no existe")
        abrir(it)


def etiqueta(it):
    if isinstance(it, dict):
        return "App: " + it.get("name", "") + (" — " + it["title"] if it.get("title") else "")
    return ("Link: " if ESQUEMA.match(it) else "") + it


# ---------- Windows: ventanas, teclado y foco ----------
if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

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


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Modos de estudio")
        self.geometry("800x440")
        self.datos = cargar()

        izq = tk.Frame(self)
        izq.pack(side="left", fill="y", padx=10, pady=10)
        tk.Label(izq, text="Modos", font=("Segoe UI", 11, "bold")).pack(anchor="w")
        self.lista_modos = tk.Listbox(izq, width=22, exportselection=False)
        self.lista_modos.pack(fill="y", expand=True)
        self.lista_modos.bind("<<ListboxSelect>>", lambda e: self.refrescar_items())
        tk.Button(izq, text="Nuevo modo", command=self.nuevo_modo).pack(fill="x", pady=(6, 0))
        tk.Button(izq, text="Renombrar", command=self.renombrar_modo).pack(fill="x")
        tk.Button(izq, text="Eliminar modo", command=self.eliminar_modo).pack(fill="x")
        tk.Button(izq, text="Capturar lo abierto", bg="#0f6b6b", fg="white",
                  command=self.capturar_sesion).pack(fill="x", pady=(14, 0))

        der = tk.Frame(self)
        der.pack(side="left", fill="both", expand=True, padx=(0, 10), pady=10)
        self.titulo = tk.Label(der, text="Elegí o creá un modo", font=("Segoe UI", 11, "bold"))
        self.titulo.pack(anchor="w")
        self.lista_items = tk.Listbox(der, selectmode="extended", exportselection=False)
        self.lista_items.pack(fill="both", expand=True)

        botones = tk.Frame(der)
        botones.pack(fill="x", pady=(6, 0))
        tk.Button(botones, text="+ Archivos", command=self.agregar_archivos).pack(side="left")
        tk.Button(botones, text="+ Carpeta", command=self.agregar_carpeta).pack(side="left", padx=4)
        tk.Button(botones, text="+ Link", command=self.agregar_link).pack(side="left")
        tk.Button(botones, text="Quitar", command=self.quitar_items).pack(side="left", padx=4)
        tk.Button(botones, text="ABRIR MODO", bg="#2e7d32", fg="white",
                  font=("Segoe UI", 10, "bold"), command=self.abrir_modo).pack(side="right")
        self.refrescar_modos()

    # --- utilidades ---
    def modo_actual(self):
        sel = self.lista_modos.curselection()
        return self.lista_modos.get(sel[0]) if sel else None

    def refrescar_modos(self, seleccionar=None):
        self.lista_modos.delete(0, "end")
        for nombre in self.datos:
            self.lista_modos.insert("end", nombre)
        if seleccionar in self.datos:
            self.lista_modos.selection_set(list(self.datos).index(seleccionar))
        self.refrescar_items()

    def refrescar_items(self):
        self.lista_items.delete(0, "end")
        modo = self.modo_actual()
        self.titulo.config(text=modo if modo else "Elegí o creá un modo")
        if modo:
            for it in self.datos[modo]:
                self.lista_items.insert("end", etiqueta(it))

    def requiere_modo(self):
        modo = self.modo_actual()
        if not modo:
            messagebox.showinfo("Modos", "Primero elegí o creá un modo.")
        return modo

    # --- modos ---
    def nuevo_modo(self):
        nombre = simpledialog.askstring("Nuevo modo", "Nombre del modo (ej: Física):")
        if not nombre or not nombre.strip():
            return
        nombre = nombre.strip()
        if nombre in self.datos:
            messagebox.showwarning("Modos", "Ya existe un modo con ese nombre.")
            return
        self.datos[nombre] = []
        guardar(self.datos)
        self.refrescar_modos(nombre)

    def renombrar_modo(self):
        modo = self.requiere_modo()
        if not modo:
            return
        nuevo = simpledialog.askstring("Renombrar", "Nuevo nombre:", initialvalue=modo)
        if not nuevo or not nuevo.strip() or nuevo.strip() in self.datos:
            return
        nuevo = nuevo.strip()
        self.datos = {(nuevo if k == modo else k): v for k, v in self.datos.items()}
        guardar(self.datos)
        self.refrescar_modos(nuevo)

    def eliminar_modo(self):
        modo = self.requiere_modo()
        if modo and messagebox.askyesno("Eliminar", f"¿Eliminar el modo '{modo}'?"):
            del self.datos[modo]
            guardar(self.datos)
            self.refrescar_modos()

    # --- contenido ---
    def agregar(self, elementos):
        modo = self.modo_actual()
        for e in elementos:
            if e and e not in self.datos[modo]:
                self.datos[modo].append(e)
        guardar(self.datos)
        self.refrescar_items()

    def agregar_archivos(self):
        if self.requiere_modo():
            self.agregar(filedialog.askopenfilenames(title="Elegí archivos"))

    def agregar_carpeta(self):
        if self.requiere_modo():
            self.agregar([filedialog.askdirectory(title="Elegí una carpeta")])

    def agregar_link(self):
        if not self.requiere_modo():
            return
        url = simpledialog.askstring("Link", "Pegá la dirección (video, documento, página...):")
        if not url:
            return
        url = normalizar_link(url)
        if url:
            self.agregar([url])
        else:
            messagebox.showwarning("Link", "Esa dirección no es válida.")

    def quitar_items(self):
        modo = self.modo_actual()
        if not modo:
            return
        for i in reversed(self.lista_items.curselection()):
            del self.datos[modo][i]
        guardar(self.datos)
        self.refrescar_items()

    def abrir_modo(self):
        modo = self.requiere_modo()
        if not modo:
            return
        errores = []
        for it in self.datos[modo]:
            try:
                abrir_item(it)
            except Exception as e:
                errores.append(f"{etiqueta(it)}: {e}")
        if errores:
            messagebox.showwarning("Algunos no se abrieron", "\n".join(errores))

    # --- capturar lo que está abierto (Windows) ---
    def capturar_sesion(self):
        if sys.platform != "win32":
            return messagebox.showinfo("Capturar", "Capturar lo abierto solo funciona en Windows por ahora.")
        try:
            import psutil
        except ImportError:
            return messagebox.showerror("Falta psutil", "Instalalo con:\n\npip install psutil")
        if not messagebox.askokcancel(
                "Capturar lo abierto",
                "Voy a recorrer tus navegadores pestaña por pestaña para leer los links.\n\n"
                "No toques el teclado ni el mouse hasta que esta ventana vuelva a aparecer."):
            return
        try:
            portapapeles = self.clipboard_get()
        except tk.TclError:
            portapapeles = ""
        self.iconify()
        self.update()
        time.sleep(0.8)
        try:
            apps, navegadores = self.escanear(psutil)
            urls = []
            for hwnd in navegadores:
                urls += self.pestanas_de(hwnd)
        finally:
            self.clipboard_clear()
            self.clipboard_append(portapapeles)
            self.deiconify()
            self.lift()
        self.elegir_y_guardar(apps, list(dict.fromkeys(urls)))

    def escanear(self, psutil):
        apps, navegadores = {}, []
        for hwnd, titulo, pid in ventanas_visibles():
            if pid == os.getpid():
                continue
            try:
                p = psutil.Process(pid)
                nombre, exe, args = p.name(), p.exe(), p.cmdline()[1:]
            except (psutil.Error, OSError):
                continue  # sin permisos (programas como administrador)
            if nombre.lower() in NAVEGADORES:
                navegadores.append(hwnd)
            elif exe and nombre.lower() not in IGNORAR and not any(a.startswith("--type=") for a in args):
                apps.setdefault((exe, tuple(args)),
                                {"app": exe, "args": args, "name": nombre, "title": titulo})
        return list(apps.values()), navegadores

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

    def elegir_y_guardar(self, apps, urls):
        entradas = [(etiqueta(a), a) for a in apps] + [("Link: " + u, u) for u in urls]
        if not entradas:
            return messagebox.showinfo("Capturar", "No encontré nada para guardar.")
        dlg = tk.Toplevel(self)
        dlg.title("Guardar lo abierto")
        dlg.geometry("680x440")
        dlg.transient(self)
        dlg.grab_set()
        tk.Label(dlg, text="Lo resaltado se guarda. Hacé clic en un elemento para quitarlo o ponerlo.",
                 anchor="w").pack(fill="x", padx=10, pady=(10, 4))
        lb = tk.Listbox(dlg, selectmode="multiple", exportselection=False)
        lb.pack(fill="both", expand=True, padx=10)
        for texto, _ in entradas:
            lb.insert("end", texto)
        lb.selection_set(0, "end")

        pie = tk.Frame(dlg)
        pie.pack(fill="x", padx=10, pady=10)
        tk.Label(pie, text="Guardar como modo:").pack(side="left")
        nombre = tk.Entry(pie, width=28)
        nombre.insert(0, self.modo_actual() or time.strftime("Sesión %d-%m %H:%M"))
        nombre.pack(side="left", padx=6)

        def ok():
            n = nombre.get().strip()
            sel = lb.curselection()
            if not n or not sel:
                return messagebox.showwarning("Guardar", "Poné un nombre y dejá algo seleccionado.", parent=dlg)
            if n in self.datos:
                r = messagebox.askyesnocancel(
                    "Modo existente",
                    f"'{n}' ya existe.\n\nSí = reemplazar su contenido\nNo = agregar a lo que ya tiene",
                    parent=dlg)
                if r is None:
                    return
                if r:
                    self.datos[n] = []
            else:
                self.datos[n] = []
            for i in sel:
                if entradas[i][1] not in self.datos[n]:
                    self.datos[n].append(entradas[i][1])
            guardar(self.datos)
            dlg.destroy()
            self.refrescar_modos(n)

        tk.Button(pie, text="Guardar modo", bg="#2e7d32", fg="white", command=ok).pack(side="right")


if __name__ == "__main__":
    App().mainloop()
