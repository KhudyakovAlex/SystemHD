"""Окно эмулятора: параметры контроллера и клеммы HD1407."""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from .device import Device, Point


_CODES = {0: "AI", 1: "AO", 3: "BI", 4: "BO"}


class Window:
    def __init__(self, device: Device, bind: str, port: int, *, present: bool = True) -> None:
        self.device = device
        self.bind = bind
        self.port = port
        self.root = tk.Tk()
        self.root.title("SystemeHD — эмулятор контроллера")
        self.root.minsize(960, 640)
        self.name = tk.StringVar(value=device.name)
        self.status = tk.StringVar(value="запуск")
        self._rows: dict[tuple[int, int], dict] = {}
        self._drag: set[tuple[int, int]] = set()
        self._log_shown = ""
        self._after: str | None = None
        self._suspend = True
        self._build()
        self._suspend = False
        if present:
            self.root.state("zoomed")
            self.root.lift()
        else:
            self.root.withdraw()
        self.root.protocol("WM_DELETE_WINDOW", self.root.quit)
        self._after = self.root.after(400, self._tick)

    def _build(self) -> None:
        panes = ttk.Panedwindow(self.root, orient="horizontal")
        panes.pack(fill="both", expand=True)
        main = ttk.Frame(panes)
        journal_box = ttk.LabelFrame(panes, text="Журнал", padding=4)
        panes.add(main, weight=3)
        panes.add(journal_box, weight=1)

        top = ttk.Frame(main, padding=8)
        top.pack(fill="x")
        ttk.Label(top, textvariable=self.status).pack(side="left")

        form = ttk.LabelFrame(main, text="Контроллер", padding=8)
        form.pack(fill="x", padx=8)
        ttk.Label(form, text="Имя").grid(row=0, column=0, sticky="w")
        ttk.Entry(form, textvariable=self.name, width=16).grid(row=0, column=1, padx=4)
        ttk.Button(form, text="Записать", command=self._save).grid(row=0, column=2, padx=6)
        ttk.Label(form, text=f"instance {self.device.instance}").grid(row=0, column=3, padx=12)
        ttk.Label(form, text=f"UDP {self.port}").grid(row=0, column=4, padx=6)
        ttk.Label(form, text="HD1407").grid(row=0, column=5, padx=6)

        line = ttk.LabelFrame(main, text="Входы и выходы", padding=8)
        line.pack(fill="both", expand=True, padx=8, pady=8)
        head = ttk.Frame(line)
        head.pack(fill="x")
        for text, width in (("Тип", 22), ("Имя", 8), ("Объект", 8), ("Значение", 36)):
            ttk.Label(head, text=text, width=width).pack(side="left")
        holder = ttk.Frame(line)
        holder.pack(fill="both", expand=True)
        self.canvas = tk.Canvas(holder, highlightthickness=0)
        scroll = ttk.Scrollbar(holder, command=self.canvas.yview)
        self.devices = ttk.Frame(self.canvas)
        self.canvas.create_window((0, 0), window=self.devices, anchor="nw")
        self.devices.bind("<Configure>", lambda _event: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.configure(yscrollcommand=scroll.set)
        self.canvas.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        self.canvas.bind("<MouseWheel>", self._wheel)
        for key, point in self.device.points.items():
            self._rows[key] = self._make_row(point)

        bottom = ttk.Frame(main, padding=8)
        bottom.pack(fill="x")
        ttk.Button(bottom, text="Сброс значений", command=self.device.reset_values).pack(side="left")

        self.journal = tk.Text(journal_box, wrap="none", state="disabled", width=36)
        journal_scroll = ttk.Scrollbar(journal_box, command=self.journal.yview)
        self.journal.configure(yscrollcommand=journal_scroll.set)
        self.journal.pack(side="left", fill="both", expand=True)
        journal_scroll.pack(side="right", fill="y")

    def _make_row(self, point: Point) -> dict:
        spec = point.spec
        key = (spec.object_type, spec.instance)
        frame = tk.Frame(self.devices, padx=2, pady=2)
        frame.pack(fill="x")
        title = tk.Label(frame, text=_title(spec.name, spec.object_type), width=22, anchor="w")
        title.pack(side="left")
        tk.Label(frame, text=spec.name, width=8, anchor="w").pack(side="left")
        code = _CODES.get(spec.object_type, str(spec.object_type))
        tk.Label(frame, text=f"{code} {spec.instance}", width=8, anchor="w").pack(side="left")
        text = tk.StringVar()
        if spec.analog:
            var: tk.Variable = tk.DoubleVar(value=float(point.present()))
            scale = ttk.Scale(frame, from_=0, to=10, variable=var, length=220, command=lambda _value: self._commit(key))
            scale.pack(side="left", padx=6)
            scale.bind("<ButtonPress-1>", lambda _event: self._drag.add(key))
            scale.bind("<ButtonRelease-1>", lambda _event: self._drag.discard(key))
            scale.bind("<MouseWheel>", self._wheel)
            text.set(f"{float(point.present()):.1f}")
        else:
            var = tk.IntVar(value=int(point.present()))
            check = ttk.Checkbutton(frame, variable=var, command=lambda: self._commit(key))
            check.pack(side="left", padx=6)
            check.bind("<MouseWheel>", self._wheel)
            text.set("замкнут" if point.present() else "разомкнут")
        tk.Label(frame, textvariable=text, width=12, anchor="w").pack(side="left")
        for widget in frame.winfo_children():
            widget.bind("<MouseWheel>", self._wheel)
        frame.bind("<MouseWheel>", self._wheel)
        return {"var": var, "text": text, "analog": spec.analog}

    def _save(self) -> None:
        self.device.rename(self.name.get())
        self.name.set(str(self.device.panel_state()["name"]))

    def _commit(self, key: tuple[int, int]) -> None:
        if self._suspend:
            return
        self.device.set_present(key[0], key[1], float(self._rows[key]["var"].get()))

    def _tick(self) -> None:
        state = self.device.panel_state()
        values = state["values"]
        self._suspend = True
        try:
            for key, row in self._rows.items():
                value = values[key]
                if row["analog"]:
                    row["text"].set(f"{float(value):.1f}")
                    if key in self._drag:
                        continue
                    shown = min(10.0, max(0.0, float(value)))
                    if abs(float(row["var"].get()) - shown) >= 0.05:
                        row["var"].set(shown)
                else:
                    current = 1 if value else 0
                    row["text"].set("замкнут" if current else "разомкнут")
                    if int(row["var"].get()) != current:
                        row["var"].set(current)
        finally:
            self._suspend = False
        self.status.set(f"в сети udp {self.bind}:{self.port}; {state['name']}; instance {self.device.instance}")
        shown = "\n".join(state["log"])
        if shown != self._log_shown:
            self._log_shown = shown
            self.journal.configure(state="normal")
            self.journal.delete("1.0", "end")
            self.journal.insert("1.0", shown)
            self.journal.configure(state="disabled")
            self.journal.see("end")
        self._after = self.root.after(400, self._tick)

    def _wheel(self, event: tk.Event) -> None:
        self.canvas.yview_scroll(int(-event.delta / 120), "units")

    def run(self) -> None:
        self.root.mainloop()

    def close(self) -> None:
        if self._after is not None:
            try:
                self.root.after_cancel(self._after)
            except tk.TclError:
                pass
            self._after = None
        try:
            self.root.destroy()
        except tk.TclError:
            pass


def _title(name: str, object_type: int) -> str:
    if object_type == 3:
        return "дискретный вход"
    if object_type == 0:
        return "универсальный вход"
    if object_type == 4:
        return "дискретный выход"
    if name.startswith("VO"):
        return "выход напряжения"
    return "аналоговый выход"
