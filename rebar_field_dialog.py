"""Offline field-map dialog. Only explicit layer selections become calculations."""
import csv
import math
import os
import tempfile
from pathlib import Path

import numpy as np
from matplotlib import colormaps
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
from matplotlib.figure import Figure
from matplotlib.ticker import MaxNLocator
try:
    from PySide6 import QtCore as C, QtWidgets as W
except ImportError:
    from PyQt5 import QtCore as C, QtWidgets as W

from rebar_field import compute_field

PLANES = {"XY": "Z", "XZ": "Y", "YZ": "X"}
REASONS = {
    "bars_total": "Записей в файле", "bars_context": "В этом контексте",
    "bars_named": "После фильтра марки", "bars_contributing": "Учтено стержней",
    "segments_contributing": "Учтено прямых участков", "cells_with_data": "Ячеек с данными",
    "bars_invalid_record": "Некорректных записей", "bars_context_unknown": "Без распознанного контекста",
    "bars_other_context": "В других контекстах", "bars_other_name": "Другой марки",
    "bars_ambiguous_id": "Без уникального ID", "bars_partial": "Неполных/с замечаниями",
    "bars_bad_diameter": "Без пригодного диаметра", "bars_bad_axis": "Без точной оси",
    "bars_invalid_geometry": "С некорректной геометрией", "bars_self_overlap": "С самоналожением оси",
    "segments_curved": "Дуговых участков (не учтены)", "segments_outside_band": "Участков вне слоя",
    "segments_nonplanar": "Не параллельны плоскости слоя", "segments_degenerate": "Вырожденных участков",
    "segments_off_direction": "Другого направления", "segments_outside_bounds": "Вне границ сетки",
    "source_unresolved_groups": "Неразрешённые группы/ветви (весь файл)",
    "unresolved_groups": "Неразрешённые группы/ветви (весь файл)",
}

def _num(v):
    return f"{v:g}"

def _input(text, label):
    try:
        value = float(text.strip().replace(",", "."))
        if math.isfinite(value): return value
    except ValueError:
        pass
    raise ValueError(f"{label}: введите число в миллиметрах.")

def _axis_labels(r):
    a,b = r["plane"]
    return (a,b) if r["angle_deg"] == 0 else ("U","V")

def _band_title(r):
    normal = PLANES[r["plane"]]
    lo, hi = r["z_range"]
    return f"{_num(lo)} ≤ {normal} < {_num(hi)} мм"

def write_field_csv(result, target):
    """UTF-8 BOM CSV for Excel. Empty As = no accepted contribution, never a zero."""
    p=Path(target); tmp=None
    try:
        with tempfile.NamedTemporaryFile(mode="w",dir=p.parent,delete=False,encoding="utf-8-sig",newline="") as f:
            tmp=Path(f.name); out=csv.writer(f, delimiter=";")
            out.writerow(["context","plane","normal_axis","band_min_incl_mm","band_max_excl_mm","angle_deg",
                          "direction_uv","dir_tolerance_deg","mark_filter","cell_mm","u0_mm","v0_mm",
                          "u1_mm","v1_mm","As_cm2_per_m","has_data"])
            dx=result["cell_mm"]; ox,oy=result["origin"]; mark=result.get("name") or ""
            if mark.lstrip().startswith(("=","+","-","@")): mark="'"+mark
            common=(result["context"],result["plane"],result["normal_axis"],*result["z_range"],result["angle_deg"],
                    "U" if result["direction"] in ("U","X") else "V",result["tolerance_deg"],mark,dx)
            for j,row in enumerate(result["values"]):
                for i,value in enumerate(row):
                    out.writerow((*common,ox+i*dx,oy+j*dx,ox+(i+1)*dx,oy+(j+1)*dx,
                                  "" if value is None else value, int(value is not None)))
        os.replace(tmp,p)
    finally:
        if tmp is not None: tmp.unlink(missing_ok=True)

