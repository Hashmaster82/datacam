import json
import socket
import threading
import time
import tkinter as tk
from tkinter import ttk, messagebox, simpledialog
from urllib.parse import quote, urlsplit
from pathlib import Path

import cv2
from PIL import Image, ImageTk

UNKNOWN, ONLINE, WARNING, OFFLINE = "Не проверена", "Online", "Нет видео", "Offline"


def stream(camera, models, sub=False):
    template = models.get(camera.get("model"), {}).get("rtsp_template_2" if sub else "rtsp_template")
    address = camera.get("ip", "").strip()
    if not template or not address:
        return ""
    prefix = "stream" if camera.get("use_stream") else "web"
    try:
        if "{ip}:" in template:
            address = urlsplit("//" + address).hostname
        url = template.format(ip=address, user=quote(camera.get(prefix+"_user", "admin"), safe=""),
                              password=quote(camera.get(prefix+"_pass", "admin"), safe=""))
        parts = urlsplit(url)
        if parts.scheme == "rtsp" and parts.hostname and (parts.port or 554):
            return url
    except (ValueError, KeyError, IndexError, AttributeError):
        pass
    return ""


def capture(url):
    return cv2.VideoCapture(url, cv2.CAP_FFMPEG, [
        cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, 4500, cv2.CAP_PROP_READ_TIMEOUT_MSEC, 4000])


def probe(url, address, on_frame=None):
    if url:
        try:
            cap = capture(url)
            try:
                if cap.isOpened():
                    ok, frame = cap.read()
                    if ok:
                        if on_frame is not None:
                            on_frame(frame)
                        return ONLINE
            finally:
                cap.release()
        except cv2.error:
            pass
    try:
        web = urlsplit("//" + address)
        if not web.hostname:
            return UNKNOWN
        ports = [web.port or 80]
        if url:
            ports.append(urlsplit(url).port or 554)
        for port in set(ports):
            try:
                with socket.create_connection((web.hostname, port), timeout=1):
                    return WARNING
            except ConnectionRefusedError:
                return WARNING
            except OSError:
                continue
        return OFFLINE
    except (ValueError, UnicodeError):
        return UNKNOWN


class Feed:
    def __init__(self, url):
        self.stop = threading.Event()
        self.frame = None
        self.status = "Подключение…"
        threading.Thread(target=self.run, args=(url,), daemon=True).start()

    def run(self, url):
        while not self.stop.is_set():
            try:
                cap = capture(url)
                try:
                    last = 0
                    while not self.stop.is_set() and cap.isOpened():
                        ok, frame = cap.read()
                        if not ok:
                            break
                        if time.monotonic() - last >= .065:
                            self.frame = frame
                            last = time.monotonic()
                finally:
                    cap.release()
            except cv2.error:
                pass
            self.frame = None
            self.status = "Нет видео · повтор через 5 с"
            if self.stop.wait(5):
                break
            self.status = "Подключение…"


