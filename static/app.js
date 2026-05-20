const $ = (id) => document.getElementById(id);

const sourceType = $('sourceType');
const cameraIndex = $('cameraIndex');
const filePath = $('filePath');
const directoryPath = $('directoryPath');
const streamUrl = $('streamUrl');
const maxFrames = $('maxFrames');
const fpsLimit = $('fpsLimit');
const timeoutSec = $('timeoutSec');
const mode = $('mode');
const motionMethod = $('motionMethod');
const motionThreshold = $('motionThreshold');
const staticPixelThreshold = $('staticPixelThreshold');
const minOverlapRatio = $('minOverlapRatio');
const accumulationStrategy = $('accumulationStrategy');
const noiseEstimation = $('noiseEstimation');
const scaleFactor = $('scaleFactor');
const upscaleMethod = $('upscaleMethod');
const shaderRuntime = $('shaderRuntime');
const allowShaderFallback = $('allowShaderFallback');
const upscaleModelPath = $('upscaleModelPath');
const deblurMethod = $('deblurMethod');
const fftEnhance = $('fftEnhance');
const deblurModelPath = $('deblurModelPath');
const statusText = $('statusText');
const statusDetail = $('statusDetail');
const progressFill = $('progressFill');
const eventLog = $('eventLog');
const metricsBody = $('metricsBody');
const compareResults = $('compareResults');
const resultSummary = $('resultSummary');
const imageOriginal = $('imageOriginal');
const imageAccumulated = $('imageAccumulated');
const imageRestored = $('imageRestored');
const imageUpscaled = $('imageUpscaled');
const livePreview = $('livePreview');
const liveEnabled = $('liveEnabled');

const stageOrder = ['CONFIGURING_CAMERA', 'CAPTURING', 'ANALYZING_MOTION', 'ACCUMULATING', 'RESTORING', 'UPSCALING', 'EVALUATING', 'COMPLETED'];
const singleFrameModes = ['BASELINE', 'SHADER_ONLY', 'NEURAL_ONLY'];
const restorationModes = ['DEBLUR_UPSCALE', 'FFT_UPSCALE', 'FULL_RESTORE'];
const shaderModes = ['SHADER_ONLY', 'TEMPORAL_SHADER'];
const neuralModes = ['NEURAL_ONLY', 'HYBRID', 'MFSR_NEURAL'];
const mfsrModes = ['MFSR', 'MFSR_NEURAL'];
const shaderMethods = ['FSR_COMPAT', 'FSRCNNX_COMPAT', 'VSR_COMPAT'];
const neuralMethods = ['REAL_ESRGAN', 'SWINIR', 'HAT'];
const allUpscaleMethods = ['BICUBIC', ...neuralMethods, 'MFSR', ...shaderMethods];

const modeUpscaleMap = {
  BASELINE:        ['BICUBIC'],
  SHADER_ONLY:     shaderMethods,
  TEMPORAL_ONLY:   ['BICUBIC'],
  TEMPORAL_SHADER: shaderMethods,
  NEURAL_ONLY:     neuralMethods,
  HYBRID:          neuralMethods,
  MFSR:            ['MFSR'],
  MFSR_NEURAL:     neuralMethods,
  DEBLUR_UPSCALE:  ['BICUBIC', ...neuralMethods, ...shaderMethods],
  FFT_UPSCALE:     ['BICUBIC', ...neuralMethods, ...shaderMethods],
  FULL_RESTORE:    ['BICUBIC', ...neuralMethods, ...shaderMethods],
};

const modeAccumStrategy = {
  MFSR:       ['SUBPIXEL'],
  MFSR_NEURAL:['SUBPIXEL'],
};

const modeDeblur = {
  DEBLUR_UPSCALE: ['WIENER', 'RICHARDSON_LUCY', 'BLIND', 'NAFNET', 'RESTORMER'],
  FULL_RESTORE:   ['WIENER', 'RICHARDSON_LUCY', 'BLIND', 'NAFNET', 'RESTORMER'],
};

