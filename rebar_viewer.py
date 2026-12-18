"""Offline desktop viewer for JSON produced by rebar_ifc.py (run on Python 3.13)."""
import argparse
import sys
from pathlib import Path

try:
    from PySide6 import QtCore as C, QtWidgets as W
except ImportError:
    from PyQt5 import QtCore as C, QtWidgets as W

from rebar_view_data import description, fmt, load_document, number, paths_for, row_text
from rebar_view_plot import AxisCanvas

Qt = C.Qt


class BarTable(C.QAbstractTableModel):
    headings = ("Марка", "Ø, мм", "Ось, мм", "Запись", "IFC #")
    def __init__(self, parent):
        super().__init__(parent)
        self.bars, self.rows = [], []

    def reset_rows(self, bars, rows):
        self.beginResetModel()
        self.bars, self.rows = bars, rows
        self.endResetModel()

    def rowCount(self, parent=C.QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=C.QModelIndex()):
        return 0 if parent.isValid() else len(self.headings)

    def headerData(self, section, orient, role=Qt.ItemDataRole.DisplayRole):
        if role == Qt.ItemDataRole.DisplayRole and orient == Qt.Orientation.Horizontal:
            return self.headings[section]

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if index.isValid() and role == Qt.ItemDataRole.DisplayRole:
            return row_text(self.bars[self.rows[index.row()]])[index.column()]


class Job(C.QThread):
    def __init__(self, func, parent):
        super().__init__(parent)
        self.func, self.result, self.error = func, None, None

    def run(self):
        try: self.result = self.func()
        except Exception as exc: self.error = f"{type(exc).__name__}: {exc}"


