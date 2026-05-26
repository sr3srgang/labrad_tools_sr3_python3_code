import json
import threading
import time
from pathlib import Path

import cv2
import numpy as np
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, Response
from matplotlib import cm
from pydantic import BaseModel
from nicegui import app, ui
from twisted.internet import reactor
from twisted.internet.defer import inlineCallbacks

from client_tools.connection3 import connection


CAMERA_NAME = 'horizontal_mot'
DISPLAY_KEY = CAMERA_NAME + '_display'
PORT = 8081


class RoiPayload(BaseModel):
    x: int = 0
    y: int = 0
    w: int = 1
    h: int = 1


class CameraState:
    def __init__(self):
        self.lock = threading.Lock()
        self.connected = False
        self.message = 'Waiting for LabRAD'
        self.file_path = ''
        self.settings = {}
        self.client_full_sum = None
        self.latest_counts = None
        self.updated_at = None
        self.history = []
        self.image_stats = {}
        self.server_roi: dict | None = None   # {x, y, w, h} in served-image pixel coords
        self.roi_sum: int | None = None

    def _compute_roi_sum(self, raw):
        """Sum pixels in the server_roi region, mapping from served-image coords to raw."""
        with self.lock:
            roi = self.server_roi
        if roi is None:
            return int(np.sum(raw.astype(np.int64)))
        # Served image = np.rot90(raw, 1): served[by, bx] = raw[bx, ncols-1-by]
        # ROI in served space {x, y, w, h} → raw rows [x, x+w), raw cols [ncols-y-h, ncols-y)
        nrows, ncols = raw.shape
        r0 = max(0, roi['x'])
        r1 = min(nrows, roi['x'] + roi['w'])
        c0 = max(0, ncols - roi['y'] - roi['h'])
        c1 = min(ncols, ncols - roi['y'])
        return int(np.sum(raw[r0:r1, c0:c1].astype(np.int64)))

    def update(self, file_path, settings):
        image = cv2.imread(file_path, 0)
        client_full_sum = None
        image_stats = {}
        roi_sum = None
        if image is not None:
            arr = image.astype(np.float64)
            client_full_sum = int(np.sum(image.astype(np.int64)))
            image_stats = {
                'min': float(np.min(arr)),
                'max': float(np.max(arr)),
                'mean': float(np.mean(arr)),
                'std': float(np.std(arr)),
            }
            roi_sum = self._compute_roi_sum(image)

        latest_counts = settings.get('server_full_sum', client_full_sum)
        now = time.time()

        with self.lock:
            self.file_path = file_path
            self.settings = settings
            self.client_full_sum = client_full_sum
            self.latest_counts = latest_counts
            self.updated_at = now
            self.message = 'Live'
            self.image_stats = image_stats
            self.roi_sum = roi_sum
            if latest_counts is not None:
                self.history.append((now, float(latest_counts)))
                cutoff = now - 24 * 3600
                self.history = [(t, y) for t, y in self.history if t >= cutoff]

        if roi_sum is not None:
            threading.Thread(target=_write_mot_fluro, args=(roi_sum,), daemon=True).start()

    def snapshot(self):
        with self.lock:
            return {
                'connected': self.connected,
                'message': self.message,
                'file_path': self.file_path,
                'settings': dict(self.settings),
                'client_full_sum': self.client_full_sum,
                'latest_counts': self.latest_counts,
                'updated_at': self.updated_at,
                'history': list(self.history),
                'image_stats': dict(self.image_stats),
                'roi_sum': self.roi_sum,
            }


state = CameraState()


def _write_mot_fluro(value):
    try:
        from influxdb.influxdb_write import write_influxdb
        write_influxdb('mot_fluro', float(value))
    except Exception as e:
        print('InfluxDB error:', e)


def parse_settings(value):
    if len(value) < 2:
        return {}
    try:
        return json.loads(value[1])
    except Exception:
        return {}