class FieldCanvas(FigureCanvasQTAgg):
    def __init__(self):
        super().__init__(Figure(figsize=(6, 4), facecolor="white"))
        self.field=None; self.inspect_cell=None
        self.mpl_connect("motion_notify_event",self._hover)
        self.mpl_connect("button_press_event",self._hover)
        self.placeholder("Введите границы одного слоя\nи нажмите «Построить».")

    def _hover(self, event):
        if self.field is None or self.inspect_cell is None: return
        r=self.field
        if not self.figure.axes or event.inaxes is not self.figure.axes[0] or event.xdata is None or event.ydata is None:
            self.inspect_cell("Наведите курсор на ячейку, чтобы увидеть значение."); return
        ox,oy=r["origin"]; dx=r["cell_mm"]
        i,j=math.floor((event.xdata-ox)/dx),math.floor((event.ydata-oy)/dx)
        ny,nx=r["shape"]
        if not (0<=i<nx and 0<=j<ny):
            self.inspect_cell("За пределами сетки."); return
        a,b=_axis_labels(r); v=r["values"][j][i]
        value="Нет учтённых данных" if v is None else f"As = {v:.5g} см²/м"
        self.inspect_cell(f"{a}: {_num(ox+i*dx)}…{_num(ox+(i+1)*dx)}; "
                          f"{b}: {_num(oy+j*dx)}…{_num(oy+(j+1)*dx)} мм. {value}.")

    def placeholder(self, message):
        self.field=None
        if self.inspect_cell is not None: self.inspect_cell("")
        self.figure.clear()
        self.figure.text(.5, .5, message, ha="center", va="center", color="#435361")
        self.draw_idle()

    def show_map(self, r, name):
        self.field=r
        if self.inspect_cell is not None: self.inspect_cell("Наведите курсор на ячейку, чтобы увидеть значение.")
        fig = self.figure; fig.clear()
        fig.subplots_adjust(left=.16, right=.9, bottom=.22, top=.8)
        ax = fig.add_subplot(111)
        z = np.ma.masked_invalid(np.asarray(r["values"], dtype=float))
        ny,nx = z.shape
        u,v = r["origin"]; step = r["cell_mm"]
        coords = (u, u+nx*step, v, v+ny*step)
        palette = colormaps["viridis"].copy(); palette.set_bad("#e6e9eb")
        a,b = _axis_labels(r)
        axis = a if r["direction"] in ("X","U") else b
        im = ax.imshow(z, interpolation="nearest", origin="lower", extent=coords,
                       cmap=palette, vmin=0, vmax=float(z.max()) if z.count() and z.max()>0 else 1,
                       aspect="equal")
        # Small grids are also legible in a standalone PNG; dense maps retain
        # nearest-neighbour colours, with numeric cursor readout instead.
        if max(nx,ny)<=10 and nx*ny<=36:
            ax.vlines([u+i*step for i in range(1,nx)], v,v+ny*step,color="black",alpha=.22,linewidth=.7)
            ax.hlines([v+j*step for j in range(1,ny)], u,u+nx*step,color="black",alpha=.22,linewidth=.7)
            for j,row in enumerate(r["values"]):
                for i,value in enumerate(row):
                    if value is None: continue
                    red,green,blue,_=palette(im.norm(value))
                    dark=(.2126*red+.7152*green+.0722*blue)<.5
                    ax.text(u+(i+.5)*step,v+(j+.5)*step,f"{value:.4g}",ha="center",va="center",
                            color="white" if dark else "#161c21",fontsize=9)
        ax.set_xlabel(a+" · мм"); ax.set_ylabel(b+" · мм")
        ax.ticklabel_format(useOffset=False, style="plain", axis="both")
        ax.tick_params(labelsize=8); ax.xaxis.set_major_locator(MaxNLocator(nbins=5))
        fig.colorbar(im,ax=ax,shrink=.8,pad=.065).set_label("As, см²/м")
        fig.suptitle("Армирование по данным IFC · "+axis, fontsize=14, y=.96)
        # Keep the exported PNG intelligible after it leaves the application.
        fig.text(.5,.865, f'{r["plane"]}  ·  {_band_title(r)}  ·  угол {_num(r["angle_deg"])}°  ·  ячейка {_num(step)} мм',
                 ha="center", fontsize=9)
        fig.text(.5,.085, f'Контекст {r["context"]}  ·  марка: {name or "все"}',ha="center",fontsize=9,parse_math=False)
        fig.text(.5,.035,"Среднее по полной ячейке. Серый: нет учтённых данных, не ноль.",
                 ha="center", fontsize=8, color="#435361")
        self.draw_idle()