class Window(W.QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Арматура IFC • просмотр JSON")
        self.resize(1240, 780)
        self.path, self.doc, self.cache, self.bars, self.job = None, {}, [], [], None
        self.model = BarTable(self)
        self.table = W.QTableView()
        self.table.setModel(self.model)
        self.table.setSelectionBehavior(W.QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(W.QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(0, W.QHeaderView.ResizeMode.Stretch)
        for col, width in enumerate((0, 60, 75, 83, 88)):
            if col: self.table.setColumnWidth(col, width)
        self.name = W.QLineEdit(placeholderText="Найти марку: ASTX, ASBX…")
        self.dia, self.ctx = W.QComboBox(), W.QComboBox()
        self.ctx.setToolTip("Координаты разных IFC-контекстов не совмещаются.")
        self.detail = W.QPlainTextEdit(readOnly=True)
        self.detail.setPlaceholderText("Выбери стержень в таблице: здесь появятся его параметры и XYZ.")
        self.canvas = AxisCanvas()
        self.open_btn = W.QPushButton("Открыть JSON…")
        self.field_btn = W.QPushButton("Карта армирования…")
        self.field_btn.setToolTip("Поле фактической площади арматуры в см²/м по одному слою JSON")
        self.field_dialog = None
        self.export_sel = W.QPushButton("STEP: выбранные…")
        self.export_rows = W.QPushButton("STEP: по фильтру…")
        self.summary, self.count = W.QLabel("Откройте JSON выгрузки"), W.QLabel()
        self.shell = W.QCheckBox("Объём выбранного")
        self.shell.setToolTip("Приближённый контур по номинальному диаметру • один выбранный стержень")
        self.shell.setChecked(True)
        self.worker_note = W.QLabel()
        self.statusBar().addWidget(self.worker_note)
        for b in (self.export_rows, self.export_sel, self.field_btn): b.setEnabled(False)
        left = W.QWidget(); ll = W.QVBoxLayout(left)
        ll.addWidget(W.QLabel("<b>Ведомость стержней</b>")); ll.addWidget(self.name)
        f = W.QFormLayout(); f.addRow("Диаметр", self.dia); f.addRow("Контекст IFC", self.ctx)
        ll.addLayout(f); ll.addWidget(self.count); ll.addWidget(self.table, 3); ll.addWidget(self.detail, 1)
        right = W.QWidget(); rr = W.QVBoxLayout(right); rr.addWidget(self.canvas, 1)
        controls = W.QHBoxLayout()
        for title, fn in (("Весь вид", self.canvas.fit), ("К выделению", lambda: self.canvas.fit(True)),
                          ("Сверху", lambda: self._view(90, -90)), ("Изометрия", lambda: self._view(27, -60))):
            b = W.QPushButton(title); b.clicked.connect(lambda checked=False, cb=fn: cb()); controls.addWidget(b)
        controls.addWidget(self.shell); rr.addLayout(controls)
        rr.addWidget(W.QLabel("ЛКМ: вращать • Колесо: масштаб • Красный: выбор • Охра: неполная запись"))
        split = W.QSplitter(); split.addWidget(left); split.addWidget(right); split.setSizes([460, 750])
        central = W.QWidget(); layout = W.QVBoxLayout(central); top = W.QHBoxLayout()
        for w in (self.open_btn, self.summary): top.addWidget(w)
        top.addStretch()
        for w in (self.field_btn, self.export_sel, self.export_rows): top.addWidget(w)
        layout.addLayout(top); layout.addWidget(split); self.setCentralWidget(central)
        self.timer = C.QTimer(self); self.timer.setInterval(140); self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.filter)
        self.name.textChanged.connect(lambda *_: self.timer.start())
        for widget in (self.dia, self.ctx): widget.currentIndexChanged.connect(lambda *_: self.filter())
        self.table.selectionModel().selectionChanged.connect(self.update_selection)
        self.shell.toggled.connect(self.update_selection)
        self.open_btn.clicked.connect(self.browse)
        self.field_btn.clicked.connect(self.open_field)
        self.export_sel.clicked.connect(lambda: self.ask_export(self.selected()))
        self.export_rows.clicked.connect(lambda: self.ask_export(self.model.rows[:]))

    def open_field(self):
        if self.job is not None or not self.bars: return
        from rebar_field_dialog import FieldDialog
        if self.field_dialog is not None:
            self.field_dialog.raise_()
            return
        self.field_dialog = FieldDialog(self.doc, self.ctx.currentData(), self.path, Job, self)
        dlg = self.field_dialog
        def closed(*_):
            self.field_dialog = None
            dlg.deleteLater()
        dlg.finished.connect(closed)
        dlg.open()

    def _view(self, elev, azim):
        self.canvas.ax.view_init(elev=elev, azim=azim); self.canvas.draw_idle()

    def browse(self):
        path, _ = W.QFileDialog.getOpenFileName(self, "Выгрузка арматуры", "", "JSON (*.json)")
        if path: self.load(path)

    def run_job(self, text, func, done):
        if self.job is not None: return
        self.job = Job(func, self)
        self.worker_note.setText(text); self.open_btn.setEnabled(False)
        self.export_rows.setEnabled(False); self.export_sel.setEnabled(False); self.field_btn.setEnabled(False)
        def finish():
            job, self.job = self.job, None
            self.open_btn.setEnabled(True); self.worker_note.clear()
            try:
                if job.error:
                    W.QMessageBox.warning(self, "Операция не выполнена", job.error)
                else: done(job.result)
            finally:
                job.deleteLater(); self.enable_exports()
        self.job.finished.connect(finish); self.job.start()

    def load(self, path):
        def read():
            d = load_document(path)
            return d, [paths_for(b) for b in d["bars"]]
        def loaded(result):
            self.path = Path(path)
            self.doc, self.cache = result; self.bars = self.doc["bars"]
            self.setWindowTitle(self.path.name+" • Арматура IFC")
            for widget in (self.name, self.dia, self.ctx): widget.blockSignals(True)
            self.name.clear(); self.dia.clear(); self.ctx.clear()
            self.dia.addItem("Все диаметры", "any")
            ds = {b.get("nominal_diameter_mm") for b in self.bars}
            for d in sorted(v for v in ds if number(v)): self.dia.addItem(fmt(d)+" мм", d)
            if None in ds: self.dia.addItem("Не задан", None)
            for ctx in sorted({b.get("frame_context") for b in self.bars}, key=str):
                self.ctx.addItem(str(ctx) if ctx is not None else "Не указан", ctx)
            self.ctx.setEnabled(self.ctx.count() > 1)
            for widget in (self.name, self.dia, self.ctx): widget.blockSignals(False)
            s = self.doc.get("summary") or {}
            self.summary.setText(f"Записей: {len(self.bars)}  •  неполных: {s.get('partial_bars', '—')}  •  неразрешённых групп/ветвей: {s.get('unresolved_groups','—')}")
            self.filter()
        self.run_job("Читаю оси из JSON…", read, loaded)

    def filter(self):
        self.timer.stop()
        n, d, ctx = self.name.text().strip().casefold(), self.dia.currentData(), self.ctx.currentData()
        ids = [i for i,b in enumerate(self.bars)
               if n in str(b.get("name") or "").casefold() and b.get("frame_context") == ctx
               and (d == "any" or b.get("nominal_diameter_mm") == d)]
        self.model.reset_rows(self.bars, ids); self.detail.clear()
        self.count.setText(f"По фильтру: {len(ids)}   •   с видимой осью: {sum(bool(self.cache[i]) for i in ids)}")
        self.canvas.set_rows(self.bars, self.cache, ids); self.enable_exports()

    def selected(self):
        return sorted(self.model.rows[idx.row()] for idx in self.table.selectionModel().selectedRows())

    def enable_exports(self):
        self.field_btn.setEnabled(self.job is None and bool(self.bars) and self.ctx.currentData() is not None)
        self.export_sel.setEnabled(self.job is None and bool(self.selected()))
        self.export_rows.setEnabled(self.job is None and bool(self.model.rows))

    def update_selection(self, *_):
        ids = self.selected()
        self.detail.setPlainText(description(self.bars[ids[0]]) if len(ids) == 1
                                 else (f"Выбрано стержней: {len(ids)}" if ids else ""))
        self.canvas.select(self.bars, self.cache, ids, self.shell.isChecked())
        self.enable_exports()

    def ask_export(self, ids):
        if not ids: return
        proposed = str(self.path.with_name(self.path.stem+"_bars.stp"))
        target, _ = W.QFileDialog.getSaveFileName(self, f"STEP: {len(ids)} записей", proposed,
                    "STEP (*.stp *.step)", options=W.QFileDialog.Option.DontConfirmOverwrite)
        if not target: return
        target = Path(target)
        if not target.suffix: target = target.with_suffix(".stp")
        if target.suffix.lower() not in (".stp", ".step"):
            W.QMessageBox.warning(self,"Требуется STEP","Укажите расширение .stp или .step."); return
        force = target.exists()
        if force and W.QMessageBox.question(self,"Замена файла", f"Заменить существующий {target.name}?",
                W.QMessageBox.StandardButton.Yes | W.QMessageBox.StandardButton.No,
                W.QMessageBox.StandardButton.No) != W.QMessageBox.StandardButton.Yes: return
        self.export(ids, target, force)

    def export(self, ids, target, force=False):
        document = self.doc
        def write():
            from rebar_step import export_step
            return export_step(document, target, selected_indices=ids, force=force)
        def written(r):
            msg = f"Создано тел: {r['exported']}. Пропущено записей: {r['skipped']}.\n{target}"
            if r.get("unresolved_groups"): msg += f"\nНеразрешённые группы/ветви в исходном JSON: {r['unresolved_groups']}."
            if r["skipped"]:
                msg += "\n" + "\n".join(f"{e.get('id', '?')}: {e.get('reason', '?')}" for e in r.get("issues", [])[:8])
            (W.QMessageBox.warning if r["skipped"] or r.get("unresolved_groups") else W.QMessageBox.information)(self, "Результат STEP", msg)
        self.run_job("Формирую твёрдые тела STEP…",
                     write, written)

    def closeEvent(self, event):
        if self.job is not None:
            event.ignore(); self.worker_note.setText("Дождитесь окончания операции перед закрытием."); return
        super().closeEvent(event)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Просмотрщик JSON и экспорт объёмных стержней в STEP")
    parser.add_argument("json", nargs="?", help="файл из команды extract")
    args = parser.parse_args(argv)
    app = W.QApplication.instance() or W.QApplication(sys.argv[:1])
    win = Window(); win.show()
    if args.json: C.QTimer.singleShot(0, lambda: win.load(args.json))
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