const modeFFT = {
  FFT_UPSCALE:  ['HIGH_BOOST', 'HOMOMORPHIC', 'BANDPASS'],
  FULL_RESTORE: ['HIGH_BOOST', 'HOMOMORPHIC', 'BANDPASS'],
};

let _rawStreamUrl = '';
let _liveTimer = null;

function escapeHtml(text) {
  const el = document.createElement('span');
  el.textContent = String(text);
  return el.innerHTML;
}

function setSelectOptions(select, values) {
  const prev = select.value;
  select.innerHTML = values.map((v) => {
    const s = escapeHtml(v);
    return `<option value="${s}">${s}</option>`;
  }).join('');
  if (values.includes(prev)) select.value = prev;
}

function filterSelect(select, allowed, fallback) {
  const prev = select.value;
  const opts = Array.from(select.options);
  let hasVisible = false;
  opts.forEach((opt) => {
    const show = allowed.includes(opt.value);
    opt.hidden = !show;
    opt.disabled = !show;
    if (show) hasVisible = true;
  });
  if (!allowed.includes(prev)) {
    select.value = fallback || allowed[0] || '';
  }
}

function updateModeConstraints() {
  const m = mode.value;
  const isSingle = singleFrameModes.includes(m);
  const needsRestore = restorationModes.includes(m);

  const allowedUpscale = modeUpscaleMap[m] || allUpscaleMethods;
  filterSelect(upscaleMethod, allowedUpscale, allowedUpscale[0]);

  const allowedAccum = modeAccumStrategy[m] || ['MEAN', 'MEDIAN', 'WEIGHTED', 'SUBPIXEL'];
  filterSelect(accumulationStrategy, allowedAccum, allowedAccum[0]);

  const allowedDeblur = modeDeblur[m] || ['NONE', 'WIENER', 'RICHARDSON_LUCY', 'BLIND', 'NAFNET', 'RESTORMER'];
  if (needsRestore && m !== 'FFT_UPSCALE') {
    filterSelect(deblurMethod, allowedDeblur.filter((v) => v !== 'NONE'), allowedDeblur[0]);
  } else {
    filterSelect(deblurMethod, ['NONE', ...allowedDeblur], 'NONE');
  }

  const allowedFFT = modeFFT[m] || ['NONE', 'HIGH_BOOST', 'HOMOMORPHIC', 'BANDPASS'];
  if (m === 'FFT_UPSCALE' || m === 'FULL_RESTORE') {
    filterSelect(fftEnhance, allowedFFT.filter((v) => v !== 'NONE'), allowedFFT[0]);
  } else {
    filterSelect(fftEnhance, ['NONE', ...allowedFFT], 'NONE');
  }

  accumulationStrategy.closest('label').parentElement.style.opacity = isSingle ? '0.4' : '';
  noiseEstimation.closest('label').parentElement.style.opacity = isSingle ? '0.4' : '';
  motionMethod.closest('label').parentElement.style.opacity = isSingle ? '0.4' : '';
  deblurMethod.closest('label').style.opacity = needsRestore ? '' : '0.4';
  fftEnhance.closest('label').style.opacity = needsRestore ? '' : '0.4';

  const showShader = shaderModes.includes(m) || shaderMethods.includes(upscaleMethod.value);
  shaderRuntime.closest('label').style.display = showShader ? '' : 'none';
  allowShaderFallback.closest('label').style.display = showShader ? '' : 'none';

  const showSubpixelFusion = accumulationStrategy.value === 'SUBPIXEL' || mfsrModes.includes(m);
  $('subpixelFusion').closest('label').style.display = showSubpixelFusion ? '' : 'none';
}

function setStatus(title, detail) {
  statusText.textContent = title;
  statusDetail.textContent = detail || '';
}

function appendLog(message) {
  eventLog.textContent = `${message}\n${eventLog.textContent}`.slice(0, 8000);
}

function clearOutputs() {
  metricsBody.innerHTML = '';
  compareResults.innerHTML = '';
  [imageOriginal, imageAccumulated, imageRestored, imageUpscaled].forEach((img) => {
    img.removeAttribute('src');
    img.closest('figure').style.display = '';
  });
}