def receive_update(context, update_json):
    try:
        update = json.loads(update_json)
        value = update.get(DISPLAY_KEY)
        if not value:
            return
        file_path = value[0]
        settings = parse_settings(value)
        state.update(file_path, settings)
    except Exception as exc:
        with state.lock:
            state.message = 'Update error: {}'.format(exc)


@inlineCallbacks
def connect_labrad():
    try:
        cxn = connection()
        yield cxn.connect(name='nicegui camera viewer')
        server = yield cxn.get_server('camera')
        update_id = int(np.random.randint(0, 2**31 - 1))
        yield server.signal__update(update_id)
        yield server.addListener(listener=receive_update, source=None, ID=update_id)
        with state.lock:
            state.connected = True
            state.message = 'Connected to LabRAD'
    except Exception as exc:
        with state.lock:
            state.connected = False
            state.message = 'LabRAD connection failed: {}'.format(exc)


def start_labrad_thread():
    def run():
        reactor.callWhenRunning(connect_labrad)
        reactor.run(installSignalHandlers=False)

    thread = threading.Thread(target=run, name='labrad-listener', daemon=True)
    thread.start()


@app.get('/api/latest-image')
def latest_image():
    snapshot = state.snapshot()
    file_path = snapshot['file_path']
    if not file_path:
        return PlainTextResponse('No image yet', status_code=404)
    path = Path(file_path)
    if not path.exists():
        return PlainTextResponse('Image not found: {}'.format(file_path), status_code=404)
    img = None
    last_error = ''
    for _ in range(3):
        try:
            raw_bytes = path.read_bytes()
            if not raw_bytes:
                last_error = 'image file is empty'
                time.sleep(0.03)
                continue
            arr = np.frombuffer(raw_bytes, dtype=np.uint8)
            img = cv2.imdecode(arr, cv2.IMREAD_GRAYSCALE)
            if img is not None:
                break
            last_error = 'could not decode image'
        except (OSError, cv2.error) as exc:
            last_error = str(exc)
        time.sleep(0.03)
    if img is None:
        return PlainTextResponse('Image temporarily unavailable: {}'.format(last_error), status_code=503)
    # Match beta client: .T + origin='lower' = 90° CCW rotation; magma colormap clim 0-255
    img = np.rot90(img, 1)
    colored = cm.magma(img / 255.0)
    colored_rgb = (colored[:, :, :3] * 255).astype(np.uint8)
    colored_bgr = cv2.cvtColor(colored_rgb, cv2.COLOR_RGB2BGR)
    success, buffer = cv2.imencode('.png', colored_bgr)
    if not success:
        return PlainTextResponse('Could not encode image', status_code=500)
    return Response(content=buffer.tobytes(), media_type='image/png')


@app.post('/api/set-roi')
def set_roi(roi: RoiPayload):
    with state.lock:
        state.server_roi = {'x': roi.x, 'y': roi.y, 'w': roi.w, 'h': roi.h}
    return JSONResponse({'ok': True})


@app.get('/api/state')
def api_state():
    snapshot = state.snapshot()
    return JSONResponse({
        'connected': snapshot['connected'],
        'message': snapshot['message'],
        'file_path': snapshot['file_path'],
        'settings': snapshot['settings'],
        'client_full_sum': snapshot['client_full_sum'],
        'latest_counts': snapshot['latest_counts'],
        'updated_at': snapshot['updated_at'],
        'history': snapshot['history'][-600:],
        'image_stats': snapshot['image_stats'],
        'roi_sum': snapshot['roi_sum'],
    })


@app.get('/assets/plotly.min.js')
def plotly_js():
    try:
        from plotly.offline import get_plotlyjs
    except Exception as exc:
        return PlainTextResponse('Plotly is not available: {}'.format(exc), status_code=404)
    return Response(content=get_plotlyjs(), media_type='application/javascript')


