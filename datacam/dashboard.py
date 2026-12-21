import io
import json
import os
import queue
import threading
import time
import uuid
import tkinter as tk
from tkinter.font import Font
from datetime import datetime
from pathlib import Path
from tkinter import ttk, messagebox, filedialog
from PIL import Image, ImageTk, ImageOps

import cv2
from .video import capture, UNKNOWN, ONLINE, OFFLINE, WARNING, Wall, stream, probe

GROUPS = {
    "Паспорт": dict(name="Название", inventory="Инвентарный номер", sn="Серийный номер",
                    mac="MAC", site="Объект", building="Здание", floor="Этаж", room="Помещение"),
    "Сеть и видео": dict(mask="Маска", gateway="Шлюз", vlan="VLAN", ports="Порты",
                        resolution="Разрешение", fps="FPS", codec="Кодек", bitrate="Битрейт, кбит/с"),
    "Обслуживание": dict(switch="Коммутатор", switch_port="Порт", poe="PoE", recorder="Регистратор",
                          installed="Установлена", warranty="Гарантия до", service="Последняя проверка",
                          comment="Комментарий")
}
FIELDS = {k:v for group in GROUPS.values() for k,v in group.items()}
STATES = [ONLINE, WARNING, OFFLINE, UNKNOWN]


def make_preview(frame):
    # Bound the queue and cache cost even for high-resolution cameras.
    h, w = frame.shape[:2]
    scale = min(640 / w, 480 / h, 1)
    image = cv2.resize(frame, (max(1, round(w*scale)), max(1, round(h*scale))),
                       interpolation=cv2.INTER_AREA)
    ok, jpeg = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 86])
    if ok:
        small = Image.fromarray(cv2.cvtColor(image, cv2.COLOR_BGR2RGB))
        small.thumbnail((78, 42))
        return jpeg.tobytes(), small


def worker(tasks, results, stop):
    while not stop.is_set():
        try:
            key, url, address = tasks.get_nowait()
        except queue.Empty:
            return
        try:
            frames = []
            state = probe(url, address, frames.append)
        except Exception:
            state = UNKNOWN
        preview = None
        if frames:
            try:
                preview = make_preview(frames.pop())
            except (cv2.error, ValueError, AttributeError):
                pass
        results.put((key, state, datetime.now().strftime("%Y-%m-%d %H:%M:%S"), preview))