function updateSourceFields() {
  document.querySelectorAll('.source-field').forEach((n) => n.classList.toggle('active', n.dataset.source === sourceType.value));
}

function maskStreamInput() {
  if (!streamUrl.value) return;
  if (!_rawStreamUrl) _rawStreamUrl = streamUrl.value;
  streamUrl.value = streamUrl.value.replace(/:(.*?)@/, ':***@');
}

function unmaskStreamInput() {
  if (_rawStreamUrl) streamUrl.value = _rawStreamUrl;
}

function selectedValue(select) {
  return select.value || null;
}

// --- Live preview ---

let _refreshInFlight = false;

function forceRefreshPreview() {
  if (sourceType.value !== 'CAMERA') return;
  const idx = Number(cameraIndex.value || 0);
  const img = new Image();
  img.onload = () => { livePreview.src = img.src; _refreshInFlight = false; };
  img.onerror = () => { _refreshInFlight = false; };
  _refreshInFlight = true;
  img.src = `/api/camera/frame?camera_index=${idx}&_t=${Date.now()}`;
}

function refreshLivePreview() {
  if (_refreshInFlight) return;
  if (!liveEnabled.checked) return;
  forceRefreshPreview();
}

function startLivePreview() {
  stopLivePreview();
  forceRefreshPreview();
  _liveTimer = setInterval(refreshLivePreview, 1000);
}

function stopLivePreview() {
  if (_liveTimer) { clearInterval(_liveTimer); _liveTimer = null; }
}

liveEnabled.addEventListener('change', () => {
  if (liveEnabled.checked) startLivePreview(); else stopLivePreview();
});

$('refreshPreviewBtn').addEventListener('click', forceRefreshPreview);

sourceType.addEventListener('change', () => {
  updateSourceFields();
  if (sourceType.value === 'CAMERA') {
    if (liveEnabled.checked) startLivePreview();
    loadCameraCapabilities();
  } else {
    stopLivePreview();
    loadCameraCapabilities();
  }
});

// --- Camera settings ---

let _cameraControls = [];
let _applyDebounce = null;

async function applySingleSetting(name, value) {
  const idx = Number(cameraIndex.value || 0);
  try {
    await fetchJson('/api/camera/configure', {
      method: 'POST',
      body: JSON.stringify({ camera_index: idx, settings: { [name]: value } }),
    });
  } catch (e) {
    appendLog(`Camera ${name} error: ${e.message}`);
  }
}

async function loadCameraCapabilities() {
  const container = $('cameraControls');
  if (sourceType.value !== 'CAMERA') {
    container.innerHTML = '<span class="muted">Camera controls available only for local cameras</span>';
    _cameraControls = [];
    return;
  }
  const idx = Number(cameraIndex.value || 0);
  try {
    const caps = await fetchJson(`/api/camera/capabilities?camera_index=${idx}`);
    _cameraControls = caps.controls;
    if (!caps.controls.length) {
      container.innerHTML = '<span class="muted">No adjustable controls found</span>';
      return;
    }
    container.innerHTML = '';
    caps.controls.forEach((ctrl) => {
      const row = document.createElement('div');
      row.className = 'range-row';
      const lbl = document.createElement('span');
      lbl.textContent = ctrl.name;
      const range = document.createElement('input');
      range.type = 'range';
      range.min = ctrl.min_value;
      range.max = ctrl.max_value;
      range.step = ctrl.step;
      range.value = ctrl.current_value;
      range.dataset.controlName = ctrl.name;
      range.dataset.defaultValue = ctrl.default_value;
      const val = document.createElement('span');
      val.className = 'range-val';
      val.textContent = ctrl.current_value;
      range.addEventListener('input', () => {
        val.textContent = range.value;
        clearTimeout(_applyDebounce);
        _applyDebounce = setTimeout(() => applySingleSetting(ctrl.name, Number(range.value)), 150);
      });
      row.append(lbl, range, val);
      container.appendChild(row);
    });
  } catch (e) {
    container.innerHTML = `<span class="muted">Failed: ${escapeHtml(e.message)}</span>`;
    _cameraControls = [];
  }
}