@app.get('/')
def plain_viewer():
    return HTMLResponse(r'''
<!doctype html>
<html>
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Horizontal MOT Camera</title>
  <style>
    body { margin: 0; font-family: Arial, sans-serif; background: #f4f6f8; color: #1f2937; }
    header { background: #111827; color: white; padding: 12px 18px; display: flex; justify-content: space-between; align-items: center; }
    main { display: grid; grid-template-columns: minmax(0, 1fr) 390px; gap: 16px; padding: 16px; }
    .panel { background: white; border: 1px solid #d8dee6; border-radius: 8px; padding: 14px; }
    #countBox { background: white; border: 1px solid #d8dee6; border-radius: 8px; padding: 12px 16px; margin-bottom: 12px; }
    #bigCount { font-size: 42px; line-height: 1.05; font-weight: 800; letter-spacing: 0; }
    #subCount { color: #64748b; font-size: 13px; margin-top: 6px; }
    #imageWrap { background: #050505; border: 2px solid #94a3b8; border-radius: 8px; padding: 8px; }
    #imageCanvas { width: 100%; display: block; background: black; border-radius: 4px; cursor: crosshair; box-sizing: border-box; }
    #statsBar { display: flex; gap: 24px; padding: 8px 4px; font-size: 13px; color: #475569; flex-wrap: wrap; }
    #statsBar span { background: white; border: 1px solid #d8dee6; border-radius: 6px; padding: 4px 10px; }
    #statsBar .stat-label { color: #94a3b8; font-size: 11px; display: block; }
    #statsBar .stat-val { font-weight: 700; color: #1f2937; font-size: 14px; }
    #chart { width: 100%; height: 310px; margin-top: 16px; background: white; border: 1px solid #d8dee6; border-radius: 8px; }
    .row { display: flex; justify-content: space-between; gap: 12px; padding: 5px 0; border-bottom: 1px solid #eef2f7; }
    .key { color: #64748b; font-size: 12px; }
    .value { text-align: right; font-size: 13px; overflow-wrap: anywhere; }
    .big { font-size: 18px; font-weight: 700; margin-bottom: 8px; }
    .controls { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 5px; margin-top: 8px; }
    .plotControls { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; margin-top: 10px; }
    input, select, button { font: inherit; border: 1px solid #cbd5e1; border-radius: 6px; padding: 6px 8px; background: white; }
    .controls input { width: 100%; min-width: 0; box-sizing: border-box; padding: 5px 4px; font-size: 12px; }
    button { cursor: pointer; background: #f8fafc; }
    button:hover { background: #e2e8f0; }
    .primary { background: #2563eb; color: white; border-color: #2563eb; }
    .primary:hover { background: #1d4ed8; }
    @media (max-width: 1000px) { main { grid-template-columns: 1fr; } }
  </style>
</head>
<body>
  <header>
    <div>Horizontal MOT Camera</div>
    <div id="status">Starting</div>
  </header>
  <main>
    <section>
      <div id="countBox">
        <div id="bigCount">--</div>
        <div id="subCount">Waiting for frames</div>
      </div>
      <div id="imageWrap">
        <canvas id="imageCanvas"></canvas>
      </div>
      <div class="plotControls panel">
        <button onclick="setRange(60)">1 min</button>
        <button onclick="setRange(5 * 60)">5 min</button>
        <button onclick="setRange(15 * 60)">15 min</button>
        <button onclick="setRange(null)">All</button>
        <span style="margin-left:8px">Window</span>
        <input id="rangeValue" type="number" min="1" value="1" style="width:70px">
        <select id="rangeUnit"><option value="min">min</option><option value="sec">sec</option><option value="hr">hr</option></select>
        <button class="primary" onclick="applyRange()">Apply</button>
      </div>
      <div id="chart"></div>
      <div id="statsBar">
        <span style="color:#94a3b8;font-size:11px;align-self:center">ROI sum (window)</span>
        <span><span class="stat-label">Min</span><span class="stat-val" id="stat_min">--</span></span>
        <span><span class="stat-label">Max</span><span class="stat-val" id="stat_max">--</span></span>
        <span><span class="stat-label">Mean</span><span class="stat-val" id="stat_mean">--</span></span>
        <span><span class="stat-label">Std</span><span class="stat-val" id="stat_std">--</span></span>
      </div>
    </section>
    <aside class="panel">
      <div class="big">ROI / Display</div>
      <div class="row"><span class="key">ROI sum</span><span class="value" id="roi_sum"></span></div>
      <div class="row"><span class="key">Server full sum</span><span class="value" id="server_full_sum"></span></div>
      <div class="row"><span class="key">Client full sum</span><span class="value" id="client_full_sum"></span></div>
      <div class="row"><span class="key">Updated</span><span class="value" id="updated"></span></div>
      <div class="row"><span class="key">File</span><span class="value" id="file_path"></span></div>
      <div class="controls">
        <input id="roiX" type="number" min="0" placeholder="x">
        <input id="roiY" type="number" min="0" placeholder="y">
        <input id="roiW" type="number" min="1" placeholder="w">
        <input id="roiH" type="number" min="1" placeholder="h">
      </div>
      <div class="plotControls">
        <button class="primary" onclick="applyRoiInputs()">Apply ROI</button>
        <button onclick="zoomToRoi()">Zoom ROI</button>
        <button onclick="homeRoi()">Home</button>
        <button onclick="clearHistory()">Clear plot</button>
      </div>
      <p style="font-size:12px;color:#64748b;margin-top:8px">Drag on the image to set ROI. Zoom ROI magnifies the current ROI. Home returns to full frame.</p>
      <hr style="border:none;border-top:1px solid #eef2f7;margin:14px 0">
      <div id="settings"></div>
    </aside>
  </main>
<script src="/assets/plotly.min.js"></script>
<script>
let latestImage = null;
let latestStamp = null;
let roi = null;
let imageData = null;
let lastPostedRoi = null;
let lastPushedAt = null;
let drawRect = {x: 0, y: 0, w: 1, h: 1};
let view = null;
let dragging = false;
let dragStart = null;
let roiHistory = [];
let chartRangeSeconds = 60;

const fields = [
  'camera_id', 'frame_status', 'frame_id', 'Gain', 'GainAuto', 'ExposureAuto',
  'BlackLevel', 'Gamma', 'StreamBytesPerSecond', 'GVSPPacketSize',
  'StatPacketMissed', 'StatPacketErrors', 'StatPacketResent'
];
const settingsDiv = document.getElementById('settings');
for (const key of fields) {
  const row = document.createElement('div');
  row.className = 'row';
  row.innerHTML = `<span class="key">${key}</span><span class="value" id="setting_${key}"></span>`;
  settingsDiv.appendChild(row);
}
function fmt(value) {
  if (value === null || value === undefined || value === '') return '';
  const n = Number(value);
  return Number.isFinite(n) ? n.toExponential(6) : String(value);
}
function fmtTime(ts) {
  if (!ts) return '';
  return new Date(ts * 1000).toLocaleTimeString();
}
function fullView() {
  return {x: 0, y: 0, w: latestImage.naturalWidth, h: latestImage.naturalHeight};
}
function currentView() {
  if (!latestImage) return {x: 0, y: 0, w: 1, h: 1};
  return view || fullView();
}
function imageToCanvas(x, y) {
  const v = currentView();
  return {x: drawRect.x + (x - v.x) * drawRect.w / v.w,
          y: drawRect.y + (y - v.y) * drawRect.h / v.h};
}
function canvasToImage(clientX, clientY) {
  const canvas = document.getElementById('imageCanvas');
  const r = canvas.getBoundingClientRect();
  const v = currentView();
  const x = v.x + (clientX - r.left - drawRect.x) * v.w / drawRect.w;
  const y = v.y + (clientY - r.top - drawRect.y) * v.h / drawRect.h;
  return {
    x: Math.max(0, Math.min(latestImage.naturalWidth - 1, Math.round(x))),
    y: Math.max(0, Math.min(latestImage.naturalHeight - 1, Math.round(y))),
  };
}
function currentRoi() {
  if (!latestImage) return null;
  const full = fullView();
  if (!roi) return full;
  return {
    x: Math.max(0, Math.min(full.w - 1, Math.round(roi.x))),
    y: Math.max(0, Math.min(full.h - 1, Math.round(roi.y))),
    w: Math.max(1, Math.min(full.w - Math.round(roi.x), Math.round(roi.w))),
    h: Math.max(1, Math.min(full.h - Math.round(roi.y), Math.round(roi.h))),
  };
}
function updateRoiInputs() {
  const r = currentRoi();
  if (!r) return;
  document.getElementById('roiX').value = r.x;
  document.getElementById('roiY').value = r.y;
  document.getElementById('roiW').value = r.w;
  document.getElementById('roiH').value = r.h;
}
function applyRoiInputs() {
  roi = {
    x: Number(document.getElementById('roiX').value || 0),
    y: Number(document.getElementById('roiY').value || 0),
    w: Number(document.getElementById('roiW').value || 1),
    h: Number(document.getElementById('roiH').value || 1),
  };
  updateRoiInputs();
  drawImage();
  updateRoiCountAndHistory(latestStamp, false);
}
function zoomToRoi() {
  const r = currentRoi();
  if (!r || !latestImage) return;
  view = {x: r.x, y: r.y, w: r.w, h: r.h};
  drawImage();
}
function homeRoi() {
  roi = null;
  view = null;
  updateRoiInputs();
  drawImage();
  updateRoiCountAndHistory(latestStamp, false);
}
function clearHistory() {
  roiHistory = [];
  clearStats();
  drawChart();
}
function setRange(seconds) {
  chartRangeSeconds = seconds;
  if (seconds !== null) {
    if (seconds % 3600 === 0) {
      document.getElementById('rangeValue').value = seconds / 3600;
      document.getElementById('rangeUnit').value = 'hr';
    } else if (seconds % 60 === 0) {
      document.getElementById('rangeValue').value = seconds / 60;
      document.getElementById('rangeUnit').value = 'min';
    } else {
      document.getElementById('rangeValue').value = seconds;
      document.getElementById('rangeUnit').value = 'sec';
    }
  }
  drawChart();
}
function applyRange() {
  const v = Number(document.getElementById('rangeValue').value || 1);
  const unit = document.getElementById('rangeUnit').value;
  setRange(unit === 'hr' ? v * 3600 : unit === 'min' ? v * 60 : v);
}
function drawImage() {
  const canvas = document.getElementById('imageCanvas');
  const wrap = document.getElementById('imageWrap');
  if (!latestImage) {
    canvas.height = 420;
    return;
  }
  const v = currentView();
  const cssW = Math.max(320, wrap.clientWidth - 16);
  const cssH = Math.min(window.innerHeight * 0.64, cssW * v.h / v.w);
  canvas.style.height = cssH + 'px';
  canvas.width = Math.round(cssW * devicePixelRatio);
  canvas.height = Math.round(cssH * devicePixelRatio);
  const ctx = canvas.getContext('2d');
  ctx.setTransform(devicePixelRatio, 0, 0, devicePixelRatio, 0, 0);
  ctx.clearRect(0, 0, cssW, cssH);
  const scale = Math.min(cssW / v.w, cssH / v.h);
  drawRect.w = v.w * scale;
  drawRect.h = v.h * scale;
  drawRect.x = (cssW - drawRect.w) / 2;
  drawRect.y = (cssH - drawRect.h) / 2;
  ctx.drawImage(latestImage, v.x, v.y, v.w, v.h, drawRect.x, drawRect.y, drawRect.w, drawRect.h);
  ctx.strokeStyle = 'white';
  ctx.lineWidth = 2;
  ctx.strokeRect(drawRect.x + 1, drawRect.y + 1, drawRect.w - 2, drawRect.h - 2);
  const r = currentRoi();
  if (r && (r.x !== 0 || r.y !== 0 || r.w !== latestImage.naturalWidth || r.h !== latestImage.naturalHeight)) {
    const p = imageToCanvas(r.x, r.y);
    const p2 = imageToCanvas(r.x + r.w, r.y + r.h);
    const x = Math.max(drawRect.x, Math.min(drawRect.x + drawRect.w, p.x));
    const y = Math.max(drawRect.y, Math.min(drawRect.y + drawRect.h, p.y));
    const x2 = Math.max(drawRect.x, Math.min(drawRect.x + drawRect.w, p2.x));
    const y2 = Math.max(drawRect.y, Math.min(drawRect.y + drawRect.h, p2.y));
    ctx.strokeStyle = '#22c55e';
    ctx.lineWidth = 2;
    ctx.strokeRect(x, y, x2 - x, y2 - y);
    ctx.fillStyle = 'rgba(34, 197, 94, 0.12)';
    ctx.fillRect(x, y, x2 - x, y2 - y);
  }
  if (view) {
    ctx.fillStyle = 'rgba(15, 23, 42, 0.72)';
    ctx.fillRect(drawRect.x + 8, drawRect.y + 8, 118, 24);
    ctx.fillStyle = 'white';
    ctx.font = '13px Arial';
    ctx.fillText('Zoomed ROI', drawRect.x + 16, drawRect.y + 25);
  }
}
function sumRoi() {
  const r = currentRoi();
  if (!imageData || !r) return null;
  let total = 0;
  const width = imageData.width;
  const data = imageData.data;
  const x0 = r.x, y0 = r.y, x1 = r.x + r.w, y1 = r.y + r.h;
  for (let y = y0; y < y1; y++) {
    let idx = (y * width + x0) * 4;
    for (let x = x0; x < x1; x++, idx += 4) total += data[idx];
  }
  return total;
}
function updateRoiCountAndHistory(timestamp, append) {
  const value = sumRoi();
  document.getElementById('roi_sum').textContent = fmt(value);
  document.getElementById('bigCount').textContent = fmt(value || '');
  if (timestamp) {
    document.getElementById('subCount').textContent = 'ROI sum at ' + fmtTime(timestamp);
    if (append && value !== null) roiHistory.push([timestamp, value]);
  }
  drawChart();
}
function filteredHistory() {
  if (chartRangeSeconds === null || roiHistory.length === 0) return roiHistory;
  const latest = roiHistory[roiHistory.length - 1][0];
  return roiHistory.filter(p => p[0] >= latest - chartRangeSeconds);
}
function drawChart() {
  const history = filteredHistory();
  if (typeof Plotly === 'undefined') {
    document.getElementById('status').textContent = 'Plotly failed to load';
    return;
  }
  const chart = document.getElementById('chart');
  const x = history.map(p => new Date(p[0] * 1000));
  const y = history.map(p => p[1]);
  const latest = roiHistory.length ? roiHistory[roiHistory.length - 1][0] : null;
  const layout = {
    margin: {l: 64, r: 20, t: 18, b: 48},
    paper_bgcolor: 'white',
    plot_bgcolor: 'white',
    showlegend: false,
    hovermode: 'closest',
    xaxis: {
      title: '',
      type: 'date',
      gridcolor: '#eef2f7',
      zeroline: false,
      tickformat: '%H:%M:%S',
      range: chartRangeSeconds === null || latest === null
        ? undefined
        : [new Date((latest - chartRangeSeconds) * 1000), new Date(latest * 1000)],
      autorange: chartRangeSeconds === null || latest === null,
    },
    yaxis: {
      title: 'ROI sum',
      gridcolor: '#eef2f7',
      zeroline: false,
      tickformat: '.2e',
    },
  };
  const data = [{
    x,
    y,
    type: 'scatter',
    mode: 'lines+markers',
    line: {color: '#2563eb', width: 2.5},
    marker: {color: '#ef4444', size: 8, line: {color: 'white', width: 1.5}},
    hovertemplate: '%{x|%H:%M:%S}<br>ROI sum: %{y:.6e}<extra></extra>',
  }];
  Plotly.react(chart, data, layout, {
    displaylogo: false,
    responsive: true,
    modeBarButtonsToRemove: ['lasso2d', 'select2d'],
  });
  if (!history || history.length < 2) { clearStats(); return; }
  const mn = Math.min(...y), mx = Math.max(...y);
  const mean = y.reduce((a, b) => a + b, 0) / y.length;
  const std = Math.sqrt(y.reduce((a, b) => a + (b - mean) ** 2, 0) / y.length);
  document.getElementById('stat_min').textContent = mn.toExponential(3);
  document.getElementById('stat_max').textContent = mx.toExponential(3);
  document.getElementById('stat_mean').textContent = mean.toExponential(3);
  document.getElementById('stat_std').textContent = std.toExponential(3);
}
function clearStats() {
  ['stat_min','stat_max','stat_mean','stat_std'].forEach(id => document.getElementById(id).textContent = '--');
}
function loadImage(url, timestamp) {
  const img = new Image();
  img.onload = () => {
    latestImage = img;
    latestStamp = timestamp;
    const off = document.createElement('canvas');
    off.width = img.naturalWidth;
    off.height = img.naturalHeight;
    const ctx = off.getContext('2d');
    ctx.drawImage(img, 0, 0);
    imageData = ctx.getImageData(0, 0, off.width, off.height);
    if (!roi) updateRoiInputs();
    drawImage();
  };
  img.src = url;
}
async function refresh() {
  try {
    const r = await fetch('/api/state', {cache: 'no-store'});
    const s = await r.json();
    document.getElementById('status').textContent = s.message || '';
    document.getElementById('server_full_sum').textContent = fmt(s.latest_counts);
    document.getElementById('client_full_sum').textContent = fmt(s.client_full_sum);
    document.getElementById('updated').textContent = fmtTime(s.updated_at);
    document.getElementById('file_path').textContent = s.file_path || '';
    if (s.file_path && s.updated_at !== latestStamp) {
      loadImage('/api/latest-image?t=' + (s.updated_at || Date.now()), s.updated_at);
    }
    for (const key of fields) {
      document.getElementById('setting_' + key).textContent = s.settings?.[key] ?? '';
    }
    if (s.roi_sum != null) {
      document.getElementById('roi_sum').textContent = fmt(s.roi_sum);
      document.getElementById('bigCount').textContent = fmt(s.roi_sum);
      if (s.updated_at && s.updated_at !== lastPushedAt) {
        lastPushedAt = s.updated_at;
        document.getElementById('subCount').textContent = 'ROI sum at ' + fmtTime(s.updated_at);
        roiHistory.push([s.updated_at, s.roi_sum]);
        roiHistory = roiHistory.filter(p => p[0] >= (s.updated_at - 24 * 3600));
        drawChart();
      }
    }
    const cr = currentRoi();
    if (cr) {
      const roiJson = JSON.stringify(cr);
      if (roiJson !== lastPostedRoi) {
        lastPostedRoi = roiJson;
        fetch('/api/set-roi', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: roiJson});
      }
    }
  } catch (e) {
    document.getElementById('status').textContent = 'Browser update error: ' + e;
  }
}
document.getElementById('imageCanvas').addEventListener('mousedown', e => {
  if (!latestImage) return;
  dragging = true;
  dragStart = canvasToImage(e.clientX, e.clientY);
});
document.getElementById('imageCanvas').addEventListener('mousemove', e => {
  if (!dragging || !latestImage) return;
  const p = canvasToImage(e.clientX, e.clientY);
  roi = {
    x: Math.min(dragStart.x, p.x),
    y: Math.min(dragStart.y, p.y),
    w: Math.max(1, Math.abs(p.x - dragStart.x)),
    h: Math.max(1, Math.abs(p.y - dragStart.y)),
  };
  updateRoiInputs();
  drawImage();
});
window.addEventListener('mouseup', () => {
  if (dragging) {
    dragging = false;
    updateRoiCountAndHistory(latestStamp, false);
  }
});
window.addEventListener('resize', () => {
  drawImage();
  if (typeof Plotly !== 'undefined') Plotly.Plots.resize(document.getElementById('chart'));
});
setInterval(refresh, 500);
refresh();
</script>
</body>
</html>
''')


start_labrad_thread()


if __name__ in {'__main__', '__mp_main__'}:
    ui.run(host='0.0.0.0', port=PORT, reload=False, title='Horizontal MOT Camera')
