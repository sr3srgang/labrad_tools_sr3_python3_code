import asyncio
import copy
import json
import os
import re
import socket
import threading
import time
import traceback
from pathlib import Path

import numpy as np
import plotly.graph_objects as go
from fastapi.responses import JSONResponse
from nicegui import app, ui
from plotly.subplots import make_subplots
from scipy.optimize import curve_fit
from scipy.signal import savgol_filter
from twisted.internet import reactor
from twisted.internet.defer import inlineCallbacks

from client_tools.connection3 import connection
from data_analysis.cavity_clock.helpers import calc_excitation
from data_analysis.cavity_clock.MM_plotter_package import (
    c_bkgd,
    cs,
    get_lp_traces,
    process_shot_var,
)
from data_analysis.cavity_clock.read_data import (
    get_conductor_params,
    get_expt,
    get_metadata,
    get_pmt_data,
    sweep_params,
)
from pico.clients.cavity_clock_clients.nicegui_listeners import local_path
from pico.clients.cavity_clock_clients.params import pico_shot_range


DEFAULT_PORT = int(os.getenv('CAVITY_CLOCK_NICEGUI_PORT', '8082'))
HOST = os.getenv('CAVITY_CLOCK_NICEGUI_HOST', '0.0.0.0')

PLOT_BG = '#181b1f'
PAPER_BG = '#111217'
TEXT_COLOR = '#ccccdc'
MUTED_TEXT = 'rgba(204,204,220,0.65)'
GRID_COLOR = 'rgba(204,204,220,0.12)'
AXIS_COLOR = 'rgba(204,204,220,0.65)'
MARKER_SIZE = 6
MARKER_LINE = {'width': .7, 'color': '#181b1f'}
PMT_COLORS = {
    'gnd': '#1F78C1',
    'background': '#705DA0',
    'exc': '#EF843C',
    'total': '#ccccdc',
    'exc_frac': '#BA43A9',
}
CAVITY_COLORS = [
    '#7EB26D',
    '#EAB839',
    '#6ED0E0',
    '#EF843C',
    '#E24D42',
    '#1F78C1',
    '#BA43A9',
]

LAYOUT_CONFIG_PATH = Path(__file__).parent / 'cavity_clock_layout.json'
ERROR_LOG_DIR = LAYOUT_CONFIG_PATH.parent / 'logs'

THEMES = ['custom', 'plotly_dark', 'plotly', 'plotly_white',
          'ggplot2', 'seaborn', 'simple_white', 'presentation', 'none']

FONT_SIZE_PRESETS = {'small': 10, 'medium': 12, 'large': 15, 'xlarge': 18}

FIT_FORMULAS = {
    'Gaussian':        'A·exp(-(x-μ)²/2σ²)+b',
    'Inv. Gaussian':  '-A·exp(-(x-μ)²/2σ²)+b',
    'Lorentzian':      'A·(γ/2)²/[(x-x₀)²+(γ/2)²]+b',
    'Inv. Lorentzian':'-A·(γ/2)²/[(x-x₀)²+(γ/2)²]+b',
    'Rabi':            'A·sinc²[w(x-x₀)]+b',
    'Inv. Rabi':      '-A·sinc²[w(x-x₀)]+b',
    'Sine':            'b + ½(1 + C·sin(2πfx+φ))',
    'Cosine':          'b + ½(1 - C·cos(2πfx+φ))',
    'Linear':          'ax+b',
    'Exp. decay':      'A·exp(-x/τ)+b',
    'Local max':       'parabolic peak',
    'Local min':       'parabolic min',
    'Mean/Std':        'ȳ, σ_y',
}


# Math operations: name → (formula label, n_traces, param_names)
MATH_OPS = {
    'Difference':     ('A − B',                        2, []),
    'Scaled diff':    ('A − k·B',                      2, ['k']),
    'Ratio':          ('A / B',                        2, []),
    'Asymmetry':      ('(A−B)/(A+B)',                  2, []),
    'Normalized exc': ('A/(A+B)',                      2, []),
    'Scale + offset': ('k·A + c',                     1, ['k', 'c']),
    'Detrend':        ('A − mean(A)',                  1, []),
    'Running mean':   ('mean(A, N)',                   1, ['N']),
    'Running std':    ('std(A, N)',                    1, ['N']),
    'Z-score':        ('(A − mean) / std(A)',          1, []),
    'Outlier clip':   ('|A−mean| > k·σ  →  NaN',      1, ['k']),
    'Freq → N':       ('N(Δf[Hz], δc[MHz], g[kHz])',  1, ['delta_c', 'g']),
    'Exc → φ':        ('arcsin((2(A−b)−1)/C)  [rad]', 1, ['k', 'c']),
    'Custom':         ('expr(A, B, x)',                2, ['expr']),
}

_DARK_THEMES = {'custom', 'plotly_dark'}

_PAGE_VARS_DARK = {
    '--cc-bg-body':        '#111217',
    '--cc-bg-panel':       '#181b1f',
    '--cc-bg-card':        '#22252b',
    '--cc-bg-expansion':   '#1a1b1e',
    '--cc-text':           '#ccccdc',
    '--cc-text-dim':       'rgba(204,204,220,0.65)',
    '--cc-text-muted':     'rgba(204,204,220,0.55)',
    '--cc-text-faint':     'rgba(204,204,220,0.35)',
    '--cc-text-btn':       'rgba(204,204,220,0.75)',
    '--cc-border':         'rgba(204,204,220,0.12)',
    '--cc-border-weak':    'rgba(204,204,220,0.08)',
    '--cc-border-hover':   'rgba(204,204,220,0.45)',
    '--cc-border-focus':   'rgba(204,204,220,0.20)',
    '--cc-border-menu':    'rgba(204,204,220,0.15)',
    '--cc-accent':         '#7EB26D',
    '--cc-hover-bg':       'rgba(204,204,220,0.05)',
    '--cc-hover-btn':      'rgba(204,204,220,0.08)',
    '--cc-hover-item':     'rgba(204,204,220,0.07)',
    '--cc-active-item':    'rgba(204,204,220,0.12)',
    '--cc-shadow':         'rgba(0,0,0,0.50)',
}

_PAGE_VARS_LIGHT = {
    '--cc-bg-body':        '#f0f2f5',
    '--cc-bg-panel':       '#ffffff',
    '--cc-bg-card':        '#f5f5f7',
    '--cc-bg-expansion':   '#ebebee',
    '--cc-text':           '#1a1a2e',
    '--cc-text-dim':       'rgba(0,0,0,0.65)',
    '--cc-text-muted':     'rgba(0,0,0,0.55)',
    '--cc-text-faint':     'rgba(0,0,0,0.35)',
    '--cc-text-btn':       'rgba(0,0,0,0.70)',
    '--cc-border':         'rgba(0,0,0,0.12)',
    '--cc-border-weak':    'rgba(0,0,0,0.08)',
    '--cc-border-hover':   'rgba(0,0,0,0.35)',
    '--cc-border-focus':   'rgba(0,0,0,0.20)',
    '--cc-border-menu':    'rgba(0,0,0,0.15)',
    '--cc-accent':         '#5a8c4a',
    '--cc-hover-bg':       'rgba(0,0,0,0.04)',
    '--cc-hover-btn':      'rgba(0,0,0,0.06)',
    '--cc-hover-item':     'rgba(0,0,0,0.06)',
    '--cc-active-item':    'rgba(0,0,0,0.10)',
    '--cc-shadow':         'rgba(0,0,0,0.15)',
}


def _page_theme_js(theme):
    """Return JS that applies page CSS variables for the given Plotly theme name."""
    vs = _PAGE_VARS_DARK if theme in _DARK_THEMES else _PAGE_VARS_LIGHT
    return '; '.join(
        "document.documentElement.style.setProperty('{}','{}')".format(k, v)
        for k, v in vs.items()
    )


DEFAULT_LAYOUT = {
    'label_tables': [
        {
            'name': 'Default (no labels)',
            'labels': [],
        },
    ],
    'active_label_table': 'Default (no labels)',
    'theme': 'custom',
    'tabs': [
        {
            'name': 'Clock & Cavity',
            'plots': [
                {'key': 'pmt_trace'},
                {'key': 'pmt_atom'},
                {'key': 'pmt_exc'},
                {'key': 'cavity_trace'},
                {'key': 'cavity_freq'},
                {'key': 'cavity_exc'},
            ],
        }
    ]
}


def _normalize_plot_item(item):
    """Normalize a plot list entry (legacy string or new dict) to a dict."""
    if isinstance(item, str):
        return {'key': item}
    if isinstance(item, dict) and 'key' in item:
        return item
    return None


# Maps plot key → (display title, builder method name on CavityClockState)
PLOT_REGISTRY = {
    'pmt_trace':    ('PMT trace',               '_build_pmt_trace'),
    'pmt_atom':     ('PMT atom number',          '_build_pmt_atom'),
    'pmt_exc':      ('PMT excitation',           '_build_pmt_exc'),
    'cavity_trace': ('Cavity trace',             '_build_cavity_trace'),
    'cavity_freq':  ('Cavity frequency shifts',  '_build_cavity_freq'),
    'cavity_exc':   ('Cavity excitation',        '_build_cavity_exc'),
    'cavity_phase': ('Cavity fit phase',         '_build_cavity_phase'),
    'cavity_amp':   ('Cavity fit amplitude',     '_build_cavity_amp'),
}

# Default axis ranges per plot key.  None means auto/Plotly-controlled.
PLOT_DEFAULTS = {
    'pmt_trace':    {'xlim': [0.0, 1.0],  'ylim': [0.0, 1.0]},
    'pmt_atom':     {'xlim': None,         'ylim': None},
    'pmt_exc':      {'xlim': None,         'ylim': [0.0, 1.0]},
    'cavity_trace': {'xlim': None,         'ylim': None},
    'cavity_freq':  {'xlim': None,         'ylim': None,        'ylim2': None},
    'cavity_exc':   {'xlim': None,         'ylim': [0.0, 1.0]},
    'cavity_phase': {'xlim': None,         'ylim': None},
    'cavity_amp':   {'xlim': None,         'ylim': None},
}

# Dynamic panel types: key prefix → (display name, builder method name)
# These use the format  prefix:title  so users can create many instances.
DYNAMIC_PLOT_BUILDERS = {
    'blank':       ('Blank / Math output',  '_build_blank_out'),
    'correlation': ('Correlation (A vs B)', '_build_correlation'),
    'adev':        ('Allan deviation',       '_build_adev'),
}

DYNAMIC_PLOT_DEFAULTS = {
    'blank':       {'xlim': None, 'ylim': None},
    'correlation': {'xlim': None, 'ylim': None},
    'adev':        {'xlim': None, 'ylim': None},
}


def _key_base(key):
    """Return the type prefix of a dynamic key (before first ':'), or the key itself."""
    return key.split(':', 1)[0] if ':' in key else key


def _key_label(key):
    """Return the user title of a dynamic key (after first ':'), or None for static keys."""
    return key.split(':', 1)[1] if ':' in key else None


def _is_valid_plot_key(key):
    return key in PLOT_REGISTRY or _key_base(key) in DYNAMIC_PLOT_BUILDERS


def _range_kwargs(lim):
    """Return Plotly range kwargs for a limit setting.

    lim=None or [None, None] → no constraint (auto both sides).
    [lo, None] / [None, hi] / [lo, hi] → Plotly range with None meaning auto for that end.
    """
    if not lim:
        return {}
    lo, hi = lim[0], lim[1]
    if lo is None and hi is None:
        return {}
    return {'range': [lo, hi]}


def _fmt_freq(v):
    """Auto-range a frequency value (in Hz) to Hz / kHz / MHz."""
    av = abs(v)
    if av >= 1e6:
        return '{:.4g} MHz'.format(v * 1e-6)
    if av >= 1e3:
        return '{:.4g} kHz'.format(v * 1e-3)
    return '{:.4g} Hz'.format(v)


def _to_list(value):
    if value is None:
        return []
    return np.asarray(value).tolist()


def _safe_float(value):
    try:
        return float(value)
    except Exception:
        return None


_LATEX_CHARS = frozenset('_^{}\\')


def _latex_to_html(label):
    """Convert LaTeX subscript/superscript notation to Plotly HTML tags."""
    result = re.sub(r'_\{([^}]*)\}', r'<sub>\1</sub>', label)
    result = re.sub(r'\^\{([^}]*)\}', r'<sup>\1</sup>', result)
    result = re.sub(r'_([^{<\s])', r'<sub>\1</sub>', result)
    result = re.sub(r'\^([^{<\s])', r'<sup>\1</sup>', result)
    return result


def _plotly_label(label, prefix=None):
    """Format a label for Plotly trace names using HTML superscript/subscript."""
    if not label:
        return prefix or ''
    if any(c in label for c in _LATEX_CHARS):
        html = _latex_to_html(label)
        return '{} {}'.format(prefix, html) if prefix else html
    return '{} {}'.format(prefix, label) if prefix else label


def _strip_plotly_latex(name):
    """Strip HTML tags from a Plotly trace name for plain-text display."""
    if name:
        return re.sub(r'<[^>]+>', '', name)
    return name


def gaussian(x, mu, sig, a, b):
    return a * np.exp(-np.power(x - mu, 2.) / (2 * np.power(sig, 2.))) + b


def expanded_cavity_windows(seq, n_traces):
    windows = []
    cav_seq = []
    for item in seq or []:
        if 'cav_' not in item:
            continue
        cav_seq.append(item)
        match = re.search(r'_(\d+)trig\b', item)
        repeat = int(match.group(1)) if match else 1
        if repeat == 3:
            # 3-trigger windows are always sweep / fixed / sweep
            windows.extend([False, True, False])
        else:
            windows.extend(['fixed' in item] * repeat)

    if len(windows) != n_traces:
        raise ValueError(
            'Cavity window count mismatch: sequence gives {} windows, '
            'HDF5 has {} traces. Cavity entries: {}'.format(
                len(windows), n_traces, cav_seq))

    return np.asarray(windows, dtype=bool)


def parabola(x, x0, a, b):
    return (np.asarray(x) - x0) ** 2 * a + b


def lorentzian(x, x0, gamma, A, b):
    return A / (1.0 + ((np.asarray(x) - x0) / gamma) ** 2) + b


def rabi_sinc2(x, x0, w, A, b):
    return A * np.sinc((np.asarray(x) - x0) * w) ** 2 + b


def linear_fit(x, a, b):
    return np.asarray(x, dtype=float) * a + b


def exp_decay(x, A, tau, b):
    return A * np.exp(-np.asarray(x, dtype=float) / tau) + b


def Q_fit_phase(t, delta, A, kappa, phi, c):
    """Mixed dispersive + absorptive cavity response."""
    x = (t - delta) / (kappa / 2.0)
    disp = x / (1.0 + x**2)
    absorp = 1.0 / (1.0 + x**2)
    return A * (np.sin(phi-np.pi/2) * disp + np.cos(phi-np.pi/2) * absorp) + c


def fixed_fit(t, b):
    return 0.0 * t + b


def ramsey_fringe(x, C, f, phi, b):
    """Ramsey fringe: b + 0.5*(1 - C*cos(2πfx + φ)).  C > 0 is contrast."""
    return b + 0.5 * (1.0 - C * np.cos(2 * np.pi * f * np.asarray(x, dtype=float) + phi))