$('resetCameraBtn').addEventListener('click', async () => {
  const idx = Number(cameraIndex.value || 0);
  const settings = {};
  $('cameraControls').querySelectorAll('input[type="range"]').forEach((range) => {
    const def = Number(range.dataset.defaultValue);
    range.value = def;
    range.nextElementSibling.textContent = def;
    settings[range.dataset.controlName] = def;
  });
  try {
    await fetchJson('/api/camera/configure', {
      method: 'POST',
      body: JSON.stringify({ camera_index: idx, settings }),
    });
    setStatus('Camera reset', 'Defaults restored');
    appendLog('Camera reset to defaults');
  } catch (e) {
    setStatus('Camera error', e.message);
  }
});

cameraIndex.addEventListener('change', () => {
  if (liveEnabled.checked) refreshLivePreview();
  loadCameraCapabilities();
});

// --- Config builders ---

function buildSourceConfig() {
  const base = {
    type: sourceType.value,
    max_frames: Number(maxFrames.value || 8),
    connection_timeout_sec: Number(timeoutSec.value || 10),
  };
  if (fpsLimit.value) base.fps_limit = Number(fpsLimit.value);
  if (sourceType.value === 'CAMERA') base.camera_index = Number(cameraIndex.value || 0);
  if (sourceType.value === 'IP_CAMERA') base.stream_url = _rawStreamUrl || streamUrl.value;
  if (sourceType.value === 'FILE') base.file_path = selectedValue(filePath);
  if (sourceType.value === 'DIRECTORY') base.directory_path = selectedValue(directoryPath);
  return base;
}

function buildCameraConfig() {
  const config = { enabled: true };
  $('cameraControls').querySelectorAll('input[type="range"]').forEach((range) => {
    config[range.dataset.controlName] = Number(range.value);
  });
  return config;
}

function buildRestorationConfig() {
  if (deblurMethod.value === 'NONE' && fftEnhance.value === 'NONE') return null;
  return {
    enabled: true,
    deblur_method: deblurMethod.value,
    fft_enhance: fftEnhance.value,
    psf_estimation: (deblurMethod.value === 'WIENER' || deblurMethod.value === 'RICHARDSON_LUCY') ? 'GAUSSIAN' : 'NONE',
    psf_kernel_size: 15, psf_sigma: 2.0, psf_radius: 5.0,
    wiener_snr: 30.0, rl_iterations: 20,
    deblur_model_path: selectedValue(deblurModelPath),
    high_boost_factor: 1.5,
    homomorphic_gamma_l: 0.5, homomorphic_gamma_h: 2.0,
    bandpass_low_cutoff: 0.05, bandpass_high_cutoff: 0.8,
    device: 'CPU',
  };
}

function buildUpscaleConfig(methodOverride = null) {
  const method = methodOverride || upscaleMethod.value;
  const config = { method, scale_factor: Number(scaleFactor.value || 4), device: 'CPU' };
  if (['REAL_ESRGAN', 'SWINIR', 'HAT'].includes(method)) config.model_path = selectedValue(upscaleModelPath);
  if (shaderMethods.includes(method)) {
    config.shader_runtime = shaderRuntime.value;
    config.allow_shader_fallback = allowShaderFallback.checked;
  }
  return config;
}

function buildPipelineConfig(modeOverride = null, upscaleMethodOverride = null) {
  const pm = modeOverride || mode.value;
  const config = {
    mode: pm,
    source: buildSourceConfig(),
    motion_threshold: Number(motionThreshold.value || 0.02),
    motion_method: motionMethod.value,
    min_overlap_ratio: Number(minOverlapRatio.value || 0.5),
    static_pixel_threshold: Number(staticPixelThreshold.value || 0.05),
    upscale: buildUpscaleConfig(upscaleMethodOverride),
  };
  if (sourceType.value === 'CAMERA') config.camera = buildCameraConfig();
  if (!singleFrameModes.includes(pm)) {
    config.accumulation = {
      strategy: accumulationStrategy.value,
      frame_count: Number(maxFrames.value || 8),
      noise_estimation: noiseEstimation.value,
      subpixel_fusion: $('subpixelFusion').value,
    };
  }
  const restoration = buildRestorationConfig();
  if (restoration && restorationModes.includes(pm)) config.restoration = restoration;
  return config;
}

