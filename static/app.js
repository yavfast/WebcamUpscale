const sourceType = document.getElementById('sourceType');
const cameraIndex = document.getElementById('cameraIndex');
const filePath = document.getElementById('filePath');
const directoryPath = document.getElementById('directoryPath');
const streamUrl = document.getElementById('streamUrl');
const maxFrames = document.getElementById('maxFrames');
const fpsLimit = document.getElementById('fpsLimit');
const timeoutSec = document.getElementById('timeoutSec');
const mode = document.getElementById('mode');
const motionMethod = document.getElementById('motionMethod');
const motionThreshold = document.getElementById('motionThreshold');
const staticPixelThreshold = document.getElementById('staticPixelThreshold');
const minOverlapRatio = document.getElementById('minOverlapRatio');
const accumulationStrategy = document.getElementById('accumulationStrategy');
const noiseEstimation = document.getElementById('noiseEstimation');
const scaleFactor = document.getElementById('scaleFactor');
const upscaleMethod = document.getElementById('upscaleMethod');
const shaderRuntime = document.getElementById('shaderRuntime');
const allowShaderFallback = document.getElementById('allowShaderFallback');
const upscaleModelPath = document.getElementById('upscaleModelPath');
const deblurMethod = document.getElementById('deblurMethod');
const fftEnhance = document.getElementById('fftEnhance');
const deblurModelPath = document.getElementById('deblurModelPath');
const statusText = document.getElementById('statusText');
const statusDetail = document.getElementById('statusDetail');
const progressFill = document.getElementById('progressFill');
const eventLog = document.getElementById('eventLog');
const metricsBody = document.getElementById('metricsBody');
const compareResults = document.getElementById('compareResults');
const resultSummary = document.getElementById('resultSummary');
const imageOriginal = document.getElementById('imageOriginal');
const imageAccumulated = document.getElementById('imageAccumulated');
const imageRestored = document.getElementById('imageRestored');
const imageUpscaled = document.getElementById('imageUpscaled');

const stageOrder = ['CONFIGURING_CAMERA', 'CAPTURING', 'ANALYZING_MOTION', 'ACCUMULATING', 'RESTORING', 'UPSCALING', 'EVALUATING', 'COMPLETED'];
const singleFrameModes = ['BASELINE', 'SHADER_ONLY', 'NEURAL_ONLY'];
const restorationModes = ['DEBLUR_UPSCALE', 'FFT_UPSCALE', 'FULL_RESTORE'];
const shaderMethods = ['FSR_COMPAT', 'FSRCNNX_COMPAT', 'VSR_COMPAT'];

let _rawStreamUrl = '';

function escapeHtml(text) {
  const el = document.createElement('span');
  el.textContent = String(text);
  return el.innerHTML;
}

function setSelectOptions(select, values) {
  const previous = select.value;
  select.innerHTML = values.map((entry) => {
    const safe = escapeHtml(entry);
    return `<option value="${safe}">${safe}</option>`;
  }).join('');
  if (values.includes(previous)) {
    select.value = previous;
  }
}

function setStatus(title, detail) {
  statusText.textContent = title;
  statusDetail.textContent = detail;
}

function appendLog(message) {
  eventLog.textContent = `${message}\n${eventLog.textContent}`.trim();
}

function clearOutputs() {
  metricsBody.innerHTML = '';
  compareResults.innerHTML = '';
  [imageOriginal, imageAccumulated, imageRestored, imageUpscaled].forEach((img) => {
    img.removeAttribute('src');
  });
}

function updateSourceFields() {
  document.querySelectorAll('.source-field').forEach((node) => {
    node.classList.toggle('active', node.dataset.source === sourceType.value);
  });
}

function maskStreamInput() {
  if (!streamUrl.value) return;
  if (!_rawStreamUrl) _rawStreamUrl = streamUrl.value;
  streamUrl.value = streamUrl.value.replace(/:(.*?)@/, ':***@');
}

function unmaskStreamInput() {
  if (_rawStreamUrl) {
    streamUrl.value = _rawStreamUrl;
  }
}

function selectedValue(select) {
  return select.value || null;
}