class FieldDialog(W.QDialog):
    def __init__(self, doc, context, path, job_class, parent=None):
        super().__init__(parent)
        self.doc, self.context, self.path, self.job_class = doc, context, Path(path), job_class
        self.job, self.result, self.export_name = None, None, None
        self.setWindowTitle("Карта фактического армирования · см²/м")
        self.resize(990, 690)
        outer = W.QVBoxLayout(self)
        heading = W.QLabel("<b>Армирование по данным IFC</b>   ·   средняя площадь стержней на метр")
        outer.addWidget(heading)
        body = W.QHBoxLayout(); outer.addLayout(body,1)
        self.settings = W.QWidget(); self.settings.setMaximumWidth(375)
        formbox = W.QVBoxLayout(self.settings); formbox.setContentsMargins(0,0,8,0)
        form = W.QFormLayout(); form.setFieldGrowthPolicy(W.QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        formbox.addLayout(form); body.addWidget(self.settings)
        self.plane,self.direction,self.mark=W.QComboBox(),W.QComboBox(),W.QComboBox()
        self.plane.addItems(["XY","XZ","YZ"])
        self.z_low,self.z_high=W.QLineEdit(),W.QLineEdit()
        for e in (self.z_low,self.z_high):
            e.setPlaceholderText("мм")
            e.setToolTip("Координата оси стержня в системе IFC-контекста. Верхняя граница не включается.")
        self.band_label = W.QLabel()
        pair = W.QHBoxLayout(); pair.addWidget(self.z_low); pair.addWidget(W.QLabel("…")); pair.addWidget(self.z_high)
        self.cell,self.angle=W.QDoubleSpinBox(),W.QDoubleSpinBox()
        self.cell.setRange(.01,1e9); self.cell.setDecimals(2); self.cell.setValue(1000); self.cell.setSuffix(" мм")
        self.angle.setRange(-180,180); self.angle.setDecimals(2); self.angle.setSuffix("°")
        self.angle.setToolTip("Поворот оси U от первой оси плоскости к второй; ось V перпендикулярна U.")
        self.mark.addItem("Все марки", None)
        for t in sorted({str(b["name"]) for b in doc["bars"] if b.get("frame_context")==context and b.get("name")}):
            self.mark.addItem(t,t)
        self.mark.setSizeAdjustPolicy(W.QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        form.addRow("Контекст IFC", W.QLabel(str(context))); form.addRow("Плоскость",self.plane)
        form.addRow(self.band_label, pair)
        form.addRow("Ячейка",self.cell); form.addRow("Поворот осей",self.angle)
        form.addRow("Направление",self.direction); form.addRow("Марка",self.mark)
        hint=W.QLabel("Укажи диапазон одного слоя в координатах выгрузки. Верх и низ плиты автоматически не определяются. Фильтры ведомости сюда не переносятся.")
        hint.setWordWrap(True); formbox.addWidget(hint)
        self.build_btn=W.QPushButton("Построить"); formbox.addWidget(self.build_btn); formbox.addStretch()
        chart=W.QVBoxLayout(); self.canvas=FieldCanvas(); chart.addWidget(self.canvas,1)
        self.cursor_value=W.QLabel(); self.cursor_value.setWordWrap(True); chart.addWidget(self.cursor_value)
        self.canvas.inspect_cell=self.cursor_value.setText; body.addLayout(chart,1)
        self.notice=W.QLabel(); self.notice.setWordWrap(True); outer.addWidget(self.notice)
        self.more=W.QPlainTextEdit(); self.more.setReadOnly(True); self.more.setMaximumHeight(115); self.more.hide()
        outer.addWidget(self.more)
        bottom=W.QHBoxLayout(); outer.addLayout(bottom)
        self.details_btn=W.QPushButton("Отчёт расчёта"); self.details_btn.setCheckable(True)
        self.png_btn=W.QPushButton("Сохранить PNG…"); self.csv_btn=W.QPushButton("Сохранить CSV…")
        self.close_btn=W.QPushButton("Закрыть")
        bottom.addWidget(self.details_btn); bottom.addStretch()
        for w in (self.png_btn,self.csv_btn,self.close_btn): bottom.addWidget(w)
        self.close_btn.clicked.connect(self.reject); self.build_btn.clicked.connect(self.start)
        self.details_btn.toggled.connect(self.more.setVisible)
        self.png_btn.clicked.connect(lambda: self.save("png")); self.csv_btn.clicked.connect(lambda: self.save("csv"))
        self.plane.currentIndexChanged.connect(self._plane_changed)
        self.angle.valueChanged.connect(self._dirs)
        self._plane_changed()
        for signal in (self.direction.currentIndexChanged,self.mark.currentIndexChanged,self.cell.valueChanged,
                       self.z_low.textChanged,self.z_high.textChanged): signal.connect(self.invalidate)

    def _dirs(self,*_):
        prev=max(self.direction.currentIndex(),0); a,b=self.plane.currentText()
        ra=self.angle.value()!=0
        self.direction.blockSignals(True); self.direction.clear()
        self.direction.addItem("U (повёрнутая)" if ra else a,"X")
        self.direction.addItem("V (поперёк U)" if ra else b,"Y")
        self.direction.setCurrentIndex(prev); self.direction.blockSignals(False)
        self.invalidate()

    def _plane_changed(self,*_):
        n = PLANES[self.plane.currentText()]
        self.band_label.setText(f"Слой по {n}")
        self.z_low.clear(); self.z_high.clear(); self._dirs()

    def invalidate(self,*_):
        if self.result is not None: self.canvas.placeholder("Параметры изменены. Нажмите «Построить».")
        self.result=None; self.png_btn.setEnabled(False); self.csv_btn.setEnabled(False)
        self.details_btn.setChecked(False); self.details_btn.setEnabled(False); self.more.clear()
        self.notice.setText("Учитываются только прямые участки, параллельные выбранной плоскости; допуск по направлению ±1°. Без контура конструкции и проверки несущей способности.")

    def start(self):
        if self.job is not None: return
        try:
            lo=_input(self.z_low.text(),"Нижняя граница"); hi=_input(self.z_high.text(),"Верхняя граница")
            if lo>=hi: raise ValueError("Нижняя граница слоя должна быть меньше верхней.")
        except ValueError as e:
            self.notice.setText(str(e)); return
        kwargs=dict(context=self.context, plane=self.plane.currentText(), direction=self.direction.currentData(),
                    angle_deg=self.angle.value(), z_min=lo,z_max=hi,cell_mm=self.cell.value(),name=self.mark.currentData())
        doc=self.doc; self.export_name=kwargs["name"]
        self.invalidate(); self.canvas.placeholder("Расчёт карты…")
        self.settings.setEnabled(False); self.close_btn.setEnabled(False)
        self.notice.setText("Расчёт по осям и номинальным диаметрам…")
        self.job=self.job_class(lambda: compute_field(doc, **kwargs),self)
        self.job.finished.connect(self._done); self.job.start()

    def _done(self):
        j,self.job=self.job,None
        self.settings.setEnabled(True); self.close_btn.setEnabled(True)
        try:
            if j.error:
                msg=j.error.removeprefix("ValueError: ")
                for key in sorted(REASONS,key=len,reverse=True):
                    msg=msg.replace(key+"=", REASONS[key]+": ")
                self.notice.setText(msg); self.canvas.placeholder("Карта не построена."); return
            self.result = r = j.result
            self.canvas.show_map(r,self.export_name)
            diag = r["diagnostics"]
            unresolved=(self.doc.get("summary") or {}).get("unresolved_groups",diag.get("source_unresolved_groups","нет сведений"))
            rejected=sum(diag.get(k,0) for k in ("bars_invalid_record","bars_ambiguous_id","bars_partial","bars_bad_diameter","bars_bad_axis","bars_self_overlap","bars_invalid_geometry"))
            self.notice.setText(f'Стержней с вкладом: {diag["bars_contributing"]} · прямых участков: {diag["segments_contributing"]} · ячеек с данными: {diag["cells_with_data"]}. '
                                f'Непригодных записей: {rejected} (в т. ч. неполных: {diag.get("bars_partial",0)}); '
                                f'без контекста: {diag.get("bars_context_unknown",0)}; неразрешённых групп/ветвей в файле: {unresolved}. '
                                'Серый цвет не означает отсутствие арматуры.')
            lines=[f"{REASONS.get(k,k)}: {unresolved if k == 'source_unresolved_groups' else v}" for k,v in diag.items()]
            if "source_unresolved_groups" not in diag and "unresolved_groups" not in diag: lines.append(f"Неразрешённые группы/ветви (весь файл): {unresolved}")
            self.more.setPlainText("\n".join(lines))
            for w in (self.png_btn,self.csv_btn,self.details_btn): w.setEnabled(True)
        finally: j.deleteLater()

    def reject(self):
        if self.job is None: super().reject()

    def closeEvent(self, e):
        if self.job is not None: e.ignore()
        else: super().closeEvent(e)

    def save(self, ext):
        if self.result is None: return
        path,_=W.QFileDialog.getSaveFileName(self, "Карта армирования", str(self.path.with_name(self.path.stem+"_As."+ext)), f"{ext.upper()} (*.{ext})")
        if not path: return
        target=Path(path)
        # The dialog confirms overwrites for the selected name. Never add a
        # suffix silently if the adjusted path already exists.
        if not target.suffix:
            target=target.with_suffix("."+ext)
            if target.exists() and W.QMessageBox.question(self,"Замена файла",f"Заменить {target.name}?",W.QMessageBox.StandardButton.Yes|W.QMessageBox.StandardButton.No,W.QMessageBox.StandardButton.No)!=W.QMessageBox.StandardButton.Yes: return
        if target.suffix.lower()!="."+ext:
            self.notice.setText(f"Для этого экспорта укажите расширение .{ext}."); return
        try:
            if ext=="png": self.canvas.figure.savefig(target,dpi=160,bbox_inches="tight")
            else:
                result=self.result
                self.settings.setEnabled(False); self.close_btn.setEnabled(False)
                self.png_btn.setEnabled(False); self.csv_btn.setEnabled(False)
                self.notice.setText("Сохраняю ячейки в CSV…")
                self.job=self.job_class(lambda: write_field_csv(result,target),self)
                def saved():
                    j,self.job=self.job,None
                    for w in (self.settings,self.close_btn,self.png_btn,self.csv_btn): w.setEnabled(True)
                    self.notice.setText(j.error or f"Сохранено: {target}"); j.deleteLater()
                self.job.finished.connect(saved); self.job.start(); return
        except (OSError,ValueError) as e:
            self.notice.setText(f"Не удалось сохранить: {e}"); return
        self.notice.setText(f"Сохранено: {target}")
