# Viewer-only listener helpers for the NiceGUI cavity clock client.
# These mirror listeners.py but never write to InfluxDB.
import numpy as np
from pathlib import Path, PurePosixPath, PureWindowsPath

from data_analysis.cavity_clock.read_data import get_metadata, get_pmt_data
from data_analysis.cavity_clock.helpers import calc_excitation
from data_analysis.cavity_clock.MM_plotter_package import (
    c_bkgd,
    cs,
    get_windows,
    process_shot_var,
)
from pico.clients.cavity_clock_clients.params import pico_shot_range


PATH_PREFIXES = {
    '/home/srgang/H': 'H:/',
    '/home/srgang/h': 'H:/',
}


def local_path(path):
    if not path:
        return path

    path_text = str(path)
    if Path(path_text).exists():
        return path_text

    for remote_prefix, local_prefix in PATH_PREFIXES.items():
        if path_text.startswith(remote_prefix + '/'):
            suffix = path_text[len(remote_prefix):].lstrip('/')
            candidate = str(PureWindowsPath(local_prefix) / PurePosixPath(suffix))
            return candidate

    return path_text


def _record_path(update, server_name):
    record = update.get('record')
    if isinstance(record, dict):
        return local_path(record.get(server_name))
    return None


def append_data(data_x, data_y, x, y):
    if data_x is not None:
        data_x.append(x)
    if data_y is not None:
        data_y.append(y)


def filtered_cavity_time_domain(update, ax, seq):
    value = _record_path(update, 'cavity_probe_pico')
    if value is None or seq is None:
        return False, None, None

    fixed_ixs = get_windows(seq)
    ax.set_facecolor('xkcd:pinkish grey')
    ax.clear()
    datums, _ = process_shot_var(value, fixed_ixs, ax=ax)
    ax.legend(labelcolor='k')
    ax.set_xlabel('Time (ms)', color='white')
    ax.set_ylabel('Homodyne Voltage', color='white')
    return True, datums, fixed_ixs


def sweep_to_f(update, ax, ax2, data_x, data_y, datums, sweep, fixed_ixs, ax_name=None):
    value = _record_path(update, 'cavity_probe_pico')
    if value is None or datums is None or sweep is None or fixed_ixs is None:
        return False, None, None

    ax.set_facecolor('xkcd:pinkish grey')
    shot_num, x = get_metadata(
        value, ax_name=ax_name, str_end='.cavity_probe_pico_A.hdf5')
    if x is None:
        x = shot_num
    if shot_num is None or shot_num <= 1 or x is None:
        return False, None, None

    datums = np.asarray(datums)
    fixed_ixs = np.asarray(fixed_ixs, dtype=bool)
    swept_ixs = np.array([i for i in np.arange(len(fixed_ixs)) if not fixed_ixs[i]])
    if len(swept_ixs) == 0:
        return False, None, None

    mod_rate = 1.5e6
    t_range = .04
    v_range = sweep[1] - sweep[0]
    conv = v_range / t_range * mod_rate

    markers_fixed = ['.', '.', 'o', 'o', '.', '.', 'o', 'o']
    marker_swept = 'x'
    dfs = np.zeros(len(fixed_ixs))
    fixed_counter = 0
    last_swept = swept_ixs[-1]

    for i in np.arange(len(fixed_ixs)):
        color = c_bkgd if i == len(fixed_ixs) - 1 else cs[i % len(cs)]
        if not fixed_ixs[i]:
            dfs[i] = (datums[i, 0] - datums[last_swept, 0]) * conv
            ax.plot(x, dfs[i], marker_swept, color=color)
        else:
            dfs[i] = datums[i, 0]
            ax2.plot(
                x,
                dfs[i],
                markers_fixed[fixed_counter % len(markers_fixed)],
                color=color,
                alpha=.1,
            )
            fixed_counter += 1

    ax.set_ylabel('delta freq, sweep', color='white')
    ax2.set_ylabel('delta v, fixed', color='white')
    append_data(data_x, data_y, x, dfs)
    return True, x, dfs


def exc_frac_cavity(ax, data_x, data_y, x, dfs, fixed_ixs, cav_detuning=2e6):
    if x is None or dfs is None or fixed_ixs is None:
        return False

    ax.set_facecolor('xkcd:pinkish grey')

    def f_to_n_delta(f, delta):
        return f * delta / 5e3**2 * (1 + f / delta)

    def f_to_n(f):
        return f_to_n_delta(f, cav_detuning)

    swepts = np.asarray(dfs)[np.logical_not(fixed_ixs)]
    if len(swepts) < 2:
        return False

    g = f_to_n(swepts[0])
    e = f_to_n(swepts[1])
    exc_frac = e / (e + g)
    append_data(data_x, data_y, x, exc_frac)
    ax.plot(x, exc_frac, 'ok')
    ax.set_ylabel('Excitation fraction', color='white')
    return True


def pmt_trace(update, ax):
    value = _record_path(update, 'clock_pico')
    if value is None:
        return False

    ax.set_facecolor('xkcd:pinkish grey')
    gnd, exc, background, ts = get_pmt_data(value)
    ts *= 1e3
    ax.clear()
    ax.plot(ts, gnd, 'o', color='black')
    ax.plot(ts, background, 'o', color='gray')
    ax.plot(ts, exc, 'o', color='white', alpha=.6)
    ax.fill_between(ts[pico_shot_range], 0,
                    gnd[pico_shot_range], alpha=.4, color='grey')
    ax.set_xlabel('Time (ms)', color='white')
    ax.set_ylabel('PMT Voltage', color='white')
    return True


def pmt_atom_number(update, ax, data_x, data_y, ax_name=None):
    value = _record_path(update, 'clock_pico')
    if value is None:
        return False, None, None, None

    ax.set_facecolor('xkcd:pinkish grey')
    shot_num, x_ax = get_metadata(value, ax_name=ax_name)
    if x_ax is None:
        x_ax = shot_num

    gnd, exc, background, _ = get_pmt_data(value)
    atom_num = np.sum((gnd + exc - 2 * background)[pico_shot_range])
    num_gnd = np.sum((gnd - background)[pico_shot_range])
    num_exc = np.sum((exc - background)[pico_shot_range])

    if shot_num is None or shot_num < 2:
        return False, None, None, None

    append_data(data_x, data_y, x_ax, atom_num)
    ax.plot(x_ax, num_gnd, 's', color='white', fillstyle='none', zorder=3)
    ax.plot(x_ax, num_exc, 'd', color='white', zorder=2)
    ax.plot(x_ax, atom_num, 'o', color='k')
    ax.set_ylabel('PMT atom number', color='white')
    return True, x_ax, num_gnd, num_exc


def pmt_exc_frac(ax, data_x, data_y, x, n_g, n_e):
    ax.set_facecolor('xkcd:pinkish grey')
    if x is None:
        return False

    exc_frac = calc_excitation(n_g, n_e)
    ax.plot(x, exc_frac, 'o', color='k')
    ax.set_ylabel('Excitation fraction', color='white')
    append_data(data_x, data_y, x, exc_frac)
    return True
