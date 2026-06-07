const $ = (id) => document.getElementById(id);

const sourceType = $('sourceType');
const cameraIndex = $('cameraIndex');
const filePath = $('filePath');
const directoryPath = $('directoryPath');
const streamUrl = $('streamUrl');
const maxFrames = $('maxFrames');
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
const wienerSnr = $('wienerSnr');
const rlMaxIterations = $('rlMaxIterations');
const rlAlpha = $('rlAlpha');
const psfEstimation = $('psfEstimation');
const psfKernelSize = $('psfKernelSize');
const psfSigma = $('psfSigma');
const psfRadius = $('psfRadius');
const statusText = $('statusText');
const statusDetail = $('statusDetail');
const progressFill = $('progressFill');
const resultSummary = $('resultSummary');
const imageOriginal = $('imageOriginal');
const imageCorrected = $('imageCorrected');
const pipelineType = $('pipelineType');
const exposureComp = $('exposureComp');
const exposureVal = $('exposureVal');
const aiStrength = $('aiStrength');
const aiStrengthVal = $('aiStrengthVal');

const stageOrder = ['CONFIGURING_CAMERA', 'CAPTURING', 'PRE_CORRECTING', 'ANALYZING_MOTION', 'ACCUMULATING', 'RESTORING', 'UPSCALING', 'FFT_FILTERING', 'AI_CORRECTING', 'EVALUATING', 'COMPLETED'];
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

// Cap rendered <img> at its natural pixel dimensions so the frame never upscales.
function capToNaturalSize(img) {
  if (!img) return;
  const apply = () => {
    if (img.naturalWidth) img.style.maxWidth = img.naturalWidth + 'px';
  };
  if (img.complete && img.naturalWidth) apply();
  else img.addEventListener('load', apply, { once: true });
}

