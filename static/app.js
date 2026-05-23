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

const imagePreCorrected = $('imagePreCorrected');
const imageFftFiltered = $('imageFftFiltered');
const imageAiCorrected = $('imageAiCorrected');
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
  [imageOriginal, imagePreCorrected, imageAccumulated, imageRestored, imageUpscaled, imageFftFiltered, imageAiCorrected].forEach((img) => {
    if (img) { img.removeAttribute('src'); img.closest('figure').style.display = ''; }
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

// --- Live preview (MJPEG stream) ---

function startLivePreview() {
  stopLivePreview();
  if (sourceType.value !== 'CAMERA') return;
  const idx = Number(cameraIndex.value || 0);
  livePreview.src = `/api/camera/mjpeg?camera_index=${idx}&fps=10`;
}

function stopLivePreview() {
  livePreview.removeAttribute('src');
}

sourceType.addEventListener('change', () => {
  updateSourceFields();
  if (sourceType.value === 'CAMERA') {
    startLivePreview();
    loadCameraCapabilities();
  } else {
    stopLivePreview();
    loadCameraCapabilities();
  }
});

// --- Camera settings ---

let _cameraControls = [];
let _applyDebounce = null;
let _syncInterval = null;
let _syncPaused = false;
let _autoTuneToggling = false;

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
    _stopControlSync();
    return;
  }
  const idx = Number(cameraIndex.value || 0);
  try {
    const caps = await fetchJson(`/api/camera/capabilities?camera_index=${idx}`);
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
        _syncPaused = true;
        clearTimeout(_applyDebounce);
        _applyDebounce = setTimeout(() => {
          applySingleSetting(ctrl.name, Number(range.value));
          _syncPaused = false;
        }, 150);
      });
      row.append(lbl, range, val);
      container.appendChild(row);
      resetSettings[ctrl.name] = ctrl.default_value;
    });
    // Auto-reset to defaults on camera connect
    try {
      await fetchJson('/api/camera/configure', {
        method: 'POST',
        body: JSON.stringify({ camera_index: idx, settings: resetSettings }),
      });
      appendLog('Camera reset to defaults on connect');
    } catch (e2) {
      appendLog(`Auto-reset warning: ${e2.message}`);
    }
    _startControlSync(idx);
  } catch (e) {
    container.innerHTML = `<span class="muted">Failed: ${escapeHtml(e.message)}</span>`;
    _cameraControls = [];
    _stopControlSync();
  }
}

function _stopControlSync() {
  if (_syncInterval) { clearInterval(_syncInterval); _syncInterval = null; }
}

