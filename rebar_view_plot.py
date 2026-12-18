"""One batched overview artist per status plus an independently replaceable selection."""
import numpy as np
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
from matplotlib.figure import Figure
from mpl_toolkits.mplot3d.art3d import Line3DCollection, Poly3DCollection

from rebar_view_data import tube_faces


class AxisCanvas(FigureCanvasQTAgg):
    def __init__(self):
        fig = Figure(figsize=(7, 5), facecolor="#f5f8fa")
        fig.subplots_adjust(left=.035, right=.95, top=.97, bottom=.08)
        super().__init__(fig)
        self.ax = fig.add_subplot(111, projection="3d", proj_type="ortho")
        self.ax.set_facecolor("#f5f8fa")
        for axis, title in zip((self.ax.xaxis, self.ax.yaxis, self.ax.zaxis), "XYZ"):
            axis.set_label_text(title+" · мм", color="#435361")
            axis.set_pane_color((0.93, 0.95, 0.96, 0.45))
            axis.set_tick_params(labelsize=8, colors="#435361")
        self.ax.set_box_aspect((1, 1, 1))
        self.ax.view_init(elev=27, azim=-60)
        self.base = []
        self.selected = []
        self.bounds = None
        self.sel_bounds = None
        self.mpl_connect("scroll_event", self._scroll)

    def set_rows(self, bars, cache, rows):
        for artist in self.base:
            artist.remove()
        self.base = []
        groups = [[], []]
        for i in rows:
            groups[bars[i].get("status") != "complete"].extend(cache[i])
        for paths, col in zip(groups, ("#245b78", "#bf7133")):
            if paths:
                art = Line3DCollection(paths, colors=col, linewidths=1.1)
                self.ax.add_collection3d(art, autolim=False)
                self.base.append(art)
        self.bounds = self._bounds(groups[0]+groups[1])
        self.select(bars, cache, [], False)
        self.fit()

    @staticmethod
    def _bounds(paths):
        if not paths: return None
        pts = np.concatenate(paths)
        return pts.min(axis=0), pts.max(axis=0)

    def select(self, bars, cache, ids, solid):
        for art in self.selected:
            art.remove()
        self.selected = []
        paths = [path for i in ids for path in cache[i]]
        self.sel_bounds = self._bounds(paths)
        if paths:
            art = Line3DCollection(paths, colors="#e03e39", linewidths=2.8)
            self.ax.add_collection3d(art, autolim=False)
            self.selected.append(art)
        if solid and len(ids) == 1:
            i = ids[0]
            fs = tube_faces(cache[i], bars[i].get("nominal_diameter_mm"))
            if fs:
                shell = Poly3DCollection(fs, facecolors="#e69a42", alpha=0.56, edgecolors="none")
                self.ax.add_collection3d(shell, autolim=False)
                self.selected.append(shell)
                self.sel_bounds = self._bounds([np.asarray(fs).reshape(-1, 3)])
        self.draw_idle()

    def fit(self, selected=False):
        bounds = self.sel_bounds if selected else self.bounds
        if bounds is None:
            if selected: return
            bounds = (np.array([-50.]*3), np.array([50.]*3))
        lo, hi = bounds
        mid = (lo + hi) / 2
        radius = max(1.0, float(max(hi - lo))*0.54)
        for setter, c in zip((self.ax.set_xlim, self.ax.set_ylim, self.ax.set_zlim), mid):
            setter(c-radius, c+radius)
        self.draw_idle()

    def _scroll(self, event):
        if event.inaxes is not self.ax: return
        scale = .8 if event.step > 0 else 1.25
        for getter, setter in ((self.ax.get_xlim, self.ax.set_xlim),
                               (self.ax.get_ylim, self.ax.set_ylim),
                               (self.ax.get_zlim, self.ax.set_zlim)):
            lo, hi = getter()
            c, r = (lo+hi)/2, (hi-lo)*scale/2
            setter(c-r, c+r)
        self.draw_idle()