function buildSourceConfig() {
  const base = {
    type: sourceType.value,
    max_frames: Number(maxFrames.value || 8),
    connection_timeout_sec: Number(timeoutSec.value || 10),
  };

  if (fpsLimit.value) {
    base.fps_limit = Number(fpsLimit.value);
  }

  if (sourceType.value === 'CAMERA') {
    base.camera_index = Number(cameraIndex.value || 0);
  }
  if (sourceType.value === 'IP_CAMERA') {
    base.stream_url = _rawStreamUrl || streamUrl.value;
  }
  if (sourceType.value === 'FILE') {
    base.file_path = selectedValue(filePath);
  }
  if (sourceType.value === 'DIRECTORY') {
    base.directory_path = selectedValue(directoryPath);
  }
  return base;
}

function buildRestorationConfig() {
  const hasRestoration = deblurMethod.value !== 'NONE' || fftEnhance.value !== 'NONE';
  if (!hasRestoration) {
    return null;
  }
  return {
    enabled: true,
    deblur_method: deblurMethod.value,
    fft_enhance: fftEnhance.value,
    psf_estimation: deblurMethod.value === 'WIENER' || deblurMethod.value === 'RICHARDSON_LUCY' ? 'GAUSSIAN' : 'NONE',
    psf_kernel_size: 15,
    psf_sigma: 2.0,
    psf_radius: 5.0,
    wiener_snr: 30.0,
    rl_iterations: 20,
    deblur_model_path: selectedValue(deblurModelPath),
    high_boost_factor: 1.5,
    homomorphic_gamma_l: 0.5,
    homomorphic_gamma_h: 2.0,
    bandpass_low_cutoff: 0.05,
    bandpass_high_cutoff: 0.8,
    device: 'CPU',
  };
}

function buildUpscaleConfig(methodOverride = null) {
  const method = methodOverride || upscaleMethod.value;
  const config = {
    method,
    scale_factor: Number(scaleFactor.value || 4),
    device: 'CPU',
  };
  if (['REAL_ESRGAN', 'SWINIR', 'HAT'].includes(method)) {
    config.model_path = selectedValue(upscaleModelPath);
  }
  if (shaderMethods.includes(method)) {
    config.shader_runtime = shaderRuntime.value;
    config.allow_shader_fallback = allowShaderFallback.checked;
  }
  return config;
}

function buildPipelineConfig(modeOverride = null, upscaleMethodOverride = null) {
  const pipelineMode = modeOverride || mode.value;
  const config = {
    mode: pipelineMode,
    source: buildSourceConfig(),
    motion_threshold: Number(motionThreshold.value || 0.02),
    motion_method: motionMethod.value,
    min_overlap_ratio: Number(minOverlapRatio.value || 0.5),
    static_pixel_threshold: Number(staticPixelThreshold.value || 0.05),
    upscale: buildUpscaleConfig(upscaleMethodOverride),
  };

  if (!singleFrameModes.includes(pipelineMode)) {
    config.accumulation = {
      strategy: accumulationStrategy.value,
      frame_count: Number(maxFrames.value || 8),
      noise_estimation: noiseEstimation.value,
    };
  }

  const restoration = buildRestorationConfig();
  if (restoration && restorationModes.includes(pipelineMode)) {
    config.restoration = restoration;
  }

  return config;
}

function selectedShaderMethod() {
  return shaderMethods.includes(upscaleMethod.value) ? upscaleMethod.value : 'FSR_COMPAT';
}

async function fetchJson(url, options = {}) {
  const response = await fetch(url, {
    headers: { 'Content-Type': 'application/json' },
    ...options,
  });
  const payload = await response.json();
  if (!response.ok) {
    throw new Error(payload.message || payload.detail || 'Request failed');
  }
  return payload;
}

function renderMetrics(metrics) {
  metricsBody.innerHTML = Object.entries(metrics)
    .map(([key, value]) => `<tr><td>${key.toUpperCase()}</td><td>${value == null ? '—' : Number(value).toFixed(4)}</td></tr>`)
    .join('');
}

function renderStageImages(stageImages) {
  imageOriginal.src = stageImages.original || '';
  imageAccumulated.src = stageImages.accumulated || '';
  imageRestored.src = stageImages.restored || '';
  imageUpscaled.src = stageImages.upscaled || '';
}