function clearOutputs() {
  imageOriginal?.removeAttribute('src');
  imageCorrected?.removeAttribute('src');
  setCorrectedPlaceholder();
  renderStageProfile(null);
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

// --- Original frame: bind to camera MJPEG when the source is a local camera. ---

function setOriginalLive() {
  if (!imageOriginal) return;
  if (sourceType.value !== 'CAMERA') {
    imageOriginal.removeAttribute('src');
    setCorrectedPlaceholder();
    return;
  }
  // Camera availability unknown or known-bad — don't bind MJPEG (the browser
  // would otherwise hammer reconnects and the server would spam V4L2 opens).
  if (_cameraAvailable !== true) {
    setOriginalPlaceholder();
    setCorrectedPlaceholder();
    return;
  }
  const idx = Number(cameraIndex.value || 0);
  imageOriginal.src = `/api/camera/mjpeg?camera_index=${idx}&fps=10`;
  capToNaturalSize(imageOriginal);
  // Update placeholder once we know the original's natural size.
  imageOriginal.addEventListener('load', setCorrectedPlaceholder, { once: true });
}

// --- Idle-state placeholders for both video frames ----------------------------
// Inline SVG data-URLs keep the frame's physical footprint while no pipeline
// is running. Original and Corrected use the same generator, different labels.
function _makePlaceholderSrc(label, w, h) {
  const fontSize = Math.max(12, Math.round(h * 0.04));
  const svg =
    `<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 ${w} ${h}' width='${w}' height='${h}'>` +
      `<rect width='100%' height='100%' fill='#0a0a1a'/>` +
      `<text x='50%' y='50%' fill='#556' text-anchor='middle' dominant-baseline='middle' ` +
            `font-family='system-ui, sans-serif' font-size='${fontSize}'>` +
        label +
      `</text>` +
    `</svg>`;
  return 'data:image/svg+xml;utf8,' + encodeURIComponent(svg);
}

function setCorrectedPlaceholder() {
  if (!imageCorrected) return;
  if (_processingStreamId || _batchRunId) return; // active — don't clobber live output
  const w = imageOriginal?.naturalWidth || 640;
  const h = imageOriginal?.naturalHeight || 480;
  imageCorrected.src = _makePlaceholderSrc('No correction — press Start', w, h);
  capToNaturalSize(imageCorrected);
}

function setOriginalPlaceholder() {
  if (!imageOriginal) return;
  if (_processingStreamId || _batchRunId) return;
  // Use last-known natural size if available, else default to 640x480.
  const w = imageOriginal.naturalWidth || 640;
  const h = imageOriginal.naturalHeight || 480;
  imageOriginal.src = _makePlaceholderSrc('Camera idle — press Start', w, h);
  capToNaturalSize(imageOriginal);
}

// Snapshot the last decoded frame of <img> into a static data URL so the
// preview freezes on Stop for post-mortem inspection instead of being
// replaced with the idle placeholder. Same-origin MJPEG → no canvas taint.
function freezeLastFrame(img, fallbackLabel) {
  if (!img) return;
  const w = img.naturalWidth;
  const h = img.naturalHeight;
  if (!w || !h || !img.complete) {
    img.src = _makePlaceholderSrc(fallbackLabel, w || 640, h || 480);
    capToNaturalSize(img);
    return;
  }
  try {
    const canvas = document.createElement('canvas');
    canvas.width = w;
    canvas.height = h;
    canvas.getContext('2d').drawImage(img, 0, 0, w, h);
    img.src = canvas.toDataURL('image/jpeg', 0.92);
    capToNaturalSize(img);
  } catch (_) {
    img.src = _makePlaceholderSrc(fallbackLabel, w, h);
    capToNaturalSize(img);
  }
}

sourceType.addEventListener('change', async () => {
  updateSourceFields();
  _cameraAvailable = null;
  clearTimeout(_cameraRetryTimer);
  if (sourceType.value === 'CAMERA' && isUiRunning()) {
    await loadCameraCapabilities();
  } else {
    _stopControlSync();
  }
  setOriginalLive();
});

// --- Camera settings ---

let _cameraControls = [];
let _applyDebounce = null;
let _modeRefresh = null;  // [C_CAM Phase 10] debounced re-render after a menu/bool control change
let _syncInterval = null;
let _syncPaused = false;
let _autoTuneToggling = false;

// Camera availability: null = unknown (not yet probed), true = open OK,
// false = probe failed (device missing / V4L2 locked / wrong index).
// While not strictly `true`, ALL camera-resource requests (capabilities,
// histograms, MJPEG, auto-tune) are suppressed to avoid hammering a wedged
// V4L2 device and flooding the server log.
let _cameraAvailable = null;
let _cameraRetryTimer = null;

function isCameraReady() {
  return sourceType.value === 'CAMERA' && _cameraAvailable === true;
}

function _scheduleCameraRetry(ms = 10000) {
  clearTimeout(_cameraRetryTimer);
  _cameraRetryTimer = setTimeout(() => {
    // Don't auto-retry probing the camera when the user has stopped — they
    // explicitly don't want camera traffic right now.
    if (isUiRunning() && sourceType.value === 'CAMERA' && _cameraAvailable !== true) {
      loadCameraCapabilities();
    }
  }, ms);
}

async function applySingleSetting(name, value) {
  const idx = Number(cameraIndex.value || 0);
  try {
    await fetchJson('/api/camera/configure', {
      method: 'POST',
      body: JSON.stringify({ camera_index: idx, settings: { [name]: value } }),
    });
  } catch (e) {
    setStatus('Camera error', e.message);
  }
}

async function loadCameraCapabilities(resetToDefaults = true) {
  const container = $('cameraControls');
  if (sourceType.value !== 'CAMERA') {
    container.innerHTML = '<span class="muted">Camera controls available only for local cameras</span>';
    _cameraControls = [];
    _stopControlSync();
    _cameraAvailable = null;  // not applicable for non-camera sources
    clearTimeout(_cameraRetryTimer);
    return;
  }
  const idx = Number(cameraIndex.value || 0);
  try {
    const caps = await fetchJson(`/api/camera/capabilities?camera_index=${idx}`);
    // Probe succeeded — mark camera as ready; this unblocks histogram polling,
    // MJPEG binding, control sync.
    const wasUnready = _cameraAvailable !== true;
    _cameraAvailable = true;
    clearTimeout(_cameraRetryTimer);
    if (wasUnready) {
      setOriginalLive();  // now safe to bind MJPEG
    }
    // Populate resolution selector
    const resSel = $('cameraResolution');
    if (resSel && caps.resolutions) {
      const prev = resSel.value;
      resSel.innerHTML = caps.resolutions
        .sort((a, b) => b[0] * b[1] - a[0] * a[1])
        .map(([w, h]) => `<option value="${w}x${h}">${w} × ${h}</option>`)
        .join('');
      if (prev && resSel.querySelector(`option[value="${prev}"]`)) resSel.value = prev;
    }

    _cameraControls = caps.controls;
    if (!caps.controls.length) {
      container.innerHTML = '<span class="muted">No adjustable controls found</span>';
      return;
    }
    container.innerHTML = '';
    const resetSettings = {};
    // After a menu/bool change, dependent controls flip active (e.g. exposure_time_absolute
    // becomes active when auto_exposure→Manual) → re-render WITHOUT re-resetting sliders.
    const refreshAfterMode = () => { clearTimeout(_modeRefresh); _modeRefresh = setTimeout(() => loadCameraCapabilities(false), 250); };
    caps.controls.forEach((ctrl) => {
      const type = ctrl.control_type || 'int';
      const row = document.createElement('div');
      row.className = 'range-row';
      const lbl = document.createElement('span');
      lbl.textContent = ctrl.active ? ctrl.name : `${ctrl.name} (inactive)`;
      let input, valEl = null;
      if (type === 'menu' && ctrl.menu_items) {
        input = document.createElement('select');
        Object.entries(ctrl.menu_items).forEach(([v, label]) => {
          const o = document.createElement('option');
          o.value = v; o.textContent = label; input.appendChild(o);
        });
        input.value = String(ctrl.current_value);
        input.addEventListener('change', () => { applySingleSetting(ctrl.name, Number(input.value)); refreshAfterMode(); });
      } else if (type === 'bool') {
        input = document.createElement('input');
        input.type = 'checkbox';
        input.checked = !!ctrl.current_value;
        input.addEventListener('change', () => { applySingleSetting(ctrl.name, input.checked ? 1 : 0); refreshAfterMode(); });
      } else {
        input = document.createElement('input');
        input.type = 'range';
        input.min = ctrl.min_value; input.max = ctrl.max_value; input.step = ctrl.step; input.value = ctrl.current_value;
        valEl = document.createElement('span');
        valEl.className = 'range-val';
        valEl.textContent = ctrl.current_value;
        input.addEventListener('input', () => {
          valEl.textContent = input.value;
          _syncPaused = true;
          clearTimeout(_applyDebounce);
          _applyDebounce = setTimeout(() => { applySingleSetting(ctrl.name, Number(input.value)); _syncPaused = false; }, 150);
        });
        resetSettings[ctrl.name] = ctrl.default_value;  // only int image controls auto-reset
      }
      input.dataset.controlName = ctrl.name;
      input.dataset.controlType = type;
      if (ctrl.default_value !== undefined) input.dataset.defaultValue = ctrl.default_value;
      if (!ctrl.active) { input.disabled = true; row.classList.add('control-inactive'); }
      row.append(lbl, input);
      if (valEl) row.append(valEl);
      container.appendChild(row);
    });
    // Auto-reset only the int image controls to defaults on initial camera connect
    // (NOT on mode-change re-render, and NOT exposure/WB mode — preserve the user's choice).
    if (resetToDefaults) {
      try {
        await fetchJson('/api/camera/configure', {
          method: 'POST',
          body: JSON.stringify({ camera_index: idx, settings: resetSettings }),
        });
      } catch (_) { /* ignore — server already logged */ }
    }
    _startControlSync(idx);
  } catch (e) {
    container.innerHTML = `<span class="muted">Camera unavailable — ${escapeHtml(e.message)}</span>`;
    _cameraControls = [];
    _stopControlSync();
    _cameraAvailable = false;
    // Release any open MJPEG handle so the browser stops reconnecting.
    if (imageOriginal) imageOriginal.removeAttribute('src');
    setOriginalPlaceholder();
    setCorrectedPlaceholder();
    setStatus('Camera unavailable', '');
    _scheduleCameraRetry();  // try again in ~10s
  }
}

function _stopControlSync() {
  if (_syncInterval) { clearInterval(_syncInterval); _syncInterval = null; }
}

function _updateSlidersFromControls(controls) {
  controls.forEach((ctrl) => {
    const el = $('cameraControls')?.querySelector(`[data-control-name="${ctrl.name}"]`);
    if (!el || document.activeElement === el) return;
    const val = ctrl.current_value ?? ctrl.value;
    const type = el.dataset.controlType || 'int';
    if (type === 'bool') {
      el.checked = !!val;
    } else if (type === 'menu') {
      if (String(el.value) !== String(val)) el.value = String(val);
    } else if (Number(el.value) !== val) {
      el.value = val;
      if (el.nextElementSibling) el.nextElementSibling.textContent = val;
    }
  });
}

async function _pollAutoTuneState(cameraIdx) {
  try {
    const r = await fetchJson(`/api/camera/auto-tune/state?camera_index=${cameraIdx}`);
    if (r.applied) {
      const entries = Object.entries(r.applied).map(([name, value]) => ({ name, current_value: value }));
      _updateSlidersFromControls(entries);
    }
    return r;
  } catch { return null; }
}

function _startControlSync(cameraIdx) {
  _stopControlSync();
  if (!isCameraReady()) return;  // don't even start the timer
  const SYNC_MS = 500;
  _syncInterval = setInterval(async () => {
    if (_syncPaused || !isCameraReady()) { _stopControlSync(); return; }
    try {
      const caps = await fetchJson(`/api/camera/capabilities?camera_index=${cameraIdx}`);
      if (caps.controls) _updateSlidersFromControls(caps.controls);
      if (!_autoTuneToggling && ($('autoTuneBrightnessCheckbox')?.checked || $('autoTuneSaturationCheckbox')?.checked || $('autoTuneExposureCheckbox')?.checked)) {
        const r = await _pollAutoTuneState(cameraIdx);
        if (r && !_autoTuneToggling) {
          if (r.brightness !== undefined) $('autoTuneBrightnessCheckbox').checked = r.brightness;
          if (r.saturation !== undefined) $('autoTuneSaturationCheckbox').checked = r.saturation;
          if (r.exposure !== undefined && $('autoTuneExposureCheckbox')) $('autoTuneExposureCheckbox').checked = r.exposure;
        }
      }
    } catch { /* ignore transient errors */ }
  }, SYNC_MS);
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
  } catch (e) {
    setStatus('Camera error', e.message);
  }
});

async function _toggleAutoTune(field, on) {
  const idx = Number(cameraIndex.value || 0);
  _autoTuneToggling = true;
  try {
    // fps_target is omitted → server uses its default (30); auto-exposure is a
    // temporary stabilization aid, so the ceiling is not a user-facing knob.
    const result = await fetchJson('/api/camera/auto-tune', {
      method: 'POST',
      body: JSON.stringify({ camera_index: idx, [field]: on }),
    });
    if (result.brightness !== undefined) $('autoTuneBrightnessCheckbox').checked = result.brightness;
    if (result.saturation !== undefined) $('autoTuneSaturationCheckbox').checked = result.saturation;
    if (result.exposure !== undefined && $('autoTuneExposureCheckbox')) $('autoTuneExposureCheckbox').checked = result.exposure;
    if (on && !_syncInterval) _startControlSync(idx);
  } catch (e) {
    setStatus('Auto-tune error', e.message);
  } finally {
    _autoTuneToggling = false;
  }
}
$('autoTuneBrightnessCheckbox')?.addEventListener('change', () =>
  _toggleAutoTune('brightness', $('autoTuneBrightnessCheckbox').checked));
$('autoTuneSaturationCheckbox')?.addEventListener('change', () =>
  _toggleAutoTune('saturation', $('autoTuneSaturationCheckbox').checked));
$('autoTuneExposureCheckbox')?.addEventListener('change', () =>
  _toggleAutoTune('exposure', $('autoTuneExposureCheckbox').checked));