function _updateSlidersFromControls(controls) {
  controls.forEach((ctrl) => {
    const slider = $('cameraControls')?.querySelector(`input[data-control-name="${ctrl.name}"]`);
    if (!slider || document.activeElement === slider) return;
    const val = ctrl.current_value ?? ctrl.value;
    if (Number(slider.value) !== val) {
      slider.value = val;
      slider.nextElementSibling.textContent = val;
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
  const SYNC_MS = 500;
  _syncInterval = setInterval(async () => {
    if (_syncPaused || sourceType.value !== 'CAMERA') { _stopControlSync(); return; }
    try {
      const caps = await fetchJson(`/api/camera/capabilities?camera_index=${cameraIdx}`);
      if (caps.controls) _updateSlidersFromControls(caps.controls);
      if (!_autoTuneToggling && ($('autoTuneBrightnessCheckbox')?.checked || $('autoTuneSaturationCheckbox')?.checked)) {
        const r = await _pollAutoTuneState(cameraIdx);
        if (r && !_autoTuneToggling) {
          if (r.brightness !== undefined) $('autoTuneBrightnessCheckbox').checked = r.brightness;
          if (r.saturation !== undefined) $('autoTuneSaturationCheckbox').checked = r.saturation;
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
    appendLog('Camera reset to defaults');
  } catch (e) {
    setStatus('Camera error', e.message);
  }
});

async function _toggleAutoTune(field, on) {
  const idx = Number(cameraIndex.value || 0);
  _autoTuneToggling = true;
  try {
    const result = await fetchJson('/api/camera/auto-tune', {
      method: 'POST',
      body: JSON.stringify({ camera_index: idx, [field]: on }),
    });
    if (result.brightness !== undefined) $('autoTuneBrightnessCheckbox').checked = result.brightness;
    if (result.saturation !== undefined) $('autoTuneSaturationCheckbox').checked = result.saturation;
    appendLog(`Auto ${field} ${on ? 'enabled' : 'disabled'}`);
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
    appendLog('Auto brightness disabled (manual override)');
  }
  if (saturationControls.includes(name) && $('autoTuneSaturationCheckbox')?.checked) {
    $('autoTuneSaturationCheckbox').checked = false;
    _autoTuneToggling = true;
    fetchJson('/api/camera/auto-tune', {
      method: 'POST',
      body: JSON.stringify({ camera_index: idx, saturation: false }),
    }).catch(() => {}).finally(() => { _autoTuneToggling = false; });
    appendLog('Auto saturation disabled (manual override)');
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
    appendLog(`Resolution set to ${w}×${h}`);
  } catch (e) {
    setStatus('Resolution error', e.message);
  }
});

cameraIndex.addEventListener('change', () => {
  startLivePreview();
  loadCameraCapabilities();
  loadNoiseProfileStatus();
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
    appendLog(`Dark frame calibration: ${r.hot_pixels_found} hot pixels found`);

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
    appendLog(`Dark calibration error: ${e.message}`);
  }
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
  const config = { enabled: true, adaptive: ($('autoTuneBrightnessCheckbox')?.checked || $('autoTuneSaturationCheckbox')?.checked) || false };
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
    white_balance: $('preCorrectWB')?.checked ?? true,
    auto_levels: $('preCorrectLevels')?.checked ?? false,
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

function buildStreamConfig() {
  const explicit = $('streamEnabled')?.checked;
  if (!explicit && !_processingStreamId) return null;
  return {
    enabled: true,
    accumulation_strategy: $('streamStrategy')?.value || 'EMA',
    ema_alpha: Number($('streamAlpha')?.value || 0.1),
    accumulation_window: Number($('streamWindow')?.value || 6),
    target_fps: Number($('streamTargetFps')?.value || 15),
  };
}

function buildFlexibleConfig() {
  const method = upscaleMethod.value;
  const isMFSR = method === 'MFSR';
  const motionOn = $('motionEnabled')?.checked ?? true;
  const accumOn = $('accumulationEnabled')?.checked ?? true;
  const upscaleOn = $('upscaleEnabled')?.checked ?? true;
  const noiseOn = $('noiseEnabled')?.checked || false;
  const stages = {
    camera_config: sourceType.value === 'CAMERA',
    pre_correction: $('preCorrectEnabled')?.checked || noiseOn,
    motion_analysis: motionOn,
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
  return config;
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

function renderStageImages(stageImages) {
  const stageMap = {
    imageOriginal: 'original',
    imagePreCorrected: 'pre_corrected',
    imageAccumulated: 'accumulated',
    imageRestored: 'restored',
    imageUpscaled: 'upscaled',
    imageFftFiltered: 'fft_filtered',
    imageAiCorrected: 'ai_corrected',
  };
  Object.entries(stageMap).forEach(([imgId, key]) => {
    const img = $(imgId);
    if (!img) return;
    const url = stageImages[key];
    if (url) {
      img.src = url;
      img.closest('figure').style.display = '';
      if (key === 'pre_corrected' || (key === 'original' && !stageImages.pre_corrected)) {
        img.onload = () => {
          const h = _computeHistogramFromImage(img);
          if (h) setCorrectedHistograms(h.brightness, h.saturation);
        };
      }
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

let _processingStreamId = null;
let _fpsPollTimer = null;

async function runPipeline() {
  const isCamera = sourceType.value === 'CAMERA' || sourceType.value === 'IP_CAMERA';
  if (isCamera) {
    return startProcessingStream();
  }
  // Batch mode for file/directory
  clearOutputs();
  eventLog.textContent = '';
  progressFill.style.width = '0%';
  setStatus('Running...', '');
  const start = await fetchJson('/api/pipeline/run', { method: 'POST', body: JSON.stringify(buildPipelineConfig()) });
  const result = await waitForResult(start.run_id);
  renderMetrics(result.metrics);
  renderStageImages(result.stage_images);
  const upInfo = result.upscale ? `${result.upscale.method} ${result.upscale.scale_factor}x` : 'no upscale';
  let summary = `${result.source} | ${result.frame_count}fr | ${upInfo}`;
  if (result.pre_correction?.noise) {
    const n = result.pre_correction.noise;
    summary += ` | noise: ${n.defects_corrected}/${n.defects_found} px (${n.processing_time_sec.toFixed(3)}s)`;
  }
  resultSummary.textContent = summary;
  setStatus('Done', upInfo);
  const resultsPanel = document.querySelector('.results-panel');
  if (resultsPanel) {
    resultsPanel.scrollIntoView({ behavior: 'smooth', block: 'start' });
    resultsPanel.classList.add('flash');
    setTimeout(() => resultsPanel.classList.remove('flash'), 1500);
  }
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
  stopLivePreview();
  setStatus('Starting stream...', '');
  const config = buildPipelineConfig();
  if (!config.stream) config.stream = { enabled: true };
  config.stream.enabled = true;
  try {
    const res = await fetchJson('/api/stream/start', { method: 'POST', body: JSON.stringify(config) });
    _processingStreamId = res.stream_id;
    $('processedVideoContainer').style.display = '';
    $('stageGrid').style.display = 'none';
    $('processedVideo').src = `/api/stream/mjpeg?stream_id=${_processingStreamId}`;
    $('runButton').textContent = 'Stop';
    setStatus('Processing', _processingStreamId);
    _fpsPollTimer = setInterval(pollFps, 2000);
  } catch (e) {
    setStatus('Stream error', e.message);
    startLivePreview();
  }
}

async function stopProcessingStream() {
  if (!_processingStreamId) return;
  clearInterval(_fpsPollTimer);
  $('processedVideo').removeAttribute('src');
  try {
    const res = await fetchJson(`/api/stream/stop?stream_id=${_processingStreamId}`, { method: 'POST' });
    setStatus('Stopped', `${res.stats.frame_number} frames, ${res.stats.actual_fps.toFixed(1)} fps`);
  } catch (e) {
    setStatus('Stop error', e.message);
  }
  _processingStreamId = null;
  $('processedVideoContainer').style.display = 'none';
  $('stageGrid').style.display = '';
  $('runButton').textContent = 'Run Pipeline';
  setTimeout(startLivePreview, 500);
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
      // Update noise info panel
      const noiseInfo = $('noiseProfileInfo');
      if (noiseInfo && s.noise_active) {
        let status = `Active — ${s.noise_defects_found} defects`;
        if (s.dark_frame_applied) status += ' + dark frame';
        noiseInfo.textContent = status;
      }
    }
  } catch {}
}

$('stopProcessingBtn')?.addEventListener('click', () => stopProcessingStream());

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
      appendLog(`Stream update: ${e.message}`);
    }
  }, 200);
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

// --- UI state — server is the single source of truth ---
//
// Bootstrap: GET /api/ui/state → apply to form
// On change/input: PATCH /api/ui/state with the single changed field
// Every 3s: GET — if revision changed since last apply (i.e., someone else
// wrote it), apply diff to form. No localStorage. Single client.

const _STATE_FIELDS = [
  'sourceType', 'cameraIndex', 'cameraResolution', 'streamUrl', 'maxFrames', 'fpsLimit', 'timeoutSec',
  'pipelineType', 'mode', 'motionMethod', 'motionThreshold', 'staticPixelThreshold', 'minOverlapRatio',
  'accumulationStrategy', 'noiseEstimation', 'subpixelFusion', 'scaleFactor', 'upscaleMethod',
  'shaderRuntime', 'upscaleModelPath', 'deblurMethod', 'fftEnhance', 'deblurModelPath',
  'fftFilterMethod', 'fftBoostFactor', 'aiModelType', 'streamStrategy', 'streamAlpha',
  'streamWindow', 'streamTargetFps', 'exposureComp', 'aiStrength',
  'noiseWindowSize', 'noiseHotThreshold',
];
const _STATE_CHECKBOXES = [
  'allowShaderFallback', 'preCorrectEnabled', 'preCorrectGamma',
  'preCorrectWB', 'preCorrectLevels', 'motionEnabled', 'accumulationEnabled', 'upscaleEnabled',
  'fftFilterEnabled', 'aiCorrectionEnabled', 'streamEnabled',
  'noiseEnabled', 'noiseDarkFrame', 'noiseBanding', 'noiseFlatField',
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
        const opt = el.querySelector(`option[value="${CSS.escape(newVal)}"]`);
        if (!opt) return;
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

// --- Range slider bindings ---
if (exposureComp) exposureComp.addEventListener('input', () => { if (exposureVal) exposureVal.textContent = exposureComp.value; });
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

// --- Stream controls ---
let _activeStreamId = null;
let _streamPollTimer = null;

async function startStream() {
  try {
    const config = buildPipelineConfig();
    if (!config.stream) config.stream = buildStreamConfig() || { enabled: true };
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
$('testSourceButton').addEventListener('click', () => testSource().catch((e) => setStatus('Error', e.message)));
$('runButton').addEventListener('click', () => {
  if (_processingStreamId) {
    stopProcessingStream().catch((e) => setStatus('Failed', e.message));
  } else {
    runPipeline().catch((e) => setStatus('Failed', e.message));
  }
});
$('compareButton').addEventListener('click', () => compareModes().catch((e) => setStatus('Failed', e.message)));

loadSources().then(async () => {
  await initUIState();
  setInterval(_pollUIState, 3000);
  updateSourceFields();
  updateModeConstraints();
  updatePipelineTypeUI();
  // Reconnect to active stream if server has one running
  try {
    const s = await fetchJson('/api/stream/stats');
    if (s.active && s.stream_id) {
      _processingStreamId = s.stream_id;
      $('processedVideoContainer').style.display = '';
      $('stageGrid').style.display = 'none';
      $('processedVideo').src = `/api/stream/mjpeg?stream_id=${s.stream_id}`;
      $('runButton').textContent = 'Stop';
      setStatus('Processing', `${s.actual_fps.toFixed(1)} fps`);
      _fpsPollTimer = setInterval(pollFps, 2000);
      if (sourceType.value === 'CAMERA') loadCameraCapabilities();
      _startHistogramPolling();
      return;
    }
  } catch {}
  setStatus('Ready', '');
  if (sourceType.value === 'CAMERA') {
    loadCameraCapabilities().then(() => startLivePreview());
    loadNoiseProfileStatus();
  }
  _startHistogramPolling();
}).catch((e) => setStatus('Init failed', e.message));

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
    if (sourceType.value !== 'CAMERA') return;
    const idx = Number(cameraIndex.value || 0);
    try {
      const h = await fetchJson(`/api/camera/histograms?camera_index=${idx}`);
      if (h.brightness) _drawHistogram('histBrightnessOrig', h.brightness, 0);
      if (h.saturation) _drawHistogram('histSaturationOrig', h.saturation, 280);
    } catch { /* ignore */ }
    if (_correctedHistograms) {
      if (_correctedHistograms.brightness) _drawHistogram('histBrightnessCorrected', _correctedHistograms.brightness, 140);
      if (_correctedHistograms.saturation) _drawHistogram('histSaturationCorrected', _correctedHistograms.saturation, 200);
    }
  }, 600);
}

function setCorrectedHistograms(brightness, saturation) {
  _correctedHistograms = { brightness, saturation };
}