function renderCompare(report) {
  compareResults.innerHTML = '';
  report.entries.forEach((entry) => {
    const card = document.createElement('article');
    card.className = 'compare-card';
    const title = document.createElement('strong');
    title.textContent = entry.mode;
    const timePara = document.createElement('p');
    timePara.textContent = `Time: ${Number(entry.processing_time_sec).toFixed(2)}s`;
    const metricsPara = document.createElement('p');
    metricsPara.textContent = `Primary metrics: PSNR ${entry.metrics.psnr ?? '—'}, SSIM ${entry.metrics.ssim ?? '—'}`;
    const img = document.createElement('img');
    img.src = entry.image_url;
    img.alt = entry.mode;
    card.append(title, timePara, metricsPara, img);
    compareResults.appendChild(card);
  });
}

function updateProgress(stage) {
  const index = stageOrder.indexOf(stage);
  const progress = index === -1 ? 8 : index + 1;
  progressFill.style.width = `${Math.min(100, (progress / stageOrder.length) * 100)}%`;
}

async function loadSources() {
  const [sources, models] = await Promise.all([
    fetchJson('/api/sources'),
    fetchJson('/api/models'),
  ]);

  cameraIndex.innerHTML = sources.cameras
    .map((camera) => `<option value="${camera.index}">${camera.label}${camera.available ? '' : ' (unavailable)'}</option>`)
    .join('');

  filePath.innerHTML = sources.files.map((entry) => `<option value="${entry}">${entry}</option>`).join('');
  directoryPath.innerHTML = sources.directories.map((entry) => `<option value="${entry}">${entry}</option>`).join('');

  const modelOptions = ['<option value="">None</option>']
    .concat(models.models.map((entry) => `<option value="${entry}">${entry}</option>`));
  upscaleModelPath.innerHTML = modelOptions.join('');
  deblurModelPath.innerHTML = modelOptions.join('');

  if (Array.isArray(models.upscale_methods)) {
    setSelectOptions(upscaleMethod, models.upscale_methods);
  }
  if (Array.isArray(models.pipeline_modes)) {
    setSelectOptions(mode, models.pipeline_modes);
  }
  if (Array.isArray(models.shader_runtimes)) {
    setSelectOptions(shaderRuntime, models.shader_runtimes.map((entry) => entry.runtime));
    const unavailableRuntimes = models.shader_runtimes
      .filter((entry) => !entry.available)
      .map((entry) => `${entry.runtime}: ${entry.reason || 'unavailable'}`);
    shaderRuntime.title = unavailableRuntimes.join('\n');
  }
}

async function testSource() {
  setStatus('Testing source', 'Capturing a short preview from the selected input.');
  appendLog('Testing source...');
  const response = await fetchJson('/api/capture', {
    method: 'POST',
    body: JSON.stringify({ ...buildSourceConfig(), max_frames: 1 }),
  });
  setStatus('Source ready', `${response.frame_count} frame captured from ${response.source}`);
  appendLog(`Source ready: ${response.source}`);
}

async function waitForResult(runId) {
  const eventSource = new EventSource(`/api/pipeline/status?run_id=${runId}`);
  return new Promise((resolve, reject) => {
    eventSource.onmessage = async (event) => {
      const payload = JSON.parse(event.data);
      appendLog(`[${payload.stage}] ${payload.message || ''}`.trim());
      updateProgress(payload.stage);
      if (payload.stage === 'FINAL') {
        eventSource.close();
        if (payload.payload.status === 'failed') {
          reject(new Error(payload.payload.error?.message || 'Run failed'));
        } else {
          resolve(payload.payload);
        }
      }
    };
    eventSource.onerror = () => {
      eventSource.close();
      reject(new Error('SSE connection failed'));
    };
  });
}

async function runPipeline() {
  clearOutputs();
  eventLog.textContent = '';
  progressFill.style.width = '0%';
  setStatus('Starting pipeline', 'Submitting configuration to the API.');
  const start = await fetchJson('/api/pipeline/run', {
    method: 'POST',
    body: JSON.stringify(buildPipelineConfig()),
  });
  const result = await waitForResult(start.run_id);
  renderMetrics(result.metrics);
  renderStageImages(result.stage_images);
  resultSummary.textContent = `${result.source} · ${result.frame_count} frames · ${result.upscale.method}`;
  setStatus('Pipeline completed', 'Results and metrics are ready.');
}