$('cameraControls')?.addEventListener('input', (e) => {
  if (!e.target.matches('input[type="range"]')) return;
  const name = e.target.dataset.controlName;
  const idx = Number(cameraIndex.value || 0);
  const brightnessControls = ['brightness', 'contrast', 'gain', 'backlight_compensation'];
  const saturationControls = ['saturation'];
  if (brightnessControls.includes(name) && $('autoTuneBrightnessCheckbox')?.checked) {
    $('autoTuneBrightnessCheckbox').checked = false;
    _autoTuneToggling = true;
    fetchJson('/api/camera/auto-tune', {
      method: 'POST',
      body: JSON.stringify({ camera_index: idx, brightness: false }),
    }).catch(() => {}).finally(() => { _autoTuneToggling = false; });
  }
  if (saturationControls.includes(name) && $('autoTuneSaturationCheckbox')?.checked) {
    $('autoTuneSaturationCheckbox').checked = false;
    _autoTuneToggling = true;
    fetchJson('/api/camera/auto-tune', {
      method: 'POST',
      body: JSON.stringify({ camera_index: idx, saturation: false }),
    }).catch(() => {}).finally(() => { _autoTuneToggling = false; });
  }
  // Manual exposure override turns off auto-exposure [C_CAM_04_03]
  const exposureControls = ['exposure_time_absolute', 'auto_exposure', 'gain'];
  if (exposureControls.includes(name) && $('autoTuneExposureCheckbox')?.checked) {
    $('autoTuneExposureCheckbox').checked = false;
    _autoTuneToggling = true;
    fetchJson('/api/camera/auto-tune', {
      method: 'POST',
      body: JSON.stringify({ camera_index: idx, exposure: false }),
    }).catch(() => {}).finally(() => { _autoTuneToggling = false; });
  }
});

$('cameraResolution')?.addEventListener('change', async () => {
  const val = $('cameraResolution').value;
  if (!val) return;
  const [w, h] = val.split('x').map(Number);
  const idx = Number(cameraIndex.value || 0);
  try {
    await fetchJson('/api/camera/configure', {
      method: 'POST',
      body: JSON.stringify({ camera_index: idx, settings: { resolution_width: w, resolution_height: h } }),
    });
    setStatus('Resolution', `${w}×${h}`);
  } catch (e) {
    setStatus('Resolution error', e.message);
  }
});

cameraIndex.addEventListener('change', async () => {
  _cameraAvailable = null;
  clearTimeout(_cameraRetryTimer);
  if (isUiRunning()) {
    await loadCameraCapabilities();
    if (_cameraAvailable === true) loadNoiseProfileStatus();
  }
  setOriginalLive();
});

// --- Noise calibration & profile ---

let _noiseProfileCameraId = null;

async function loadNoiseProfileStatus() {
  const info = $('noiseProfileInfo');
  const badge = $('noiseProfileBadge');
  if (!info || !badge) return;
  if (sourceType.value !== 'CAMERA') {
    info.textContent = '';
    badge.style.display = 'none';
    _noiseProfileCameraId = null;
    return;
  }
  // /api/noise/identify opens the camera under the hood — skip while
  // availability is unknown or known-bad to avoid V4L2 retry spam.
  if (_cameraAvailable !== true) {
    info.textContent = '';
    badge.style.display = 'none';
    _noiseProfileCameraId = null;
    return;
  }
  try {
    const identity = await fetchJson(`/api/noise/identify?camera_index=${Number(cameraIndex.value || 0)}`);
    _noiseProfileCameraId = identity.camera_id;
    const profile = await fetchJson(`/api/noise/profiles/${identity.camera_id}`);
    const parts = [];
    if (profile.has_dark) parts.push('dark');
    if (profile.has_flat) parts.push('flat');
    if (profile.has_adaptive) parts.push('adaptive');
    const stats = profile.statistics;
    info.textContent = `${identity.camera_name} — ${parts.join(', ') || 'no calibration'} | ${stats.total_defects} defects`;
    badge.textContent = parts.length ? parts.length + ' cal' : '';
    badge.style.display = parts.length ? '' : 'none';
  } catch {
    info.textContent = 'No profile';
    badge.style.display = 'none';
    _noiseProfileCameraId = null;
  }
}

// --- Dark frame calibration dialog workflow ---

function showCalibDialog() {
  $('calibDialog').style.display = '';
  $('calibMessage').textContent = 'Close the lens cap tightly, then click Continue.';
  $('calibProgress').style.display = 'none';
  $('calibResult').style.display = 'none';
  $('calibResult').className = '';
  $('calibContinueBtn').disabled = false;
  $('calibContinueBtn').textContent = 'Continue';
  $('calibActions').style.display = '';
}

function hideCalibDialog() {
  $('calibDialog').style.display = 'none';
}

$('calibDarkBtn')?.addEventListener('click', showCalibDialog);
$('calibCancelBtn')?.addEventListener('click', hideCalibDialog);

$('calibContinueBtn')?.addEventListener('click', async () => {
  const btn = $('calibContinueBtn');
  btn.disabled = true;
  btn.textContent = 'Calibrating...';
  $('calibMessage').textContent = 'Resetting camera parameters, capturing dark frames...';
  $('calibProgress').style.display = '';
  $('calibProgressFill').style.width = '30%';
  $('calibStatus').textContent = 'Resetting camera to defaults...';
  setStatus('Calibrating', 'Dark frame capture in progress');

  try {
    $('calibProgressFill').style.width = '50%';
    $('calibStatus').textContent = 'Capturing 32 frames...';

    const r = await fetchJson('/api/noise/calibrate/dark', {
      method: 'POST',
      body: JSON.stringify({ camera_index: Number(cameraIndex.value || 0), frame_count: 32 }),
    });

    $('calibProgressFill').style.width = '100%';
    $('calibStatus').textContent = 'Done!';
    $('calibResult').style.display = '';
    $('calibResult').className = 'success';
    $('calibResult').textContent = `${r.hot_pixels_found} hot pixels found, mean dark level: ${r.mean_dark_level.toFixed(4)}`;
    $('calibMessage').textContent = 'Calibration complete. Camera settings restored.';
    btn.textContent = 'Done';

    setStatus('Calibrated', `${r.hot_pixels_found} hot pixels`);

    // Auto-enable noise detection with dark frame subtraction
    const noiseEnabled = $('noiseEnabled');
    const darkFrame = $('noiseDarkFrame');
    if (noiseEnabled && !noiseEnabled.checked) {
      noiseEnabled.checked = true;
      _patchField('noiseEnabled', true);
    }
    if (darkFrame && !darkFrame.checked) {
      darkFrame.checked = true;
      _patchField('noiseDarkFrame', true);
    }
    pushStreamConfig();

    loadNoiseProfileStatus();

    setTimeout(hideCalibDialog, 2000);
  } catch (e) {
    $('calibResult').style.display = '';
    $('calibResult').className = 'error';
    $('calibResult').textContent = `Error: ${e.message}`;
    $('calibMessage').textContent = 'Calibration failed. Camera settings restored.';
    btn.disabled = false;
    btn.textContent = 'Retry';
    setStatus('Calibration failed', e.message);
  }
});

// --- Config builders ---

function buildSourceConfig() {
  const base = {
    type: sourceType.value,
    max_frames: Number(maxFrames.value || 8),
  };
  if (sourceType.value === 'CAMERA') base.camera_index = Number(cameraIndex.value || 0);
  if (sourceType.value === 'IP_CAMERA') base.stream_url = _rawStreamUrl || streamUrl.value;
  if (sourceType.value === 'FILE') base.file_path = selectedValue(filePath);
  if (sourceType.value === 'DIRECTORY') base.directory_path = selectedValue(directoryPath);
  return base;
}

function buildCameraConfig() {
  const config = { enabled: true, adaptive: ($('autoTuneBrightnessCheckbox')?.checked || $('autoTuneSaturationCheckbox')?.checked) || false };
  $('cameraControls').querySelectorAll('input[type="range"]').forEach((range) => {
    config[range.dataset.controlName] = Number(range.value);
  });
  return config;
}