function selectedShaderMethod() {
  return shaderMethods.includes(upscaleMethod.value) ? upscaleMethod.value : 'FSR_COMPAT';
}

// --- API ---

async function fetchJson(url, options = {}) {
  const response = await fetch(url, { headers: { 'Content-Type': 'application/json' }, ...options });
  const payload = await response.json();
  if (!response.ok) {
    let msg = payload.message || payload.detail || 'Request failed';
    if (Array.isArray(msg)) msg = msg.map((e) => (typeof e === 'object' ? `${(e.loc || []).join('.')}: ${e.msg}` : String(e))).join('; ');
    else if (typeof msg === 'object') msg = JSON.stringify(msg);
    console.error(`[API ${response.status}] ${url}`, payload);
    throw new Error(msg);
  }
  return payload;
}

// --- Render ---

function renderMetrics(metrics) {
  metricsBody.innerHTML = Object.entries(metrics)
    .map(([k, v]) => `<tr><td>${escapeHtml(k.toUpperCase())}</td><td>${v == null ? '—' : Number(v).toFixed(4)}</td></tr>`)
    .join('');
}

function renderStageImages(stageImages) {
  [imageOriginal, imageAccumulated, imageRestored, imageUpscaled].forEach((img) => {
    const key = img.id.replace('image', '').toLowerCase();
    const url = stageImages[key];
    if (url) {
      img.src = url;
      img.closest('figure').style.display = '';
    } else {
      img.removeAttribute('src');
      img.closest('figure').style.display = 'none';
    }
  });
}

function renderCompare(report) {
  compareResults.innerHTML = '';
  report.entries.forEach((entry) => {
    const card = document.createElement('article');
    card.className = 'compare-card';
    const title = document.createElement('strong');
    title.textContent = entry.mode;
    const info = document.createElement('p');
    info.textContent = `${Number(entry.processing_time_sec).toFixed(2)}s | PSNR ${entry.metrics.psnr ?? '—'} SSIM ${entry.metrics.ssim ?? '—'}`;
    const img = document.createElement('img');
    img.src = entry.image_url;
    img.alt = entry.mode;
    card.append(title, info, img);
    compareResults.appendChild(card);
  });
}

function updateProgress(stage) {
  const i = stageOrder.indexOf(stage);
  const pct = i === -1 ? 100 : ((i + 1) / stageOrder.length) * 100;
  progressFill.style.width = `${Math.min(100, pct)}%`;
}

// --- Actions ---

async function loadSources() {
  const [sources, models] = await Promise.all([fetchJson('/api/sources'), fetchJson('/api/models')]);

  cameraIndex.innerHTML = sources.cameras
    .map((c) => `<option value="${c.index}">${escapeHtml(c.label)}${c.available ? '' : ' (n/a)'}</option>`)
    .join('');
  filePath.innerHTML = sources.files.map((f) => `<option value="${escapeHtml(f)}">${escapeHtml(f)}</option>`).join('');
  directoryPath.innerHTML = sources.directories.map((d) => `<option value="${escapeHtml(d)}">${escapeHtml(d)}</option>`).join('');

  const modelOpts = ['<option value="">None</option>'].concat(models.models.map((m) => `<option value="${escapeHtml(m)}">${escapeHtml(m)}</option>`));
  upscaleModelPath.innerHTML = modelOpts.join('');
  deblurModelPath.innerHTML = modelOpts.join('');

  if (models.upscale_methods) setSelectOptions(upscaleMethod, models.upscale_methods);
  if (models.pipeline_modes) setSelectOptions(mode, models.pipeline_modes);
  if (models.shader_runtimes) {
    setSelectOptions(shaderRuntime, models.shader_runtimes.map((r) => r.runtime));
    shaderRuntime.title = models.shader_runtimes.filter((r) => !r.available).map((r) => `${r.runtime}: ${r.reason || 'n/a'}`).join('\n');
  }
}

