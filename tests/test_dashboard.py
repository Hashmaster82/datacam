import tempfile
import time
import numpy as np
import unittest
from unittest.mock import patch
import tkinter as tk
from pathlib import Path
from datacam import app as main, video


class Tests(unittest.TestCase):
    def test_first_launch(self):
        with tempfile.TemporaryDirectory() as folder:
            data = str(Path(folder) / "Datacam")
            with patch.object(main, "DEFAULT_DATA_DIR", data), patch.object(
                main, "SETTINGS_JSON", str(Path(folder) / "settings.json")
            ):
                self.assertEqual(main.load_settings()["data_dir_path"], data)
                self.assertTrue(main.load_models(data))
                self.assertTrue((Path(data) / "models.json").is_file())
                self.assertEqual(main.load_cameras(data), [])

    def test_probe(self):
        cam = dict(ip="10.0.0.1", model="test", stream_user="a@", stream_pass="b#", use_stream=True)
        models = {"test":{"rtsp_template":"rtsp://{user}:{password}@{ip}:554/1"}}
        url = video.stream(cam, models)
        self.assertEqual(url,"rtsp://a%40:b%23@10.0.0.1:554/1")
        self.assertFalse(video.stream(cam,models,True))
        with patch("datacam.video.capture") as cap, patch("datacam.video.socket.create_connection") as connect:
            cap.return_value.read.return_value = True, None
            self.assertEqual(video.probe(url,cam["ip"]),video.ONLINE)
            cap.return_value.read.return_value = False, None
            self.assertEqual(video.probe(url,cam["ip"]),video.WARNING)
            connect.side_effect = TimeoutError
            self.assertEqual(video.probe(url,cam["ip"]),video.OFFLINE)

    def test_local_video(self):
        with tempfile.TemporaryDirectory() as d:
            path = str(Path(d)/"test.avi")
            writer = video.cv2.VideoWriter(path,video.cv2.VideoWriter_fourcc(*"MJPG"),10,(128,72))
            for i in range(20):
                writer.write(np.full((72,128,3), i*10, dtype=np.uint8))
            writer.release()
            self.assertEqual(video.probe(path,""), video.ONLINE)

    def test_app(self):
        with tempfile.TemporaryDirectory() as d, patch.object(main,"SETTINGS_JSON",str(Path(d)/"settings.json")):
            main.save_settings({"data_dir_path":d})
            main.ensure_data_files_exist(d)
            main.save_cameras([dict(line=str(i),ip="",model="demo") for i in range(3)],d)
            root = tk.Tk()
            self.addCleanup(lambda: root.destroy() if not closed else None)
            closed = False
            app = main.CameraApp(root)
            root.withdraw()
            root.update()
            self.assertEqual(app.tree.column("#1","id"), "health")
            self.assertEqual(app.tree["displaycolumns"], (
                "health", "line", "ip", "model", "comment", "sn", "mac", "fw",
                "web_user", "web_pass", "stream_user", "stream_pass",
            ))
            # Keep the comment visible at the right edge for the tooltip test.
            app.tree.configure(displaycolumns=("health", "name", "line", "ip",
                                                "model", "success", "comment"))
            app.cameras[0]["comment"] = "W"*500
            app.cameras[1]["comment"] = "Short"
            app.cameras[0]["name"] = "W"*18
            app.refresh_table()
            self.assertEqual(app.tree.column("comment","width"),220)
            self.assertGreater(app.tree.column("name","width"),180)
            self.assertFalse(app.tree.column("comment","stretch"))
            self.assertEqual(app.actions.grid_info()["column"],1)
            root.attributes("-alpha",0)
            root.state("normal")
            root.geometry("900x600")
            root.deiconify()
            root.update()
            app.show_info()
            root.update()
            dialog = root.grab_current()
            self.assertEqual(dialog.title(), "О программе")
            dialog.focus_force()
            root.update()
            dialog.event_generate("<Escape>")
            root.update()
            self.assertIsNone(root.grab_current())
            root.update()
            with patch.object(main, "monitor_work_area", return_value=(0,0,1280,680)), \
                    patch.object(main.CameraDossierWindow, "load_screenshot"):
                detail = main.CameraDossierWindow(root, app.cameras[0], app.models, d, app.cameras)
                root.update()
                win = detail.window
                self.assertGreaterEqual(win.winfo_y(), 0)
                self.assertLessEqual(win.winfo_rooty()+win.winfo_height(), 680)
                win.destroy()
            app.place_action_buttons()
            root.update_idletasks()
            x = app.rtsp_buttons[0].winfo_rootx()
            app.tree.xview_moveto(1)
            root.update()
            app.place_action_buttons()
            root.update_idletasks()
            self.assertGreater(app.tree.xview()[0],0)
            self.assertEqual(app.rtsp_buttons[0].winfo_rootx(),x)
            self.assertGreater(app.web_buttons[0].winfo_rootx(),x)
            self.assertEqual(app.web_buttons[1].winfo_y(),app.tree.bbox("1")[1]+2)
            self.assertLessEqual(app.tree.column("comment","width"),220)
            for row in ("0", "1"):
                cx, cy, cw, ch = app.tree.bbox(row, "comment")
                app.tree.event_generate("<Motion>", x=cx+cw//2, y=cy+ch//2)
                root.after(420, root.quit)
                root.mainloop()
                if row == "0":
                    self.assertIsNotNone(app.tooltip)
                    self.assertEqual(app.tooltip.winfo_children()[0]["text"], "W"*500)
                else:
                    self.assertIsNone(app.tooltip)
            app.tree.event_generate("<Leave>")
            self.assertIsNone(app.tip_row)
            root.withdraw()
            app.tree.selection_set("0","1")
            self.assertEqual(len(app.selected()),2)
            app.open_wall()
            wall = app.wall
            wall.window.withdraw()
            for n in range(1,5):
                wall.size.set(n)
                wall.build()
                self.assertEqual(len(wall.labels), n*n)
            feed = unittest.mock.Mock(frame=np.zeros((120,160,3),dtype=np.uint8))
            wall.feeds["mock"] = feed
            wall.urls[0] = "mock"
            wall.paint()
            self.assertIsNotNone(wall.labels[0].photo)
            wall.full(True)
            wall.full(False)
            with patch("datacam.video.simpledialog.askstring",return_value="test"):
                wall.save()
            wall.load(None)
            wall.window.destroy()
            app.passport(app.cameras[0])
            app.commit_fields(root.grab_current(),app.selected(),{"site":"abc"})
            self.assertEqual(main.load_cameras(d)[1]["site"],"abc")
            app.search_var.set("abc")
            self.assertEqual(len(app.tree.get_children()),2)
            key = app.key(app.cameras[0])
            for index, state in enumerate((video.ONLINE,video.OFFLINE,video.ONLINE)):
                def simulate(url, address, on_frame):
                    if state == video.ONLINE:
                        on_frame(np.full((540,960,3),index*100,dtype=np.uint8))
                    return state
                with patch("datacam.dashboard.probe",side_effect=simulate) as probe:
                    app.tree.set("0", "name", "stale")
                    if index == 0:
                        root.deiconify()
                        root.update()
                        app.tree.focus_force()
                        root.update()
                        app.tree.event_generate("<F5>")
                    else:
                        app.refresh_button.invoke()
                    self.assertEqual(app.tree.set("0","name"), app.cameras[0]["name"])
                    self.assertEqual(app.pending, len(app.cameras))
                    app.refresh_button.invoke()
                    deadline = time.monotonic()+2
                    while app.pending and time.monotonic()<deadline:
                        time.sleep(.01)
                        app.poll()
                self.assertEqual(probe.call_count, len(app.cameras))
                self.assertEqual(app.tree.set("0","health"),state)
                self.assertTrue(app.tree.item("0","image"))
                if index == 0:
                    first = app.previews[key][0]
                elif index == 1:
                    self.assertEqual(app.previews[key][0],first)
                else:
                    self.assertNotEqual(app.previews[key][0],first)
            app.refresh_table()
            root.deiconify()
            app.tree.xview_moveto(0)
            root.update()
            self.assertTrue(app.tree.item("0","image"))
            x,y,w,h = app.tree.bbox("0","#0")
            image_pixels = [px for px in range(x, x+w)
                            if app.tree.identify_element(px, y+h//2) in ("image", "Treeitem.image")]
            self.assertEqual(len(image_pixels), app.previews[key][1].width())
            self.assertGreaterEqual(min(image_pixels)-x, 4)
            self.assertGreaterEqual(app.tree.bbox("0","health")[0]-max(image_pixels), 4)
            app.tree.event_generate("<Motion>",x=x+w//2,y=y+h//2)
            root.after(450,root.quit)
            root.mainloop()
            self.assertEqual(app.tooltip.photo.width(),640)
            self.assertEqual(app.tooltip.photo.height(),360)
            app.tree.event_generate("<Leave>")
            self.assertIsNone(app.tooltip)
            root.withdraw()
            self.assertEqual(len(app.log.read_text(encoding="utf8").splitlines()),9)
            self.assertTrue(app.last)
            app.tree.configure(displaycolumns=("name","model"))
            app.place_action_buttons()
            app.dark.set(True)
            app.theme()
            app.columns_dialog()
            app.history()
            app.close_dashboard()
            closed = True
            root2 = tk.Tk()
            try:
                app2 = main.CameraApp(root2)
                root2.withdraw()
                self.assertTrue(app2.dark.get())
                self.assertEqual(app2.tree["displaycolumns"],("name","model"))
                self.assertEqual(app.last,app2.last)
                app2.open_wall()
                app2.wall.choice.set("test")
                app2.wall.load(None)
                self.assertEqual(app2.wall.slots[0][0],app2.cameras[0]["uid"])
            finally:
                root2.destroy()


if __name__ == "__main__":
    unittest.main()