// Snap to the backend invariant: psf_kernel_size must be an ODD integer in [3, 51].
// Without this an even/out-of-range value makes RestorationConfig invalid, the whole
// PipelineConfig is rejected (HTTP 422) and the stream silently keeps its old config.
function _oddKernelSize(value, dflt = 15) {
  let k = Math.round(Number(value));
  if (!Number.isFinite(k)) k = dflt;
  k = Math.min(51, Math.max(3, k));
  if (k % 2 === 0) k += (k < 51 ? 1 : -1);
  return k;
}

function _clamp(value, lo, hi, dflt) {
  const n = Number(value);
  return Number.isFinite(n) ? Math.min(hi, Math.max(lo, n)) : dflt;
}

function buildRestorationConfig() {
  if (deblurMethod.value === 'NONE' && fftEnhance.value === 'NONE') return null;
  const needsPsf = deblurMethod.value === 'WIENER' || deblurMethod.value === 'RICHARDSON_LUCY';
  // Coerce every numeric to the RestorationConfig constraints so the config is always
  // valid — a rejected config would make /api/stream/update 422 and deblur silently no-op.
  return {
    enabled: true,
    deblur_method: deblurMethod.value,
    fft_enhance: fftEnhance.value,
    psf_estimation: needsPsf ? (psfEstimation?.value || 'GAUSSIAN') : 'NONE',
    psf_kernel_size: _oddKernelSize(psfKernelSize?.value),
    psf_sigma: _clamp(psfSigma?.value, 0.1, 100.0, 2.0),
    psf_radius: _clamp(psfRadius?.value, 0.1, 100.0, 5.0),
    wiener_snr: _clamp(wienerSnr?.value, 0.1, 1000.0, 30.0),
    rl_max_iterations: Math.round(_clamp(rlMaxIterations?.value, 2, 500, 50)),
    rl_alpha: _clamp(rlAlpha?.value, 0.1, 1000.0, 4.0),
    deblur_model_path: selectedValue(deblurModelPath),
    high_boost_factor: 1.5,
    homomorphic_gamma_l: 0.5, homomorphic_gamma_h: 2.0,
    bandpass_low_cutoff: 0.05, bandpass_high_cutoff: 0.8,
    device: 'CPU',
  };
}