async function testSource() {
  setStatus('Testing...', '');
  appendLog('Testing source...');
  const r = await fetchJson('/api/capture', { method: 'POST', body: JSON.stringify({ ...buildSourceConfig(), max_frames: 1 }) });
  setStatus('Source OK', `${r.source} ${r.width}x${r.height}`);
  appendLog(`Source OK: ${r.source}`);
}

async function waitForResult(runId) {
  const es = new EventSource(`/api/pipeline/status?run_id=${runId}`);
  return new Promise((resolve, reject) => {
    es.onmessage = (event) => {
      const p = JSON.parse(event.data);
      appendLog(`[${p.stage}] ${p.message || ''}`);
      updateProgress(p.stage);
      if (p.stage === 'FINAL') {
        es.close();
        if (p.payload.status === 'failed') reject(new Error(p.payload.error?.message || 'Run failed'));
        else resolve(p.payload);
      }
    };
    es.onerror = () => { es.close(); reject(new Error('SSE connection lost')); };
  });
}

async function runPipeline() {
  clearOutputs();
  eventLog.textContent = '';
  progressFill.style.width = '0%';
  setStatus('Running...', '');
  const start = await fetchJson('/api/pipeline/run', { method: 'POST', body: JSON.stringify(buildPipelineConfig()) });
  const result = await waitForResult(start.run_id);
  renderMetrics(result.metrics);
  renderStageImages(result.stage_images);
  resultSummary.textContent = `${result.source} | ${result.frame_count}fr | ${result.upscale.method}`;
  setStatus('Done', `${result.upscale.method} ${result.upscale.scale_factor}x`);
}

function availableCompareModes() {
  const m = ['BASELINE', 'SHADER_ONLY', 'TEMPORAL_ONLY', 'TEMPORAL_SHADER', 'MFSR'];
  if (selectedValue(upscaleModelPath)) m.push('NEURAL_ONLY', 'HYBRID', 'MFSR_NEURAL', 'DEBLUR_UPSCALE', 'FFT_UPSCALE', 'FULL_RESTORE');
  return m;
}

function configForMode(name) {
  if (name === 'BASELINE') return buildPipelineConfig('BASELINE', 'BICUBIC');
  if (name === 'TEMPORAL_ONLY') return buildPipelineConfig('TEMPORAL_ONLY', 'BICUBIC');
  if (name === 'SHADER_ONLY') return buildPipelineConfig('SHADER_ONLY', selectedShaderMethod());
  if (name === 'TEMPORAL_SHADER') return buildPipelineConfig('TEMPORAL_SHADER', selectedShaderMethod());
  if (name === 'MFSR') { const c = buildPipelineConfig('MFSR', 'MFSR'); c.accumulation.strategy = 'SUBPIXEL'; return c; }

  const neural = shaderMethods.includes(upscaleMethod.value) || upscaleMethod.value === 'BICUBIC' ? 'REAL_ESRGAN' : upscaleMethod.value;
  const c = buildPipelineConfig(name, neural);
  if (!c.accumulation && !singleFrameModes.includes(name))
    c.accumulation = { strategy: accumulationStrategy.value, frame_count: Number(maxFrames.value || 8), noise_estimation: noiseEstimation.value, subpixel_fusion: $('subpixelFusion').value };
  if (name === 'MFSR_NEURAL') c.accumulation.strategy = 'SUBPIXEL';
  if (['DEBLUR_UPSCALE', 'FULL_RESTORE'].includes(name) && deblurMethod.value === 'NONE') {
    const r = buildRestorationConfig() || {};
    c.restoration = { ...r, enabled: true, deblur_method: 'WIENER', fft_enhance: name === 'FULL_RESTORE' ? 'HIGH_BOOST' : 'NONE', psf_estimation: 'GAUSSIAN' };
  }
  if (name === 'FFT_UPSCALE' && fftEnhance.value === 'NONE') {
    const r = buildRestorationConfig() || {};
    c.restoration = { ...r, enabled: true, deblur_method: 'NONE', fft_enhance: 'HIGH_BOOST' };
  }
  return c;
}