class Wall:
    def __init__(self, app):
        self.app = app
        w = self.window = tk.Toplevel(app.root)
        w.title("Datacam · Видеостена")
        w.geometry("1060x680")
        self.path = Path(app.data_dir) / "layouts.json"
        self.layouts = json.loads(self.path.read_text(encoding="utf8")) if self.path.exists() else {}
        self.feeds = {}
        self.slots = [("", False)] * 16
        self.update_choices()
        selected = app.selected()
        for i, cam in enumerate(selected[:16]):
            self.slots[i] = (cam["uid"], False)
        bar = self.bar = ttk.Frame(w, padding=6)
        bar.pack(fill="x")
        self.size = tk.IntVar(value=4 if len(selected)>9 else 3 if len(selected)>4 else 2)
        for n in range(1, 5):
            ttk.Radiobutton(bar, text=f"{n}×{n}", variable=self.size, value=n,
                            command=self.build).pack(side="left", padx=4)
        self.choice = ttk.Combobox(bar, values=list(self.layouts), state="readonly", width=18)
        self.choice.pack(side="left", padx=8)
        self.choice.bind("<<ComboboxSelected>>", self.load)
        ttk.Button(bar, text="Сохранить как…", command=self.save).pack(side="left")
        ttk.Button(bar, text="На весь экран · F11", command=self.toggle).pack(side="right")
        w.bind("<F11>", self.toggle)
        w.bind("<Escape>", lambda e: self.full(False))
        w.bind("<Destroy>", self.destroyed)
        self.board = None
        self.build()
        self.paint()

    def update_choices(self):
        self.cameras = {c["uid"]: c for c in self.app.cameras}
        self.ids = [""] + list(self.cameras)
        self.names = ["Пусто"] + [f"{i}. {c.get('name') or c.get('line','')}  {c.get('ip','')}"
                                   for i, c in enumerate(self.app.cameras, 1)]

    def refresh_cameras(self):
        previous = self.names, self.ids
        self.update_choices()
        if previous != (self.names, self.ids):
            self.slots = [(key if key in self.cameras else "", sub) for key, sub in self.slots]
            self.build()
        else:
            self.sync()

    def destroyed(self, event):
        if event.widget == self.window:
            for feed in self.feeds.values():
                feed.stop.set()

    def toggle(self, event=None):
        self.full(not self.window.attributes("-fullscreen"))

    def full(self, enabled):
        self.window.attributes("-fullscreen", enabled)
        for panel in [self.bar] + self.panels:
            if enabled:
                panel.pack_forget()
            else:
                panel.pack(fill="x", before=panel.master.pack_slaves()[0] if not panel.winfo_manager() else None)

    def save(self):
        name = simpledialog.askstring("Раскладка", "Название", parent=self.window)
        if not name or not name.strip():
            return
        if name in self.layouts and not messagebox.askyesno("Раскладка", "Заменить раскладку?", parent=self.window):
            return
        self.layouts[name] = [self.size.get(), self.slots.copy()]
        try:
            if self.cameras:
                self.app.persist()
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.layouts, ensure_ascii=False), encoding="utf8")
            tmp.replace(self.path)
        except OSError as exc:
            messagebox.showerror("Сохранение", str(exc), parent=self.window)
            return
        self.choice.configure(values=list(self.layouts))
        self.choice.set(name)

    def load(self, event):
        n, slots = self.layouts[self.choice.get()]
        self.size.set(n)
        self.slots = [(key if key in self.cameras else "", sub) for key, sub in slots]
        self.build()

    def drop(self, event, i):
        for j, label in enumerate(self.labels):
            x, y = event.x_root-label.winfo_rootx(), event.y_root-label.winfo_rooty()
            if i != j and 0 <= x < label.winfo_width() and 0 <= y < label.winfo_height():
                self.slots[i], self.slots[j] = self.slots[j], self.slots[i]
                self.build()
                break

    def assign(self, i, box, sub):
        self.slots[i] = (self.ids[box.current()], sub.get())
        self.sync()

    def build(self):
        if self.board:
            self.board.destroy()
        b = self.board = tk.Frame(self.window, bg="#29364a")
        b.pack(expand=True, fill="both")
        self.labels, self.panels = [], []
        n = self.size.get()
        for i in range(n):
            b.rowconfigure(i, weight=1, uniform="r")
            b.columnconfigure(i, weight=1, uniform="c")
        for i, (key, secondary) in enumerate(self.slots[:n*n]):
            cell = tk.Frame(b, bg="#0b1420")
            cell.grid(row=i//n, column=i%n, sticky="nsew", padx=1, pady=1)
            cell.pack_propagate(False)
            top = ttk.Frame(cell)
            top.pack(fill="x")
            self.panels.append(top)
            box = ttk.Combobox(top, values=self.names, state="readonly", width=9)
            box.current(self.ids.index(key))
            box.pack(side="left", expand=True, fill="x")
            sub = tk.BooleanVar(value=secondary)
            def change(event=None, i=i, box=box, sub=sub):
                self.assign(i, box, sub)
            box.bind("<<ComboboxSelected>>", change)
            ttk.Checkbutton(top, text="Доп.", variable=sub, command=change).pack(side="right")
            label = tk.Label(cell, bg="#0b1420", fg="#aec4db", cursor="fleur")
            label.pack(expand=True, fill="both")
            label.bind("<ButtonRelease-1>", lambda e, i=i: self.drop(e, i))
            self.labels.append(label)
        self.sync()
        if self.window.attributes("-fullscreen"):
            self.full(True)

    def sync(self):
        self.urls = [stream(self.cameras.get(key, {}), self.app.models, sub)
                     for key, sub in self.slots[:len(self.labels)]]
        for url in set(self.feeds)-set(self.urls):
            self.feeds.pop(url).stop.set()
        for url in set(self.urls)-set(self.feeds)-{""}:
            self.feeds[url] = Feed(url)

    def paint(self):
        for i, label in enumerate(self.labels):
            feed = self.feeds.get(self.urls[i])
            frame = feed.frame if feed else None
            if frame is None:
                msg = "Нет шаблона или IP" if self.slots[i][0] else "Выберите камеру"
                label.configure(image="", text=feed.status if feed else msg)
                label.photo = None
                continue
            h, w = frame.shape[:2]
            scale = min(label.winfo_width()/w, label.winfo_height()/h)
            small = cv2.resize(frame, (max(1,int(w*scale)), max(1,int(h*scale))))
            label.photo = ImageTk.PhotoImage(Image.fromarray(cv2.cvtColor(small, cv2.COLOR_BGR2RGB)))
            label.configure(image=label.photo)
        self.window.after(80, self.paint)