// Show only the deblur params relevant to the selected method:
//  - Wiener SNR for WIENER/BLIND; R-L max-iterations + α (auto-stop) for RICHARDSON_LUCY
//  - PSF subsection for methods that estimate a kernel (WIENER/RL full; BLIND kernel-size only)
//  - sigma for GAUSSIAN, radius for DISK; model path for neural stubs only
function updateDeblurVisibility() {
  const m = deblurMethod?.value || 'NONE';
  const needsPsf = m === 'WIENER' || m === 'RICHARDSON_LUCY';
  const isBlind = m === 'BLIND';
  const isNeural = m === 'NAFNET' || m === 'RESTORMER';
  const est = psfEstimation?.value || 'GAUSSIAN';
  const show = (id, on) => { const el = $(id); if (el) el.style.display = on ? '' : 'none'; };
  show('wienerSnrRow', m === 'WIENER' || isBlind);
  show('rlMaxIterationsRow', m === 'RICHARDSON_LUCY');
  show('rlAlphaRow', m === 'RICHARDSON_LUCY');
  show('psfSection', needsPsf || isBlind);
  show('psfEstimationRow', needsPsf);
  show('psfSigmaRow', needsPsf && est === 'GAUSSIAN');
  show('psfRadiusRow', needsPsf && est === 'DISK');
  show('deblurModelRow', isNeural);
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

function buildNoiseDetectionConfig() {
  if (!$('noiseEnabled')?.checked) return null;
  const hot = Number($('noiseHotThreshold')?.value || 5);
  const config = {
    enabled: true,
    adaptive_window_size: Number($('noiseWindowSize')?.value || 5),
    hot_threshold: hot,
    dead_threshold: hot,
  };
  if ($('noiseBanding')?.checked) config.banding_correction = true;
  if ($('noiseDarkFrame')?.checked) config.dark_frame_subtraction = true;
  if ($('noiseFlatField')?.checked) config.flat_field_correction = true;
  return config;
}

function buildPreCorrectionConfig() {
  const enabled = $('preCorrectEnabled')?.checked;
  const noiseConfig = buildNoiseDetectionConfig();
  if (!enabled && !noiseConfig) return null;
  const config = {
    enabled: true,
    gamma_correction: $('preCorrectGamma')?.checked ?? true,
    tone_target: Number($('toneTarget')?.value ?? 0.45),
    tone_strength: Number($('toneStrength')?.value ?? 0.7),
    tone_compression: Number($('toneCompression')?.value ?? 0.5),
    white_balance: $('preCorrectWB')?.checked ?? true,
    wb_strength: Number($('wbStrength')?.value ?? 0.7),
    auto_levels: $('preCorrectLevels')?.checked ?? false,
    levels_strength: Number($('levelsStrength')?.value ?? 0.7),
    exposure_compensation: Number(exposureComp?.value || 0),
  };
  if (noiseConfig) config.noise_detection = noiseConfig;
  return config;
}

function buildFFTFilterConfig() {
  const enabled = $('fftFilterEnabled')?.checked;
  if (!enabled) return null;
  return {
    enabled: true,
    method: $('fftFilterMethod')?.value || 'HIGH_BOOST',
    high_boost_factor: Number($('fftBoostFactor')?.value || 1.5),
  };
}

function buildAICorrectionConfig() {
  const enabled = $('aiCorrectionEnabled')?.checked;
  if (!enabled) return null;
  return {
    enabled: true,
    model_type: $('aiModelType')?.value || 'GENERAL_ENHANCE',
    strength: Number(aiStrength?.value || 0.8),
    device: 'CPU',
  };
}

// Always returns a populated stream config so block_motion (and other
// stream knobs) survive the very first /api/stream/start after a server
// restart. The caller decides whether to attach it (or force enabled=true).
function buildStreamConfig() {
  return {
    enabled: $('streamEnabled')?.checked || false,
    accumulation_strategy: $('streamStrategy')?.value || 'EMA',
    ema_alpha: Number($('streamAlpha')?.value || 0.1),
    accumulation_window: Number($('streamWindow')?.value || 6),
    target_fps: Number($('streamTargetFps')?.value || 15),
    block_motion: buildBlockMotionConfig(),
    ema_adaptive_threshold: buildAdaptiveEmaConfig(),
  };
}

function buildBlockMotionConfig() {
  return {
    enabled: $('blockMotionEnabled')?.checked || false,
    block_size: Number($('blockMotionBlockSize')?.value || 8),
    downscale: Number($('blockMotionDownscale')?.value || 4),
    diff_threshold: Number($('blockMotionDiffThreshold')?.value || 0.04),
    blur_sigma: Number($('blockMotionBlurSigma')?.value || 1.0),
    dilate_blocks: Number($('blockMotionDilateBlocks')?.value || 1),
  };
}

// [SP_TAC_01_04] Per-pixel adaptive threshold for the EMA strategy (default off)
function buildAdaptiveEmaConfig() {
  return {
    enabled: $('emaAdaptiveEnabled')?.checked || false,
    mode: $('emaAdaptiveMode')?.value || 'HARD',
    sensitivity_k: Number($('emaAdaptiveSensitivity')?.value || 1.0),
    noise_floor: Number($('emaAdaptiveNoiseFloor')?.value || 1e-4),
    shot_slope: Number($('emaAdaptiveShotSlope')?.value || 2e-3),
  };
}

function buildFlexibleConfig() {
  const method = upscaleMethod.value;
  const isMFSR = method === 'MFSR';
  const accumOn = $('accumulationEnabled')?.checked ?? true;
  const upscaleOn = $('upscaleEnabled')?.checked ?? true;
  const noiseOn = $('noiseEnabled')?.checked || false;
  const stages = {
    camera_config: sourceType.value === 'CAMERA',
    pre_correction: $('preCorrectEnabled')?.checked || noiseOn,
    motion_analysis: accumOn,
    accumulation: accumOn,
    deblur: deblurMethod.value !== 'NONE',
    upscale: upscaleOn,
    fft_filter: $('fftFilterEnabled')?.checked || false,
    ai_correction: $('aiCorrectionEnabled')?.checked || false,
  };
  const config = {
    stages,
    source: buildSourceConfig(),
    motion_threshold: Number(motionThreshold.value || 0.02),
    motion_method: motionMethod.value,
    min_overlap_ratio: Number(minOverlapRatio.value || 0.5),
    static_pixel_threshold: Number(staticPixelThreshold.value || 0.05),
  };
  if (stages.accumulation) {
    const accumStrategy = isMFSR ? 'SUBPIXEL' : accumulationStrategy.value;
    config.accumulation = {
      strategy: accumStrategy,
      frame_count: Number(maxFrames.value || 8),
      noise_estimation: noiseEstimation.value,
      subpixel_fusion: $('subpixelFusion').value,
    };
  }
  if (stages.upscale) config.upscale = buildUpscaleConfig();
  if (sourceType.value === 'CAMERA') config.camera = buildCameraConfig();
  if (stages.deblur) {
    const restoration = buildRestorationConfig();
    if (restoration) config.restoration = restoration;
  }
  if (stages.pre_correction) {
    const preCorr = buildPreCorrectionConfig();
    if (preCorr) config.pre_correction = preCorr;
  }
  if (stages.fft_filter) {
    const fftF = buildFFTFilterConfig();
    if (fftF) config.fft_filter = fftF;
  }
  if (stages.ai_correction) {
    const aiCorr = buildAICorrectionConfig();
    if (aiCorr) config.ai_correction = aiCorr;
  }
  const stream = buildStreamConfig();
  if (stream) config.stream = stream;
  const optimization = buildOptimizationConfig();
  if (optimization) config.optimization = optimization;
  return config;
}

// [SP_PO_01_01] Optional acceleration config. OFF → omit the key entirely so the
// backend sees optimization=None (pre-C_PO bit-identical CPU path). Level 1 (UMat) is
// wired into batch run_pipeline only — see PL_PO Phase 5b.
function buildOptimizationConfig() {
  const gpuMode = $('gpuMode')?.value || 'OFF';
  if (gpuMode === 'OFF') return null;
  return { gpu: { mode: gpuMode } };
}

function buildPipelineConfig(modeOverride = null, upscaleMethodOverride = null) {
  if (!modeOverride && pipelineType?.value === 'stages') return buildFlexibleConfig();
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
  const optimization = buildOptimizationConfig();
  if (optimization) config.optimization = optimization;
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

function _computeHistogramFromImage(img) {
  const canvas = document.createElement('canvas');
  canvas.width = img.naturalWidth || img.width;
  canvas.height = img.naturalHeight || img.height;
  if (!canvas.width || !canvas.height) return null;
  const ctx = canvas.getContext('2d');
  ctx.drawImage(img, 0, 0);
  const data = ctx.getImageData(0, 0, canvas.width, canvas.height).data;
  const brightness = new Array(256).fill(0);
  const saturation = new Array(256).fill(0);
  for (let i = 0; i < data.length; i += 4) {
    const r = data[i], g = data[i+1], b = data[i+2];
    const gray = Math.round(0.299 * r + 0.587 * g + 0.114 * b);
    brightness[gray]++;
    const mx = Math.max(r, g, b), mn = Math.min(r, g, b);
    const sat = mx === 0 ? 0 : Math.round(((mx - mn) / mx) * 255);
    saturation[sat]++;
  }
  return { brightness, saturation };
}

// Pick the most-processed stage available as "corrected". Stages are ordered
// from latest to earliest so we surface the deepest available output.
const CORRECTED_PRIORITY = ['ai_corrected', 'fft_filtered', 'upscaled', 'restored', 'accumulated', 'pre_corrected'];

function renderResults(stageImages) {
  const origUrl = stageImages.original;
  if (origUrl && imageOriginal) {
    imageOriginal.src = origUrl;
    capToNaturalSize(imageOriginal);
  }
  const correctedKey = CORRECTED_PRIORITY.find((k) => stageImages[k]) || 'original';
  const correctedUrl = stageImages[correctedKey];
  if (correctedUrl && imageCorrected) {
    imageCorrected.src = correctedUrl;
    capToNaturalSize(imageCorrected);
    imageCorrected.onload = () => {
      const h = _computeHistogramFromImage(imageCorrected);
      if (h) setCorrectedHistograms(h.brightness, h.saturation);
    };
  }
}

// [SP_PO_01_10/01_11] Render per-stage profiling (shared by live stream + batch result).
// rows: [{name, backend, ms, transfer_ms}]. Empty/falsy → hide the panel.
function renderStageProfile(rows, totalLabel) {
  const el = $('stageProfile');
  if (!el) return;
  if (!rows || !rows.length) { el.style.display = 'none'; el.innerHTML = ''; return; }
  const body = rows.map((r) => {
    const xfer = (r.transfer_ms || 0) > 0.05 ? ` <span class="muted">+${r.transfer_ms.toFixed(1)} xfer</span>` : '';
    const cls = r.backend === 'UMAT' ? 'umat' : (r.backend === 'CPU_PARALLEL' ? 'par' : 'cpu');
    return `<tr><td>${r.name}</td><td><span class="backend-badge ${cls}">${r.backend}</span></td><td class="num">${r.ms.toFixed(1)} ms${xfer}</td></tr>`;
  }).join('');
  el.innerHTML = `<table class="profile-table"><thead><tr><th>Stage</th><th>Backend</th><th>Compute</th></tr></thead><tbody>${body}</tbody></table>${totalLabel ? `<div class="muted profile-total">${totalLabel}</div>` : ''}`;
  el.style.display = '';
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

async function waitForResult(runId) {
  const es = new EventSource(`/api/pipeline/status?run_id=${runId}`);
  return new Promise((resolve, reject) => {
    es.onmessage = (event) => {
      const p = JSON.parse(event.data);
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

let _processingStreamId = null;
let _fpsPollTimer = null;
let _batchRunId = null;  // active batch pipeline run, null when idle

function _setRunningUI(running) {
  const btn = $('runButton');
  if (!btn) return;
  btn.textContent = running ? 'Stop' : 'Start';
  btn.dataset.state = running ? 'running' : 'idle';
  // Persist the running intent server-side so a page reload restores it.
  const chk = $('uiRunning');
  if (chk && chk.checked !== running) {
    chk.checked = running;
    if (!_applyingRemote) _patchField('uiRunning', running);
  }
}

function isUiRunning() {
  return $('uiRunning')?.checked === true;
}

function isPipelineRunning() {
  return _processingStreamId !== null || _batchRunId !== null;
}

async function runPipeline() {
  const isCamera = sourceType.value === 'CAMERA' || sourceType.value === 'IP_CAMERA';
  if (isCamera) {
    // Set uiRunning=true so the camera probe + subsequent histogram polling
    // are unblocked. Revert if probe fails.
    _setRunningUI(true);
    if (sourceType.value === 'CAMERA') {
      await loadCameraCapabilities();
      if (_cameraAvailable !== true) {
        setStatus('Camera unavailable', 'Connect a camera and press Start again');
        _setRunningUI(false);
        return;
      }
      loadNoiseProfileStatus();
    }
    return startProcessingStream();
  }
  // Batch mode for file/directory
  clearOutputs();
  progressFill.style.width = '0%';
  setStatus('Running...', '');
  const start = await fetchJson('/api/pipeline/run', { method: 'POST', body: JSON.stringify(buildPipelineConfig()) });
  _batchRunId = start.run_id;
  _setRunningUI(true);
  try {
    const result = await waitForResult(start.run_id);
    renderResults(result.stage_images);
    if (result.timing && result.timing.stages?.length) {
      const rows = result.timing.stages.map((t) => ({ name: t.stage, backend: t.backend, ms: t.compute_ms, transfer_ms: t.transfer_ms }));
      const tm = result.timing;
      renderStageProfile(rows, `total ${tm.total_ms.toFixed(1)} ms · xfer ${tm.total_transfer_ms.toFixed(1)} ms · upload ${tm.upload_count} / readback ${tm.readback_count}`);
    } else {
      renderStageProfile(null);
    }
    const upInfo = result.upscale ? `${result.upscale.method} ${result.upscale.scale_factor}x` : 'no upscale';
    let summary = `${result.source} | ${result.frame_count}fr | ${upInfo}`;
    if (result.pre_correction?.noise) {
      const n = result.pre_correction.noise;
      summary += ` | noise: ${n.defects_corrected}/${n.defects_found} px (${n.processing_time_sec.toFixed(3)}s)`;
    }
    resultSummary.textContent = summary;
    setStatus('Done', upInfo);
  } finally {
    _batchRunId = null;
    _setRunningUI(false);
    // After batch run finishes, if no corrected output is shown, fall back to placeholder.
    if (!imageCorrected?.src || imageCorrected.src === window.location.href) {
      setCorrectedPlaceholder();
    }
  }
}

// User-initiated stop: cancels any active stream and any in-flight batch run.
async function stopPipeline() {
  if (_processingStreamId) {
    await stopProcessingStream();
  }
  if (_batchRunId) {
    try {
      await fetchJson(`/api/pipeline/cancel?run_id=${_batchRunId}`, { method: 'POST' });
      setStatus('Cancelling...', _batchRunId);
    } catch (e) {
      setStatus('Cancel failed', e.message);
    }
  }
  _setRunningUI(false);
}

async function stopActiveServerStream() {
  try {
    const s = await fetchJson('/api/stream/stats');
    if (s.active && s.stream_id) {
      await fetchJson(`/api/stream/stop?stream_id=${s.stream_id}`, { method: 'POST' });
    }
  } catch {}
}

async function startProcessingStream() {
  if (_processingStreamId) {
    await stopProcessingStream();
  }
  await stopActiveServerStream();
  setStatus('Starting stream...', '');
  const config = buildPipelineConfig();
  // buildStreamConfig() always populates the full payload (incl. block_motion);
  // we only need to force enabled=true regardless of the checkbox.
  if (!config.stream) config.stream = buildStreamConfig();
  config.stream.enabled = true;
  try {
    const res = await fetchJson('/api/stream/start', { method: 'POST', body: JSON.stringify(config) });
    _processingStreamId = res.stream_id;
    setOriginalLive();
    imageCorrected.src = `/api/stream/mjpeg?stream_id=${_processingStreamId}`;
    capToNaturalSize(imageCorrected);
    setStatus('Processing', _processingStreamId);
    _fpsPollTimer = setInterval(pollFps, 2000);
    _setRunningUI(true);
  } catch (e) {
    setStatus('Stream error', e.message);
    _setRunningUI(false);
  }
}

async function stopProcessingStream() {
  if (!_processingStreamId) return;
  clearInterval(_fpsPollTimer);
  // Snapshot last visible frames BEFORE tearing down MJPEG, so the previews
  // freeze on the final received frame for post-stop diagnostics instead of
  // going blank.
  freezeLastFrame(imageOriginal, 'Camera idle — press Start');
  freezeLastFrame(imageCorrected, 'No correction — press Start');
  try {
    const res = await fetchJson(`/api/stream/stop?stream_id=${_processingStreamId}`, { method: 'POST' });
    setStatus('Stopped', `${res.stats.frame_number} frames, ${res.stats.actual_fps.toFixed(1)} fps`);
  } catch (e) {
    setStatus('Stop error', e.message);
  }
  _processingStreamId = null;
  _setRunningUI(false);
}

async function pollFps() {
  if (!_processingStreamId) return;
  try {
    const s = await fetchJson('/api/stream/stats');
    if (s.active) {
      let info = `${s.actual_fps.toFixed(1)} fps | #${s.frame_number}`;
      if (s.noise_active) {
        info += ` | noise: ${s.noise_defects_corrected} px`;
        if (s.dark_frame_applied) info += ' | DF';
      }
      $('processedFps').textContent = info;
      // Raw camera capture FPS on the Original frame — shows any processing-induced drop.
      const origFps = $('originalFps');
      if (origFps) {
        origFps.textContent = (typeof s.camera_fps === 'number' && s.camera_fps > 0)
          ? `${s.camera_fps.toFixed(1)} fps` : '-- fps';
      }
      // [SP_PO_01_10] Live per-stage profiling under the FPS badge.
      const st = s.stage_timings;
      if (st && Object.keys(st).length) {
        const rows = Object.entries(st).map(([name, t]) => ({ name, backend: t.backend, ms: t.ms, transfer_ms: t.transfer_ms || 0 }));
        const perFrame = rows.reduce((a, r) => a + r.ms, 0);
        renderStageProfile(rows, `per-frame compute ≈ ${perFrame.toFixed(1)} ms (cap ≈ ${perFrame > 0 ? (1000 / perFrame).toFixed(0) : '∞'} fps); actual fps is capture-bound`);
      }
      const noiseInfo = $('noiseProfileInfo');
      if (noiseInfo && s.noise_active) {
        let status = `Active — ${s.noise_defects_found} defects`;
        if (s.dark_frame_applied) status += ' + dark frame';
        noiseInfo.textContent = status;
      }
    }
  } catch {}
}

let _streamUpdateDebounce = null;
function pushStreamConfig() {
  if (!_processingStreamId) return;
  clearTimeout(_streamUpdateDebounce);
  _streamUpdateDebounce = setTimeout(async () => {
    try {
      const config = buildPipelineConfig();
      if (!config.stream) config.stream = { enabled: true };
      config.stream.enabled = true;
      await fetchJson('/api/stream/update', { method: 'POST', body: JSON.stringify(config) });
    } catch (e) {
      // Do NOT swallow silently: a rejected (e.g. 422) update means the live stream
      // keeps its previous config, so the UI change appears to do nothing. Surface it.
      console.warn('Stream config update rejected — stream kept previous config:', e?.message || e);
      setStatus('Config update rejected', e?.message || String(e));
    }
  }, 200);
}


// --- UI state — server is the single source of truth ---
//
// Bootstrap: GET /api/ui/state → apply to form
// On change/input: PATCH /api/ui/state with the single changed field
// Every 3s: GET — if revision changed since last apply (i.e., someone else
// wrote it), apply diff to form. No localStorage. Single client.

const _STATE_FIELDS = [
  'sourceType', 'cameraIndex', 'cameraResolution', 'streamUrl', 'maxFrames',
  'pipelineType', 'mode', 'gpuMode', 'motionMethod', 'motionThreshold', 'staticPixelThreshold', 'minOverlapRatio',
  'accumulationStrategy', 'noiseEstimation', 'subpixelFusion', 'scaleFactor', 'upscaleMethod',
  'shaderRuntime', 'upscaleModelPath', 'deblurMethod', 'fftEnhance', 'deblurModelPath',
  'wienerSnr', 'rlMaxIterations', 'rlAlpha', 'psfEstimation', 'psfKernelSize', 'psfSigma', 'psfRadius',
  'fftFilterMethod', 'fftBoostFactor', 'aiModelType', 'streamStrategy', 'streamAlpha',
  'streamWindow', 'streamTargetFps', 'exposureComp', 'aiStrength',
  'toneTarget', 'toneStrength', 'toneCompression', 'wbStrength', 'levelsStrength',
  'noiseWindowSize', 'noiseHotThreshold',
  'blockMotionBlockSize', 'blockMotionDownscale',
  'blockMotionDiffThreshold', 'blockMotionBlurSigma', 'blockMotionDilateBlocks',
  'emaAdaptiveMode', 'emaAdaptiveSensitivity', 'emaAdaptiveNoiseFloor', 'emaAdaptiveShotSlope',
];
const _STATE_CHECKBOXES = [
  'allowShaderFallback', 'preCorrectEnabled', 'preCorrectGamma',
  'preCorrectWB', 'preCorrectLevels', 'accumulationEnabled', 'upscaleEnabled',
  'fftFilterEnabled', 'aiCorrectionEnabled', 'streamEnabled',
  'noiseEnabled', 'noiseDarkFrame', 'noiseBanding', 'noiseFlatField',
  'blockMotionEnabled', 'emaAdaptiveEnabled',
  // Persisted Start/Stop intent — survives page reload.
  'uiRunning',
];
// Compatibility aliases for code that still references the old names
const _PERSISTED_IDS = _STATE_FIELDS;
const _PERSISTED_CHECKBOXES = _STATE_CHECKBOXES;

let _stateRevision = 0;
let _applyingRemote = false;

function _applyFields(fields) {
  _applyingRemote = true;
  try {
    _STATE_FIELDS.forEach((id) => {
      if (!(id in fields)) return;
      const el = $(id);
      if (!el) return;
      const newVal = String(fields[id] ?? '');
      if (el.tagName === 'SELECT') {
        // Match by the option .value PROPERTY, not a [value="…"] attribute selector:
        // bare <option>TEXT</option> options carry no value attribute (value derives
        // from text content), so an attribute selector never matches them and the
        // dropdown silently fails to restore on reload.
        if (!Array.from(el.options).some((o) => o.value === newVal)) return;
      }
      if (el.value !== newVal) {
        el.value = newVal;
        el.dispatchEvent(new Event('input', { bubbles: true }));
        el.dispatchEvent(new Event('change', { bubbles: true }));
      }
    });
    _STATE_CHECKBOXES.forEach((id) => {
      if (!(id in fields)) return;
      const el = $(id);
      if (!el) return;
      const newVal = Boolean(fields[id]);
      if (el.checked !== newVal) {
        el.checked = newVal;
        el.dispatchEvent(new Event('change', { bubbles: true }));
      }
    });
  } finally {
    _applyingRemote = false;
  }
}

// Debounced per-field PATCH — coalesces a burst of input events (slider
// drag, fast typing) into a single PATCH carrying the final value(s).
const _patchPending = {};
let _patchTimer = null;
function _patchField(id, value) {
  if (_applyingRemote) return;
  _patchPending[id] = value;
  clearTimeout(_patchTimer);
  _patchTimer = setTimeout(async () => {
    const body = { ..._patchPending };
    for (const k of Object.keys(_patchPending)) delete _patchPending[k];
    try {
      const r = await fetch('/api/ui/state', {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      });
      if (r.ok) {
        const data = await r.json();
        _stateRevision = data.revision;
      }
    } catch (_) { /* offline ok */ }
  }, 250);
}

async function initUIState() {
  try {
    const r = await fetch('/api/ui/state');
    if (!r.ok) return;
    const data = await r.json();
    _stateRevision = data.revision;
    if (data.fields && Object.keys(data.fields).length > 0) {
      _applyFields(data.fields);
    } else {
      // First run — seed server with current HTML defaults
      const fields = {};
      _STATE_FIELDS.forEach((id) => { const el = $(id); if (el) fields[id] = el.value; });
      _STATE_CHECKBOXES.forEach((id) => { const el = $(id); if (el) fields[id] = el.checked; });
      const r2 = await fetch('/api/ui/state', {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(fields),
      });
      if (r2.ok) { const d2 = await r2.json(); _stateRevision = d2.revision; }
    }
  } catch (_) { /* offline ok */ }
}

async function _pollUIState() {
  try {
    const r = await fetch('/api/ui/state');
    if (!r.ok) return;
    const data = await r.json();
    if (data.revision > _stateRevision) {
      _applyFields(data.fields || {});
      _stateRevision = data.revision;
    }
  } catch (_) { /* offline ok */ }
}

document.addEventListener('change', (e) => {
  pushStreamConfig();
  const el = e.target;
  if (!el || !el.id || _applyingRemote) return;
  if (_STATE_CHECKBOXES.includes(el.id)) _patchField(el.id, el.checked);
  else if (_STATE_FIELDS.includes(el.id)) _patchField(el.id, el.value);
});
document.addEventListener('input', (e) => {
  const el = e.target;
  if (!el || !el.id) return;
  if (_STATE_FIELDS.includes(el.id) || _STATE_CHECKBOXES.includes(el.id)) {
    pushStreamConfig();
    if (!_applyingRemote && _STATE_FIELDS.includes(el.id)) _patchField(el.id, el.value);
  }
});

// (Bootstrap is wired into the main loadSources() chain below.)

// --- Init ---

// --- DeBlur param visibility ---
if (deblurMethod) deblurMethod.addEventListener('change', updateDeblurVisibility);
if (psfEstimation) psfEstimation.addEventListener('change', updateDeblurVisibility);
updateDeblurVisibility();

// Keep psf kernel size on the valid odd grid in the input itself (snap the displayed
// value; also heals a stale even value loaded from server state). buildRestorationConfig
// coerces defensively regardless, but this keeps the UI honest.
function _normalizePsfKernelInput() {
  if (!psfKernelSize) return;
  const snapped = String(_oddKernelSize(psfKernelSize.value));
  if (snapped !== psfKernelSize.value) {
    psfKernelSize.value = snapped;
    if (!_applyingRemote) _patchField('psfKernelSize', snapped);
  }
}
if (psfKernelSize) psfKernelSize.addEventListener('change', _normalizePsfKernelInput);

// --- Range slider bindings ---
if (exposureComp) exposureComp.addEventListener('input', () => { if (exposureVal) exposureVal.textContent = exposureComp.value; });
// Pre-correction tone/WB/levels strength sliders → live numeric readout [C_PCR_03_01b]
[['toneTarget', 'toneTargetVal'], ['toneStrength', 'toneStrengthVal'],
 ['toneCompression', 'toneCompressionVal'], ['wbStrength', 'wbStrengthVal'],
 ['levelsStrength', 'levelsStrengthVal']].forEach(([id, outId]) => {
  const el = $(id), out = $(outId);
  if (el && out) el.addEventListener('input', () => { out.textContent = el.value; });
});
const noiseThresholdSlider = $('noiseHotThreshold');
const noiseThresholdVal = $('noiseThresholdVal');
if (noiseThresholdSlider) noiseThresholdSlider.addEventListener('input', () => { if (noiseThresholdVal) noiseThresholdVal.textContent = noiseThresholdSlider.value; });
if (aiStrength) aiStrength.addEventListener('input', () => { if (aiStrengthVal) aiStrengthVal.textContent = aiStrength.value; });
const streamAlphaSlider = $('streamAlpha');
const streamAlphaVal = $('streamAlphaVal');
if (streamAlphaSlider) streamAlphaSlider.addEventListener('input', () => { if (streamAlphaVal) streamAlphaVal.textContent = streamAlphaSlider.value; });

// --- Pipeline type toggle ---
const flexibleUpscaleMethods = ['BICUBIC', ...neuralMethods, ...shaderMethods];

function updatePipelineTypeUI() {
  const isLegacy = pipelineType?.value === 'mode';
  const modeLabel = $('modeLabel');
  if (modeLabel) modeLabel.style.display = isLegacy ? '' : 'none';
  document.querySelectorAll('.stage-panel').forEach((p) => {
    p.style.display = isLegacy ? 'none' : '';
  });
  if (!isLegacy) {
    filterSelect(upscaleMethod, flexibleUpscaleMethods, 'BICUBIC');
  }
}
if (pipelineType) pipelineType.addEventListener('change', updatePipelineTypeUI);

// [SP_TAC_01_04] Adaptive-threshold group is EMA-only — hide for rolling strategies.
function updateStreamStrategyUI() {
  const opts = $('emaAdaptiveOpts');
  if (opts) opts.style.display = ($('streamStrategy')?.value === 'EMA') ? '' : 'none';
}
$('streamStrategy')?.addEventListener('change', updateStreamStrategyUI);

// --- Stream controls ---
let _activeStreamId = null;
let _streamPollTimer = null;

async function startStream() {
  try {
    const config = buildPipelineConfig();
    if (!config.stream) config.stream = buildStreamConfig();
    config.stream.enabled = true;
    const res = await fetchJson('/api/stream/start', { method: 'POST', body: JSON.stringify(config) });
    _activeStreamId = res.stream_id;
    $('streamStartBtn').disabled = true;
    $('streamStopBtn').disabled = false;
    $('streamPreview').style.display = '';
    setStatus('Streaming', res.stream_id);
    _streamPollTimer = setInterval(pollStreamFrame, 200);
  } catch (e) {
    setStatus('Stream error', e.message);
  }
}

async function stopStream() {
  if (!_activeStreamId) return;
  clearInterval(_streamPollTimer);
  try {
    const res = await fetchJson('/api/stream/stop', { method: 'POST', body: JSON.stringify({ stream_id: _activeStreamId }) });
    setStatus('Stream stopped', `${res.stats.frame_number} frames, ${res.stats.actual_fps.toFixed(1)} fps`);
  } catch (e) {
    setStatus('Stop error', e.message);
  }
  _activeStreamId = null;
  $('streamStartBtn').disabled = false;
  $('streamStopBtn').disabled = true;
  $('streamPreview').style.display = 'none';
}

function pollStreamFrame() {
  if (!_activeStreamId) return;
  const img = $('streamFrame');
  if (img) img.src = `/api/stream/frame?stream_id=${_activeStreamId}&_t=${Date.now()}`;
}

$('streamStartBtn')?.addEventListener('click', startStream);
$('streamStopBtn')?.addEventListener('click', stopStream);

streamUrl.addEventListener('focus', unmaskStreamInput);
streamUrl.addEventListener('blur', maskStreamInput);
mode.addEventListener('change', updateModeConstraints);
upscaleMethod.addEventListener('change', updateModeConstraints);
accumulationStrategy.addEventListener('change', updateModeConstraints);

loadSources().then(async () => {
  await initUIState();
  setInterval(_pollUIState, 3000);
  updateSourceFields();
  updateModeConstraints();
  updatePipelineTypeUI();
  updateStreamStrategyUI();
  // Histogram polling timer is always set up; the per-tick gate checks
  // both isUiRunning() and isCameraReady(), so a stopped session emits zero
  // GETs until Start is pressed.
  _startHistogramPolling();
  setOriginalPlaceholder();
  setCorrectedPlaceholder();

  // Reconnect to an already-running server-side stream, if any. The stream
  // surviving page reload is authoritative: if it exists, restore running UI.
  try {
    const s = await fetchJson('/api/stream/stats');
    if (s.active && s.stream_id) {
      _processingStreamId = s.stream_id;
      if (sourceType.value === 'CAMERA') await loadCameraCapabilities();
      setOriginalLive();
      imageCorrected.src = `/api/stream/mjpeg?stream_id=${s.stream_id}`;
      capToNaturalSize(imageCorrected);
      setStatus('Processing', `${s.actual_fps.toFixed(1)} fps`);
      _fpsPollTimer = setInterval(pollFps, 2000);
      _setRunningUI(true);  // syncs uiRunning checkbox via _patchField
      return;
    }
  } catch {}

  // No active server stream. If the user's last persisted intent was
  // "running" but the server lost the stream (e.g., browser closed) — reset
  // to idle. Otherwise stay in whichever state was persisted (typically Stop).
  if (isUiRunning()) {
    _setRunningUI(false);  // clears stale "running" flag in server state
  }
  setStatus('Ready', '');
}).catch((e) => setStatus('Init failed', e.message));

// Toolbar Start/Stop click — single button toggles based on current state.
$('runButton')?.addEventListener('click', () => {
  if (isPipelineRunning()) {
    stopPipeline().catch((e) => setStatus('Failed', e.message));
  } else {
    runPipeline().catch((e) => setStatus('Failed', e.message));
  }
});

// --- Histogram rendering ---

function _drawHistogram(canvasId, data, hue) {
  const canvas = $(canvasId);
  if (!canvas || !data || !data.length) return;
  const dpr = window.devicePixelRatio || 1;
  const rect = canvas.getBoundingClientRect();
  canvas.width = rect.width * dpr;
  canvas.height = rect.height * dpr;
  const ctx = canvas.getContext('2d');
  ctx.scale(dpr, dpr);
  const w = rect.width;
  const h = rect.height;
  ctx.clearRect(0, 0, w, h);

  const pad = { top: 4, bottom: 14, left: 2, right: 2 };
  const pw = w - pad.left - pad.right;
  const ph = h - pad.top - pad.bottom;

  const rawMax = Math.max(...data);
  if (rawMax === 0) return;
  const sorted = [...data].sort((a, b) => a - b);
  const p98 = sorted[Math.floor(sorted.length * 0.98)] || rawMax;
  const max = Math.max(p98, 1);

  // Percentiles
  const total = data.reduce((a, b) => a + b, 0);
  let cum = 0;
  let p5 = 0, p50 = 0, p95 = 0;
  for (let i = 0; i < data.length; i++) {
    cum += data[i];
    const pct = cum / total;
    if (!p5 && pct >= 0.05) p5 = i;
    if (!p50 && pct >= 0.50) p50 = i;
    if (!p95 && pct >= 0.95) { p95 = i; break; }
  }

  // Grid lines
  ctx.strokeStyle = 'rgba(255,255,255,0.06)';
  ctx.lineWidth = 0.5;
  for (let y = 0; y < 4; y++) {
    const gy = pad.top + ph * (y / 4);
    ctx.beginPath(); ctx.moveTo(pad.left, gy); ctx.lineTo(pad.left + pw, gy); ctx.stroke();
  }

  // Bars with gradient
  const grad = ctx.createLinearGradient(0, pad.top, 0, pad.top + ph);
  grad.addColorStop(0, `hsla(${hue}, 80%, 70%, 0.95)`);
  grad.addColorStop(1, `hsla(${hue}, 60%, 40%, 0.7)`);

  const binW = pw / data.length;
  for (let i = 0; i < data.length; i++) {
    const clipped = data[i] > max;
    const barH = Math.min(data[i] / max, 1.0) * ph;
    if (barH < 0.5) continue;
    ctx.fillStyle = clipped ? `hsla(${hue}, 90%, 75%, 0.95)` : grad;
    ctx.fillRect(pad.left + i * binW, pad.top + ph - barH, Math.max(binW, 0.5), barH);
  }

  // Percentile lines
  function drawPLine(val, color, label) {
    const x = pad.left + (val / 255) * pw;
    ctx.strokeStyle = color;
    ctx.lineWidth = 1.5;
    ctx.setLineDash([3, 2]);
    ctx.beginPath(); ctx.moveTo(x, pad.top); ctx.lineTo(x, pad.top + ph); ctx.stroke();
    ctx.setLineDash([]);
    ctx.fillStyle = color;
    ctx.font = '9px system-ui';
    ctx.fillText(label, Math.min(x + 2, w - 28), pad.top + 10);
  }
  drawPLine(p5, '#5599ff', `p5=${p5}`);
  drawPLine(p50, '#44dd66', `p50=${p50}`);
  drawPLine(p95, '#ff5566', `p95=${p95}`);

  // Axis labels
  ctx.fillStyle = 'rgba(255,255,255,0.3)';
  ctx.font = '8px system-ui';
  ctx.fillText('0', pad.left, h - 2);
  ctx.fillText('128', pad.left + pw / 2 - 8, h - 2);
  ctx.fillText('255', pad.left + pw - 16, h - 2);
}

let _histInterval = null;
let _correctedHistograms = null;

function _startHistogramPolling() {
  if (_histInterval) clearInterval(_histInterval);
  _histInterval = setInterval(async () => {
    // Poll camera histograms only when the user has the pipeline started AND
    // the camera is confirmed available. Stop click → uiRunning=false → ticks
    // become no-ops. Reload while stopped → ticks also no-op until Start.
    if (isUiRunning() && isCameraReady()) {
      const idx = Number(cameraIndex.value || 0);
      try {
        const h = await fetchJson(`/api/camera/histograms?camera_index=${idx}`);
        if (h.brightness) _drawHistogram('histBrightnessOrig', h.brightness, 0);
        if (h.saturation) _drawHistogram('histSaturationOrig', h.saturation, 280);
      } catch { /* ignore */ }
    }
    // While processing, derive the corrected histogram from the live MJPEG
    // frame rendered in the right-side <img>. Same-origin canvas read is safe.
    if (_processingStreamId && imageCorrected?.naturalWidth) {
      const h = _computeHistogramFromImage(imageCorrected);
      if (h) _correctedHistograms = h;
    }
    if (_correctedHistograms) {
      if (_correctedHistograms.brightness) _drawHistogram('histBrightnessCorrected', _correctedHistograms.brightness, 140);
      if (_correctedHistograms.saturation) _drawHistogram('histSaturationCorrected', _correctedHistograms.saturation, 200);
    }
  }, 600);
}

function setCorrectedHistograms(brightness, saturation) {
  _correctedHistograms = { brightness, saturation };
}
