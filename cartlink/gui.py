"""CartLink SMS - graphical interface (tkinter)."""
import hashlib
import os
import queue
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from tkinter.scrolledtext import ScrolledText

from . import __version__
from . import driver
from . import protocol as P

SIZES = ["Auto", "32", "64", "128", "256", "512", "1024"]


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("CartLink SMS %s" % __version__)
        self.minsize(620, 560)
        self.q = queue.Queue()
        self.busy = False
        self._t0 = 0
        self._build()
        self.after(50, self._poll)
        self.after(200, self._auto_refresh)

    def _auto_refresh(self):
        self.refresh_status()                 # skipped while an operation runs
        self.after(2000, self._auto_refresh)

    # ---------------------------------------------------------------- UI
    def _build(self):
        pad = {"padx": 8, "pady": 4}
        root = ttk.Frame(self, padding=10)
        root.pack(fill="both", expand=True)

        # status
        top = ttk.Frame(root)
        top.pack(fill="x")
        self.status_dot = tk.Label(top, text="●", font=("Segoe UI", 14), fg="#999")
        self.status_dot.pack(side="left")
        self.status_lbl = ttk.Label(top, text="Recherche du dumper...")
        self.status_lbl.pack(side="left", padx=4)
        ttk.Button(top, text="Actualiser", command=self.refresh_status).pack(side="right")
        self.b_driver = ttk.Button(top, text="Installer le pilote", command=self.do_driver)
        self.b_driver.pack(side="right", padx=4)

        # cartridge info
        box = ttk.LabelFrame(root, text="Cartouche", padding=6)
        box.pack(fill="x", pady=(8, 4))
        ttk.Label(box, text="Mapper :").grid(row=0, column=0, sticky="w", **pad)
        self.mapper = ttk.Combobox(box, state="readonly", width=38,
                                   values=[v[1] for v in P.MAPPERS.values()])
        self.mapper.current(0)
        self.mapper.grid(row=0, column=1, sticky="w", **pad)
        self.b_info = ttk.Button(box, text="Lire les infos", command=self.do_info)
        self.b_info.grid(row=0, column=2, sticky="e", **pad)
        self.info_flash = ttk.Label(box, text="Flash : -")
        self.info_flash.grid(row=1, column=0, columnspan=3, sticky="w", padx=8)
        self.info_head = ttk.Label(box, text="En-tête : -")
        self.info_head.grid(row=2, column=0, columnspan=3, sticky="w", padx=8)
        box.columnconfigure(2, weight=1)

        # ROM
        rom = ttk.LabelFrame(root, text="ROM", padding=6)
        rom.pack(fill="x", pady=4)
        ttk.Label(rom, text="Taille (Ko) :").grid(row=0, column=0, sticky="w", **pad)
        self.size = ttk.Combobox(rom, state="readonly", width=8, values=SIZES)
        self.size.current(0)
        self.size.grid(row=0, column=1, sticky="w", **pad)
        self.b_dump = ttk.Button(rom, text="Dumper la ROM...", command=self.do_dump)
        self.b_dump.grid(row=0, column=2, sticky="ew", **pad)
        self.b_flash = ttk.Button(rom, text="Flasher un fichier...", command=self.do_flash)
        self.b_flash.grid(row=1, column=2, sticky="ew", **pad)
        self.b_erase = ttk.Button(rom, text="Effacer la flash", command=self.do_erase)
        self.b_erase.grid(row=1, column=1, sticky="ew", **pad)
        ttk.Label(rom, text="(cartouches flash uniquement)", foreground="#777").grid(
            row=1, column=0, sticky="w", **pad)
        rom.columnconfigure(2, weight=1)

        # SRAM
        sram = ttk.LabelFrame(root, text="Sauvegarde (SRAM)", padding=6)
        sram.pack(fill="x", pady=4)
        ttk.Label(sram, text="Taille (Ko) :").grid(row=0, column=0, sticky="w", **pad)
        self.sram_size = ttk.Combobox(sram, state="readonly", width=8, values=["8", "16", "32"])
        self.sram_size.current(0)
        self.sram_size.grid(row=0, column=1, sticky="w", **pad)
        self.b_sram_r = ttk.Button(sram, text="Lire la SRAM...", command=self.do_sram_dump)
        self.b_sram_r.grid(row=0, column=2, sticky="ew", **pad)
        self.b_sram_w = ttk.Button(sram, text="Écrire la SRAM...", command=self.do_sram_write)
        self.b_sram_w.grid(row=0, column=3, sticky="ew", **pad)
        sram.columnconfigure(2, weight=1)
        sram.columnconfigure(3, weight=1)

        # progress + log
        self.progress = ttk.Progressbar(root, maximum=1000)
        self.progress.pack(fill="x", pady=(8, 2))
        self.prog_lbl = ttk.Label(root, text="")
        self.prog_lbl.pack(anchor="w")
        self.log = ScrolledText(root, height=10, state="disabled", font=("Consolas", 9))
        self.log.pack(fill="both", expand=True, pady=(4, 0))

        self.buttons = [self.b_driver, self.b_info, self.b_dump, self.b_flash, self.b_erase, self.b_sram_r, self.b_sram_w]

    def write_log(self, msg):
        self.log.configure(state="normal")
        self.log.insert("end", time.strftime("%H:%M:%S  ") + msg + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    def mapper_value(self):
        return list(P.MAPPERS.values())[self.mapper.current()][0]

    # ---------------------------------------------------------- worker
    def run(self, label, fn, done=None):
        if self.busy:
            return
        self.busy = True
        for b in self.buttons:
            b.state(["disabled"])
        self.progress["value"] = 0
        self.prog_lbl["text"] = label
        self._t0 = time.time()
        self.write_log(label)

        def progress(cur, total):
            self.q.put(("progress", cur, total))

        def log(msg):
            self.q.put(("log", msg))

        def target():
            try:
                res = fn(progress, log)
                self.q.put(("done", done, res))
            except Exception as e:  # noqa: BLE001 - show every error to the user
                self.q.put(("error", e))

        threading.Thread(target=target, daemon=True).start()

    def _poll(self):
        try:
            while True:
                item = self.q.get_nowait()
                kind = item[0]
                if kind == "progress":
                    cur, total = item[1], item[2]
                    self.progress["value"] = 1000 * cur / max(total, 1)
                    rate = cur / max(time.time() - self._t0, 1e-3) / 1024
                    self.prog_lbl["text"] = "%d %%   (%.0f Ko/s)" % (100 * cur // max(total, 1), rate)
                elif kind == "log":
                    self.write_log(item[1])
                elif kind in ("done", "error"):
                    self.busy = False
                    for b in self.buttons:
                        b.state(["!disabled"])
                    if kind == "done":
                        self.progress["value"] = 1000
                        self.prog_lbl["text"] = "Terminé en %.1f s" % (time.time() - self._t0)
                        if item[1]:
                            item[1](item[2])
                    else:
                        self.progress["value"] = 0
                        self.prog_lbl["text"] = "Erreur"
                        self.write_log("ERREUR : %s" % item[1])
                        messagebox.showerror("CartLink SMS", str(item[1]))
                    self.refresh_status()
        except queue.Empty:
            pass
        self.after(50, self._poll)

    # ---------------------------------------------------------- actions
    def refresh_status(self):
        if self.busy:
            return
        try:
            ok = P.device_present()
        except Exception:  # noqa: BLE001
            ok = False
        try:
            has_driver = ok or driver.driver_installed()
        except Exception:  # noqa: BLE001
            has_driver = False
        self.b_driver["text"] = "Réinstaller le pilote" if has_driver else "Installer le pilote"
        self.status_dot["fg"] = "#2a9d3a" if ok else "#c0392b"
        if ok:
            self.status_lbl["text"] = "Dumper connecté (SMSdumper v2)"
        elif has_driver:
            self.status_lbl["text"] = "Dumper non détecté : branche-le et allume-le"
        else:
            self.status_lbl["text"] = "Pilote non installé : clique sur « Installer le pilote »"

    def do_driver(self):
        if not messagebox.askyesno(
                "Installer le pilote",
                "Installer le pilote WinUSB du dumper (USB 0483:5740) ?\n\n"
                "Windows va demander l'autorisation administrateur. Comme Zadig, l'installation "
                "crée un certificat local pour signer ce pilote (sa clé privée est détruite "
                "aussitôt après)."):
            return

        def done(msg):
            self.write_log("Pilote : " + msg)
            messagebox.showinfo("CartLink SMS", "Pilote : %s.\n\nSi le dumper est branché, "
                                "éteins-le et rallume-le." % msg)

        self.run("Installation du pilote...", lambda p, log: driver.install_driver(log), done)

    def do_info(self):
        m = self.mapper_value()
        self.run("Lecture des infos...", lambda p, l: P.op_info(m), self._show_info)

    def _show_info(self, info):
        man, dev = info["flash_id"]
        if info["flash_name"]:
            self.info_flash["text"] = "Flash : %s (%d Ko)  [%02X %02X]" % (
                info["flash_name"], info["flash_kb"], man, dev)
        else:
            self.info_flash["text"] = "Flash : pas de flash reconnue [%02X %02X] (cartouche ROM ?)" % (man, dev)
        h = info["header"]
        if h:
            self.info_head["text"] = "En-tête : produit %s v%d, %s, taille déclarée %s Ko, checksum 0x%04X" % (
                h["product"], h["version"], h["region"], h["size_kb"], h["checksum"])
        else:
            self.info_head["text"] = "En-tête : pas de 'TMR SEGA' (jeu japonais / SG-1000, ou pas de cartouche)"
        self.write_log(self.info_flash["text"])
        self.write_log(self.info_head["text"])

    def do_dump(self):
        m = self.mapper_value()
        size = None if self.size.get() == "Auto" else int(self.size.get())

        def done(rom):
            h = P.header_info(rom)
            ext = P.rom_extension(rom)
            console = "Game Gear" if ext == ".gg" else "Master System"
            self.write_log("Lu : %d Ko, jeu %s%s" % (len(rom) // 1024, console,
                                                       "" if h else " (pas d'en-tête 'TMR SEGA')"))
            path = filedialog.asksaveasfilename(
                title="Enregistrer la ROM (%s)" % console, defaultextension=ext,
                initialfile=("dump" + ext),
                filetypes=[("ROM " + console, "*" + ext), ("ROM Master System / Game Gear", "*.sms *.gg"),
                           ("Tous", "*.*")])
            if not path:
                self.write_log("Dump non enregistré.")
                return
            with open(path, "wb") as f:
                f.write(rom)
            self.write_log("Enregistré : %s" % path)
            self.write_log("SHA-1 : %s" % hashlib.sha1(rom).hexdigest())
            ok = P.checksum_ok(rom, h)
            if ok is not None:
                self.write_log("Checksum de l'en-tête : %s" % ("OK" if ok else "DIFFÉRENT"
                               + (" (normal pour certains jeux Game Gear japonais)" if ext == ".gg" else "")))

        self.run("Dump de la ROM...", lambda p, log: P.op_dump(m, size, p), done)

    def do_flash(self):
        path = filedialog.askopenfilename(title="Fichier à flasher",
                                          filetypes=[("ROM Master System / Game Gear", "*.sms *.gg *.bin *.sg"),
                                                     ("Tous", "*.*")])
        if not path:
            return
        data = open(path, "rb").read()
        if not messagebox.askyesno(
                "Flasher la cartouche",
                "La cartouche va être ENTIÈREMENT EFFACÉE puis réécrite avec :\n\n%s\n(%d Ko)\n\nContinuer ?"
                % (os.path.basename(path), len(data) // 1024), icon="warning"):
            return
        self.run("Flash de %s..." % os.path.basename(path),
                 lambda p, log: P.op_flash(data, p, log),
                 lambda _: messagebox.showinfo("CartLink SMS", "Flash terminé et vérifié."))

    def do_erase(self):
        if not messagebox.askyesno("Effacer la flash", "Effacer TOUTE la cartouche flash ?", icon="warning"):
            return
        self.run("Effacement...", lambda p, log: P.op_erase(log))

    def do_sram_dump(self):
        path = filedialog.asksaveasfilename(title="Enregistrer la sauvegarde", defaultextension=".sav",
                                            filetypes=[("Sauvegarde", "*.sav"), ("Tous", "*.*")])
        if not path:
            return
        size = int(self.sram_size.get())

        def job(p, log):
            data = P.op_sram_dump(size, p)
            with open(path, "wb") as f:
                f.write(data)

        self.run("Lecture de la SRAM...", job, lambda _: self.write_log("Enregistré : %s" % path))

    def do_sram_write(self):
        path = filedialog.askopenfilename(title="Sauvegarde à écrire",
                                          filetypes=[("Sauvegarde", "*.sav *.ssm *.bin"), ("Tous", "*.*")])
        if not path:
            return
        data = open(path, "rb").read()
        if not messagebox.askyesno("Écrire la SRAM", "Remplacer la sauvegarde de la cartouche ?", icon="warning"):
            return
        self.run("Écriture de la SRAM...", lambda p, log: P.op_sram_write(data, p),
                 lambda _: self.write_log("SRAM écrite et vérifiée"))


def main():
    App().mainloop()


if __name__ == "__main__":
    main()