class CavityClockState:
    def __init__(self):
        # ── LabRAD connection ────────────────────────────────────────────────
        self.lock = threading.RLock()
        self.update_id_clock = int(np.random.randint(0, 2**31 - 1))
        self.update_id_cavity = int(np.random.randint(0, 2**31 - 1))
        self.connections = []

        # ── Runtime status ───────────────────────────────────────────────────
        self.connected = {'clock_pico': False, 'cavity_probe_pico': False}
        self.message = 'Waiting for LabRAD'
        self.last_error = ''
        self.error_log: list = []
        self.error_log_version = 0
        self.seq_version = 0
        self._tab_figs: dict = {}
        self.last_update = None
        self.last_clock_path = ''
        self.last_cavity_path = ''

        # ── Experiment / sequence ────────────────────────────────────────────
        self.expt = 'Waiting for updates'
        self.b_load = None
        self.t_dark = None
        self.sweep = None
        self.seq = None
        self.shot_counter = 0
        self.counter_thresh = 200

        # ── X-axis modes ─────────────────────────────────────────────────────
        self.labels = ['Shot num', 'Frequency', 'Phase',
                       'Dark time', 'Pi time', 'specify param']
        self.default_axes = [
            None, 'clock_sg380', 'sequencer.clock_phase',
            'sequencer.t_dark', 'sequencer.t_pi', None,
        ]
        self.default_axes_labels = [
            'Shot num', 'Frequency (-116.55 MHz)', 'Ramsey phase (2 pi rad)',
            'Dark time (s)', 'Pi time (s)', 'specified param',
        ]
        self.x_mode_index = 0
        self.x_ax = None

        # ── Fit ──────────────────────────────────────────────────────────────
        self.fit_labels = [
            'Gaussian', 'Inv. Gaussian',
            'Lorentzian', 'Inv. Lorentzian',
            'Rabi', 'Inv. Rabi',
            'Sine', 'Cosine',
            'Linear', 'Exp. decay',
            'Local max', 'Local min',
            'Mean/Std',
        ]
        self.fit_index = 0
        self.fit_overlays = {}
        self._prev_phi_guess: dict = {}

        # ── Accumulated shot data ────────────────────────────────────────────
        self.pmt_trace = {}
        self.cavity_trace = {}
        self.pmt_x = []
        self.pmt_atom = []
        self.pmt_g = []
        self.pmt_e = []
        self.pmt_exc_x = []
        self.pmt_exc_y = []
        self.cavity_x = []
        self.cavity_dfs = []
        self.cavity_phases = []
        self.cavity_amps = []
        self.cavity_fixed_ixs = None
        self.cavity_exc_x = []
        self.cavity_exc_y = []
        self.version = 0

        # ── Layout / label tables (loaded last; depends on methods above) ────
        self.active_tab = 0
        self.layout_config: dict = self._load_layout()
        self.window_labels: dict = self._resolve_window_labels(None)
        self.fixed_overrides: dict = self._resolve_fixed_overrides()
        self.math_traces = list(self.layout_config.get('math_traces', []))

    @property
    def tab_names(self):
        return [t['name'] for t in self.layout_config.get('tabs', [])]

    @staticmethod
    def _load_layout() -> dict:
        try:
            if LAYOUT_CONFIG_PATH.is_file():
                with open(LAYOUT_CONFIG_PATH) as f:
                    return json.load(f)
        except Exception:
            pass
        return copy.deepcopy(DEFAULT_LAYOUT)

    def save_layout(self, config):
        with self.lock:
            # Preserve math_traces — they are managed separately and may not be in the draft.
            config['math_traces'] = list(self.math_traces)
            self.layout_config = config
            self.window_labels = self._resolve_window_labels(self.cavity_fixed_ixs)
            self.fixed_overrides = self._resolve_fixed_overrides()
            self.seq_version += 1
            self._touch()
        try:
            with open(LAYOUT_CONFIG_PATH, 'w') as f:
                json.dump(config, f, indent=2)
        except Exception as exc:
            print('Failed to save layout: {}'.format(exc))

    def update_layout_field(self, key, value):
        with self.lock:
            self.layout_config[key] = value
            self._tab_figs.clear()
            self._touch()
        try:
            with open(LAYOUT_CONFIG_PATH, 'w') as f:
                json.dump(self.layout_config, f, indent=2)
        except Exception as exc:
            print('Failed to save layout field: {}'.format(exc))

    # ── label table helpers ──────────────────────────────────────────────────

    def _get_active_label_table(self):
        """Return the active label table dict, or an empty one."""
        tables = self.layout_config.get('label_tables', [])
        active = self.layout_config.get('active_label_table', '')
        for t in tables:
            if isinstance(t, dict) and t.get('name') == active:
                return t
        return {'labels': []}

    def _resolve_window_labels(self, fixed_ixs):
        """Build {trace_idx: label_str} from the active label table's labels list."""
        table = self._get_active_label_table()
        labels_list = table.get('labels', [])
        return {i: str(lbl) for i, lbl in enumerate(labels_list) if lbl}

    def all_label_names(self):
        """All non-empty label names in the active label table."""
        t = self._get_active_label_table()
        return [l for l in t.get('labels', []) if l]

    def _resolve_fixed_overrides(self):
        """Build {trace_idx: bool} for windows whose fixed/sweep type is overridden in the label table."""
        table = self._get_active_label_table()
        overrides_list = table.get('fixed_overrides', [])
        return {i: bool(v) for i, v in enumerate(overrides_list) if v is not None}

    def _effective_is_fixed(self, i, fallback=False):
        """Return the effective fixed flag for trace i (override > cavity_fixed_ixs > fallback)."""
        if i in self.fixed_overrides:
            return self.fixed_overrides[i]
        if self.cavity_fixed_ixs is not None and i < len(self.cavity_fixed_ixs):
            return bool(self.cavity_fixed_ixs[i])
        return fallback

    def seq_window_entries(self):
        """
        Expand state.seq into a flat list of window dicts:
            {'trace_idx': int, 'seq_entry': str, 'is_fixed': bool}
        Matches exactly the order and count of HDF5 traces.
        """
        if not self.seq:
            return []
        result = []
        trace_idx = 0
        for item in self.seq:
            if 'cav_' not in item:
                continue
            match = re.search(r'_(\d+)trig\b', item)
            repeat = int(match.group(1)) if match else 1
            is_fixed = 'fixed' in item
            for _ in range(repeat):
                result.append({
                    'trace_idx': trace_idx,
                    'seq_entry': item,
                    'is_fixed': is_fixed,
                })
                trace_idx += 1
        return result

    def _label_color(self, label):
        """Consistent color for a label name, independent of trace index."""
        if not label:
            return '#6b7280'
        known = sorted(self.all_label_names())
        idx = known.index(label) if label in known else (sum(ord(c) for c in label) % len(CAVITY_COLORS))
        return CAVITY_COLORS[idx % len(CAVITY_COLORS)]

    def _plot_display_title(self, key, plot_item):
        lbl = _key_label(key)
        if lbl is not None:
            return lbl  # Dynamic panel — user-defined title
        base = PLOT_REGISTRY.get(key, (key,))[0]
        wf = plot_item.get('window_filter') if isinstance(plot_item, dict) else None
        if wf:
            return '{} [{}]'.format(base, ', '.join(_plotly_label(str(l)) for l in wf))
        return base

    def sequence_display(self):
        """Return (rows, sweep) for the sequence panel.

        rows: list of dicts with keys trace_idx (int|None), text, kind, label.
        sweep: (low, high, fixed) tuple or None.
        """
        with self.lock:
            rows = []
            if not self.seq:
                return rows, self.sweep
            trace_idx = 0
            for item in self.seq:
                if 'cav_' not in item:
                    rows.append({'trace_idx': None, 'text': item,
                                 'kind': 'other', 'label': ''})
                    continue
                match = re.search(r'_(\d+)trig\b', item)
                repeat = int(match.group(1)) if match else 1
                if repeat == 3:
                    seq_fixed = [False, True, False]
                else:
                    seq_fixed = ['fixed' in item] * repeat
                for k in range(repeat):
                    eff_fixed = self._effective_is_fixed(trace_idx, fallback=seq_fixed[k])
                    label = self.window_labels.get(trace_idx, '')
                    rows.append({
                        'trace_idx': trace_idx,
                        'text': item if k == 0 else '',
                        'kind': 'fixed' if eff_fixed else 'sweep',
                        'label': label,
                    })
                    trace_idx += 1
            return rows, self.sweep

    def get_plot_settings(self, key, plot_item=None):
        base = _key_base(key)
        defaults = dict(PLOT_DEFAULTS.get(key) or DYNAMIC_PLOT_DEFAULTS.get(base, {}))
        ps = self.layout_config.get('plot_settings', {})
        global_overrides = ps.get(key, {}) if isinstance(ps, dict) else {}
        result = {**defaults, **global_overrides}
        if isinstance(plot_item, dict):
            for lk in ('xlim', 'ylim', 'ylim2', 'a_key', 'b_key', 'tau0'):
                if lk in plot_item:
                    result[lk] = plot_item[lk]
        return result

    def _path_is_ready(self, path):
        if not path:
            return False
        try:
            return Path(path).is_file()
        except OSError:
            return False

    def _touch(self):
        self.version += 1
        self.last_update = time.time()

    def _x_label(self):
        if self.x_mode_index == 1:
            return 'Freq − 116.55 MHz (kHz)'
        return self.default_axes_labels[self.x_mode_index]

    def _scaled_x(self, x_list):
        """Convert raw x values to display units (kHz for frequency mode)."""
        if self.x_mode_index == 1 and len(x_list) > 0:
            return _to_list(np.asarray(x_list) * 1e-3)
        return _to_list(x_list)

    def _annotation_font_color(self):
        theme = self.layout_config.get('theme', 'custom')
        return 'rgba(204,204,220,0.90)' if theme in _DARK_THEMES else 'rgba(0,0,0,0.75)'

    def _fit_line_color(self):
        theme = self.layout_config.get('theme', 'custom')
        return '#6ED0E0' if theme in _DARK_THEMES else '#0078A0'

    def _set_x_mode_index_locked(self, index, reset=True):
        self.x_mode_index = int(index)
        self.x_ax = self.default_axes[self.x_mode_index]
        if reset:
            self._reset_data_locked()

    def _reset_data_locked(self):
        self.pmt_x = []
        self.pmt_atom = []
        self.pmt_g = []
        self.pmt_e = []
        self.pmt_exc_x = []
        self.pmt_exc_y = []
        self.cavity_x = []
        self.cavity_dfs = []
        self.cavity_phases = []
        self.cavity_amps = []
        self.cavity_fixed_ixs = None
        self.cavity_exc_x = []
        self.cavity_exc_y = []
        self.fit_overlays = {}
        self._prev_phi_guess = {}
        # Restore labels and overrides from layout config so they survive resets.
        self.window_labels = self._resolve_window_labels(None)
        self.fixed_overrides = self._resolve_fixed_overrides()

    def set_x_mode(self, label):
        with self.lock:
            self._set_x_mode_index_locked(self.labels.index(label), reset=True)
            self.message = 'X axis set to {}'.format(label)
            self._touch()

    def set_custom_param(self, param):
        param = (param or '').strip()
        if not param:
            return
        with self.lock:
            self.default_axes[-1] = param
            self.default_axes_labels[-1] = param
            self._set_x_mode_index_locked(len(self.default_axes) - 1, reset=True)
            self.message = 'X axis set to {}'.format(param)
            self._touch()

    def set_fit(self, label):
        with self.lock:
            self.fit_index = self.fit_labels.index(label)
            self.message = 'Fit function set to {}'.format(label)
            self._touch()

    def reset_data(self):
        with self.lock:
            self.shot_counter = 0
            self._reset_data_locked()
            self.message = 'Viewer data reset'
            self._touch()

    def set_tab(self, index):
        with self.lock:
            self.active_tab = int(index)
            self._touch()

    def _handle_experiment_change(self, update):
        this_expt, _ = get_expt(update)
        if this_expt is None:
            return

        should_reset = (
            self.expt != this_expt
            or self.shot_counter >= self.counter_thresh
        )
        if not should_reset:
            return

        if this_expt.isnumeric():
            self.expt = this_expt
            self.message = 'Experiment ended'
            return

        self._reset_data_locked()
        self.expt = this_expt
        self.shot_counter = 0
        self.message = 'Live: {}'.format(this_expt)

        keyword = 'warmup_'
        defaults = {'scan': 1, 'fixed': 0, 'flop': 4,
                    'sideband': 1, 'ramsey': 2}
        if keyword in this_expt:
            expt_type = this_expt[len(keyword):this_expt.find('#')]
            index = defaults.get(expt_type)
            if index is not None:
                self._set_x_mode_index_locked(index, reset=False)

    def _process_clock_record(self, path):
        shot_num, x = get_metadata(path, ax_name=self.x_ax)
        if x is None:
            x = shot_num

        cparams = get_conductor_params(
            path, ['sequencer.bLoad', 'sequencer.t_dark'])
        if 'sequencer.bLoad' in cparams:
            self.b_load = cparams['sequencer.bLoad']
        if 'sequencer.t_dark' in cparams:
            self.t_dark = cparams['sequencer.t_dark']

        gnd, exc, background, ts = get_pmt_data(path)
        ts_ms = np.asarray(ts) * 1e3
        self.pmt_trace = {
            'ts_ms': ts_ms,
            'gnd': np.asarray(gnd),
            'exc': np.asarray(exc),
            'background': np.asarray(background),
        }

        if shot_num is None or shot_num < 2 or x is None:
            return

        atom_num = np.sum((gnd + exc - 2 * background)[pico_shot_range])
        num_gnd = np.sum((gnd - background)[pico_shot_range])
        num_exc = np.sum((exc - background)[pico_shot_range])
        exc_frac = calc_excitation(num_gnd, num_exc)

        self.pmt_x.append(x)
        self.pmt_atom.append(atom_num)
        self.pmt_g.append(num_gnd)
        self.pmt_e.append(num_exc)
        self.pmt_exc_x.append(x)
        self.pmt_exc_y.append(exc_frac)

    def _process_cavity_record(self, path):
        if self.seq is None or self.sweep is None:
            return

        ts, trace_names, traces = get_lp_traces(path)
        fixed_ixs = expanded_cavity_windows(self.seq, len(traces))

        # Resolve user overrides before any processing so fitting uses the
        # effective type (sweep vs fixed) rather than the raw sequence type.
        self.fixed_overrides = self._resolve_fixed_overrides()
        eff_fixed_ixs = np.array([self._effective_is_fixed(i) for i in range(len(fixed_ixs))])

        datums, _ = process_shot_var(path, eff_fixed_ixs, ax=None)
        valid_mask = np.logical_and(ts > .001, ts < max(ts) - .001)
        ts_fit = ts[valid_mask]
        fit_lines = []
        shot_phases = np.full(len(fixed_ixs), np.nan)
        shot_amps   = np.full(len(fixed_ixs), np.nan)
        for i, eff_fixed in enumerate(eff_fixed_ixs):
            if i >= len(datums):
                continue
            if eff_fixed:
                fit_y = fixed_fit(ts_fit, datums[i, 0])
            else:
                y_trace = np.asarray(traces[i])[valid_mask]
                try:
                    t_min, t_max = float(np.min(ts_fit)), float(np.max(ts_fit))
                    t_span = t_max - t_min

                    lo = [t_min, 0.0,  1e-6,         -np.pi, -10.0]
                    hi = [t_max, 10.0, t_span * 4.0,  np.pi,  10.0]

                    # Seed from Q_fit result; clip to bounds so curve_fit
                    # doesn't raise "Initial guess not within bounds".
                    kappa_raw = abs(float(datums[i, 2]))
                    p0 = [
                        np.clip(float(datums[i, 0]), t_min, t_max),
                        np.clip(abs(float(datums[i, 1])), lo[1], hi[1]),
                        np.clip(kappa_raw if kappa_raw > 0 else t_span * 0.1, lo[2], hi[2]),
                        np.clip(self._prev_phi_guess.get(i, 0.0), lo[3], hi[3]),
                        np.clip(float(datums[i, 3]), lo[4], hi[4]),
                    ]
                    popt, _ = curve_fit(Q_fit_phase, ts_fit, y_trace,
                                        p0=p0, bounds=(lo, hi), maxfev=8000)
                    fit_y = Q_fit_phase(ts_fit, *popt)
                    self._prev_phi_guess[i] = float(popt[3])
                    shot_phases[i] = np.degrees(popt[3])   # phi  (deg)
                    shot_amps[i]   = popt[1]               # A    (V)
                except Exception:
                    fit_y = np.zeros_like(ts_fit)
            fit_lines.append({
                'name': trace_names[i] if i < len(trace_names) else str(i),
                'x_ms': ts_fit * 1e3,
                'y': fit_y,
                'fixed': bool(eff_fixed),
            })

        self.cavity_trace = {
            'ts_ms': np.asarray(ts) * 1e3,
            'trace_names': list(trace_names),
            'traces': [np.asarray(t) for t in traces],
            'fit_lines': fit_lines,
        }

        shot_num, x = get_metadata(
            path, ax_name=self.x_ax, str_end='.cavity_probe_pico_A.hdf5')
        if x is None:
            x = shot_num
        if shot_num is None or shot_num <= 1 or x is None:
            return

        swept_ixs = np.array([i for i in np.arange(len(eff_fixed_ixs)) if not eff_fixed_ixs[i]])
        if len(swept_ixs) == 0:
            return

        mod_rate = 1.5e6
        t_range = .04
        v_range = self.sweep[1] - self.sweep[0]
        conv = v_range / t_range * mod_rate
        dfs = np.zeros(len(eff_fixed_ixs))
        last_swept = swept_ixs[-1]
        for i in np.arange(len(eff_fixed_ixs)):
            if eff_fixed_ixs[i]:
                dfs[i] = datums[i, 0]
            else:
                dfs[i] = (datums[i, 0] - datums[last_swept, 0]) * conv

        self.cavity_x.append(x)
        self.cavity_dfs.append(dfs)
        self.cavity_phases.append(shot_phases)
        self.cavity_amps.append(shot_amps)
        self.cavity_fixed_ixs = fixed_ixs
        self.window_labels = self._resolve_window_labels(fixed_ixs)

        swepts = dfs[np.logical_not(eff_fixed_ixs)]
        if len(swepts) >= 2:
            cav_detuning = 2e6

            def f_to_n(freq):
                return freq * cav_detuning / 5e3**2 * (1 + freq / cav_detuning)

            g = f_to_n(swepts[0])
            e = f_to_n(swepts[1])
            self.cavity_exc_x.append(x)
            self.cavity_exc_y.append(e / (e + g))

        self.shot_counter += 1

    def _append_error_locked(self, exc, tb):
        ts = time.strftime('%Y-%m-%d %H:%M:%S')
        entry = {'ts': ts, 'short': str(exc).splitlines()[0][:160], 'tb': tb}
        self.error_log.insert(0, entry)
        if len(self.error_log) > 500:
            self.error_log.pop()
        self.error_log_version += 1
        try:
            ERROR_LOG_DIR.mkdir(exist_ok=True)
            log_file = ERROR_LOG_DIR / 'errors_{}.log'.format(ts[:10])
            with open(log_file, 'a', encoding='utf-8') as f:
                f.write('[{}] {}\n{}\n\n'.format(ts, str(exc), tb))
        except OSError:
            pass

    def clear_errors(self):
        with self.lock:
            self.error_log.clear()
            self.error_log_version += 1

    def receive_update(self, context, update_json):
        del context
        with self.lock:
            try:
                update = json.loads(update_json)
                self._handle_experiment_change(update)

                sweep, seq = sweep_params(update)
                if sweep is not None:
                    self.sweep = sweep
                if seq is not None:
                    if seq != self.seq:
                        self.seq_version += 1
                    self.seq = seq

                record = update.get('record', {})
                processed_record = False
                record_errors = []
                if isinstance(record, dict):
                    clock_path = record.get('clock_pico')
                    cavity_path = record.get('cavity_probe_pico')
                    if clock_path is not None:
                        self.last_clock_path = local_path(clock_path)
                        if self._path_is_ready(self.last_clock_path):
                            try:
                                self._process_clock_record(self.last_clock_path)
                                processed_record = True
                            except Exception as exc:
                                tb = traceback.format_exc()
                                record_errors.append(('clock', exc, tb))
                                self._append_error_locked(exc, tb)
                        else:
                            self.message = 'Waiting for clock file: {}'.format(
                                self.last_clock_path)
                    if cavity_path is not None:
                        self.last_cavity_path = local_path(cavity_path)
                        if self._path_is_ready(self.last_cavity_path):
                            try:
                                self._process_cavity_record(self.last_cavity_path)
                                processed_record = True
                            except Exception as exc:
                                tb = traceback.format_exc()
                                record_errors.append(('cavity', exc, tb))
                                self._append_error_locked(exc, tb)
                        else:
                            self.message = 'Waiting for cavity file: {}'.format(
                                self.last_cavity_path)

                if record_errors:
                    source, exc, tb = record_errors[-1]
                    self.last_error = tb
                    self.message = '{} update error: {}'.format(source, exc)
                else:
                    self.last_error = ''
                if (
                    processed_record
                    and not record_errors
                    and self.expt
                    and not self.expt.isnumeric()
                ):
                    self.message = 'Live: {}'.format(self.expt)
                self._touch()
            except Exception as exc:
                tb = traceback.format_exc()
                self.last_error = tb
                self.message = 'Update error: {}'.format(exc)
                self._append_error_locked(exc, tb)
                self._touch()

    def mark_connected(self, server_name, value, message=None):
        with self.lock:
            self.connected[server_name] = value
            if message:
                self.message = message
            elif all(self.connected.values()):
                self.message = 'Connected to LabRAD'
            self._touch()

    def _fit_curve(self, x, y, fit_label=None):
        x = np.asarray(x, dtype=float)
        y = np.asarray(y, dtype=float)
        good = np.isfinite(x) & np.isfinite(y)
        x = x[good]
        y = y[good]
        if len(x) <= 5:
            raise ValueError('Too few points to fit')
        if fit_label is None:
            fit_label = self.fit_labels[self.fit_index]
        result = self._fit_curve_inner(x, y, fit_label)
        result['formula'] = FIT_FORMULAS.get(fit_label, '')
        return result

    def _fit_curve_inner(self, x, y, fit_label):
        order = np.argsort(x)
        x = x[order]
        y = y[order]
        xlo, xhi = float(x[0]), float(x[-1])
        x_range = xhi - xlo
        if x_range == 0:
            raise ValueError('X range is zero')
        y_range = float(max(y) - min(y))
        amp_bound = max(y_range * 3, 1e-9)
        off_lo = float(min(y)) - y_range
        off_hi = float(max(y)) + y_range

        def _fmt_cen(v):
            if self.x_mode_index == 1:
                return 'Cen: {:.1f} Hz'.format(v)
            return 'Cen: {:.6g}'.format(v)

        def _fmt_width(w):
            if self.x_mode_index == 1:
                return 'FWHM: {:.4g} Hz'.format(w)
            return 'FWHM: {:.4g}'.format(w)

        if fit_label in ('Gaussian', 'Inv. Gaussian'):
            inv = fit_label == 'Inv. Gaussian'
            cen_idx = int(np.argmin(y) if inv else np.argmax(y))
            p0 = [x[cen_idx], x_range * 0.2,
                  (-1 if inv else 1) * y_range, float(np.median(y))]
            popt, _ = curve_fit(
                gaussian, x, y, p0=p0,
                bounds=([xlo - x_range * .1, 1e-10, -amp_bound, off_lo],
                        [xhi + x_range * .1, x_range * 2, amp_bound, off_hi]),
            )
            fwhm = abs(popt[1]) * 2 * np.sqrt(2 * np.log(2))
            fit_x = np.linspace(popt[0] - 3*abs(popt[1]), popt[0] + 3*abs(popt[1]), 300)
            return {'x': fit_x, 'y': gaussian(fit_x, *popt),
                    'title': '<br>'.join([_fmt_cen(popt[0]), _fmt_width(fwhm),
                                         'A={:.4g}'.format(popt[2]),
                                         'b={:.4g}'.format(popt[3])])}

        if fit_label in ('Lorentzian', 'Inv. Lorentzian'):
            inv = fit_label == 'Inv. Lorentzian'
            cen_idx = int(np.argmin(y) if inv else np.argmax(y))
            p0 = [x[cen_idx], x_range * 0.1,
                  (-1 if inv else 1) * y_range, float(np.median(y))]
            popt, _ = curve_fit(
                lorentzian, x, y, p0=p0,
                bounds=([xlo - x_range * .1, 1e-10, -amp_bound, off_lo],
                        [xhi + x_range * .1, x_range * 2, amp_bound, off_hi]),
            )
            fwhm = 2 * abs(popt[1])
            fit_x = np.linspace(xlo, xhi, 300)
            return {'x': fit_x, 'y': lorentzian(fit_x, *popt),
                    'title': '<br>'.join([_fmt_cen(popt[0]), _fmt_width(fwhm),
                                         'A={:.4g}'.format(popt[2]),
                                         'b={:.4g}'.format(popt[3])])}

        if fit_label in ('Rabi', 'Inv. Rabi'):
            inv = fit_label == 'Inv. Rabi'
            cen_idx = int(np.argmin(y) if inv else np.argmax(y))
            # w = 1/width; FWHM of sinc² is 0.886/w
            w_guess = 0.886 / (x_range * 0.3)
            p0 = [x[cen_idx], w_guess,
                  (-1 if inv else 1) * y_range, float(np.median(y))]
            popt, _ = curve_fit(
                rabi_sinc2, x, y, p0=p0,
                bounds=([xlo - x_range * .1, 0.886 / (x_range * 2), -amp_bound, off_lo],
                        [xhi + x_range * .1, np.inf, amp_bound, off_hi]),
            )
            fwhm = 0.886 / abs(popt[1])
            fit_x = np.linspace(xlo, xhi, 400)
            return {'x': fit_x, 'y': rabi_sinc2(fit_x, *popt),
                    'title': '<br>'.join([_fmt_cen(popt[0]), _fmt_width(fwhm),
                                         'A={:.4g}'.format(popt[2]),
                                         'b={:.4g}'.format(popt[3])])}

        if fit_label == 'Linear':
            popt, _ = curve_fit(linear_fit, x, y)
            fit_x = np.linspace(xlo, xhi, 100)
            if self.x_mode_index == 1:
                title = 'Slope: {:.4g} /Hz  ({:.4g} /kHz)'.format(
                    popt[0], popt[0] * 1e3)
            else:
                title = 'Slope: {:.4g}'.format(popt[0])
            return {'x': fit_x, 'y': linear_fit(fit_x, *popt), 'title': title}

        if fit_label == 'Exp. decay':
            A_guess = float(y[0] - y[-1])
            tau_guess = x_range / 3.0
            b_guess = float(y[-1])
            p0 = [A_guess if A_guess != 0 else y_range, tau_guess, b_guess]
            popt, _ = curve_fit(
                exp_decay, x, y, p0=p0,
                bounds=([-amp_bound, 1e-10, off_lo],
                        [amp_bound, x_range * 100, off_hi]),
            )
            title = 'τ={:.4g}<br>A={:.4g}<br>b={:.4g}'.format(popt[1], popt[0], popt[2])
            fit_x = np.linspace(xlo, xhi, 200)
            return {'x': fit_x, 'y': exp_decay(fit_x, *popt), 'title': title}

        if fit_label in ('Local max', 'Local min'):
            find_max = fit_label == 'Local max'
            n = len(x)
            # Savitzky-Golay smooth: window ~20% of points, minimum 5, must be odd
            sg_win = max(5, int(n * 0.2))
            if sg_win % 2 == 0:
                sg_win += 1
            y_smooth = (savgol_filter(y, sg_win, polyorder=min(3, sg_win - 1))
                        if n >= sg_win else y.copy())
            peak_idx = int(np.argmax(y_smooth) if find_max else np.argmin(y_smooth))
            # Parabolic fit window: ~15% of points each side, minimum 3
            half_win = max(3, int(n * 0.15))
            lo = max(0, peak_idx - half_win)
            hi = min(n, peak_idx + half_win + 1)
            x_win, y_win = x[lo:hi], y[lo:hi]
            if len(x_win) < 3:
                raise ValueError('Too few points around extremum')
            a_guess = (-y_range if find_max else y_range) / max((x_range * 0.1) ** 2, 1e-20)
            popt, _ = curve_fit(parabola, x_win, y_win,
                                p0=[x[peak_idx], a_guess, float(y[peak_idx])])
            center = popt[0]
            fit_x = np.linspace(x_win[0], x_win[-1], 150)
            peak_y = parabola(center, *popt)
            label = 'Max' if find_max else 'Min'
            if self.x_mode_index == 1:
                title = '{}:{:.1f} Hz<br>y={:.4g}'.format(label, center, peak_y)
            else:
                title = '{}:{:.4g}<br>y={:.4g}'.format(label, center, peak_y)
            return {'x': fit_x, 'y': parabola(fit_x, *popt), 'title': title}

        if fit_label in ('Sine', 'Cosine'):
            N = len(x)
            dx = x_range / max(N - 1, 1)
            freqs = np.fft.rfftfreq(N, d=dx)
            fft_mag = np.abs(np.fft.rfft(y - np.mean(y)))
            f_guess = float(freqs[np.argmax(fft_mag[1:]) + 1]) if N > 2 else 1.0 / x_range
            # Sine: b + 0.5*(1 + C*sin(...)) = b + 0.5*(1 - C*cos(... + π/2))
            phi0 = np.pi / 2 if fit_label == 'Sine' else 0.0
            C_guess = min(abs(y_range) * 2.0, 2.0)
            p0 = [C_guess, f_guess, phi0, float(np.mean(y))]
            f_nyq = 0.5 / dx if dx > 0 else np.inf
            popt, _ = curve_fit(
                ramsey_fringe, x, y, p0=p0, maxfev=10000,
                bounds=([1e-6, 1e-30, -2 * np.pi, off_lo],
                        [np.inf, f_nyq * 2, 2 * np.pi, off_hi]),
            )
            period = 1.0 / abs(popt[1]) if popt[1] != 0 else np.inf
            fit_x = np.linspace(xlo, xhi, 400)
            title = 'f={:.4g}<br>T={:.4g}<br>C={:.3g}<br>φ={:.3g} rad'.format(
                popt[1], period, popt[0], popt[2])
            return {'x': fit_x, 'y': ramsey_fringe(fit_x, *popt), 'title': title}

        if fit_label == 'Mean/Std':
            mean = float(np.mean(y))
            std = float(np.std(y, ddof=1))
            n = len(y)
            title = 'Mean: {:.4g}<br>Std: {:.4g}<br>N: {:d}'.format(mean, std, n)
            return {'x': [], 'y': [], 'title': title}

        raise ValueError('Unknown fit type: {}'.format(fit_label))

    def _get_trace_xy(self, plot_key, trace_idx):
        """Return (x_list, y_list) for the given plot key and trace index."""
        if isinstance(trace_idx, str) and trace_idx.startswith('math:'):
            name = trace_idx[5:]
            mt = next((m for m in self.math_traces if m['name'] == name), None)
            if mt is None:
                return None, None
            try:
                xa, y = self._compute_math_result(mt, self._get_raw_sources())
                return xa.tolist(), y.tolist()
            except Exception:
                return None, None
        if plot_key == 'pmt_exc':
            return self.pmt_exc_x, self.pmt_exc_y
        if plot_key == 'cavity_exc':
            return self.cavity_exc_x, self.cavity_exc_y
        if plot_key == 'pmt_atom':
            ys = [self.pmt_g, self.pmt_e, self.pmt_atom]
            if trace_idx < len(ys):
                return self.pmt_x, ys[trace_idx]
        if plot_key == 'cavity_freq' and self.cavity_x and self.cavity_dfs:
            arr = np.asarray(self.cavity_dfs)
            if trace_idx < arr.shape[1]:
                return self.cavity_x, arr[:, trace_idx].tolist()
        if plot_key == 'cavity_phase' and self.cavity_x and self.cavity_phases:
            arr = np.asarray(self.cavity_phases)
            if trace_idx < arr.shape[1]:
                return self.cavity_x, arr[:, trace_idx].tolist()
        if plot_key == 'cavity_amp' and self.cavity_x and self.cavity_amps:
            arr = np.asarray(self.cavity_amps)
            if trace_idx < arr.shape[1]:
                return self.cavity_x, arr[:, trace_idx].tolist()
        return None, None

    def get_fit_targets(self):
        """Return list of dicts {plot_key, trace_idx, label} for all fittable traces."""
        targets = []
        if self.pmt_exc_x:
            targets.append({'plot_key': 'pmt_exc', 'trace_idx': 0, 'label': 'PMT excitation'})
        if self.cavity_exc_x:
            targets.append({'plot_key': 'cavity_exc', 'trace_idx': 0, 'label': 'Cavity excitation'})
        if self.pmt_x:
            for i, name in enumerate(['PMT ground', 'PMT excited', 'PMT total']):
                targets.append({'plot_key': 'pmt_atom', 'trace_idx': i, 'label': name})
        if self.cavity_x and self.cavity_dfs:
            arr = np.asarray(self.cavity_dfs)
            for i in range(arr.shape[1]):
                label = self.window_labels.get(i) or 'Cav freq {}'.format(i)
                targets.append({'plot_key': 'cavity_freq', 'trace_idx': i, 'label': label})
        if self.cavity_x and self.cavity_phases:
            arr = np.asarray(self.cavity_phases)
            for i in range(arr.shape[1]):
                if not self._effective_is_fixed(i):
                    label = self.window_labels.get(i) or 'Cav phase {}'.format(i)
                    targets.append({'plot_key': 'cavity_phase', 'trace_idx': i, 'label': label})
        if self.cavity_x and self.cavity_amps:
            arr = np.asarray(self.cavity_amps)
            for i in range(arr.shape[1]):
                if not self._effective_is_fixed(i):
                    label = self.window_labels.get(i) or 'Cav amp {}'.format(i)
                    targets.append({'plot_key': 'cavity_amp', 'trace_idx': i, 'label': label})
        for mt in self.math_traces:
            if mt.get('enabled', True):
                targets.append({
                    'plot_key': mt['plot_key'],
                    'trace_idx': 'math:' + mt['name'],
                    'label': '[M] ' + mt['name'],
                })
        return targets

    def do_fit(self, plot_key, trace_idx, fit_label=None):
        with self.lock:
            if fit_label is None:
                fit_label = self.fit_labels[self.fit_index]
            x, y = self._get_trace_xy(plot_key, trace_idx)
            try:
                self.fit_overlays[(plot_key, trace_idx)] = self._fit_curve(x, y, fit_label)
                self.message = 'Fit updated: {} [{}]'.format(plot_key, trace_idx)
            except Exception as exc:
                self.fit_overlays.pop((plot_key, trace_idx), None)
                self.message = 'Fit failed: {}'.format(exc)
            self._touch()

    def clear_fit(self, plot_key, trace_idx):
        with self.lock:
            self.fit_overlays.pop((plot_key, trace_idx), None)
            self._touch()

    def clear_all_fits(self):
        with self.lock:
            self.fit_overlays.clear()
            self._touch()

    def make_figure_for_tab(self, tab_idx):
        with self.lock:
            cached = self._tab_figs.get(tab_idx)
            if cached is not None and cached[0] == self.version:
                return cached[1]
            fig = self._make_figure_for_tab_locked(tab_idx)
            self._tab_figs[tab_idx] = (self.version, fig)
            return fig

    def make_figure(self):
        return self.make_figure_for_tab(self.active_tab)

    def _make_figure_for_tab_locked(self, tab_index):
        tabs = self.layout_config.get('tabs', [])
        if not tabs or tab_index >= len(tabs):
            return go.Figure()
        raw_plots = tabs[tab_index].get('plots', [])
        plots = [p for p in
                 (_normalize_plot_item(item) for item in raw_plots)
                 if p is not None and _is_valid_plot_key(p.get('key', ''))]
        n = len(plots)
        if n == 0:
            return go.Figure()

        ncols = self._best_ncols(n)
        nrows = (n + ncols - 1) // ncols
        specs = [[{'secondary_y': True} for _ in range(ncols)] for _ in range(nrows)]
        titles = [self._plot_display_title(p['key'], p) for p in plots]
        while len(titles) < nrows * ncols:
            titles.append('')

        fig = make_subplots(
            rows=nrows,
            cols=ncols,
            specs=specs,
            subplot_titles=titles,
            vertical_spacing=.10,
            horizontal_spacing=.08,
        )

        for idx, plot_item in enumerate(plots):
            key = plot_item['key']
            base = _key_base(key)
            r = idx // ncols + 1
            c = idx % ncols + 1
            legend_name = 'legend' if idx == 0 else 'legend{}'.format(idx + 1)
            settings = self.get_plot_settings(key, plot_item)
            window_filter = plot_item.get('window_filter')  # None = show all
            if base in DYNAMIC_PLOT_BUILDERS:
                builder_name = DYNAMIC_PLOT_BUILDERS[base][1]
                getattr(self, builder_name)(
                    fig, r, c, legend_name, settings,
                    window_filter=window_filter, plot_key=key)
            else:
                getattr(self, PLOT_REGISTRY[key][1])(
                    fig, r, c, legend_name, settings, window_filter=window_filter)

        self._hide_empty_subplots(fig, n, ncols, nrows)
        self._style_figure_base(fig, nrows=nrows)
        self._place_dynamic_legends(fig, n)
        return fig

    # ── per-plot builders ────────────────────────────────────────────────────

    def _build_pmt_trace(self, fig, row, col, legend_name, settings, window_filter=None):
        if self.pmt_trace:
            t = self.pmt_trace['ts_ms']
            for name, y, color in [
                ('gnd', self.pmt_trace['gnd'], PMT_COLORS['gnd']),
                ('background', self.pmt_trace['background'], PMT_COLORS['background']),
                ('exc', self.pmt_trace['exc'], PMT_COLORS['exc']),
            ]:
                fig.add_trace(
                    go.Scattergl(
                        x=_to_list(t), y=_to_list(y),
                        mode='markers',
                        marker=self._dot(color),
                        name='PMT {}'.format(name),
                        legend=legend_name,
                    ),
                    row=row, col=col,
                )
        xlim, ylim = settings.get('xlim'), settings.get('ylim')
        fig.update_xaxes(title_text='Time (ms)', row=row, col=col, **_range_kwargs(xlim))
        fig.update_yaxes(title_text='PMT voltage', row=row, col=col, **_range_kwargs(ylim))

    def _build_pmt_atom(self, fig, row, col, legend_name, settings, window_filter=None):
        self._render_fit_overlays_for_plot(fig, 'pmt_atom', row, col, legend_name)
        if self.pmt_x:
            for name, y, color in [
                ('ground', self.pmt_g, PMT_COLORS['gnd']),
                ('excited', self.pmt_e, PMT_COLORS['exc']),
                ('total', self.pmt_atom, PMT_COLORS['total']),
            ]:
                fig.add_trace(
                    go.Scatter(
                        x=self._scaled_x(self.pmt_x), y=_to_list(y),
                        mode='markers',
                        marker=self._marker(color),
                        name='PMT {}'.format(name),
                        legend=legend_name,
                    ),
                    row=row, col=col,
                )
        xlim, ylim = settings.get('xlim'), settings.get('ylim')
        self._render_math_traces_for_plot(fig, 'pmt_atom', row, col, legend_name)
        fig.update_xaxes(title_text=self._x_label(), row=row, col=col, **_range_kwargs(xlim))
        rng = _range_kwargs(ylim)
        fig.update_yaxes(title_text='Atom number', row=row, col=col,
                         **(rng if rng else {'rangemode': 'tozero'}))

    def _build_pmt_exc(self, fig, row, col, legend_name, settings, window_filter=None):
        self._render_fit_overlays_for_plot(fig, 'pmt_exc', row, col, legend_name)
        self._add_excitation_plot(
            fig, self.pmt_exc_x, self.pmt_exc_y, 'pmt_exc',
            row=row, col=col, legend_name=legend_name)
        self._render_math_traces_for_plot(fig, 'pmt_exc', row, col, legend_name)
        xlim, ylim = settings.get('xlim'), settings.get('ylim')
        fig.update_xaxes(title_text=self._x_label(), row=row, col=col, **_range_kwargs(xlim))
        fig.update_yaxes(title_text='Excitation fraction', row=row, col=col, **_range_kwargs(ylim))

    def _build_cavity_trace(self, fig, row, col, legend_name, settings, window_filter=None):
        if self.cavity_trace:
            t = self.cavity_trace['ts_ms']
            traces = self.cavity_trace['traces']
            trace_names = self.cavity_trace['trace_names']
            step = max(1, int(len(t) / 900))
            for i, y in enumerate(traces):
                label = self.window_labels.get(i)
                if window_filter is not None and label not in window_filter:
                    continue
                color = self._label_color(label) if label else self._trace_color(i, len(traces))
                display_name = label if label else trace_names[i] if i < len(trace_names) else str(i)
                fig.add_trace(
                    go.Scattergl(
                        x=_to_list(t[::step]),
                        y=_to_list(np.asarray(y)[::step]),
                        mode='markers',
                        marker=self._dot(color, opacity=0.25),
                        name=_plotly_label(display_name, 'Raw'),
                        legend=legend_name,
                        showlegend=False,
                    ),
                    row=row, col=col,
                )
            for i, fit in enumerate(self.cavity_trace.get('fit_lines', [])):
                label = self.window_labels.get(i)
                if window_filter is not None and label not in window_filter:
                    continue
                color = self._label_color(label) if label else self._trace_color(i, len(traces))
                display_name = label if label else fit['name']
                fig.add_trace(
                    go.Scatter(
                        x=_to_list(fit['x_ms']),
                        y=_to_list(fit['y']),
                        mode='lines',
                        line={'width': 2, 'color': color},
                        name=_plotly_label(display_name, 'Fit'),
                        legend=legend_name,
                    ),
                    row=row, col=col,
                )
        xlim, ylim = settings.get('xlim'), settings.get('ylim')
        fig.update_xaxes(title_text='Time (ms)', row=row, col=col, **_range_kwargs(xlim))
        fig.update_yaxes(title_text='Homodyne voltage', row=row, col=col, **_range_kwargs(ylim))

    def _build_cavity_freq(self, fig, row, col, legend_name, settings, window_filter=None):
        self._render_fit_overlays_for_plot(fig, 'cavity_freq', row, col, legend_name)
        if self.cavity_x and self.cavity_dfs:
            arr = np.asarray(self.cavity_dfs)
            for i in np.arange(arr.shape[1]):
                label = self.window_labels.get(i)
                if window_filter is not None and label not in window_filter:
                    continue
                is_fixed = self._effective_is_fixed(i)
                color = self._label_color(label) if label else self._trace_color(i, arr.shape[1])
                display_name = label if label else 'Cav window {}'.format(i)
                fig.add_trace(
                    go.Scatter(
                        x=self._scaled_x(self.cavity_x),
                        y=_to_list(arr[:, i]),
                        mode='markers',
                        marker=self._marker(color, opacity=.85),
                        name=_plotly_label(display_name),
                        legend=legend_name,
                    ),
                    row=row, col=col,
                    secondary_y=is_fixed,
                )
        xlim = settings.get('xlim')
        ylim = settings.get('ylim')
        ylim2 = settings.get('ylim2')
        self._render_math_traces_for_plot(fig, 'cavity_freq', row, col, legend_name)
        fig.update_xaxes(title_text=self._x_label(), row=row, col=col, **_range_kwargs(xlim))
        fig.update_yaxes(title_text='Delta freq, sweep', row=row, col=col, secondary_y=False,
                         **_range_kwargs(ylim))
        fig.update_yaxes(title_text='Delta V, fixed', row=row, col=col, secondary_y=True,
                         **_range_kwargs(ylim2))

    def _build_cavity_exc(self, fig, row, col, legend_name, settings, window_filter=None):
        self._render_fit_overlays_for_plot(fig, 'cavity_exc', row, col, legend_name)
        self._add_excitation_plot(
            fig, self.cavity_exc_x, self.cavity_exc_y, 'cavity_exc',
            row=row, col=col, legend_name=legend_name)
        self._render_math_traces_for_plot(fig, 'cavity_exc', row, col, legend_name)
        xlim, ylim = settings.get('xlim'), settings.get('ylim')
        fig.update_xaxes(title_text=self._x_label(), row=row, col=col, **_range_kwargs(xlim))
        fig.update_yaxes(title_text='Excitation fraction', row=row, col=col, **_range_kwargs(ylim))

    def _build_cavity_phase(self, fig, row, col, legend_name, settings, window_filter=None):
        self._build_cavity_fit_param(
            fig, row, col, legend_name, settings,
            data=self.cavity_phases,
            ylabel='Fit phase φ (deg)',
            plot_key='cavity_phase',
            window_filter=window_filter,
        )

    def _build_cavity_amp(self, fig, row, col, legend_name, settings, window_filter=None):
        self._build_cavity_fit_param(
            fig, row, col, legend_name, settings,
            data=self.cavity_amps,
            ylabel='Fit amplitude A (V)',
            plot_key='cavity_amp',
            window_filter=window_filter,
        )

    def _build_cavity_fit_param(self, fig, row, col, legend_name, settings,
                                data, ylabel, plot_key, window_filter=None):
        self._render_fit_overlays_for_plot(fig, plot_key, row, col, legend_name)
        if self.cavity_x and data:
            arr = np.asarray(data)
            n_traces = arr.shape[1]
            for i in range(n_traces):
                if self._effective_is_fixed(i):
                    continue
                label = self.window_labels.get(i)
                if window_filter is not None and label not in window_filter:
                    continue
                col_data = arr[:, i]
                valid = np.isfinite(col_data)
                if not np.any(valid):
                    continue
                color = self._label_color(label) if label else self._trace_color(i, n_traces)
                display_name = label if label else 'Cav win {}'.format(i)
                fig.add_trace(
                    go.Scatter(
                        x=self._scaled_x(np.asarray(self.cavity_x)[valid]),
                        y=_to_list(col_data[valid]),
                        mode='markers',
                        marker=self._marker(color, opacity=.85),
                        name=_plotly_label(display_name),
                        legend=legend_name,
                    ),
                    row=row, col=col,
                )
        self._render_math_traces_for_plot(fig, plot_key, row, col, legend_name)
        xlim, ylim = settings.get('xlim'), settings.get('ylim')
        fig.update_xaxes(title_text=self._x_label(), row=row, col=col, **_range_kwargs(xlim))
        fig.update_yaxes(title_text=ylabel, row=row, col=col,
                         **_range_kwargs(ylim))

    def _build_blank_out(self, fig, row, col, legend_name, settings,
                         window_filter=None, plot_key='blank'):
        """Blank panel — shows math traces and fit overlays targeted at this key."""
        self._render_fit_overlays_for_plot(fig, plot_key, row, col, legend_name)
        self._render_math_traces_for_plot(fig, plot_key, row, col, legend_name)
        xlim, ylim = settings.get('xlim'), settings.get('ylim')
        ylabel = _key_label(plot_key) or 'Value'
        fig.update_xaxes(title_text=self._x_label(), row=row, col=col, **_range_kwargs(xlim))
        fig.update_yaxes(title_text=ylabel, row=row, col=col, **_range_kwargs(ylim))

    def _build_correlation(self, fig, row, col, legend_name, settings,
                           window_filter=None, plot_key='correlation'):
        """Scatter of source A (y-axis) vs source B (x-axis)."""
        self._render_fit_overlays_for_plot(fig, plot_key, row, col, legend_name)
        sources = self._get_raw_sources()
        a_key = settings.get('a_key')
        b_key = settings.get('b_key')
        a_src = sources.get(a_key) if a_key else None
        b_src = sources.get(b_key) if b_key else None
        if a_src and b_src:
            xa = np.asarray(a_src['x'])
            xb = np.asarray(b_src['x'])
            ya = np.asarray(a_src['y'], dtype=float)
            yb = np.asarray(b_src['y'], dtype=float)
            common = np.intersect1d(xa, xb)
            if len(common):
                y_plot = ya[np.isin(xa, common)]
                x_plot = yb[np.isin(xb, common)]
            else:
                n = min(len(ya), len(yb))
                y_plot, x_plot = ya[:n], yb[:n]
            valid = np.isfinite(x_plot) & np.isfinite(y_plot)
            if np.any(valid):
                fig.add_trace(
                    go.Scatter(
                        x=_to_list(x_plot[valid]),
                        y=_to_list(y_plot[valid]),
                        mode='markers',
                        marker=self._marker(CAVITY_COLORS[0]),
                        name='{} vs {}'.format(a_src['label'], b_src['label']),
                        legend=legend_name,
                    ),
                    row=row, col=col,
                )
        self._render_math_traces_for_plot(fig, plot_key, row, col, legend_name)
        xlim, ylim = settings.get('xlim'), settings.get('ylim')
        x_lbl = b_src['label'] if b_src else 'B'
        y_lbl = a_src['label'] if a_src else 'A'
        fig.update_xaxes(title_text=x_lbl, row=row, col=col, **_range_kwargs(xlim))
        fig.update_yaxes(title_text=y_lbl, row=row, col=col, **_range_kwargs(ylim))

    def _build_adev(self, fig, row, col, legend_name, settings,
                    window_filter=None, plot_key='adev'):
        """Allan deviation of a chosen source."""
        import allantools
        self._render_fit_overlays_for_plot(fig, plot_key, row, col, legend_name)
        sources = self._get_raw_sources()
        a_key = settings.get('a_key')
        a_src = sources.get(a_key) if a_key else None
        if a_src:
            y = np.asarray(a_src['y'], dtype=float)
            y = y[np.isfinite(y)]
            if len(y) >= 4:
                tau0 = float(settings.get('tau0', 1.0))
                try:
                    taus, adev, _, _ = allantools.oadev(
                        y, rate=1.0 / tau0, data_type='freq', taus='all')
                    fig.add_trace(
                        go.Scatter(
                            x=_to_list(taus),
                            y=_to_list(adev),
                            mode='lines+markers',
                            marker={'size': 5},
                            line={'width': 1.5},
                            name=a_src['label'],
                            legend=legend_name,
                        ),
                        row=row, col=col,
                    )
                except Exception:
                    pass
        self._render_math_traces_for_plot(fig, plot_key, row, col, legend_name)
        xlim, ylim = settings.get('xlim'), settings.get('ylim')
        fig.update_xaxes(title_text='Averaging time (s)', type='log',
                         row=row, col=col, **_range_kwargs(xlim))
        fig.update_yaxes(title_text='Allan dev', type='log',
                         row=row, col=col, **_range_kwargs(ylim))

    # ── shared helpers ───────────────────────────────────────────────────────

    def _add_excitation_plot(self, fig, x, y, plot_key, row, col, legend_name='legend'):
        if x:
            fig.add_trace(
                go.Scatter(
                    x=self._scaled_x(x),
                    y=_to_list(y),
                    mode='markers',
                    marker=self._marker(PMT_COLORS['exc_frac']),
                    name=plot_key.replace('_', ' '),
                    legend=legend_name,
                ),
                row=row,
                col=col,
            )

    def _render_fit_overlays_for_plot(self, fig, plot_key, row, col, legend_name):
        """Add all fit overlay traces stored for plot_key onto the figure."""
        if not self.layout_config.get('show_fit', True):
            return
        fit_color = self._fit_line_color()
        dark = self.layout_config.get('theme', 'custom') in _DARK_THEMES
        ann_bg = 'rgba(0,0,0,0.25)' if dark else 'rgba(255,255,255,0.6)'

        # Place annotations in the corner opposite the subplot legend to avoid overlap.
        leg_pos = self.layout_config.get('legend_position', 'inner_top_left')
        _opposite = {
            'inner_top_left':     (0.98, 0.97, 'right', 'top'),
            'inner_top_right':    (0.02, 0.97, 'left',  'top'),
            'inner_bottom_left':  (0.98, 0.03, 'right', 'bottom'),
            'inner_bottom_right': (0.02, 0.03, 'left',  'bottom'),
        }
        ann_x, ann_y0, xanchor, yanchor = _opposite.get(
            leg_pos, (0.98, 0.97, 'right', 'top'))
        # Stack multiple annotations away from the starting corner.
        y_step = -0.12 if yanchor == 'top' else 0.12

        ann_y = ann_y0
        for (pk, ti), overlay in self.fit_overlays.items():
            if pk != plot_key:
                continue
            fig.add_trace(
                go.Scatter(
                    x=self._scaled_x(overlay['x']),
                    y=_to_list(overlay['y']),
                    mode='lines',
                    line={'color': fit_color, 'width': 3},
                    name='Fit {} [{}]'.format(pk.replace('_', ' '), ti),
                    legend=legend_name,
                ),
                row=row,
                col=col,
            )
            title = overlay['title']
            fig.add_annotation(
                text='<b>{}</b>'.format(title),
                row=row, col=col,
                xref='x domain', yref='y domain',
                x=ann_x, y=ann_y,
                xanchor=xanchor, yanchor=yanchor,
                showarrow=False,
                font={'size': 12, 'color': fit_color},
                bgcolor=ann_bg,
                borderpad=3,
                align='left',
            )
            n_lines = title.count('<br>') + 1
            ann_y += y_step * n_lines

    # ── Math trace methods ────────────────────────────────────────────────────

    def _get_raw_sources(self):
        """Return dict {key: {key,label,x,y}} for original (non-math) data."""
        out = {}
        if self.pmt_x:
            for name, y in [('PMT ground', self.pmt_g),
                             ('PMT excited', self.pmt_e),
                             ('PMT total', self.pmt_atom)]:
                k = 'pmt_atom:{}'.format(name)
                out[k] = {'key': k, 'label': name,
                           'x': list(self.pmt_x), 'y': _to_list(y)}
        if self.pmt_exc_x:
            out['pmt_exc:0'] = {'key': 'pmt_exc:0', 'label': 'PMT excitation',
                                 'x': list(self.pmt_exc_x), 'y': _to_list(self.pmt_exc_y)}
        if self.cavity_x and self.cavity_dfs:
            arr = np.asarray(self.cavity_dfs)
            for i in range(arr.shape[1]):
                lbl = self.window_labels.get(i) or 'Cav freq {}'.format(i)
                k = 'cavity_freq:{}'.format(i)
                out[k] = {'key': k, 'label': lbl,
                           'x': list(self.cavity_x), 'y': arr[:, i].tolist()}
        if self.cavity_exc_x:
            out['cavity_exc:0'] = {'key': 'cavity_exc:0', 'label': 'Cavity excitation',
                                    'x': list(self.cavity_exc_x), 'y': _to_list(self.cavity_exc_y)}
        if self.cavity_x and self.cavity_amps:
            arr = np.asarray(self.cavity_amps)
            for i in range(arr.shape[1]):
                if self._effective_is_fixed(i):
                    continue
                lbl = (self.window_labels.get(i) or 'Cav amp {}'.format(i)) + ' amp'
                k = 'cavity_amp:{}'.format(i)
                out[k] = {'key': k, 'label': lbl,
                           'x': list(self.cavity_x), 'y': arr[:, i].tolist()}
        if self.cavity_x and self.cavity_phases:
            arr = np.asarray(self.cavity_phases)
            for i in range(arr.shape[1]):
                if self._effective_is_fixed(i):
                    continue
                lbl = (self.window_labels.get(i) or 'Cav phase {}'.format(i)) + ' phase'
                k = 'cavity_phase:{}'.format(i)
                out[k] = {'key': k, 'label': lbl,
                           'x': list(self.cavity_x), 'y': arr[:, i].tolist()}
        return out

    def get_math_sources(self):
        """Return list of source dicts for the UI trace selectors (raw sources only)."""
        return list(self._get_raw_sources().values())

    def _compute_math_result(self, recipe, sources):
        """Compute (xa, y) arrays from a recipe dict and a sources dict."""
        op = recipe['op']
        src_a = sources.get(recipe.get('a_key', ''))
        if src_a is None:
            raise ValueError('Source A not found')
        xa = np.asarray(src_a['x'], dtype=float)
        ya = np.asarray(src_a['y'], dtype=float)

        formula, n_traces, _ = MATH_OPS.get(op, ('', 1, []))
        yb = None
        if n_traces == 2:
            src_b = sources.get(recipe.get('b_key', ''))
            if src_b is None:
                raise ValueError('Source B not found')
            xb = np.asarray(src_b['x'], dtype=float)
            yb = np.asarray(src_b['y'], dtype=float)
            if not np.array_equal(xa, xb):
                yb = np.interp(xa, xb, yb)

        k = float(recipe.get('k', 1.0))
        c = float(recipe.get('c', 0.0))
        N = max(1, int(recipe.get('N_window', 5)))

        if op == 'Difference':
            y = ya - yb
        elif op == 'Scaled diff':
            y = ya - k * yb
        elif op == 'Ratio':
            y = ya / yb
        elif op == 'Asymmetry':
            y = (ya - yb) / (ya + yb)
        elif op == 'Normalized exc':
            y = ya / (ya + yb)
        elif op == 'Scale + offset':
            y = k * ya + c
        elif op == 'Detrend':
            y = ya - np.mean(ya)
        elif op == 'Running mean':
            y = np.convolve(ya, np.ones(N) / N, mode='same')
        elif op == 'Running std':
            y = np.array([np.std(ya[max(0, i - N // 2): i + N // 2 + 1])
                          for i in range(len(ya))])
        elif op == 'Z-score':
            s = np.std(ya)
            y = (ya - np.mean(ya)) / s if s > 0 else np.zeros_like(ya)
        elif op == 'Outlier clip':
            mean, s = np.mean(ya), np.std(ya)
            y = np.where(np.abs(ya - mean) > k * s, np.nan, ya)
        elif op == 'Freq → N':
            dc_MHz = float(recipe.get('delta_c', 8.0))
            g_kHz = float(recipe.get('g_kHz', 5.7))
            # N = f*dc_MHz/(g_kHz²) * (1 + 0.5*f/(dc_MHz*1e6))  (f in Hz)
            y = ya * dc_MHz / (g_kHz ** 2) * (1.0 + 0.5 * ya / (dc_MHz * 1e6))
        elif op == 'Exc → φ':
            # Pe = b + 0.5*(1 + C*sin(φ))  →  φ = arcsin((2*(Pe-b)-1)/C)
            # Pe~0.5, b=0 → φ~0
            C = k if k != 0 else 1.0
            arg = np.clip((2.0 * (ya - c) - 1.0) / C, -1.0, 1.0)
            y = np.arcsin(arg)
        elif op == 'Custom':
            ns = {'A': ya, 'B': yb if yb is not None else ya, 'x': xa, 'np': np}
            y = np.asarray(eval(str(recipe.get('expr', 'A')),
                                {'__builtins__': {}}, ns), dtype=float)
        else:
            raise ValueError('Unknown op: {}'.format(op))

        return xa, y

    def compute_math_trace(self, op, a_key, b_key, k, c, N, expr,
                           name, plot_key, delta_c=8.0, g_kHz=5.7,
                           a_label='', b_label=''):
        """Validate the recipe now, then store it (result computed live at render)."""
        sources = self._get_raw_sources()
        recipe = {
            'name': name, 'plot_key': plot_key, 'op': op,
            'a_key': a_key, 'b_key': b_key,
            'k': float(k), 'c': float(c), 'N_window': max(1, int(N)),
            'expr': str(expr),
            'delta_c': float(delta_c), 'g_kHz': float(g_kHz),
            'enabled': True,
            'a_label': a_label, 'b_label': b_label,
        }
        self._compute_math_result(recipe, sources)   # raises if invalid
        with self.lock:
            self.math_traces = [mt for mt in self.math_traces if mt['name'] != name]
            self.math_traces.append(recipe)
        self._save_math_to_layout()

    def toggle_math_trace(self, name):
        with self.lock:
            for mt in self.math_traces:
                if mt['name'] == name:
                    mt['enabled'] = not mt.get('enabled', True)
                    break
        self._save_math_to_layout()

    def remove_math_trace(self, name):
        with self.lock:
            self.math_traces = [mt for mt in self.math_traces if mt['name'] != name]
        self._save_math_to_layout()

    def clear_math_traces(self):
        with self.lock:
            self.math_traces = []
        self._save_math_to_layout()

    def _save_math_to_layout(self):
        with self.lock:
            self.layout_config['math_traces'] = list(self.math_traces)
        try:
            with open(LAYOUT_CONFIG_PATH, 'w') as f:
                json.dump(self.layout_config, f, indent=2)
        except Exception as exc:
            print('Failed to save math traces: {}'.format(exc))

    def _render_math_traces_for_plot(self, fig, plot_key, row, col, legend_name):
        """Recompute and overlay math traces live onto the figure."""
        sources = self._get_raw_sources()
        for mt in self.math_traces:
            if mt['plot_key'] != plot_key or not mt.get('enabled', True):
                continue
            try:
                xa, y = self._compute_math_result(mt, sources)
            except Exception:
                continue
            fig.add_trace(
                go.Scatter(
                    x=self._scaled_x(xa.tolist()),
                    y=y.tolist(),
                    mode='markers',
                    marker={'size': 7, 'symbol': 'diamond', 'line': {'width': 0}},
                    name=_plotly_label(mt['name'], '[M]'),
                    legend=legend_name,
                ),
                row=row, col=col,
            )

    def _trace_color(self, index, total):
        if index == total - 1:
            return '#6b7280'
        return CAVITY_COLORS[index % len(CAVITY_COLORS)]

    def _marker(self, color, opacity=1.0):
        return {
            'size': MARKER_SIZE,
            'symbol': 'circle',
            'color': color,
            'opacity': opacity,
            'line': MARKER_LINE,
        }

    def _dot(self, color, opacity=0.35):
        """Subtle dot for raw time-series traces — small, no border."""
        return {
            'size': 3,
            'symbol': 'circle',
            'color': color,
            'opacity': opacity,
            'line': {'width': 0},
        }

    def _subplot_legend_layout(self, fig, xaxis_name, yaxis_name):
        x_domain = getattr(fig.layout, xaxis_name).domain
        y_domain = getattr(fig.layout, yaxis_name).domain
        pos = self.layout_config.get('legend_position', 'inner_top_left')
        dx, dy = 0.01, 0.015
        if pos == 'inner_top_right':
            lx, ly, xa, ya = x_domain[1] - dx, y_domain[1] - dy, 'right', 'top'
        elif pos == 'inner_bottom_left':
            lx, ly, xa, ya = x_domain[0] + dx, y_domain[0] + dy, 'left', 'bottom'
        elif pos == 'inner_bottom_right':
            lx, ly, xa, ya = x_domain[1] - dx, y_domain[0] + dy, 'right', 'bottom'
        else:  # inner_top_left (default)
            lx, ly, xa, ya = x_domain[0] + dx, y_domain[1] - dy, 'left', 'top'
        theme = self.layout_config.get('theme', 'custom')
        if theme in _DARK_THEMES:
            bgcolor = 'rgba(17,18,23,0.9)'
            bordercolor = 'rgba(204,204,220,0.2)'
            font_color = TEXT_COLOR
        else:
            bgcolor = 'rgba(255,255,255,0.92)'
            bordercolor = 'rgba(0,0,0,0.15)'
            font_color = 'rgba(0,0,0,0.75)'
        return {
            'x': lx, 'y': ly,
            'xanchor': xa, 'yanchor': ya,
            'bgcolor': bgcolor,
            'bordercolor': bordercolor,
            'borderwidth': 1,
            'font': {'size': 10, 'color': font_color},
            'itemsizing': 'constant',
        }

    @staticmethod
    def _best_ncols(n):
        """Choose ncols (2–4) that minimises empty cells then number of rows."""
        if n <= 3:
            return max(1, n)
        best_c, best_key = 3, (float('inf'), float('inf'))
        for c in range(2, 5):
            r = (n + c - 1) // c
            e = r * c - n
            key = (r, e)
            if key < best_key:
                best_key, best_c = key, c
        return best_c

    def _hide_empty_subplots(self, fig, n, ncols, nrows):
        """Make phantom axes for unfilled grid cells invisible."""
        for idx in range(n, nrows * ncols):
            xn = idx + 1
            yn = idx * 2 + 1
            xname = 'xaxis' if xn == 1 else 'xaxis{}'.format(xn)
            yname_p = 'yaxis' if yn == 1 else 'yaxis{}'.format(yn)
            yname_s = 'yaxis{}'.format(yn + 1)
            fig.update_layout(**{
                xname: dict(visible=False),
                yname_p: dict(visible=False),
                yname_s: dict(visible=False),
            })

    def _place_dynamic_legends(self, fig, n_plots):
        # With all secondary_y=True, plotly numbers axes as:
        # subplot idx → xaxis_num = idx+1, primary_y_num = idx*2+1
        show = self.layout_config.get('show_legend', True)
        kwargs = {}
        for idx in range(n_plots):
            xn = idx + 1
            yn = idx * 2 + 1
            xname = 'xaxis' if xn == 1 else 'xaxis{}'.format(xn)
            yname = 'yaxis' if yn == 1 else 'yaxis{}'.format(yn)
            lname = 'legend' if idx == 0 else 'legend{}'.format(idx + 1)
            kwargs[lname] = {**self._subplot_legend_layout(fig, xname, yname),
                             'visible': show}
        fig.update_layout(**kwargs)

    def _style_figure_base(self, fig, nrows=2):
        theme = self.layout_config.get('theme', 'custom')
        fs_name = self.layout_config.get('font_size', 'medium')
        fs = FONT_SIZE_PRESETS.get(fs_name, 12)
        h = max(500, min(1400, 380 * nrows + 80))
        if theme == 'custom':
            fig.update_layout(
                height=h,
                margin={'l': 50, 'r': 30, 't': 65, 'b': 45},
                paper_bgcolor=PAPER_BG,
                plot_bgcolor=PLOT_BG,
                font={'color': TEXT_COLOR, 'size': fs},
                uirevision='cavity-clock',
                title={'text': self.expt, 'x': .5, 'font': {'color': TEXT_COLOR}},
            )
            fig.update_xaxes(
                showgrid=True, gridcolor=GRID_COLOR,
                zeroline=False, linecolor=AXIS_COLOR,
                tickcolor=AXIS_COLOR, ticks='outside',
            )
            fig.update_yaxes(
                showgrid=True, gridcolor=GRID_COLOR,
                zeroline=False, linecolor=AXIS_COLOR,
                tickcolor=AXIS_COLOR, ticks='outside',
            )
        else:
            fig.update_layout(
                template=theme,
                height=h,
                margin={'l': 50, 'r': 30, 't': 65, 'b': 45},
                uirevision='cavity-clock',
                font={'size': fs},
                title={'text': self.expt, 'x': .5},
            )

    def snapshot(self):
        with self.lock:
            return {
                'connected': dict(self.connected),
                'message': self.message,
                'last_error': self.last_error,
                'last_update': self.last_update,
                'last_clock_path': self.last_clock_path,
                'last_cavity_path': self.last_cavity_path,
                'expt': self.expt,
                'b_load': '' if self.b_load is None else str(self.b_load),
                't_dark': '' if self.t_dark is None else str(self.t_dark),
                'shot_counter': self.shot_counter,
                'counter_thresh': self.counter_thresh,
                'x_label': self.labels[self.x_mode_index],
                'x_param': self.default_axes[-1] or '',
                'fit_label': self.fit_labels[self.fit_index],
                'version': self.version,
                'active_tab': self.active_tab,
                'tab_names': list(self.tab_names),
                'error_log': list(self.error_log[:100]),
                'error_log_version': self.error_log_version,
                'seq_version': self.seq_version,
            }


state = CavityClockState()


@app.get('/api/cavity-clock/state')
def api_state():
    return JSONResponse(state.snapshot())


@inlineCallbacks
def connect_one(server_name, client_name, update_id):
    try:
        cxn = connection()
        state.connections.append(cxn)
        yield cxn.connect(name=client_name)
        server = yield cxn.get_server(server_name)
        yield server.signal__update(update_id)
        yield server.addListener(
            listener=state.receive_update,
            source=None,
            ID=update_id,
        )
        state.mark_connected(server_name, True)
        print('connected to {}'.format(server_name))
    except Exception as exc:
        state.mark_connected(
            server_name,
            False,
            '{} connection failed: {}'.format(server_name, exc),
        )
        print('connection to {} failed: {}'.format(server_name, exc))


def start_labrad_thread():
    def run():
        reactor.callWhenRunning(
            connect_one,
            'clock_pico',
            'nicegui cavity clock viewer: clock',
            state.update_id_clock,
        )
        reactor.callWhenRunning(
            connect_one,
            'cavity_probe_pico',
            'nicegui cavity clock viewer: cavity',
            state.update_id_cavity,
        )
        reactor.run(installSignalHandlers=False)

    thread = threading.Thread(target=run, name='cavity-clock-labrad', daemon=True)
    thread.start()


def pick_port(start_port):
    for port in range(start_port, start_port + 20):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                sock.bind(('127.0.0.1', port))
            except OSError:
                continue
            return port
    return start_port


def allow_nicegui_without_process_pool():
    from nicegui import run as nicegui_run

    original_setup = nicegui_run.setup

    def safe_setup():
        try:
            original_setup()
        except (OSError, PermissionError) as exc:
            nicegui_run.process_pool = None
            print('NiceGUI process pool disabled: {}'.format(exc))

    nicegui_run.setup = safe_setup


# ── Module-level constants (extracted from build_page) ────────────────────────

_CFG_CARD = ('background:var(--cc-bg-card);border:1px solid var(--cc-border);'
             'margin-bottom:6px;padding:8px 10px;border-radius:4px;')
_POSITIONS = ['inner_top_left', 'inner_top_right', 'inner_bottom_left', 'inner_bottom_right']
_POS_LABELS = {
    'inner_top_left': 'TL', 'inner_top_right': 'TR',
    'inner_bottom_left': 'BL', 'inner_bottom_right': 'BR',
}
_FIT_GROUP_ORDER = [
    ('pmt_exc',     'PMT Excitation'),
    ('pmt_atom',    'PMT Atom Counts'),
    ('cavity_exc',  'Cavity Excitation'),
    ('cavity_freq', 'Cavity Frequency'),
    ('cavity_phase','Cavity Phase'),
    ('cavity_amp',  'Cavity Amplitude'),
]


class _PageContext:
    """Per-client state for build_page() — one instance per browser connection."""

    def __init__(self, state):
        self.state = state
        # per-client scalars
        self.configure_active = False
        self.fit_panel_active = False
        self.math_panel_active = False
        self.show_legend_panel = False
        self.local_active_tab = 0
        self.cfg_active_tab = 'layout'
        self.draft_config: dict = copy.deepcopy(state.layout_config)
        self.lt_open: set = set()
        self.trace_fit_fns: dict = {}
        self.last_seen: dict = {
            'version': -1, 'tab_names': None,
            'error_log_version': -1, 'seq_version': -1,
            'fit_target_keys': None,
        }
        # UI elements (populated by builders)
        self.tab_bar_el = None
        self.tab_buttons: list = []
        self.configure_btn = None
        self.fit_panel_btn = None
        self.plot_wrapper_el = None
        self.plot_panel_el = None
        self.legend_panel_el = None
        self.configure_panel_el = None
        self.fit_panel_el = None
        self.math_panel_el = None
        self.math_panel_btn = None
        self.plot_ref: dict = {}
        self.status_label = None
        self.x_select = None
        self.param_input = None
        self.fit_select = None
        self.fit_fn_select = None
        self.status_rows: dict = {}
        self.subplot_legend_label = None
        self.legend_pos_label = None
        self.hide_fit_label = None
        self.quick_target = None
        self.quick_formula_label = None
        self.quick_result_label = None
        self.cfg_tab_bar_el = None
        self.cfg_section_els: dict = {}
        # Refreshables (populated by builders)
        self.legend_panel_content = None
        self.fit_targets_content = None
        self.quick_target_select = None
        self.sequence_content = None
        self.error_log_content = None
        self.cfg_global_lims = None
        self.cfg_style = None
        self.cfg_label_tables = None
        self.cfg_tabs = None
        self.math_panel_content = None
        # math form state
        self._math_op = 'Difference'
        self._math_a_key = None
        self._math_b_key = None
        self._math_k = 1.0
        self._math_c = 0.0
        self._math_N = 5
        self._math_expr = 'A - B'
        self._math_name = 'math1'
        self._math_plot_key = 'pmt_atom'
        self._math_delta_c = 8.0
        self._math_g_kHz = 5.7
        # Handlers (populated by _setup_* functions)
        self._rebuild_tab_bar = None
        self._select_tab = None
        self._open_configure = None
        self._close_configure = None
        self._open_fit_panel = None
        self._close_fit_panel = None
        self._open_math_panel = None
        self._close_math_panel = None
        self._toggle_math_panel = None
        self._save_configure = None
        self._build_cfg_tab_bar = None
        self._select_cfg_tab = None
        self._get_draft_setting = None
        self._set_draft_setting = None
        self._global_lim_row = None
        self._plot_lim_row = None
        self._set_tab_name = None
        self._set_plot = None
        self._move_plot = None
        self._remove_plot = None
        self._add_plot = None
        self._remove_tab = None
        self._add_tab = None
        self._add_label_table = None
        self._remove_label_table = None
        self._set_table_name = None
        self._set_window_label = None
        self._set_window_fixed = None


def _add_page_css():
    ui.add_css('''
        :root {
            --cc-bg-body:      #111217;
            --cc-bg-panel:     #181b1f;
            --cc-bg-card:      #22252b;
            --cc-bg-expansion: #1a1b1e;
            --cc-text:         #ccccdc;
            --cc-text-dim:     rgba(204,204,220,0.65);
            --cc-text-muted:   rgba(204,204,220,0.55);
            --cc-text-faint:   rgba(204,204,220,0.35);
            --cc-text-btn:     rgba(204,204,220,0.75);
            --cc-border:       rgba(204,204,220,0.12);
            --cc-border-weak:  rgba(204,204,220,0.08);
            --cc-border-hover: rgba(204,204,220,0.45);
            --cc-border-focus: rgba(204,204,220,0.20);
            --cc-border-menu:  rgba(204,204,220,0.15);
            --cc-accent:       #7EB26D;
            --cc-hover-bg:     rgba(204,204,220,0.05);
            --cc-hover-btn:    rgba(204,204,220,0.08);
            --cc-hover-item:   rgba(204,204,220,0.07);
            --cc-active-item:  rgba(204,204,220,0.12);
            --cc-shadow:       rgba(0,0,0,0.50);
        }
        body { background: var(--cc-bg-body); color: var(--cc-text); font-family: Inter, Roboto, sans-serif; }
        .topbar {
            display: flex;
            align-items: center;
            gap: 12px;
            width: 100%;
            padding: 8px 16px;
            background: var(--cc-bg-panel);
            color: var(--cc-text);
            border-bottom: 1px solid var(--cc-border);
        }
        .main-grid {
            display: grid;
            grid-template-columns: minmax(0, 1fr) 300px;
            gap: 8px;
            padding: 8px;
            width: 100%;
        }
        .plot-panel {
            background: var(--cc-bg-panel);
            border: 1px solid var(--cc-border);
            border-radius: 4px;
            padding: 6px;
            box-shadow: 0 2px 6px var(--cc-shadow);
        }
        .status-panel {
            background: var(--cc-bg-panel);
            border: 1px solid var(--cc-border);
            border-radius: 4px;
            padding: 8px 10px;
        }
        .right-col {
            display: flex;
            flex-direction: column;
            gap: 8px;
            align-self: start;
        }
        .kv-row {
            display: grid;
            grid-template-columns: 76px minmax(0, 1fr);
            gap: 4px;
            padding: 2px 0;
            border-bottom: 1px solid var(--cc-border-weak);
            font-size: 11px;
        }
        .kv-row:last-child { border-bottom: none; }
        .kv-key { color: var(--cc-text-dim); }
        .kv-val { overflow-wrap: anywhere; color: var(--cc-text); }
        .tab-bar {
            display: flex;
            gap: 0;
            padding: 0 16px;
            background: var(--cc-bg-panel);
            border-bottom: 1px solid var(--cc-border);
        }
        .tab-btn {
            padding: 9px 18px;
            font-size: 14px;
            cursor: pointer;
            color: var(--cc-text-muted);
            border: none;
            border-bottom: 2px solid transparent;
            background: transparent;
            letter-spacing: 0.01em;
            transition: color 0.15s;
        }
        .tab-btn:hover { color: var(--cc-text); background: var(--cc-hover-bg); }
        .tab-btn-active { color: var(--cc-text) !important; border-bottom: 2px solid #FF780A; }
        .configure-panel {
            background: var(--cc-bg-panel);
            border: 1px solid var(--cc-border);
            border-radius: 4px;
            padding: 10px;
            overflow-y: auto;
            max-height: 860px;
        }
        .error-log-panel {
            background: var(--cc-bg-panel);
            border: 1px solid var(--cc-border);
            border-radius: 4px;
            padding: 12px;
            overflow-y: auto;
            max-height: 360px;
            flex: 1;
        }
        .fit-panel {
            background: var(--cc-bg-panel);
            border: 1px solid var(--cc-border);
            border-radius: 4px;
            padding: 8px 10px;
        }
        .fit-group { margin-bottom: 14px; }
        .fit-group-header {
            font-size: 10px; font-weight: 700; letter-spacing: 0.07em;
            text-transform: uppercase; color: var(--cc-text-dim);
            padding: 2px 0 5px; border-bottom: 1px solid var(--cc-border-weak);
            margin-bottom: 4px;
        }
        .fit-row {
            display: flex; align-items: center; gap: 8px; padding: 3px 0;
            border-bottom: 1px solid var(--cc-border-weak);
        }
        .fit-row:last-child { border-bottom: none; }
        .fit-dot-active  { color: #4ade80; font-size: 10px; width: 12px; flex-shrink: 0; }
        .fit-dot-inactive{ color: var(--cc-text-faint); font-size: 10px; width: 12px; flex-shrink: 0; }
        .fit-trace-label { font-size: 12px; color: var(--cc-text); min-width: 110px; flex-shrink: 0; }
        .fit-result-text {
            font-size: 11px; color: var(--cc-text-dim); font-family: monospace;
            flex: 1; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
        }
        .error-entry {
            padding: 6px 0;
            border-bottom: 1px solid var(--cc-border-weak);
            font-size: 11px;
        }
        .error-entry:last-child { border-bottom: none; }
        .error-ts { color: var(--cc-text-faint); font-size: 10px; margin-bottom: 2px; }
        .error-msg { color: #e06c75; word-break: break-word; }
        .error-tb { color: var(--cc-text-muted); font-size: 10px; white-space: pre-wrap;
                    word-break: break-all; margin-top: 4px; display: none; }
        .error-entry.expanded .error-tb { display: block; }
        .error-toggle { cursor: pointer; color: var(--cc-text-faint); font-size: 10px;
                        user-select: none; }
        .seq-panel {
            background: var(--cc-bg-panel);
            border: 1px solid var(--cc-border);
            border-radius: 4px;
            padding: 12px;
            overflow-y: auto;
            max-height: 420px;
        }
        .seq-sweep-info {
            font-size: 11px;
            color: var(--cc-text-dim);
            margin-bottom: 6px;
            padding-bottom: 5px;
            border-bottom: 1px solid var(--cc-border-weak);
        }
        /* 4-column grid: index | badge | sequence entry | label */
        .seq-row {
            display: grid;
            grid-template-columns: 20px 22px 1fr 72px;
            align-items: center;
            gap: 4px;
            padding: 2px 0;
            border-bottom: 1px solid var(--cc-border-weak);
            min-height: 21px;
        }
        .seq-row:last-child { border-bottom: none; }
        .seq-hdr { color: var(--cc-text-faint) !important; font-size: 10px; font-weight: 600;
                   border-bottom: 1px solid var(--cc-border) !important; padding-bottom: 4px;
                   margin-bottom: 2px; }
        .seq-col-idx { font-size: 10px; color: var(--cc-text-faint); text-align: right;
                       padding-right: 2px; }
        .seq-badge {
            display: inline-block;
            min-width: 14px;
            padding: 1px 4px;
            border-radius: 3px;
            font-size: 9px;
            font-weight: 700;
            text-align: center;
        }
        .seq-badge-sweep { background: rgba(255,120,10,0.20); color: #FF780A; }
        .seq-badge-fixed { background: rgba(110,208,224,0.18); color: #6ED0E0; }
        .seq-badge-other { background: var(--cc-border-weak); color: var(--cc-text-muted); }
        .seq-col-entry { font-size: 10px; font-family: monospace; color: var(--cc-text-dim);
                         overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
        .seq-col-label { font-size: 11px; font-weight: 600; color: var(--cc-accent);
                         overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
        .plot-wrapper { position: relative; }
        .plot-controls {
            position: absolute;
            top: 8px;
            left: 8px;
            z-index: 20;
            display: flex;
            gap: 4px;
            align-items: center;
        }
        .custom-legend-toggle {
            background: var(--cc-bg-panel);
            border: 1px solid var(--cc-border);
            color: var(--cc-text-btn);
            padding: 3px 9px;
            border-radius: 4px;
            font-size: 11px;
            cursor: pointer;
            transition: background 0.15s, color 0.15s;
        }
        .custom-legend-toggle:hover { background: var(--cc-bg-card); color: var(--cc-text); }
        .custom-legend-panel {
            position: absolute;
            top: 36px;
            right: 8px;
            width: 156px;
            max-height: calc(100% - 52px);
            overflow-y: auto;
            background: var(--cc-bg-panel);
            border: 1px solid var(--cc-border-menu);
            border-radius: 4px;
            padding: 6px 8px;
            z-index: 19;
        }
        .custom-legend-item {
            display: flex;
            align-items: center;
            gap: 6px;
            padding: 2px 0;
            font-size: 11px;
            color: var(--cc-text-dim);
            white-space: nowrap;
            overflow: hidden;
        }
        .custom-legend-swatch {
            width: 10px;
            height: 10px;
            border-radius: 2px;
            flex-shrink: 0;
        }
        .custom-legend-label { overflow: hidden; text-overflow: ellipsis; }
        .custom-legend-sep {
            border-top: 1px solid var(--cc-border-weak);
            margin: 4px 0;
        }
        .cfg-tab-bar {
            display: flex;
            gap: 0;
            border-bottom: 1px solid var(--cc-border);
            margin-bottom: 14px;
        }
        .cfg-tab-btn {
            background: transparent;
            border: none;
            padding: 5px 16px;
            font-size: 13px;
            color: var(--cc-text-btn);
            cursor: pointer;
            letter-spacing: 0.01em;
            transition: color 0.15s;
        }
        .cfg-tab-btn:hover { color: var(--cc-text); background: var(--cc-hover-bg); }
        .cfg-tab-btn-active { color: var(--cc-text) !important; border-bottom: 2px solid #FF780A; }
        @media (max-width: 1050px) {
            .main-grid { grid-template-columns: 1fr; }
        }

        /* ── Quasar overrides ── */
        .q-field__control {
            background: var(--cc-bg-card) !important;
        }
        .q-field__native, .q-field__input, .q-field__prefix, .q-field__suffix {
            color: var(--cc-text) !important;
            caret-color: var(--cc-text) !important;
        }
        .q-field__label {
            color: var(--cc-text-dim) !important;
        }
        .q-field__marginal {
            color: var(--cc-text-muted) !important;
        }
        .q-field--outlined .q-field__control:before {
            border-color: var(--cc-border-focus) !important;
        }
        .q-field--outlined:hover .q-field__control:before {
            border-color: var(--cc-border-hover) !important;
        }
        .q-field--outlined.q-field--focused .q-field__control:after {
            border-color: var(--cc-accent) !important;
        }
        .q-menu {
            background: var(--cc-bg-card) !important;
            color: var(--cc-text) !important;
            border: 1px solid var(--cc-border-menu) !important;
        }
        .q-item {
            color: var(--cc-text) !important;
        }
        .q-item:hover { background: var(--cc-hover-item) !important; }
        .q-item--active { background: var(--cc-active-item) !important; color: var(--cc-text) !important; }
        .q-item__label { color: var(--cc-text) !important; }
        .q-separator { background: var(--cc-border-weak) !important; }
        .q-card {
            background: var(--cc-bg-card) !important;
            color: var(--cc-text) !important;
            box-shadow: 0 2px 8px var(--cc-shadow) !important;
        }
        .q-card__section { color: var(--cc-text) !important; }
        .q-btn { color: var(--cc-text); }
        .q-btn--flat { color: var(--cc-text-btn) !important; }
        .q-btn--flat:hover { background: var(--cc-hover-btn) !important; }
        .q-expansion-item__content { background: var(--cc-bg-expansion) !important; }
        .q-expansion-item__toggle-icon { color: var(--cc-text-dim) !important; }
        .nicegui-label, .q-checkbox__label, .q-radio__label { color: var(--cc-text) !important; }
        input::placeholder, textarea::placeholder {
            color: var(--cc-text-faint) !important;
        }
    ''')


def _build_topbar(ctx):
    with ui.element('div').classes('topbar'):
        with ui.element('div').style('display:flex;flex-direction:column;gap:1px;'):
            ui.label('Cavity Clock Viewer').style(
                'font-size:20px;font-weight:700;letter-spacing:0;')
            ctx.status_label = ui.label('Starting').style(
                'font-size:11px;color:rgba(204,204,220,0.55);')
        with ui.element('div').style(
                'margin-left:auto;display:flex;align-items:flex-end;gap:8px;flex-wrap:wrap;'):
            ctx.x_select = ui.select(
                options=ctx.state.labels,
                value=ctx.state.labels[0],
                label='X axis',
                on_change=lambda e: ctx.state.set_x_mode(e.value),
            ).classes('w-44')
            ctx.param_input = ui.input(label='Custom parameter').classes('w-52')
            ui.button('Set', on_click=lambda: ctx.state.set_custom_param(
                ctx.param_input.value)).props('dense flat')
            ui.button('Reset', on_click=ctx.state.reset_data).props('dense flat')


def _setup_cfg_base(ctx):
    """Draft accessors, configure tab-bar, and axis-limit row builders."""
    def _get_draft_setting(key, setting_name):
        cfg = ctx.draft_config
        ps = cfg.get('plot_settings', {}) if isinstance(cfg, dict) else {}
        per_key = ps.get(key, {}) if isinstance(ps, dict) else {}
        if setting_name in per_key:
            return per_key[setting_name]
        return PLOT_DEFAULTS.get(key, {}).get(setting_name)
    ctx._get_draft_setting = _get_draft_setting

    def _set_draft_setting(key, setting_name, value):
        cfg = ctx.draft_config
        if not isinstance(cfg, dict):
            return
        if 'plot_settings' not in cfg:
            cfg['plot_settings'] = {}
        ps = cfg['plot_settings']
        if not isinstance(ps, dict):
            return
        if key not in ps:
            ps[key] = {}
        ps[key][setting_name] = value
    ctx._set_draft_setting = _set_draft_setting

    def _build_cfg_tab_bar():
        el = ctx.cfg_tab_bar_el
        if el is None:
            return
        el.clear()
        with el:
            for name, key in [('Layout', 'layout'), ('Labels', 'labels'), ('Style', 'style')]:
                is_active = ctx.cfg_active_tab == key
                btn = ui.element('button').classes(
                    'cfg-tab-btn cfg-tab-btn-active' if is_active else 'cfg-tab-btn')
                btn.on('click', lambda _, k=key: ctx._select_cfg_tab(k))
                with btn:
                    ui.label(name)
    ctx._build_cfg_tab_bar = _build_cfg_tab_bar

    def _select_cfg_tab(key):
        ctx.cfg_active_tab = key
        for k, el in ctx.cfg_section_els.items():
            el.visible = (k == key)
        _build_cfg_tab_bar()
    ctx._select_cfg_tab = _select_cfg_tab

    def _global_lim_row(key, sn, label):
        per_key = ctx.draft_config.get('plot_settings', {}).get(key, {})
        cur = per_key.get(sn)
        lo_val = cur[0] if isinstance(cur, list) else None
        hi_val = cur[1] if isinstance(cur, list) else None
        with ui.row().classes('items-center gap-1').style('margin-top:2px;'):
            ui.label(label + ':').style(
                'font-size:11px;color:var(--cc-text-muted);min-width:22px;')

            def on_lo(e, k=key, s=sn):
                ps = ctx.draft_config.setdefault('plot_settings', {})
                per = ps.setdefault(k, {})
                lst = list(per[s]) if isinstance(per.get(s), list) else [None, None]
                lst[0] = e.value
                per[s] = lst if any(v is not None for v in lst) else None

            def on_hi(e, k=key, s=sn):
                ps = ctx.draft_config.setdefault('plot_settings', {})
                per = ps.setdefault(k, {})
                lst = list(per[s]) if isinstance(per.get(s), list) else [None, None]
                lst[1] = e.value
                per[s] = lst if any(v is not None for v in lst) else None

            ui.number(value=lo_val, format='%.4g', on_change=on_lo,
                      label='min').classes('w-24').props('dense clearable')
            ui.number(value=hi_val, format='%.4g', on_change=on_hi,
                      label='max').classes('w-24').props('dense clearable')
    ctx._global_lim_row = _global_lim_row

    def _plot_lim_row(tab_idx, plot_idx, setting_name, label):
        plot_item = ctx.draft_config['tabs'][tab_idx]['plots'][plot_idx]
        key = plot_item.get('key', '')
        if setting_name not in plot_item:
            mode = 'global'
            cur = None
        elif plot_item[setting_name] is None:
            mode = 'auto'
            cur = None
        else:
            mode = 'custom'
            cur = plot_item[setting_name]
        global_val = ctx._get_draft_setting(key, setting_name)
        fallback = list(global_val) if isinstance(global_val, list) else [None, None]
        with ui.row().classes('items-center gap-1').style(
                'padding-left:22px;margin-top:2px;'):
            ui.label(label + ':').style(
                'font-size:11px;color:var(--cc-text-muted);min-width:40px;text-align:right;')
            inputs_row = ui.row().classes('items-center gap-1')

            def on_mode(v, ti=tab_idx, pi=plot_idx, sn=setting_name,
                        fb=fallback, _ir=inputs_row):
                plots = ctx.draft_config['tabs'][ti]['plots']
                if v == 'global':
                    plots[pi].pop(sn, None)
                    _ir.visible = False
                elif v == 'auto':
                    plots[pi][sn] = None
                    _ir.visible = False
                else:
                    plots[pi][sn] = list(fb)
                    _ir.visible = True

            ui.select(['global', 'auto', 'custom'], value=mode,
                      on_change=lambda e: on_mode(e.value)
                      ).props('dense outlined').style('font-size:11px;min-width:80px;')
            with inputs_row:
                inputs_row.visible = mode == 'custom'
                lo_val = cur[0] if isinstance(cur, list) else None
                hi_val = cur[1] if isinstance(cur, list) else None

                def on_lo(e, ti=tab_idx, pi=plot_idx, sn=setting_name):
                    plots = ctx.draft_config['tabs'][ti]['plots']
                    if sn in plots[pi] and isinstance(plots[pi][sn], list):
                        plots[pi][sn][0] = e.value

                def on_hi(e, ti=tab_idx, pi=plot_idx, sn=setting_name):
                    plots = ctx.draft_config['tabs'][ti]['plots']
                    if sn in plots[pi] and isinstance(plots[pi][sn], list):
                        plots[pi][sn][1] = e.value

                ui.number(value=lo_val, format='%.4g', on_change=on_lo,
                          label='min').classes('w-24').props('dense clearable')
                ui.number(value=hi_val, format='%.4g', on_change=on_hi,
                          label='max').classes('w-24').props('dense clearable')
    ctx._plot_lim_row = _plot_lim_row


def _setup_cfg_global_lims(ctx):
    """Register @ui.refreshable for the Global Axis Limits section."""
    @ui.refreshable
    def _cfg_global_lims():
        cfg = ctx.draft_config
        if cfg is None:
            return
        _COL = ('display:grid;'
                'grid-template-columns:130px 114px 114px 114px 114px 114px 114px;'
                'gap:2px 4px;align-items:center;')
        _HDR = 'font-size:10px;color:var(--cc-text-muted);text-align:center;padding-bottom:2px;'
        _LBL = ('font-size:11px;color:var(--cc-text-dim);overflow:hidden;'
                'text-overflow:ellipsis;white-space:nowrap;padding-right:2px;')
        with ui.card().classes('w-full').style(_CFG_CARD):
            ui.label('Global Axis Limits').style(
                'font-size:13px;font-weight:700;margin-bottom:4px;')
            with ui.element('div').style(
                    _COL + 'border-bottom:1px solid var(--cc-border-weak);'
                    'padding-bottom:2px;margin-bottom:3px;'):
                ui.element('div')
                for h in ['X min', 'X max', 'Y min', 'Y max', 'Y2 min', 'Y2 max']:
                    ui.label(h).style(_HDR)
            for key, (title, _) in PLOT_REGISTRY.items():
                has_y2 = key == 'cavity_freq'
                per_key = (cfg.get('plot_settings') or {}).get(key, {})

                def _mk(k, s, ix):
                    def _cb(e):
                        ps = ctx.draft_config.setdefault('plot_settings', {})
                        per = ps.setdefault(k, {})
                        lst = list(per[s]) if isinstance(per.get(s), list) else [None, None]
                        lst[ix] = e.value
                        per[s] = lst if any(v is not None for v in lst) else None
                    return _cb

                with ui.element('div').style(_COL + 'margin-bottom:1px;'):
                    ui.label(title).style(_LBL)
                    for sn in ['xlim', 'ylim']:
                        cur = per_key.get(sn)
                        lo = cur[0] if isinstance(cur, list) else None
                        hi = cur[1] if isinstance(cur, list) else None
                        ui.number(value=lo, format='%.4g', on_change=_mk(key, sn, 0)
                                  ).props('dense clearable').style('min-width:0;')
                        ui.number(value=hi, format='%.4g', on_change=_mk(key, sn, 1)
                                  ).props('dense clearable').style('min-width:0;')
                    if has_y2:
                        cur2 = per_key.get('ylim2')
                        lo2 = cur2[0] if isinstance(cur2, list) else None
                        hi2 = cur2[1] if isinstance(cur2, list) else None
                        ui.number(value=lo2, format='%.4g', on_change=_mk(key, 'ylim2', 0)
                                  ).props('dense clearable').style('min-width:0;')
                        ui.number(value=hi2, format='%.4g', on_change=_mk(key, 'ylim2', 1)
                                  ).props('dense clearable').style('min-width:0;')
                    else:
                        ui.element('div')
                        ui.element('div')
    ctx.cfg_global_lims = _cfg_global_lims


def _setup_cfg_style(ctx):
    """Register @ui.refreshable for the Style (theme / font-size) section."""
    @ui.refreshable
    def _cfg_style():
        cfg = ctx.draft_config
        if cfg is None:
            return
        cur_theme = cfg.get('theme', 'custom')
        cur_fs = cfg.get('font_size', 'medium')
        _btn = 'font-size:11px;padding:3px 8px;border-radius:3px;'
        _active = 'background:#FF780A;color:#fff;'
        _inactive = 'background:var(--cc-bg-card);color:var(--cc-text-btn);'
        _lbl = 'font-size:11px;color:var(--cc-text-muted);min-width:46px;flex-shrink:0;'
        with ui.card().classes('w-full').style(_CFG_CARD):
            ui.label('Style').style('font-size:13px;font-weight:700;margin-bottom:6px;')
            with ui.row().classes('items-center gap-2').style(
                    'flex-wrap:wrap;margin-bottom:5px;'):
                ui.label('Theme:').style(_lbl)
                for t in THEMES:
                    is_active = t == cur_theme
                    def _on_theme(_, theme=t):
                        ctx.draft_config['theme'] = theme
                        ctx.cfg_style.refresh()
                    ui.button(t, on_click=_on_theme).style(
                        _btn + (_active if is_active else _inactive)
                    ).props('no-caps dense flat')
            with ui.row().classes('items-center gap-2').style('flex-wrap:wrap;'):
                ui.label('Font:').style(_lbl)
                for name in FONT_SIZE_PRESETS:
                    is_active = name == cur_fs
                    def _on_fs(_, n=name):
                        ctx.draft_config['font_size'] = n
                        ctx.cfg_style.refresh()
                    ui.button(name, on_click=_on_fs).style(
                        _btn + (_active if is_active else _inactive)
                    ).props('no-caps dense flat')
    ctx.cfg_style = _cfg_style


def _setup_cfg_label_tables(ctx):
    """Register @ui.refreshable for the Label Tables section."""
    @ui.refreshable
    def _cfg_label_tables():
        cfg = ctx.draft_config
        if cfg is None:
            return
        with ui.card().classes('w-full').style(_CFG_CARD):
            with ui.row().classes('items-center justify-between w-full').style(
                    'margin-bottom:5px;'):
                ui.label('Label Tables').style('font-size:13px;font-weight:700;')
                ui.button('+ Add',
                          on_click=ctx._add_label_table).props('flat dense size=sm')
            all_tables = cfg.get('label_tables', [])
            active_name = cfg.get('active_label_table', '')
            table_names = [t.get('name', '') for t in all_tables]
            def on_active_change(e):
                ctx.draft_config['active_label_table'] = e.value
            with ui.row().classes('items-center gap-2').style('margin-bottom:5px;'):
                ui.label('Active:').style('font-size:11px;color:var(--cc-text-muted);flex-shrink:0;')
                ui.select(
                    options=table_names if table_names else [''],
                    value=active_name if active_name in table_names else (
                        table_names[0] if table_names else ''),
                    on_change=on_active_change,
                ).classes('flex-1').props('dense outlined')
            seq_windows = ctx.state.seq_window_entries()
            for lti, ltable in enumerate(all_tables):
                lt_name = ltable.get('name', '')
                exp = ui.expansion(lt_name, value=(lti in ctx.lt_open)).classes(
                    'w-full').style('margin-top:4px;')
                exp.on('update:modelValue', lambda e, idx=lti: (
                    ctx.lt_open.add(idx) if e.args else ctx.lt_open.discard(idx)))
                with exp:
                    with ui.row().classes('items-center gap-2').style('margin-bottom:5px;'):
                        ltn_in = ui.input('Name', value=lt_name).classes(
                            'flex-1').props('dense outlined')
                        ltn_in.on('blur', lambda e, idx=lti: ctx._set_table_name(
                            idx, e.sender.value))
                        if len(all_tables) > 1:
                            ui.button('Remove',
                                      on_click=lambda _, idx=lti: ctx._remove_label_table(idx)
                                      ).props('flat dense size=sm color=negative')
                    labels_list = ltable.get('labels', [])
                    _WR = ('display:grid;grid-template-columns:20px 74px 1fr 86px;'
                           'gap:2px 5px;align-items:center;')
                    if not seq_windows:
                        ui.label(
                            'No sequence received yet — run an experiment shot to '
                            'populate window list.'
                        ).style('font-size:11px;color:var(--cc-text-faint);font-style:italic;')
                    else:
                        with ui.element('div').style(
                                _WR + 'border-bottom:1px solid var(--cc-border-menu);'
                                'padding-bottom:2px;margin-bottom:3px;'):
                            for hdr in ['#', 'Type', 'Sequence entry', 'Label']:
                                ui.label(hdr).style(
                                    'font-size:10px;color:var(--cc-text-muted);')
                        fixed_overrides_list = ltable.get('fixed_overrides', [])
                        for win in seq_windows:
                            ti = win['trace_idx']
                            cur_label = labels_list[ti] if ti < len(labels_list) else ''
                            if (ti < len(fixed_overrides_list)
                                    and fixed_overrides_list[ti] is not None):
                                eff_fixed = fixed_overrides_list[ti]
                            else:
                                eff_fixed = win['is_fixed']
                            eff_type = 'fixed' if eff_fixed else 'sweep'
                            with ui.element('div').style(_WR + 'margin-bottom:1px;'):
                                ui.label(str(ti)).style(
                                    'font-size:11px;color:var(--cc-text-dim);text-align:right;')
                                ui.select(
                                    options=['sweep', 'fixed'],
                                    value=eff_type,
                                    on_change=lambda e, t_idx=lti, w_idx=ti:
                                        ctx._set_window_fixed(t_idx, w_idx, e.value == 'fixed'),
                                ).props('dense outlined')
                                ui.label(win['seq_entry']).style(
                                    'font-size:10px;color:var(--cc-text-muted);'
                                    'font-family:monospace;overflow:hidden;'
                                    'text-overflow:ellipsis;white-space:nowrap;')
                                lbl_in = ui.input(
                                    value=cur_label, placeholder='—'
                                ).props('dense outlined')
                                def _on_lbl(e, t_idx=lti, w_idx=ti):
                                    ctx._set_window_label(t_idx, w_idx, e.sender.value)
                                lbl_in.on('blur', _on_lbl)
    ctx.cfg_label_tables = _cfg_label_tables


def _setup_cfg_tabs(ctx):
    """Register @ui.refreshable for the Tabs / plot-layout section."""
    @ui.refreshable
    def _cfg_tabs():
        cfg = ctx.draft_config
        if cfg is None:
            return
        active_lt = next((t for t in cfg.get('label_tables', [])
                          if t.get('name') == cfg.get('active_label_table', '')), {})
        all_draft_labels = [lb for lb in active_lt.get('labels', []) if lb]
        for ti, tab in enumerate(cfg.get('tabs', [])):
            with ui.card().classes('w-full').style(_CFG_CARD):
                with ui.row().classes('items-center gap-2 w-full').style(
                        'margin-bottom:5px;'):
                    ui.label('Tab:').style('color:var(--cc-text-dim);font-size:11px;flex-shrink:0;')
                    ni = ui.input(value=tab['name']).classes('flex-1').props('dense')
                    ni.on('blur', lambda e, idx=ti: ctx._set_tab_name(idx, e.sender.value))
                    if len(cfg['tabs']) > 1:
                        ui.button('Remove',
                                  on_click=lambda _, idx=ti: ctx._remove_tab(idx)
                                  ).props('flat dense color=negative size=sm')
                raw_plots = tab.get('plots', [])
                plots = [_normalize_plot_item(p) for p in raw_plots]
                plots = [p for p in plots if p is not None]
                # Build combined type selector options
                _all_type_opts = {k: v[0] for k, v in PLOT_REGISTRY.items()}
                for _db, (_dn, _) in DYNAMIC_PLOT_BUILDERS.items():
                    _all_type_opts[_db] = _dn
                # Source options from current state data
                _src_opts = {s['key']: s['label']
                             for s in ctx.state.get_math_sources()}

                for pi, plot_item in enumerate(plots):
                    key = plot_item.get('key', '')
                    base_type = _key_base(key)
                    dyn_title = _key_label(key) or ''
                    is_dynamic = base_type in DYNAMIC_PLOT_BUILDERS
                    type_sel_val = base_type if is_dynamic else key
                    wf = plot_item.get('window_filter')
                    with ui.element('div').style('margin-bottom:5px;'):
                        with ui.row().classes('items-center gap-1'):
                            ui.label('{}.'.format(pi + 1)).style(
                                'color:var(--cc-text-dim);font-size:12px;min-width:18px;')
                            def _on_type(e, t=ti, p=pi):
                                new_base = e.value
                                item = _normalize_plot_item(
                                    ctx.draft_config['tabs'][t]['plots'][p]) or {}
                                if new_base in DYNAMIC_PLOT_BUILDERS:
                                    cur_lbl = _key_label(item.get('key', '')) or 'Panel'
                                    item['key'] = '{}:{}'.format(new_base, cur_lbl)
                                else:
                                    item['key'] = new_base
                                    item.pop('window_filter', None)
                                ctx.draft_config['tabs'][t]['plots'][p] = item
                                ctx.cfg_tabs.refresh()
                            ui.select(
                                options=_all_type_opts,
                                value=type_sel_val,
                                on_change=_on_type,
                            ).style('width:160px;')
                            if is_dynamic:
                                def _on_title(e, t=ti, p=pi, b=base_type):
                                    new_lbl = (e.value or 'Panel').strip()
                                    item = _normalize_plot_item(
                                        ctx.draft_config['tabs'][t]['plots'][p]) or {}
                                    item['key'] = '{}:{}'.format(b, new_lbl)
                                    ctx.draft_config['tabs'][t]['plots'][p] = item
                                ui.input(value=dyn_title, label='Title',
                                         on_change=_on_title).props('dense').style('width:110px;')
                            ui.button('↑', on_click=lambda _, t=ti, p=pi: ctx._move_plot(
                                t, p, -1)).props('dense flat').set_enabled(pi > 0)
                            ui.button('↓', on_click=lambda _, t=ti, p=pi: ctx._move_plot(
                                t, p, 1)).props('dense flat').set_enabled(
                                    pi < len(plots) - 1)
                            ui.button('✕', on_click=lambda _, t=ti, p=pi: ctx._remove_plot(
                                t, p)).props('dense flat color=negative')

                        # Source config for correlation / adev panels
                        if base_type in ('correlation', 'adev'):
                            with ui.row().classes('items-center gap-2').style(
                                    'padding-left:22px;margin-top:3px;flex-wrap:wrap;'):
                                a_cur = plot_item.get('a_key', '')
                                a_opts = list(_src_opts.keys())
                                a_disp = {k: v for k, v in _src_opts.items()}
                                if a_cur and a_cur not in a_disp:
                                    a_disp[a_cur] = a_cur
                                def _on_a(e, t=ti, p=pi):
                                    ctx.draft_config['tabs'][t]['plots'][p]['a_key'] = e.value
                                ui.select(options=a_disp,
                                          value=a_cur or (a_opts[0] if a_opts else ''),
                                          label='Source A (Y)',
                                          on_change=_on_a).props('dense').style('width:160px;')
                                if base_type == 'correlation':
                                    b_cur = plot_item.get('b_key', '')
                                    b_disp = dict(a_disp)
                                    def _on_b(e, t=ti, p=pi):
                                        ctx.draft_config['tabs'][t]['plots'][p]['b_key'] = e.value
                                    ui.select(options=b_disp,
                                              value=b_cur or (a_opts[0] if a_opts else ''),
                                              label='Source B (X)',
                                              on_change=_on_b).props('dense').style('width:160px;')
                                if base_type == 'adev':
                                    tau0_cur = plot_item.get('tau0', 1.0)
                                    def _on_tau0(e, t=ti, p=pi):
                                        try:
                                            ctx.draft_config['tabs'][t]['plots'][p]['tau0'] = float(e.value)
                                        except Exception:
                                            pass
                                    ui.number(value=tau0_cur, label='τ₀ (s)',
                                              on_change=_on_tau0).props('dense').style('width:90px;')

                        if all_draft_labels and key in (
                                'cavity_trace', 'cavity_freq', 'cavity_phase', 'cavity_amp'):
                            with ui.row().classes('items-center gap-1').style(
                                    'padding-left:22px;margin-top:2px;flex-wrap:wrap;'):
                                ui.label('Windows:').style(
                                    'font-size:11px;color:var(--cc-text-muted);min-width:60px;')
                                def on_all_wf(e, t=ti, p=pi):
                                    item = ctx.draft_config['tabs'][t]['plots'][p]
                                    if not isinstance(item, dict):
                                        return
                                    if e.value:
                                        item.pop('window_filter', None)
                                    else:
                                        item['window_filter'] = []
                                    ctx.cfg_tabs.refresh()
                                ui.checkbox('all', value=(wf is None),
                                            on_change=on_all_wf).props('dense')
                                if wf is not None:
                                    for lbl in all_draft_labels:
                                        def on_lbl_wf(e, t=ti, p=pi, lb=lbl):
                                            item = ctx.draft_config['tabs'][t]['plots'][p]
                                            if not isinstance(item, dict):
                                                return
                                            cur = list(item.get('window_filter') or [])
                                            if e.value:
                                                if lb not in cur:
                                                    cur.append(lb)
                                            else:
                                                if lb in cur:
                                                    cur.remove(lb)
                                            item['window_filter'] = cur
                                        ui.checkbox(lbl, value=(lbl in wf),
                                                    on_change=on_lbl_wf).props('dense')
                        lim_defs = [('xlim', 'X'), ('ylim', 'Y')]
                        if key == 'cavity_freq':
                            lim_defs.append(('ylim2', 'Y2'))
                        with ui.row().classes('items-center').style(
                                'padding-left:18px;margin-top:3px;'
                                'gap:4px 10px;flex-wrap:wrap;'):
                            for sn, lbl in lim_defs:
                                _pli = ctx.draft_config['tabs'][ti]['plots'][pi]
                                if sn not in _pli:
                                    mode = 'global'; cur = None
                                elif _pli[sn] is None:
                                    mode = 'auto'; cur = None
                                else:
                                    mode = 'custom'; cur = _pli[sn]
                                gv = ctx._get_draft_setting(key, sn)
                                fb = list(gv) if isinstance(gv, list) else [None, None]
                                lo_val = cur[0] if isinstance(cur, list) else None
                                hi_val = cur[1] if isinstance(cur, list) else None
                                with ui.row().classes('items-center gap-1'):
                                    ui.label(lbl + ':').style(
                                        'font-size:10px;color:var(--cc-text-muted);min-width:20px;')
                                    inp_row = ui.row().classes('items-center gap-1')

                                    def _om(v, _t=ti, _p=pi, _s=sn,
                                            _fb=fb, _ir=inp_row):
                                        plots = ctx.draft_config['tabs'][_t]['plots']
                                        if v == 'global':
                                            plots[_p].pop(_s, None)
                                        elif v == 'auto':
                                            plots[_p][_s] = None
                                        else:
                                            plots[_p][_s] = list(_fb)
                                        _ir.visible = (v == 'custom')

                                    ui.select(
                                        ['global', 'auto', 'custom'], value=mode,
                                        on_change=lambda e, __om=_om: __om(e.value),
                                    ).props('dense outlined').style(
                                        'width:86px;font-size:11px;')
                                    with inp_row:
                                        inp_row.visible = mode == 'custom'

                                        def _olo(e, _t=ti, _p=pi, _s=sn):
                                            plots = ctx.draft_config['tabs'][_t]['plots']
                                            if _s in plots[_p] and isinstance(plots[_p][_s], list):
                                                plots[_p][_s][0] = e.value

                                        def _ohi(e, _t=ti, _p=pi, _s=sn):
                                            plots = ctx.draft_config['tabs'][_t]['plots']
                                            if _s in plots[_p] and isinstance(plots[_p][_s], list):
                                                plots[_p][_s][1] = e.value

                                        ui.number(
                                            value=lo_val, format='%.4g', on_change=_olo,
                                            label='min',
                                        ).style('width:72px;min-width:0;').props('dense clearable')
                                        ui.number(
                                            value=hi_val, format='%.4g', on_change=_ohi,
                                            label='max',
                                        ).style('width:72px;min-width:0;').props('dense clearable')
                if len(plots) < 9:
                    ui.button('+ Add plot',
                              on_click=lambda _, idx=ti: ctx._add_plot(idx)
                              ).props('flat dense size=sm')
        ui.button('+ Add tab', on_click=ctx._add_tab).props('flat dense')
    ctx.cfg_tabs = _cfg_tabs


def _setup_configure_helpers(ctx):
    _setup_cfg_base(ctx)
    _setup_cfg_global_lims(ctx)
    _setup_cfg_style(ctx)
    _setup_cfg_label_tables(ctx)
    _setup_cfg_tabs(ctx)


def _setup_draft_mutators(ctx):
    def _set_tab_name(tab_idx, name):
        ctx.draft_config['tabs'][tab_idx]['name'] = name
    ctx._set_tab_name = _set_tab_name

    def _set_plot(tab_idx, plot_idx, key):
        plots = ctx.draft_config['tabs'][tab_idx]['plots']
        item = _normalize_plot_item(plots[plot_idx]) or {'key': key}
        item['key'] = key
        item.pop('window_filter', None)
        plots[plot_idx] = item
        ctx.cfg_tabs.refresh()
    ctx._set_plot = _set_plot

    def _move_plot(tab_idx, plot_idx, direction):
        plots = ctx.draft_config['tabs'][tab_idx]['plots']
        new_idx = plot_idx + direction
        if 0 <= new_idx < len(plots):
            plots[plot_idx], plots[new_idx] = plots[new_idx], plots[plot_idx]
        ctx.cfg_tabs.refresh()
    ctx._move_plot = _move_plot

    def _remove_plot(tab_idx, plot_idx):
        ctx.draft_config['tabs'][tab_idx]['plots'].pop(plot_idx)
        ctx.cfg_tabs.refresh()
    ctx._remove_plot = _remove_plot

    def _add_plot(tab_idx):
        all_keys = list(PLOT_REGISTRY.keys())
        existing_keys = {
            (_normalize_plot_item(p) or {}).get('key', '')
            for p in ctx.draft_config['tabs'][tab_idx]['plots']
        }
        # Prefer an unused static key; otherwise create a blank dynamic panel
        unused = next((k for k in all_keys if k not in existing_keys), None)
        if unused:
            new_key = unused
        else:
            n = sum(1 for k in existing_keys if _key_base(k) == 'blank')
            new_key = 'blank:Panel {}'.format(n + 1)
        ctx.draft_config['tabs'][tab_idx]['plots'].append({'key': new_key})
        ctx.cfg_tabs.refresh()
    ctx._add_plot = _add_plot

    def _remove_tab(tab_idx):
        ctx.draft_config['tabs'].pop(tab_idx)
        ctx.cfg_tabs.refresh()
    ctx._remove_tab = _remove_tab

    def _add_tab():
        ctx.draft_config['tabs'].append({'name': 'New Tab', 'plots': []})
        ctx.cfg_tabs.refresh()
    ctx._add_tab = _add_tab

    def _add_label_table():
        tables = ctx.draft_config.setdefault('label_tables', [])
        n = len(tables)
        tables.append({'name': 'Table {}'.format(n + 1), 'sweep': {}, 'fixed': {}})
        ctx.cfg_label_tables.refresh()
        ctx.cfg_tabs.refresh()
    ctx._add_label_table = _add_label_table

    def _remove_label_table(idx):
        tables = ctx.draft_config.get('label_tables', [])
        if 0 <= idx < len(tables):
            tables.pop(idx)
        ctx.cfg_label_tables.refresh()
        ctx.cfg_tabs.refresh()
    ctx._remove_label_table = _remove_label_table

    def _set_table_name(idx, name):
        tables = ctx.draft_config.get('label_tables', [])
        if 0 <= idx < len(tables):
            old = tables[idx].get('name', '')
            tables[idx]['name'] = name
            if ctx.draft_config.get('active_label_table') == old:
                ctx.draft_config['active_label_table'] = name
        ctx.cfg_label_tables.refresh()
        ctx.cfg_tabs.refresh()
    ctx._set_table_name = _set_table_name

    def _set_window_label(table_idx, window_idx, label):
        tables = ctx.draft_config.get('label_tables', [])
        if 0 <= table_idx < len(tables):
            labels = tables[table_idx].setdefault('labels', [])
            while len(labels) <= window_idx:
                labels.append('')
            labels[window_idx] = label
    ctx._set_window_label = _set_window_label

    def _set_window_fixed(table_idx, window_idx, is_fixed):
        tables = ctx.draft_config.get('label_tables', [])
        if 0 <= table_idx < len(tables):
            overrides = tables[table_idx].setdefault('fixed_overrides', [])
            while len(overrides) <= window_idx:
                overrides.append(None)
            overrides[window_idx] = is_fixed
    ctx._set_window_fixed = _set_window_fixed


def _build_plot_area(ctx):
    with ui.element('div').classes('plot-wrapper') as ctx.plot_wrapper_el:
        with ui.element('div').classes('plot-panel') as ctx.plot_panel_el:
            ctx.plot_ref['el'] = ui.plotly(ctx.state.make_figure())
            ctx.plot_ref['el'].style('width: 100%; height: 850px;')

        with ui.element('div').classes('custom-legend-panel') as ctx.legend_panel_el:
            @ui.refreshable
            def legend_panel_content():
                try:
                    fig = ctx.state.make_figure_for_tab(ctx.local_active_tab)
                except Exception:
                    return
                groups = {}
                for trace in fig.data:
                    if getattr(trace, 'showlegend', None) is False:
                        continue
                    name = getattr(trace, 'name', '') or ''
                    if not name:
                        continue
                    lg = getattr(trace, 'legend', 'legend') or 'legend'
                    color = None
                    if hasattr(trace, 'marker') and trace.marker:
                        c = getattr(trace.marker, 'color', None)
                        if isinstance(c, str) and c:
                            color = c
                    if not color and hasattr(trace, 'line') and trace.line:
                        c = getattr(trace.line, 'color', None)
                        if isinstance(c, str) and c:
                            color = c
                    groups.setdefault(lg, []).append((name, color or '#888888'))
                if not groups:
                    ui.label('No traces').style(
                        'font-size:10px;color:var(--cc-text-faint);')
                    return
                first = True
                for lg_key in sorted(groups.keys()):
                    if not first:
                        ui.element('div').classes('custom-legend-sep')
                    first = False
                    for name, color in groups[lg_key]:
                        with ui.element('div').classes('custom-legend-item'):
                            ui.element('div').classes('custom-legend-swatch').style(
                                'background:{};'.format(color))
                            ui.label(_strip_plotly_latex(name)).classes('custom-legend-label')
            ctx.legend_panel_content = legend_panel_content
            legend_panel_content()
        ctx.legend_panel_el.visible = False

        def _toggle_legend_panel():
            ctx.show_legend_panel = not ctx.show_legend_panel
            ctx.legend_panel_el.visible = ctx.show_legend_panel

        def _toggle_subplot_legend():
            show = not ctx.state.layout_config.get('show_legend', True)
            ctx.state.update_layout_field('show_legend', show)
            if ctx.subplot_legend_label:
                ctx.subplot_legend_label.text = 'Sub: On' if show else 'Sub: Off'

        def _cycle_legend_pos():
            cur = ctx.state.layout_config.get('legend_position', 'inner_top_left')
            idx = _POSITIONS.index(cur) if cur in _POSITIONS else 0
            nxt = _POSITIONS[(idx + 1) % len(_POSITIONS)]
            ctx.state.update_layout_field('legend_position', nxt)
            if ctx.legend_pos_label:
                ctx.legend_pos_label.text = _POS_LABELS[nxt]

        with ui.element('div').classes('plot-controls'):
            with ui.element('button').classes('custom-legend-toggle').on(
                    'click', lambda _: _toggle_legend_panel()):
                ui.label('≡ Legend')
            with ui.element('button').classes('custom-legend-toggle').on(
                    'click', lambda _: _toggle_subplot_legend()):
                show0 = ctx.state.layout_config.get('show_legend', True)
                ctx.subplot_legend_label = ui.label('Sub: On' if show0 else 'Sub: Off')
            with ui.element('button').classes('custom-legend-toggle').on(
                    'click', lambda _: _cycle_legend_pos()):
                pos0 = ctx.state.layout_config.get('legend_position', 'inner_top_left')
                ctx.legend_pos_label = ui.label(_POS_LABELS.get(pos0, 'TL'))

    with ui.element('div').classes('configure-panel') as ctx.configure_panel_el:
        ctx.configure_panel_el.visible = False
        with ui.row().classes('items-center justify-between w-full').style(
                'margin-bottom:12px;'):
            ui.label('Configure').style('font-size:16px;font-weight:700;')
            with ui.row().classes('gap-2'):
                ui.button('Save', on_click=lambda: ctx._save_configure()).props(
                    'color=primary dense')
                ui.button('Cancel', on_click=lambda: ctx._close_configure()).props(
                    'flat dense')

    with ui.element('div').classes('configure-panel') as ctx.fit_panel_el:
        ctx.fit_panel_el.visible = False
        with ui.row().classes('items-center justify-between w-full').style(
                'margin-bottom:12px;'):
            ui.label('Fit').style('font-size:16px;font-weight:700;')
            with ui.row().classes('gap-2 items-center'):
                ctx.fit_fn_select = ui.select(
                    options=ctx.state.fit_labels,
                    value=ctx.state.fit_labels[ctx.state.fit_index],
                    label='Default function',
                    on_change=lambda e: ctx.state.set_fit(e.value),
                ).style('min-width:170px;')
                ui.button('Clear all', on_click=lambda: (
                    ctx.state.clear_all_fits(),
                    ctx.fit_targets_content.refresh(),
                )).props('flat dense color=negative')
                ui.button('Close', on_click=lambda: ctx._close_fit_panel()).props(
                    'flat dense')

        @ui.refreshable
        def fit_targets_content():
            targets = ctx.state.get_fit_targets()
            if not targets:
                ui.label('No data available to fit.').style(
                    'color:var(--cc-text-muted);font-size:13px;')
                return
            grouped: dict = {}
            for tgt in targets:
                grouped.setdefault(tgt['plot_key'], []).append(tgt)
            for pk, group_title in _FIT_GROUP_ORDER:
                if pk not in grouped:
                    continue
                with ui.element('div').classes('fit-group'):
                    ui.label(group_title).classes('fit-group-header')
                    for tgt in grouped[pk]:
                        ti, lbl = tgt['trace_idx'], tgt['label']
                        has_fit = (pk, ti) in ctx.state.fit_overlays
                        fn_key = (pk, ti)
                        cur_fn = ctx.trace_fit_fns.get(
                            fn_key, ctx.state.fit_labels[ctx.state.fit_index])
                        with ui.element('div').classes('fit-row'):
                            ui.label('●' if has_fit else '○').classes(
                                'fit-dot-active' if has_fit else 'fit-dot-inactive')
                            ui.label(lbl).classes('fit-trace-label')
                            ui.select(
                                options=ctx.state.fit_labels,
                                value=cur_fn,
                                on_change=lambda e, k=fn_key: ctx.trace_fit_fns.update(
                                    {k: e.value}),
                            ).style('min-width:148px;').props('dense outlined')
                            ui.button('Fit', on_click=lambda _pk=pk, _ti=ti, _k=fn_key: (
                                ctx.state.do_fit(_pk, _ti, ctx.trace_fit_fns.get(
                                    _k, ctx.state.fit_labels[ctx.state.fit_index])),
                                ctx.fit_targets_content.refresh(),
                            )).props('color=primary dense size=sm')
                            ui.button('✕', on_click=lambda _pk=pk, _ti=ti: (
                                ctx.state.clear_fit(_pk, _ti),
                                ctx.fit_targets_content.refresh(),
                            )).props('flat dense size=sm color=negative')
                        if has_fit:
                            overlay = ctx.state.fit_overlays.get((pk, ti))
                            result = overlay.get('title', '') if overlay else ''
                            ui.label(result).style(
                                'font-size:12px;color:var(--cc-text);'
                                'font-family:monospace;font-weight:600;'
                                'padding:2px 0 4px 26px;')
        ctx.fit_targets_content = fit_targets_content
        fit_targets_content()

    with ui.element('div').classes('configure-panel') as ctx.math_panel_el:
        ctx.math_panel_el.visible = False


def _build_right_column(ctx):
    with ui.element('div').classes('fit-panel'):
        ui.label('Fit').style('font-weight:700;font-size:12px;margin-bottom:2px;')
        ctx.fit_select = ui.select(
            options=ctx.state.fit_labels,
            value=ctx.state.fit_labels[ctx.state.fit_index],
            label='Function',
            on_change=lambda e: ctx.state.set_fit(e.value),
        ).props('dense').style('width:100%;margin-bottom:4px;')

        @ui.refreshable
        def _quick_target_select():
            targets = ctx.state.get_fit_targets()
            if not targets:
                ui.label('No data').style('font-size:11px;color:var(--cc-text-muted);')
                ctx.quick_target = None
                return
            if ctx.quick_target is None:
                ctx.quick_target = targets[0]
            opts = {'{} / {}'.format(t['plot_key'].replace('_', ' '), t['label']): t
                    for t in targets}
            cur_key = '{} / {}'.format(
                (ctx.quick_target or targets[0])['plot_key'].replace('_', ' '),
                (ctx.quick_target or targets[0])['label'])
            if cur_key not in opts:
                cur_key = next(iter(opts))
            def _on_target_change(e):
                ctx.quick_target = opts.get(e.value)
            ui.select(
                options=list(opts.keys()),
                value=cur_key,
                label='Trace',
                on_change=_on_target_change,
            ).props('dense').style('width:100%;margin-bottom:4px;')
        ctx.quick_target_select = _quick_target_select
        _quick_target_select()

        def _do_quick_fit():
            tgt = ctx.quick_target
            if tgt is None:
                return
            ctx.state.do_fit(tgt['plot_key'], tgt['trace_idx'],
                             ctx.state.fit_labels[ctx.state.fit_index])
            overlay = ctx.state.fit_overlays.get((tgt['plot_key'], tgt['trace_idx']))
            if ctx.quick_formula_label:
                formula = overlay.get('formula', '') if overlay else ''
                ctx.quick_formula_label.text = formula
            if ctx.quick_result_label:
                raw = overlay.get('title', 'done') if overlay else 'failed'
                ctx.quick_result_label.text = raw.replace('<br>', '\n')

        with ui.row().classes('gap-1 items-center').style('margin-bottom:3px;'):
            ui.button('Fit', on_click=lambda: _do_quick_fit()).props(
                'color=primary dense size=sm').style('flex:1;')
            ui.button('⊞', on_click=lambda: ctx._open_fit_panel()).props(
                'flat dense size=sm').style('font-size:13px;padding:1px 4px;min-width:unset;')
            ui.button('✕', on_click=lambda: ctx.state.clear_all_fits()).props(
                'flat dense size=sm color=negative').style('min-width:unset;')

        ctx.quick_formula_label = ui.label('').style(
            'font-size:12px;color:var(--cc-text-dim);font-family:monospace;'
            'margin-bottom:2px;min-height:16px;')
        ctx.quick_result_label = ui.label('').style(
            'font-size:11px;color:var(--cc-text-dim);font-family:monospace;'
            'word-break:break-all;margin-bottom:2px;min-height:12px;'
            'white-space:pre-line;')

        def _toggle_hide_fit():
            cur = ctx.state.layout_config.get('show_fit', True)
            new_val = not cur
            ctx.state.update_layout_field('show_fit', new_val)
            if ctx.hide_fit_label:
                ctx.hide_fit_label.text = 'Hide fit' if new_val else 'Show fit'

        with ui.element('button').classes('custom-legend-toggle').on(
                'click', lambda _: _toggle_hide_fit()):
            ctx.hide_fit_label = ui.label(
                'Hide fit' if ctx.state.layout_config.get('show_fit', True)
                else 'Show fit')

    with ui.element('div').classes('status-panel'):
        ui.label('Status').style('font-weight:700;font-size:12px;margin-bottom:2px;')
        for key in [
            'Experiment', 'bLoad', 'tDark', 'Clock', 'Cavity', 'Shots',
            'X axis', 'Fit', 'Updated',
            'Clock file', 'Cavity file', 'Error',
        ]:
            with ui.element('div').classes('kv-row'):
                ui.label(key).classes('kv-key')
                ctx.status_rows[key] = ui.label('').classes('kv-val')

    with ui.element('div').classes('seq-panel'):
        ui.label('Sequence').style('font-weight:700;font-size:15px;margin-bottom:6px;')

        @ui.refreshable
        def sequence_content():
            rows, sweep = ctx.state.sequence_display()
            if sweep and any(v is not None for v in sweep):
                low, high, fixed = sweep
                parts = []
                if low is not None and high is not None:
                    parts.append('Sweep: {:.4g} → {:.4g}'.format(low, high))
                if fixed is not None:
                    parts.append('Fixed: {:.4g}'.format(fixed))
                ui.label('  |  '.join(parts)).classes('seq-sweep-info')
            if not rows:
                ui.label('No sequence').style(
                    'color:var(--cc-text-muted);font-size:12px;')
                return
            with ui.element('div').classes('seq-row seq-hdr'):
                ui.label('#').classes('seq-col-idx')
                ui.label('T').style('font-size:10px;')
                ui.label('Sequence').classes('seq-col-entry')
                ui.label('Label').classes('seq-col-label')
            for row in rows:
                with ui.element('div').classes('seq-row'):
                    idx_str = (str(row['trace_idx'])
                               if row['trace_idx'] is not None else '')
                    ui.label(idx_str).classes('seq-col-idx')
                    badge_cls = 'seq-badge seq-badge-{}'.format(row['kind'])
                    badge_text = {'sweep': 'S', 'fixed': 'F', 'other': '·'}[row['kind']]
                    ui.label(badge_text).classes(badge_cls)
                    ui.label(row['text']).classes('seq-col-entry')
                    ui.label(row['label']).classes('seq-col-label')
        ctx.sequence_content = sequence_content
        sequence_content()

    with ui.element('div').classes('error-log-panel'):
        with ui.row().classes('items-center justify-between w-full').style(
                'margin-bottom:8px;'):
            ui.label('Error Log').style('font-weight:700;font-size:15px;')
            ui.button('Clear', on_click=ctx.state.clear_errors).props('flat dense size=sm')

        @ui.refreshable
        def error_log_content():
            snap = ctx.state.snapshot()
            entries = snap.get('error_log', [])
            if not entries:
                ui.label('No errors').style(
                    'color:var(--cc-text-muted);font-size:12px;')
                return
            for idx, entry in enumerate(entries):
                elem_id = 'err-{}'.format(idx)
                with ui.element('div').classes('error-entry').props(
                        'id="{}"'.format(elem_id)):
                    ui.label(entry['ts']).classes('error-ts')
                    ui.label(entry['short']).classes('error-msg')
                    with ui.expansion('traceback').props('dense').style(
                            'font-size:10px;color:var(--cc-text-muted);'):
                        ui.label(entry['tb']).style(
                            'white-space:pre-wrap;word-break:break-all;'
                            'font-size:10px;font-family:monospace;')
        ctx.error_log_content = error_log_content
        error_log_content()


def _setup_tab_handlers(ctx):
    def _rebuild_tab_bar():
        ctx.tab_bar_el.clear()
        ctx.tab_buttons.clear()
        snap = ctx.state.snapshot()
        with ctx.tab_bar_el:
            for i, name in enumerate(snap['tab_names']):
                is_active = (i == ctx.local_active_tab
                             and not ctx.configure_active
                             and not ctx.fit_panel_active
                             and not ctx.math_panel_active)
                btn = ui.element('button').classes(
                    'tab-btn tab-btn-active' if is_active else 'tab-btn')
                btn.on('click', lambda _, idx=i: ctx._select_tab(idx))
                with btn:
                    ui.label(name)
                ctx.tab_buttons.append(btn)
            fit_cls = 'tab-btn tab-btn-active' if ctx.fit_panel_active else 'tab-btn'
            fit_btn = ui.element('button').classes(fit_cls)
            fit_btn.on('click', lambda _: ctx._toggle_fit_panel())
            with fit_btn:
                ui.label('⊞ Fit')
            ctx.fit_panel_btn = fit_btn
            math_cls = 'tab-btn tab-btn-active' if ctx.math_panel_active else 'tab-btn'
            math_btn = ui.element('button').classes(math_cls)
            math_btn.on('click', lambda _: ctx._toggle_math_panel())
            with math_btn:
                ui.label('∑ Math')
            ctx.math_panel_btn = math_btn
            cfg_cls = 'tab-btn tab-btn-active' if ctx.configure_active else 'tab-btn'
            cfg_btn = ui.element('button').classes(cfg_cls)
            cfg_btn.on('click', lambda _: ctx._toggle_configure())
            with cfg_btn:
                ui.label('⚙ Configure')
            ctx.configure_btn = cfg_btn
    ctx._rebuild_tab_bar = _rebuild_tab_bar

    def _toggle_configure():
        if ctx.configure_active:
            ctx._close_configure()
        else:
            ctx._open_configure()
    ctx._toggle_configure = _toggle_configure

    def _toggle_fit_panel():
        if ctx.fit_panel_active:
            ctx._close_fit_panel()
        else:
            ctx._open_fit_panel()
    ctx._toggle_fit_panel = _toggle_fit_panel

    def _toggle_math_panel():
        if ctx.math_panel_active:
            ctx._close_math_panel()
        else:
            ctx._open_math_panel()
    ctx._toggle_math_panel = _toggle_math_panel

    _rebuild_tab_bar()


def _setup_panel_handlers(ctx):
    def _select_tab(idx):
        ctx.local_active_tab = idx
        if ctx.configure_active:
            ctx.configure_panel_el.visible = False
            ctx.configure_active = False
            ctx.plot_wrapper_el.visible = True
        if ctx.fit_panel_active:
            ctx.fit_panel_active = False
            ctx.fit_panel_el.visible = False
            ctx.plot_wrapper_el.visible = True
        if ctx.math_panel_active:
            ctx.math_panel_active = False
            ctx.math_panel_el.visible = False
            ctx.plot_wrapper_el.visible = True
        for i, btn in enumerate(ctx.tab_buttons):
            btn.classes(replace='tab-btn tab-btn-active' if i == idx else 'tab-btn')
        if ctx.fit_panel_btn:
            ctx.fit_panel_btn.classes(replace='tab-btn')
        if ctx.math_panel_btn:
            ctx.math_panel_btn.classes(replace='tab-btn')
        if ctx.configure_btn:
            ctx.configure_btn.classes(replace='tab-btn')
        asyncio.ensure_future(_select_tab_async(idx))
    ctx._select_tab = _select_tab

    async def _select_tab_async(idx):
        # Read version BEFORE building so any shot arriving during build
        # causes the timer to detect a mismatch and trigger a follow-up update.
        pre_version = ctx.state.version
        fig = await asyncio.to_thread(ctx.state.make_figure_for_tab, idx)
        # Force Plotly.newPlot (clear+recreate) so subplot-structure changes render correctly.
        ctx.plot_panel_el.clear()
        with ctx.plot_panel_el:
            ctx.plot_ref['el'] = ui.plotly(fig)
            ctx.plot_ref['el'].style('width: 100%; height: {}px;'.format(
                fig.layout.height or 840))
        ctx.legend_panel_content.refresh()
        ctx.last_seen['version'] = pre_version

    def _open_configure():
        if ctx.fit_panel_active:
            ctx.fit_panel_active = False
            ctx.fit_panel_el.visible = False
        if ctx.math_panel_active:
            ctx.math_panel_active = False
            ctx.math_panel_el.visible = False
        ctx.configure_active = True
        ctx.draft_config = copy.deepcopy(ctx.state.layout_config)
        ctx.lt_open.clear()
        ctx.cfg_global_lims.refresh()
        ctx.cfg_style.refresh()
        ctx.cfg_label_tables.refresh()
        ctx.cfg_tabs.refresh()
        ctx._select_cfg_tab('layout')
        ctx.configure_panel_el.visible = True
        ctx.fit_panel_el.visible = False
        ctx.plot_wrapper_el.visible = False
        for btn in ctx.tab_buttons:
            btn.classes(replace='tab-btn')
        if ctx.fit_panel_btn:
            ctx.fit_panel_btn.classes(replace='tab-btn')
        if ctx.math_panel_btn:
            ctx.math_panel_btn.classes(replace='tab-btn')
        if ctx.configure_btn:
            ctx.configure_btn.classes(replace='tab-btn tab-btn-active')
    ctx._open_configure = _open_configure

    def _close_configure():
        ctx.configure_active = False
        ctx.configure_panel_el.visible = False
        ctx.plot_wrapper_el.visible = True
        active = ctx.local_active_tab
        for i, btn in enumerate(ctx.tab_buttons):
            btn.classes(replace='tab-btn tab-btn-active' if i == active else 'tab-btn')
        if ctx.fit_panel_btn:
            ctx.fit_panel_btn.classes(replace='tab-btn')
        if ctx.math_panel_btn:
            ctx.math_panel_btn.classes(replace='tab-btn')
        if ctx.configure_btn:
            ctx.configure_btn.classes(replace='tab-btn')
        asyncio.ensure_future(_select_tab_async(active))
    ctx._close_configure = _close_configure

    def _open_fit_panel():
        if ctx.configure_active:
            ctx.configure_panel_el.visible = False
            ctx.configure_active = False
        if ctx.math_panel_active:
            ctx.math_panel_el.visible = False
            ctx.math_panel_active = False
        ctx.fit_panel_active = True
        ctx.fit_targets_content.refresh()
        ctx.fit_panel_el.visible = True
        ctx.plot_wrapper_el.visible = False
        for btn in ctx.tab_buttons:
            btn.classes(replace='tab-btn')
        if ctx.configure_btn:
            ctx.configure_btn.classes(replace='tab-btn')
        if ctx.math_panel_btn:
            ctx.math_panel_btn.classes(replace='tab-btn')
        if ctx.fit_panel_btn:
            ctx.fit_panel_btn.classes(replace='tab-btn tab-btn-active')
    ctx._open_fit_panel = _open_fit_panel

    def _close_fit_panel():
        ctx.fit_panel_active = False
        ctx.fit_panel_el.visible = False
        ctx.plot_wrapper_el.visible = True
        active = ctx.local_active_tab
        for i, btn in enumerate(ctx.tab_buttons):
            btn.classes(replace='tab-btn tab-btn-active' if i == active else 'tab-btn')
        if ctx.fit_panel_btn:
            ctx.fit_panel_btn.classes(replace='tab-btn')
        if ctx.math_panel_btn:
            ctx.math_panel_btn.classes(replace='tab-btn')
        if ctx.configure_btn:
            ctx.configure_btn.classes(replace='tab-btn')
        asyncio.ensure_future(_select_tab_async(active))
    ctx._close_fit_panel = _close_fit_panel

    def _open_math_panel():
        if ctx.configure_active:
            ctx.configure_panel_el.visible = False
            ctx.configure_active = False
        if ctx.fit_panel_active:
            ctx.fit_panel_el.visible = False
            ctx.fit_panel_active = False
        ctx.math_panel_active = True
        ctx.math_panel_content.refresh()
        ctx.math_panel_el.visible = True
        ctx.plot_wrapper_el.visible = False
        for btn in ctx.tab_buttons:
            btn.classes(replace='tab-btn')
        if ctx.configure_btn:
            ctx.configure_btn.classes(replace='tab-btn')
        if ctx.fit_panel_btn:
            ctx.fit_panel_btn.classes(replace='tab-btn')
        if ctx.math_panel_btn:
            ctx.math_panel_btn.classes(replace='tab-btn tab-btn-active')
    ctx._open_math_panel = _open_math_panel

    def _close_math_panel():
        ctx.math_panel_active = False
        ctx.math_panel_el.visible = False
        ctx.plot_wrapper_el.visible = True
        active = ctx.local_active_tab
        for i, btn in enumerate(ctx.tab_buttons):
            btn.classes(replace='tab-btn tab-btn-active' if i == active else 'tab-btn')
        if ctx.fit_panel_btn:
            ctx.fit_panel_btn.classes(replace='tab-btn')
        if ctx.math_panel_btn:
            ctx.math_panel_btn.classes(replace='tab-btn')
        if ctx.configure_btn:
            ctx.configure_btn.classes(replace='tab-btn')
        asyncio.ensure_future(_select_tab_async(active))
    ctx._close_math_panel = _close_math_panel

    def _save_configure():
        ctx.state.save_layout(copy.deepcopy(ctx.draft_config))
        ui.run_javascript(_page_theme_js(ctx.draft_config.get('theme', 'custom')))
        _close_configure()
        ctx._rebuild_tab_bar()
    ctx._save_configure = _save_configure


_MATH_PARAM_LABELS = {
    ('Exc → φ', 'k'): 'C (contrast)',
    ('Exc → φ', 'c'): 'b (offset)',
}


def _math_param_summary(recipe):
    """One-line string of the recipe's non-default parameters."""
    op = recipe.get('op', '')
    _, _, params = MATH_OPS.get(op, ('', 1, []))
    parts = []
    if 'k' in params:
        lbl = _MATH_PARAM_LABELS.get((op, 'k'), 'k')
        parts.append('{}={}'.format(lbl, recipe.get('k', 1.0)))
    if 'c' in params:
        lbl = _MATH_PARAM_LABELS.get((op, 'c'), 'c')
        parts.append('{}={}'.format(lbl, recipe.get('c', 0.0)))
    if 'N' in params:
        parts.append('N={}'.format(recipe.get('N_window', 5)))
    if 'delta_c' in params:
        parts.append('δc={}MHz'.format(recipe.get('delta_c', 8.0)))
    if 'g' in params:
        parts.append('g={}kHz'.format(recipe.get('g_kHz', 5.7)))
    if 'expr' in params:
        expr = recipe.get('expr', '')
        parts.append('"{}"'.format(expr[:20] + ('…' if len(expr) > 20 else '')))
    return ',  '.join(parts)


def _setup_math_panel(ctx):
    with ctx.math_panel_el:
        with ui.row().classes('items-center justify-between w-full').style(
                'margin-bottom:12px;'):
            ui.label('Math').style('font-size:16px;font-weight:700;')
            with ui.row().classes('gap-2 items-center'):
                def _save_math():
                    ctx.state._save_math_to_layout()
                    ui.notify('Math channels saved', type='positive', timeout=2000)
                ui.button('Save', on_click=_save_math).props('flat dense color=positive')
                ui.button('Close', on_click=lambda: ctx._close_math_panel()).props('flat dense')

        @ui.refreshable
        def math_panel_content():
            sources = ctx.state.get_math_sources()
            source_keys = [s['key'] for s in sources]
            source_labels = [s['label'] for s in sources]
            key_to_label = {s['key']: s['label'] for s in sources}
            label_to_key = {s['label']: s['key'] for s in sources}

            op = ctx._math_op
            formula, n_traces, params = MATH_OPS.get(op, MATH_OPS['Difference'])

            # ── Builder form ─────────────────────────────────────────────────
            with ui.card().classes('w-full').style(_CFG_CARD):
                def _on_op(e):
                    ctx._math_op = e.value
                    math_panel_content.refresh()
                ui.select(options=list(MATH_OPS.keys()), value=op, label='Operation',
                          on_change=_on_op).props('dense').style('width:100%;margin-bottom:4px;')
                ui.label(formula).style(
                    'font-size:11px;color:var(--cc-text-muted);'
                    'font-family:monospace;margin-bottom:8px;')

                if not source_keys:
                    ui.label('No data yet — wait for a shot.').style(
                        'font-size:12px;color:var(--cc-text-muted);')
                else:
                    a_key = ctx._math_a_key if ctx._math_a_key in source_keys else source_keys[0]
                    ctx._math_a_key = a_key

                    def _on_a(e):
                        ctx._math_a_key = label_to_key.get(e.value, source_keys[0])
                    ui.select(options=source_labels,
                              value=key_to_label.get(a_key, source_labels[0]),
                              label='Trace A', on_change=_on_a,
                              ).props('dense').style('width:100%;margin-bottom:4px;')

                    if n_traces == 2:
                        b_default = source_keys[min(1, len(source_keys) - 1)]
                        b_key = ctx._math_b_key if ctx._math_b_key in source_keys else b_default
                        ctx._math_b_key = b_key

                        def _on_b(e):
                            ctx._math_b_key = label_to_key.get(e.value, source_keys[0])
                        ui.select(options=source_labels,
                                  value=key_to_label.get(b_key, source_labels[min(1, len(source_labels)-1)]),
                                  label='Trace B', on_change=_on_b,
                                  ).props('dense').style('width:100%;margin-bottom:4px;')

                    if params:
                        with ui.row().classes('gap-3 items-center').style('margin-bottom:4px;flex-wrap:wrap;'):
                            if 'k' in params:
                                _k_lbl = _MATH_PARAM_LABELS.get((op, 'k'), 'k')
                                def _on_k(e):
                                    try: ctx._math_k = float(e.value)
                                    except Exception: pass
                                ui.number(value=ctx._math_k, label=_k_lbl, on_change=_on_k,
                                          ).props('dense').style('width:110px;')
                            if 'c' in params:
                                _c_lbl = _MATH_PARAM_LABELS.get((op, 'c'), 'c')
                                def _on_c(e):
                                    try: ctx._math_c = float(e.value)
                                    except Exception: pass
                                ui.number(value=ctx._math_c, label=_c_lbl, on_change=_on_c,
                                          ).props('dense').style('width:110px;')
                            if 'N' in params:
                                def _on_n(e):
                                    try: ctx._math_N = max(1, int(e.value))
                                    except Exception: pass
                                ui.number(value=ctx._math_N, label='N (window)', format='%d',
                                          on_change=_on_n).props('dense').style('width:100px;')
                            if 'delta_c' in params:
                                def _on_dc(e):
                                    try: ctx._math_delta_c = float(e.value)
                                    except Exception: pass
                                ui.number(value=ctx._math_delta_c, label='δc (MHz)',
                                          on_change=_on_dc).props('dense').style('width:100px;')
                            if 'g' in params:
                                def _on_g(e):
                                    try: ctx._math_g_kHz = float(e.value)
                                    except Exception: pass
                                ui.number(value=ctx._math_g_kHz, label='g (kHz)',
                                          on_change=_on_g).props('dense').style('width:100px;')
                        if 'expr' in params:
                            def _on_expr(e): ctx._math_expr = e.value or ''
                            ui.input(value=ctx._math_expr,
                                     label='Expression  (A, B, x; numpy as np)',
                                     on_change=_on_expr,
                                     ).props('dense').style('width:100%;margin-bottom:4px;')

            # ── Output & compute ─────────────────────────────────────────────
            with ui.card().classes('w-full').style(_CFG_CARD):
                # Static plots (exclude raw-trace-only panels)
                out_pk_opts = [k for k in PLOT_REGISTRY
                               if k not in ('pmt_trace', 'cavity_trace')]
                # Dynamic panels from all tabs in the current layout
                for _tab in ctx.state.layout_config.get('tabs', []):
                    for _pi in _tab.get('plots', []):
                        _pn = _normalize_plot_item(_pi)
                        if _pn:
                            _pk = _pn['key']
                            if _key_base(_pk) in DYNAMIC_PLOT_BUILDERS and _pk not in out_pk_opts:
                                out_pk_opts.append(_pk)
                out_pk_labels = [
                    PLOT_REGISTRY[k][0] if k in PLOT_REGISTRY
                    else (_key_label(k) or DYNAMIC_PLOT_BUILDERS.get(_key_base(k), ('',))[0])
                    for k in out_pk_opts
                ]
                out_pk = ctx._math_plot_key if ctx._math_plot_key in out_pk_opts else out_pk_opts[0]
                ctx._math_plot_key = out_pk

                def _on_plot(e):
                    idx = out_pk_labels.index(e.value) if e.value in out_pk_labels else 0
                    ctx._math_plot_key = out_pk_opts[idx]

                with ui.row().classes('gap-3 items-center').style('margin-bottom:6px;'):
                    def _on_name(e): ctx._math_name = e.value or 'math1'
                    ui.input(value=ctx._math_name, label='Output name', on_change=_on_name,
                             ).props('dense').style('width:110px;')
                    ui.select(options=out_pk_labels, value=PLOT_REGISTRY[out_pk][0],
                              label='Add to plot', on_change=_on_plot,
                              ).props('dense').style('width:160px;')

                def _do_compute():
                    try:
                        _op = ctx._math_op
                        _, _n, _ = MATH_OPS.get(_op, ('', 1, []))
                        _a = ctx._math_a_key or (source_keys[0] if source_keys else None)
                        _b = ctx._math_b_key or (source_keys[min(1, len(source_keys) - 1)]
                                                  if len(source_keys) > 1 else _a)
                        _a_lbl = key_to_label.get(_a, _a or '')
                        _b_lbl = key_to_label.get(_b, _b or '') if _n == 2 else ''
                        ctx.state.compute_math_trace(
                            op=_op, a_key=_a, b_key=_b,
                            k=ctx._math_k, c=ctx._math_c, N=ctx._math_N,
                            expr=ctx._math_expr,
                            name=ctx._math_name or 'math1',
                            plot_key=ctx._math_plot_key,
                            delta_c=ctx._math_delta_c, g_kHz=ctx._math_g_kHz,
                            a_label=_a_lbl, b_label=_b_lbl,
                        )
                        math_panel_content.refresh()
                    except Exception as exc:
                        ui.notify(str(exc), type='negative', timeout=5000)

                with ui.row().classes('gap-2'):
                    ui.button('Add / Update', on_click=_do_compute).props(
                        'color=primary dense size=sm')
                    ui.button('Clear all', on_click=lambda: (
                        ctx.state.clear_math_traces(),
                        math_panel_content.refresh(),
                    )).props('flat dense size=sm color=negative')

            # ── Saved channels ───────────────────────────────────────────────
            if ctx.state.math_traces:
                with ui.card().classes('w-full').style(_CFG_CARD):
                    ui.label('Math channels').style(
                        'font-size:12px;font-weight:600;margin-bottom:6px;')
                    sources_dict = ctx.state._get_raw_sources()
                    for mt in list(ctx.state.math_traces):
                        enabled = mt.get('enabled', True)
                        plot_title = PLOT_REGISTRY.get(mt['plot_key'], (mt['plot_key'],))[0]

                        # try to get current result stats
                        n_pts, last_val = '?', '?'
                        try:
                            _, yy = ctx.state._compute_math_result(mt, sources_dict)
                            valid = yy[np.isfinite(yy)]
                            n_pts = str(len(yy))
                            last_val = '{:.4g}'.format(valid[-1]) if len(valid) else 'NaN'
                        except Exception:
                            pass

                        # row 1: toggle + name + delete
                        with ui.row().classes('items-center gap-2').style('margin-bottom:1px;'):
                            _col = 'positive' if enabled else 'grey'
                            ui.button('●' if enabled else '○',
                                      on_click=lambda _, n=mt['name']: (
                                          ctx.state.toggle_math_trace(n),
                                          math_panel_content.refresh(),
                                      )).props('flat dense size=xs color={}'.format(_col)).style(
                                'min-width:unset;font-size:14px;')
                            ui.label(mt['name']).style(
                                'font-size:12px;font-weight:600;flex:1;'
                                + ('color:var(--cc-text-muted);' if not enabled else ''))
                            ui.label('→ ' + plot_title).style(
                                'font-size:11px;color:var(--cc-text-muted);')
                            ui.button('✕',
                                      on_click=lambda _, n=mt['name']: (
                                          ctx.state.remove_math_trace(n),
                                          math_panel_content.refresh(),
                                      )).props('flat dense size=xs color=negative').style(
                                'min-width:unset;')

                        # row 2: op + sources
                        a_lbl = mt.get('a_label') or mt.get('a_key', '')
                        b_lbl = mt.get('b_label') or mt.get('b_key', '')
                        _, _nt, _ = MATH_OPS.get(mt['op'], ('', 1, []))
                        src_str = a_lbl + (' ,  ' + b_lbl if _nt == 2 and b_lbl else '')
                        ui.label('  {} : {}'.format(mt['op'], src_str)).style(
                            'font-size:11px;color:var(--cc-text-dim);padding-left:28px;')

                        # row 3: params + stats
                        psum = _math_param_summary(mt)
                        info = 'n={}  last={}'.format(n_pts, last_val)
                        if psum:
                            info = psum + '   |   ' + info
                        ui.label('  ' + info).style(
                            'font-size:10px;color:var(--cc-text-muted);'
                            'padding-left:28px;margin-bottom:6px;font-family:monospace;')

        ctx.math_panel_content = math_panel_content
        math_panel_content()


def _init_configure_content(ctx):
    with ctx.configure_panel_el:
        ctx.cfg_tab_bar_el = ui.element('div').classes('cfg-tab-bar')
        with ui.element('div') as _cfg_sec_layout:
            ctx.cfg_global_lims()
            ctx.cfg_tabs()
        with ui.element('div') as _cfg_sec_labels:
            ctx.cfg_label_tables()
        with ui.element('div') as _cfg_sec_style:
            ctx.cfg_style()
        ctx.cfg_section_els['layout'] = _cfg_sec_layout
        ctx.cfg_section_els['labels'] = _cfg_sec_labels
        ctx.cfg_section_els['style'] = _cfg_sec_style
        ctx._build_cfg_tab_bar()
        ctx._select_cfg_tab('layout')


def _upd(el, text):
    if el.text != text:
        el.text = text


async def _page_tick(ctx):
    snap = ctx.state.snapshot()
    connected = snap['connected']
    _upd(ctx.status_label, '{} | clock {} | cavity {}'.format(
        snap['message'],
        'on' if connected.get('clock_pico') else 'off',
        'on' if connected.get('cavity_probe_pico') else 'off',
    ))
    _upd(ctx.status_rows['Experiment'], snap['expt'])
    _upd(ctx.status_rows['bLoad'], snap['b_load'])
    _upd(ctx.status_rows['tDark'], snap['t_dark'])
    _upd(ctx.status_rows['Clock'],
         'connected' if connected.get('clock_pico') else 'offline')
    _upd(ctx.status_rows['Cavity'],
         'connected' if connected.get('cavity_probe_pico') else 'offline')
    _upd(ctx.status_rows['Shots'],
         '{}/{}'.format(snap['shot_counter'], snap['counter_thresh']))
    _upd(ctx.status_rows['X axis'],
         snap['x_param'] if snap['x_label'] == 'specify param' else snap['x_label'])
    _upd(ctx.status_rows['Fit'], snap['fit_label'])
    _upd(ctx.status_rows['Updated'],
         time.strftime('%H:%M:%S', time.localtime(snap['last_update']))
         if snap['last_update'] else '')
    _upd(ctx.status_rows['Clock file'], snap['last_clock_path'])
    _upd(ctx.status_rows['Cavity file'], snap['last_cavity_path'])
    _upd(ctx.status_rows['Error'],
         snap['last_error'].splitlines()[-1] if snap['last_error'] else '')

    if ctx.x_select.value != snap['x_label']:
        ctx.x_select.value = snap['x_label']
    if ctx.fit_select.value != snap['fit_label']:
        ctx.fit_select.value = snap['fit_label']
    if ctx.fit_fn_select.value != snap['fit_label']:
        ctx.fit_fn_select.value = snap['fit_label']
    if snap['x_param'] and ctx.param_input.value != snap['x_param']:
        ctx.param_input.value = snap['x_param']

    if snap['tab_names'] != ctx.last_seen['tab_names']:
        ctx.last_seen['tab_names'] = snap['tab_names']
        ctx._rebuild_tab_bar()
    elif not ctx.configure_active and not ctx.fit_panel_active:
        active = ctx.local_active_tab
        for i, btn in enumerate(ctx.tab_buttons):
            btn.classes(replace='tab-btn tab-btn-active' if i == active else 'tab-btn')

    if snap['version'] != ctx.last_seen['version']:
        ctx.last_seen['version'] = snap['version']
        cur_keys = [(t['plot_key'], t['trace_idx']) for t in ctx.state.get_fit_targets()]
        if cur_keys != ctx.last_seen['fit_target_keys']:
            ctx.last_seen['fit_target_keys'] = cur_keys
            ctx.quick_target_select.refresh()
        if not ctx.configure_active and not ctx.fit_panel_active:
            active = ctx.local_active_tab
            fig = await asyncio.to_thread(ctx.state.make_figure_for_tab, active)
            ctx.plot_ref['el'].update_figure(fig)
            ctx.plot_ref['el'].style('width: 100%; height: {}px;'.format(
                fig.layout.height or 840))
            ctx.legend_panel_content.refresh()
            # Pre-build all other tabs in the background so switching is instant.
            for i in range(len(snap['tab_names'])):
                if i != active:
                    asyncio.ensure_future(
                        asyncio.to_thread(ctx.state.make_figure_for_tab, i))

    if snap['error_log_version'] != ctx.last_seen['error_log_version']:
        ctx.last_seen['error_log_version'] = snap['error_log_version']
        ctx.error_log_content.refresh()

    if snap['seq_version'] != ctx.last_seen['seq_version']:
        ctx.last_seen['seq_version'] = snap['seq_version']
        ctx.sequence_content.refresh()


def _setup_timer(ctx):
    async def refresh():
        await _page_tick(ctx)
    ui.timer(.5, refresh)
    ui.timer(0, refresh, once=True)


def build_page():
    ctx = _PageContext(state)
    _add_page_css()
    _build_topbar(ctx)
    ctx.tab_bar_el = ui.element('div').classes('tab-bar')
    _setup_configure_helpers(ctx)
    _setup_draft_mutators(ctx)
    with ui.element('div').classes('main-grid'):
        with ui.element('div'):
            _build_plot_area(ctx)
        with ui.element('div').classes('right-col'):
            _build_right_column(ctx)
    _setup_tab_handlers(ctx)
    _setup_panel_handlers(ctx)
    _init_configure_content(ctx)
    _setup_math_panel(ctx)
    _setup_timer(ctx)
    ui.run_javascript(_page_theme_js(ctx.state.layout_config.get('theme', 'custom')))



@ui.page('/')
def page():
    build_page()


def main():
    allow_nicegui_without_process_pool()
    start_labrad_thread()
    port = pick_port(DEFAULT_PORT)
    print('NiceGUI cavity clock viewer listening on http://127.0.0.1:{}'.format(port))
    ui.run(host=HOST, port=port, reload=False,
           title='Cavity Clock Viewer', show=False,
           reconnect_timeout=30)


if __name__ in {'__main__', '__mp_main__'}:
    main()