class Dashboard:
    def selected(self):
        return [self.filtered_cameras[int(i)] for i in self.tree.selection()]

    def setup_dashboard(self):
        self.style.theme_use("clam")
        self.wall = None
        self.stop = threading.Event()
        self.dark = tk.BooleanVar(value=self.settings.get("dark", False))
        self.reset_monitor()
        side = self.side = tk.Frame(self.root, bg="#13243b", padx=9)
        side.pack(side="left", fill="y")
        tk.Label(side, text="DATACAM", font=("Segoe UI",16,"bold"), bg="#13243b",
                 fg="#65dfca").pack(pady=15)
        actions = [("＋  Добавить", self.open_add_camera_tab), ("Камеры", self.show_camera_list),
                   ("Журнал", self.history), ("Видеостена", self.open_wall),
                   ("Досье", self.open_camera_dossier), ("Группа", self.bulk), ("Галерея", self.generate_gallery),
                   ("Отчёт PDF", self.export_pdf), ("Экспорт Excel", self.export_excel),
                   ("Резервная копия", self.backup_main_json), ("Модели", self.open_models_tab),
                   ("Настройки", self.open_settings_tab), ("О программе", self.show_info)]
        for title, fn in actions:
            tk.Button(side, text=title, command=fn, anchor="w", font=("Segoe UI",10),
                      bg="#13243b", fg="white", activebackground="#245171", activeforeground="white",
                      relief="flat", width=17, padx=8).pack(fill="x", expand=True)
        tk.Checkbutton(side, text="Тёмная тема", variable=self.dark, command=self.theme,
                       bg="#13243b", fg="white", selectcolor="#245171").pack(pady=8)
        self.cards = []
        bar = ttk.Frame(self.root, padding=8)
        bar.pack(fill="x")
        for title in ["Всего"] + STATES:
            card = ttk.Label(bar, padding=10, anchor="center", font=("Segoe UI",11,"bold"))
            card.pack(side="left", expand=True, fill="x")
            self.cards.append(card)
        bar = ttk.Frame(self.root, padding=(12,2))
        bar.pack(fill="x")
        ttk.Label(bar, text="Автопроверка, сек. (0 — выкл.)").pack(side="left")
        self.interval = tk.StringVar(value=str(self.seconds))
        ttk.Entry(bar, width=6, textvariable=self.interval).pack(side="left", padx=6)
        ttk.Button(bar, text="Применить", command=self.schedule).pack(side="left")
        self.progress = ttk.Label(bar)
        self.progress.pack(side="left", padx=8)
        ttk.Button(bar, text="Столбцы", command=self.columns_dialog).pack(side="right")
        self.refresh_button = ttk.Button(bar, text="Обновить · F5", command=self.refresh_all)
        self.refresh_button.pack(side="right")
        self.root.protocol("WM_DELETE_WINDOW", self.close_dashboard)
        self.root.after(250, self.poll)

    def reset_monitor(self):
        self.stop.set()
        if self.wall and self.wall.window.winfo_exists():
            self.wall.window.destroy()
        self.results = queue.Queue()
        self.pending = 0
        self.states, self.last, self.thumbs = {}, {}, {}
        self.previews = {}
        self.previous = {}
        self.seconds = self.settings.get("intervals", {}).get(self.data_dir, 0)
        if hasattr(self, "interval"):
            self.interval.set(str(self.seconds))
            self.progress.configure(text="")
        self.next_check = 0
        self.log = Path(self.data_dir) / "events.jsonl"
        if self.log.exists():
            try:
                with self.log.open(encoding="utf8") as f:
                    for line in f:
                        try:
                            event = json.loads(line)
                            self.previous[event["key"]] = event["new"]
                            if event["new"] == ONLINE:
                                self.last[event["key"]] = event["time"]
                        except (ValueError, KeyError, TypeError):
                            continue
            except OSError as error:
                messagebox.showwarning("Журнал", str(error))

        self.last.update(self.settings.get("last_frames", {}).get(self.data_dir, {}))

    def schedule(self):
        try:
            seconds = int(self.interval.get())
            if seconds < 0 or 0 < seconds < 10:
                raise ValueError
        except ValueError:
            return messagebox.showwarning("Интервал", "Введите 0 или целое число от 10 секунд")
        self.seconds = seconds
        self.settings.setdefault("intervals", {})[self.data_dir] = seconds
        self.save_preferences()
        self.next_check = 0
        if not seconds:
            self.progress.configure(text="Автопроверка выключена")

    def refresh_all(self):
        self.refresh_table()
        self.check_all()

    def check_all(self):
        if self.pending or not self.cameras:
            return
        tasks = queue.Queue()
        for cam in self.cameras:
            tasks.put((self.key(cam), stream(cam, self.models), cam.get("ip","")))
        self.pending = tasks.qsize()
        self.stop = threading.Event()
        self.progress.configure(text=f"Осталось {self.pending}")
        for _ in range(min(4, self.pending)):
            threading.Thread(target=worker, args=(tasks,self.results,self.stop), daemon=True).start()

    def key(self, c):
        return (c["uid"], c.get("ip"), c.get("model"), c.get("use_stream", False),
                c.get("web_user"), c.get("web_pass"), c.get("stream_user"), c.get("stream_pass"),
                self.models.get(c.get("model"),{}).get("rtsp_template"))

    def poll(self):
        self.root.after(300, self.poll)
        if not self.pending:
            if self.seconds and time.monotonic() >= self.next_check:
                self.check_all()
            return
        changed = False
        cams = {self.key(c):c for c in self.cameras}
        while not self.results.empty():
            key, state, stamp, preview = self.results.get()
            self.pending -= 1
            changed = True
            if key not in cams:
                continue
            cam = cams[key]
            uid = key[0]
            old = self.previous.get(uid, UNKNOWN)
            self.previous[uid] = state
            self.states[key] = state
            if state == ONLINE:
                self.last[uid] = stamp
                if preview:
                    jpeg, small = preview
                    self.previews[key] = (jpeg, ImageTk.PhotoImage(small), stamp)
            if old != state:
                event = dict(time=stamp,key=uid,ip=cam.get("ip"), name=cam.get("name") or cam.get("line"),
                             old=old,new=state)
                try:
                    with self.log.open("a",encoding="utf8") as f:
                        f.write(json.dumps(event,ensure_ascii=False)+"\n")
                except OSError:
                    self.status_bar.config(text="Не удалось записать журнал")
        if changed:
            self.paint_states()
            self.progress.configure(text=f"Осталось {self.pending}" if self.pending else "Готово · "+time.strftime("%H:%M:%S"))
            if not self.pending:
                self.settings.setdefault("last_frames", {})[self.data_dir] = self.last.copy()
                self.next_check = time.monotonic()+self.seconds
                self.save_preferences()

    def paint_states(self):
        counts = [self.states.get(self.key(c), UNKNOWN) for c in self.cameras]
        for card, title, count in zip(self.cards, ["Всего"]+STATES, [len(counts)]+[counts.count(s) for s in STATES]):
            card.configure(text=f"{title}   {count}")
        for i,c in enumerate(self.filtered_cameras):
            state = self.states.get(self.key(c), UNKNOWN)
            self.tree.set(str(i),"health",state)
            self.tree.set(str(i),"success",self.last.get(c["uid"],"—"))
            preview = self.previews.get(self.key(c))
            path = c.get("view") or c.get("mount")
            image = preview[1] if preview else self.thumbs.get(path)
            self.tree.item(str(i), tags=(str(STATES.index(state)),), image=image or "")

    def history(self):
        w = tk.Toplevel(self.root)
        w.title("Журнал изменений · последние события сверху")
        box = tk.Text(w,width=92,height=26)
        box.pack(fill="both",expand=True)
        try:
            if self.log.exists():
                with self.log.open(encoding="utf8") as f:
                    for line in f:
                        try:
                            box.insert("1.0","{time}    {name}    {ip}    {old} → {new}\n".format(**json.loads(line)))
                        except (ValueError,KeyError,TypeError):
                            continue
        except OSError as exc:
            box.insert("end",str(exc))
        box.configure(state="disabled")

    def open_wall(self):
        if self.wall and self.wall.window.winfo_exists():
            self.wall.window.lift()
        else:
            self.wall = Wall(self)

    def theme(self):
        dark = self.dark.get()
        bg, fg, surface = ("#101c2b","#e2edf8","#1b3047") if dark else ("#edf3f8","#192f45","#ffffff")
        self.root.configure(bg=bg)
        self.style.configure(".", background=bg, foreground=fg, fieldbackground=surface,
                             font=("Segoe UI",10))
        self.style.configure("TCombobox",fieldbackground=surface,foreground=fg)
        self.style.map("TCombobox",fieldbackground=[("readonly",surface)],foreground=[("readonly",fg)])
        self.root.option_add("*TCombobox*Listbox.background",surface)
        self.root.option_add("*TCombobox*Listbox.foreground",fg)
        self.style.configure("Treeview",background=surface, foreground=fg, fieldbackground=surface,
                             rowheight=46,font=("Segoe UI",10))
        self.style.configure("Treeview.Heading",background=bg,foreground=fg,padding=6,font=("Segoe UI",10,"bold"))
        self.style.map("Treeview",background=[("selected","#186baa")],foreground=[("selected","white")])
        for style in ("TButton","TNotebook.Tab","Treeview.Heading"):
            self.style.map(style,background=[("active","#246898"),("selected","#186baa")],
                           foreground=[("active","white"),("selected","white")])
        colors = ["#184037","#4d391e","#532834",surface] if dark else ["#e0f7ee","#fff0cc","#ffe2e5",surface]
        for i,color in enumerate(colors):
            self.tree.tag_configure(str(i), background=color,foreground=fg)
            self.cards[i+1].configure(background=color,foreground=fg)
        for widget in (self.list_frame, self.search_frame, self.status_bar, self.tree.master):
            widget.configure(bg=bg)
        self.status_bar.configure(fg=fg)
        self.search_entry.configure(bg=surface,fg=fg,insertbackground=fg)

    def setup_tree(self):
        tree = self.tree
        for key,title,width in [("health","Статус",112),("success","Успешный кадр",165),("name","Название",145)]:
            tree.heading(key,text=title,command=lambda k=key:self.sort_column(k,False))
            tree.column(key,width=width)
        tree.heading("#0",text="Кадр")
        # Flat rows need no expansion indicator. Center the image in the whole cell.
        self.style.layout("Camera.Treeview.Item", [("Treeitem.image", {"sticky": ""})])
        tree.configure(style="Camera.Treeview")
        tree.column("#0", width=90, minwidth=90, stretch=False)
        self.order = ["health","name","line","ip","model","success","comment",
                      "sn","mac","fw","web_user","web_pass","stream_user","stream_pass"]
        defaults = set(self.order) - {"name", "success"}
        visible = set(self.settings.get("visible", defaults))
        if not self.settings.get("auto_columns"):
            visible.add("comment")
        tree.configure(displaycolumns=[key for key in self.order if key in visible])
        self.settings.pop("widths", None)
        for seq,action in [("<F5>",self.refresh_all),("<Control-n>",self.open_add_camera_tab),
                           ("<Control-f>",self.search_entry.focus_set),("<Control-g>",self.bulk),
                           ("<Control-w>",self.open_wall)]:
            self.root.bind(seq,lambda e,fn=action:fn())
        tree.bind("<Return>",lambda e:self.open_camera_dossier())
        self.tip_row = self.tip_timer = self.tooltip = self.tip_kind = None
        tree.bind("<Motion>", self.hover_cell, add="+")
        for event in ("<Leave>", "<ButtonPress>", "<Configure>", "<Unmap>", "<Escape>"):
            tree.bind(event, self.hide_tooltip, add="+")
        if self.settings.get("geometry"):
            self.root.state("normal")
            self.root.geometry(self.settings["geometry"])
            if self.settings.get("zoomed"):
                self.root.state("zoomed")

        self.theme()

    def hide_tooltip(self, event=None):
        if self.tip_timer is not None:
            self.tree.after_cancel(self.tip_timer)
        if self.tooltip is not None:
            self.tooltip.destroy()
        self.tip_row = self.tip_timer = self.tooltip = self.tip_kind = None

    def hover_cell(self, event):
        tree = self.tree
        row = tree.identify_row(event.y)
        column = tree.identify_column(event.x)
        region = tree.identify_region(event.x, event.y)
        if row and column == "#0" and region == "tree":
            kind = "frame"
        elif row and region == "cell" and column and tree.column(column, "id") == "comment":
            kind = "comment"
        else:
            self.hide_tooltip()
            return
        self.tip_xy = event.x_root, event.y_root
        if (self.tip_row, self.tip_kind) == (row, kind):
            return
        self.hide_tooltip()
        self.tip_row, self.tip_kind = row, kind
        self.tip_timer = tree.after(350, self.show_cell_tip)

    def show_cell_tip(self):
        self.tip_timer = None
        row = self.tip_row
        if not self.tree.exists(row):
            return
        if self.tip_kind == "frame":
            cam = self.filtered_cameras[int(row)]
            preview = self.previews.get(self.key(cam))
            if preview:
                source, caption = io.BytesIO(preview[0]), preview[2]
            else:
                source = cam.get("view") or cam.get("mount")
                caption = "Снимок из досье" if cam.get("view") else "Фото монтажа"
            photo = thumbnail(source, (640, 480))
            if photo:
                self.show_tooltip(caption, photo)
            return
        if "comment" not in self.tree["displaycolumns"]:
            return
        bbox = self.tree.bbox(row, "comment")
        text = self.tree.set(row, "comment")
        if not bbox or not text:
            return
        font = Font(root=self.root, font=self.style.lookup("Treeview", "font"))
        lines = text.splitlines()
        if (len(lines) * font.metrics("linespace") <= bbox[3] - 4 and
                all(font.measure(line) <= bbox[2] - 4 for line in lines)):
            return
        self.show_tooltip(text)

    def show_tooltip(self, text, photo=None):
        tip = self.tooltip = tk.Toplevel(self.root)
        tip.withdraw()
        tip.overrideredirect(True)
        tip.attributes("-topmost", True)
        screen = tip.winfo_screenwidth()
        tip.photo = photo
        ttk.Label(tip, text=text, image=photo or "", compound="top", justify="left", padding=10, relief="solid",
                  borderwidth=1, wraplength=min(520, screen-40)).pack()
        tip.update_idletasks()
        x, y = self.tip_xy
        width = tip.winfo_reqwidth()
        x = x+12 if x+12+width < screen else max(0, x-width-12)
        height = tip.winfo_reqheight()
        y = y+20 if y+20+height < tip.winfo_screenheight() else max(0, y-height-8)
        tip.geometry(f"+{x}+{y}")
        tip.deiconify()

    def fit_columns(self):
        self.hide_tooltip()
        body = Font(root=self.root, font=self.style.lookup("Treeview", "font"))
        heading = Font(root=self.root, font=self.style.lookup("Treeview.Heading", "font"))
        for key in self.tree["displaycolumns"]:
            minimum = heading.measure(self.tree.heading(key, "text")) + 24
            if key == "health":
                values = STATES
            elif key == "success":
                values = ["2000-12-31 23:59:59"]
            else:
                values = {str(c.get(key, ""))[:80] for c in self.filtered_cameras}
            limit = 220 if key == "comment" else 360
            width = max(minimum, 180 if key == "comment" else 0)
            for value in values:
                width = max(width, body.measure(value) + 18)
                if width >= limit:
                    break
            if key == "health":
                minimum = width
            self.tree.column(key, width=min(width, limit), minwidth=min(minimum, limit),
                             stretch=key != "comment")

    def columns_dialog(self):
        w = tk.Toplevel(self.root)
        w.title("Столбцы")
        options = {}
        for i,key in enumerate(self.order):
            options[key] = tk.BooleanVar(value=key in self.tree["displaycolumns"])
            ttk.Checkbutton(w,text=self.tree.heading(key,"text") or key,variable=options[key]).grid(
                row=i//2,column=i%2,sticky="w",padx=10,pady=5)
        def apply():
            self.tree.configure(displaycolumns=[k for k,v in options.items() if v.get()])
            self.fit_columns()
            self.schedule_button_placement()
            w.destroy()
        ttk.Button(w,text="Применить",command=apply).grid(row=9,columnspan=2,pady=10)

    def close_dashboard(self):
        self.stop.set()
        self.settings.update(dark=self.dark.get(),visible=list(self.tree["displaycolumns"]),
                             auto_columns=True,
                             geometry=self.root.geometry(),zoomed=self.root.state()=="zoomed")
        self.save_preferences()
        self.root.destroy()

    def bulk(self):
        cams = self.selected()
        if not cams:
            return messagebox.showinfo("Группа","Выберите строки с Ctrl или Shift")
        w = tk.Toplevel(self.root)
        w.title(f"Изменить камер · {len(cams)}")
        w.grab_set()
        field = ttk.Combobox(w,values=list(FIELDS.values()),state="readonly")
        field.current(list(FIELDS).index("site"))
        field.pack(padx=20,pady=12)
        value = ttk.Entry(w,width=38)
        value.pack(padx=20)
        def apply():
            key = list(FIELDS)[field.current()]
            if messagebox.askyesno("Подтверждение",f"Заменить «{FIELDS[key]}» у {len(cams)} камер?",parent=w):
                self.commit_fields(w,cams,{key:value.get().strip()})
        ttk.Button(w,text="Применить",command=apply).pack(pady=12)

    def commit_fields(self,w,cams,updates):
        originals = [c.copy() for c in cams]
        for c in cams:
            c.update(updates)
        try:
            self.persist()
        except OSError as exc:
            for c,old in zip(cams,originals):
                c.clear()
                c.update(old)
            return messagebox.showerror("Сохранение",str(exc),parent=w)
        w.destroy()
        self.on_search_change()

    def passport(self,c):
        w = tk.Toplevel(self.root)
        w.title(f"Досье   ·   {c.get('model','')}   /   {c.get('ip','')}")
        w.grab_set()
        tabs = ttk.Notebook(w)
        tabs.pack(fill="both",expand=True,padx=12,pady=10)
        values = {}
        for title,fields in GROUPS.items():
            panel = ttk.Frame(tabs,padding=15)
            tabs.add(panel,text=title)
            panel.columnconfigure(1,weight=1)
            for i,(key,label) in enumerate(fields.items()):
                ttk.Label(panel,text=label).grid(row=i,column=0,sticky="w",pady=6)
                values[key] = tk.StringVar(value=c.get(key,""))
                ttk.Entry(panel,textvariable=values[key],width=46).grid(row=i,column=1,sticky="ew",padx=12)
        panel = ttk.Frame(tabs,padding=12)
        tabs.add(panel,text="Фото и файлы")
        for i,(key,title) in enumerate([("mount","Фото монтажа"),("view","Изображение с камеры")]):
            values[key] = tk.StringVar(value=c.get(key,""))
            preview = ttk.Label(panel,anchor="center")
            preview.grid(row=0,column=i,padx=5)
            def show(key=key,preview=preview):
                preview.photo = thumbnail(values[key].get(),(286,156))
                preview.configure(image=preview.photo or "",text="" if preview.photo else "Нет изображения")
            def choose(key=key,show=show):
                path = filedialog.askopenfilename(parent=w,filetypes=[("Фото","*.jpg *.jpeg *.png *.webp *.bmp")])
                if path:
                    values[key].set(path)
                    show()
            show()
            ttk.Button(panel,text=title,command=choose).grid(row=1,column=i,pady=5)
        def snapshot():
            url = stream(c, self.models)
            if not url:
                return messagebox.showwarning("Снимок","Проверьте IP и шаблон RTSP",parent=w)
            result = queue.Queue()
            def read():
                image = None
                try:
                    cap = capture(url)
                    try:
                        ok, frame = cap.read()
                        if ok:
                            image = Image.fromarray(cv2.cvtColor(frame,cv2.COLOR_BGR2RGB))
                    finally:
                        cap.release()
                except cv2.error:
                    pass
                result.put(image)

            def finish():
                if result.empty():
                    w.after(100,finish)
                    return
                button.configure(state="normal",text="Получить кадр по RTSP")
                image = result.get()
                if image is None:
                    return messagebox.showwarning("Снимок","Не удалось получить кадр",parent=w)
                path = Path(self.data_dir).resolve() / "screenshots" / (uuid.uuid4().hex+".jpg")
                try:
                    path.parent.mkdir(exist_ok=True,parents=True)
                    image.save(path,quality=90)
                except OSError as error:
                    return messagebox.showerror("Снимок",str(error),parent=w)
                values["view"].set(str(path))
                show()

            button.configure(state="disabled",text="Получение кадра…")
            threading.Thread(target=read,daemon=True).start()
            w.after(100,finish)
        button = ttk.Button(panel,text="Получить кадр по RTSP",command=snapshot)
        button.grid(row=4,column=1,pady=6)
        files = tk.Listbox(panel,width=88,height=5)
        files.grid(row=2,columnspan=2,pady=5)
        for path in c.get("attachments",[]):
            files.insert("end",path)
        def attach():
            for path in filedialog.askopenfilenames(parent=w):
                files.insert("end",path)
        ttk.Button(panel,text="Добавить ссылки на файлы",command=attach).grid(row=3,column=0)
        ttk.Button(panel,text="Убрать ссылку",command=lambda:files.delete("active")).grid(row=3,column=1)
        def reveal(event):
            if files.curselection():
                path = Path(files.get("active")).parent
                if path.is_dir():
                    os.startfile(str(path))
        files.bind("<Double-1>",reveal)
        def save():
            updates = {k:v.get().strip() for k,v in values.items()}
            updates["attachments"] = list(files.get(0,"end"))
            self.commit_fields(w,[c],updates)
        ttk.Button(w,text="Сохранить",command=save).pack(side="right",padx=12,pady=8)
        ttk.Button(w,text="RTSP и снимок",command=lambda:self.legacy_dossier(w,c)).pack(side="left",padx=12)


def thumbnail(path,size):
    if path:
        try:
            with Image.open(path) as im:
                im.thumbnail(size)
                return ImageTk.PhotoImage(ImageOps.exif_transpose(im))
        except (OSError,ValueError):
            pass