function availableCompareModes() {
  const modes = ['BASELINE', 'SHADER_ONLY', 'TEMPORAL_ONLY', 'TEMPORAL_SHADER', 'MFSR'];
  if (selectedValue(upscaleModelPath)) {
    modes.push('NEURAL_ONLY', 'HYBRID', 'MFSR_NEURAL', 'DEBLUR_UPSCALE', 'FFT_UPSCALE', 'FULL_RESTORE');
  }
  return modes;
}

function configForMode(modeName) {
  if (modeName === 'BASELINE') {
    return buildPipelineConfig('BASELINE', 'BICUBIC');
  }
  if (modeName === 'TEMPORAL_ONLY') {
    return buildPipelineConfig('TEMPORAL_ONLY', 'BICUBIC');
  }
  if (modeName === 'SHADER_ONLY') {
    return buildPipelineConfig('SHADER_ONLY', selectedShaderMethod());
  }
  if (modeName === 'TEMPORAL_SHADER') {
    return buildPipelineConfig('TEMPORAL_SHADER', selectedShaderMethod());
  }
  if (modeName === 'MFSR') {
    const config = buildPipelineConfig('MFSR', 'MFSR');
    config.accumulation.strategy = 'SUBPIXEL';
    return config;
  }

  const neuralFallback = shaderMethods.includes(upscaleMethod.value) || upscaleMethod.value === 'BICUBIC' ? 'REAL_ESRGAN' : upscaleMethod.value;
  const config = buildPipelineConfig(modeName, neuralFallback);
  if (!config.accumulation && !singleFrameModes.includes(modeName)) {
    config.accumulation = { strategy: accumulationStrategy.value, frame_count: Number(maxFrames.value || 8), noise_estimation: noiseEstimation.value };
  }
  if (['MFSR_NEURAL'].includes(modeName)) {
    config.accumulation.strategy = 'SUBPIXEL';
  }
  if (['DEBLUR_UPSCALE', 'FULL_RESTORE'].includes(modeName) && deblurMethod.value === 'NONE') {
    const restoration = buildRestorationConfig() || {};
    config.restoration = { ...restoration, enabled: true, deblur_method: 'WIENER', fft_enhance: modeName === 'FULL_RESTORE' ? 'HIGH_BOOST' : 'NONE', psf_estimation: 'GAUSSIAN' };
  }
  if (modeName === 'FFT_UPSCALE' && fftEnhance.value === 'NONE') {
    const restoration = buildRestorationConfig() || {};
    config.restoration = { ...restoration, enabled: true, deblur_method: 'NONE', fft_enhance: 'HIGH_BOOST' };
  }
  return config;
}

async function compareModes() {
  clearOutputs();
  eventLog.textContent = '';
  progressFill.style.width = '0%';
  setStatus('Starting comparison', 'Running multiple pipeline modes on the same source.');
  const payload = {
    modes: availableCompareModes().map((entry) => configForMode(entry)),
    primary_metric: 'BRISQUE',
  };
  const start = await fetchJson('/api/pipeline/compare', {
    method: 'POST',
    body: JSON.stringify(payload),
  });
  const result = await waitForResult(start.run_id);
  renderCompare(result.report);
  setStatus('Comparison completed', `Best mode: ${result.report.best_mode}`);
  resultSummary.textContent = `Comparison complete for ${result.report.input_description}`;
}

sourceType.addEventListener('change', updateSourceFields);
streamUrl.addEventListener('focus', unmaskStreamInput);
streamUrl.addEventListener('blur', maskStreamInput);
document.getElementById('testSourceButton').addEventListener('click', () => testSource().catch((error) => setStatus('Source error', error.message)));
document.getElementById('runButton').addEventListener('click', () => runPipeline().catch((error) => setStatus('Run failed', error.message)));
document.getElementById('compareButton').addEventListener('click', () => compareModes().catch((error) => setStatus('Compare failed', error.message)));

loadSources()
  .then(() => {
    updateSourceFields();
    setStatus('Ready', 'Sources and model lists loaded.');
  })
  .catch((error) => setStatus('Initialization failed', error.message));