async function compareModes() {
  clearOutputs();
  eventLog.textContent = '';
  progressFill.style.width = '0%';
  setStatus('Comparing...', '');
  const payload = { modes: availableCompareModes().map(configForMode), primary_metric: 'BRISQUE' };
  const start = await fetchJson('/api/pipeline/compare', { method: 'POST', body: JSON.stringify(payload) });
  const result = await waitForResult(start.run_id);
  renderCompare(result.report);
  setStatus('Compare done', `Best: ${result.report.best_mode}`);
  resultSummary.textContent = `Compare: ${result.report.input_description}`;
}

// --- Persist settings ---

const _STORAGE_KEY = 'webcamUpscale_settings';
const _PERSISTED_IDS = [
  'sourceType', 'cameraIndex', 'streamUrl', 'maxFrames', 'fpsLimit', 'timeoutSec',
  'mode', 'motionMethod', 'motionThreshold', 'staticPixelThreshold', 'minOverlapRatio',
  'accumulationStrategy', 'noiseEstimation', 'subpixelFusion', 'scaleFactor', 'upscaleMethod',
  'shaderRuntime', 'upscaleModelPath', 'deblurMethod', 'fftEnhance', 'deblurModelPath',
];
const _PERSISTED_CHECKBOXES = ['allowShaderFallback', 'liveEnabled'];

function saveSettings() {
  const data = {};
  _PERSISTED_IDS.forEach((id) => { const el = $(id); if (el) data[id] = el.value; });
  _PERSISTED_CHECKBOXES.forEach((id) => { const el = $(id); if (el) data[id] = el.checked; });
  if (_rawStreamUrl) data._rawStreamUrl = _rawStreamUrl;
  try { localStorage.setItem(_STORAGE_KEY, JSON.stringify(data)); } catch {}
}

function restoreSettings() {
  let data;
  try { data = JSON.parse(localStorage.getItem(_STORAGE_KEY)); } catch {}
  if (!data) return;
  _PERSISTED_IDS.forEach((id) => {
    const el = $(id);
    if (el && data[id] !== undefined) {
      const opt = el.querySelector(`option[value="${CSS.escape(data[id])}"]`);
      if (el.tagName === 'SELECT' && !opt) return;
      el.value = data[id];
    }
  });
  _PERSISTED_CHECKBOXES.forEach((id) => {
    const el = $(id);
    if (el && data[id] !== undefined) el.checked = data[id];
  });
  if (data._rawStreamUrl) _rawStreamUrl = data._rawStreamUrl;
}

let _saveDebounce = null;
function scheduleSave() {
  clearTimeout(_saveDebounce);
  _saveDebounce = setTimeout(saveSettings, 300);
}

document.addEventListener('change', scheduleSave);
document.addEventListener('input', (e) => {
  if (e.target && _PERSISTED_IDS.includes(e.target.id)) scheduleSave();
});

// --- Init ---

streamUrl.addEventListener('focus', unmaskStreamInput);
streamUrl.addEventListener('blur', maskStreamInput);
mode.addEventListener('change', updateModeConstraints);
upscaleMethod.addEventListener('change', updateModeConstraints);
accumulationStrategy.addEventListener('change', updateModeConstraints);
$('testSourceButton').addEventListener('click', () => testSource().catch((e) => setStatus('Error', e.message)));
$('runButton').addEventListener('click', () => runPipeline().catch((e) => setStatus('Failed', e.message)));
$('compareButton').addEventListener('click', () => compareModes().catch((e) => setStatus('Failed', e.message)));

loadSources().then(() => {
  restoreSettings();
  updateSourceFields();
  updateModeConstraints();
  setStatus('Ready', '');
  if (sourceType.value === 'CAMERA') {
    startLivePreview();
    loadCameraCapabilities();
  }
}).catch((e) => setStatus('Init failed', e.message));
