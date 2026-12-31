/**
 * Main UI Controller for Lyric Video Maker by Shawn.
 *
 * Manages:
 * - Native file selection dialogs & media probing via local Python API
 * - Synchronized HTML5 video/image/audio playback & Canvas lyric overlay
 * - Dynamic @font-face loading for selected Windows or custom fonts
 * - Smart audio codec / container / sample-rate validation (AAC vs PCM up to 192kHz)
 * - Asynchronous FFmpeg export job lifecycle & real-time progress modal
 */

(() => {
  const $ = (id) => document.getElementById(id);

  // Application state
  const state = {
    system: null,
    background: null,     // probed media object
    audio: null,          // probed separate audio object
    audioSource: "separate", // "separate" | "video"
    lrc: null,            // parsed lrc object
    lyricOffsetMs: 0,
    durationMode: "match_audio_loop",
    outputPath: "",
    activeJobId: null,
    pollTimer: null,
    isPlaying: false,
    loadedFonts: new Map(), // font_id -> css family name
    style: {
      preset: "bottom_double",
      font_id: "",
      font_family: "Microsoft YaHei",
      loaded_font_family: "Microsoft YaHei",
      font_size: 56,
      bold: true,
      italic: false,
      h_align: "center",
      margin_v: 80,
      fade_ms: 180,
      primary_color: "#ffffff",
      secondary_color: "#ffd166",
      outline_color: "#000000",
      outline_width: 3.0,
      shadow_depth: 2.0,
      bg_box_enabled: false,
      bg_box_opacity: 0.55,
    },
    export: {
      resolution_tier: "1080p",
      aspect_ratio: "16:9",
      fps: 30,
      video_quality: "high",
      video_bitrate_mbps: 25,
      video_codec: "libx264",
      container: ".mp4",
      audio_codec: "aac",
      sample_rate: 48000,
      audio_bitrate_kbps: 320,
      bg_fit: "cover",
      bg_dim: 15,
      bg_blur: 0,
    },
  };

  const previewVideo = $("previewVideo");
  const previewImage = $("previewImage");
  const previewAudio = $("previewAudio");
  const stageWrapper = $("stageWrapper");
  const stageFrame = $("stageFrame");
  const stagePlaceholder = $("stagePlaceholder");
  const lyricCanvas = $("lyricCanvas");
  const renderer = new window.LyricPreviewRenderer(lyricCanvas);

  let lastActiveLyricIdx = -1;
  let toastTimer = null;

  // -------------------------------------------------------------------------
  // Utilities
  // -------------------------------------------------------------------------
  function showToast(msg, duration = 2600) {
    const el = $("toast");
    el.textContent = msg;
    el.classList.remove("hidden");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.add("hidden"), duration);
  }

  function formatTime(sec) {
    const s = Math.max(0, Number(sec) || 0);
    const m = Math.floor(s / 60);
    const rem = s % 60;
    return `${String(m).padStart(2, "0")}:${rem.toFixed(1).padStart(4, "0")}`;
  }

  async function apiGet(url) {
    const res = await fetch(url);
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || `请求失败 (${res.status})`);
    return data;
  }

  async function apiPost(url, payload = {}) {
    const res = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || `请求失败 (${res.status})`);
    return data;
  }

  function mediaUrl(filePath) {
    return `/api/media?path=${encodeURIComponent(filePath)}`;
  }

  // Compute target preview/output duration
  function getTargetDuration() {
    const bg = state.background;
    const bgDur = bg && bg.media_type === "video" ? bg.duration : 0;
    let audioDur = 0;
    if (state.audioSource === "video" && bg && bg.has_audio) {
      audioDur = bg.duration;
    } else if (state.audio) {
      audioDur = state.audio.duration;
    }
    if (!audioDur) return bgDur || 0;
    if (bg && bg.media_type === "video" && state.durationMode === "match_video" && bgDur > 0) {
      return bgDur;
    }
    return audioDur;
  }

  // Compute output dimensions matching core/config.py
  function computeOutputDims() {
    const tiers = { "720p": 1280, "1080p": 1920, "1440p": 2560, "2160p": 3840 };
    const maxLong = tiers[state.export.resolution_tier] || 1920;
    const ratios = {
      "16:9": [16, 9],
      "9:16": [9, 16],
      "1:1": [1, 1],
      "4:3": [4, 3],
      "3:4": [3, 4],
      "21:9": [21, 9],
    };
    let rw = 16, rh = 9;
    if (state.export.aspect_ratio === "original" && state.background && state.background.width > 0) {
      rw = state.background.width;
      rh = state.background.height;
    } else if (ratios[state.export.aspect_ratio]) {
      [rw, rh] = ratios[state.export.aspect_ratio];
    }

    let w, h;
    if (rw >= rh) {
      w = maxLong;
      h = Math.round((w * rh) / rw);
      if (h > 2160) { h = 2160; w = Math.round((h * rw) / rh); }
    } else {
      h = maxLong;
      w = Math.round((h * rw) / rh);
      if (w > 2160) { w = 2160; h = Math.round((w * rh) / rw); }
    }
    w = Math.max(2, Math.floor(w / 2) * 2);
    h = Math.max(2, Math.floor(h / 2) * 2);
    return { w, h };
  }

  // -------------------------------------------------------------------------
  // Stage Geometry & Media Sync
  // -------------------------------------------------------------------------
  function updateStageLayout() {
    const { w, h } = computeOutputDims();
    const ratio = w / h;
    const wrapW = stageWrapper.clientWidth - 8;
    const wrapH = stageWrapper.clientHeight - 8;
    if (wrapW <= 0 || wrapH <= 0) return;

    let frameW = wrapW;
    let frameH = frameW / ratio;
    if (frameH > wrapH) {
      frameH = wrapH;
      frameW = frameH * ratio;
    }
    stageFrame.style.width = `${Math.round(frameW)}px`;
    stageFrame.style.height = `${Math.round(frameH)}px`;
    renderer.resize(frameW, frameH);
    applyBackgroundCss();
    updateSpecPill();
  }

  function applyBackgroundCss() {
    const fitMap = { cover: "cover", contain: "contain", stretch: "fill" };
    const fit = fitMap[state.export.bg_fit] || "cover";
    const blur = state.export.bg_blur > 0 ? `blur(${state.export.bg_blur * 0.6}px)` : "none";
    previewVideo.style.objectFit = fit;
    previewImage.style.objectFit = fit;
    previewVideo.style.filter = blur;
    previewImage.style.filter = blur;
  }

  function updateSpecPill() {
    const { w, h } = computeOutputDims();
    const fpsLabel = state.export.fps === "source" ? "原帧率" : `${state.export.fps}Hz`;
    const ac = state.export.audio_codec === "aac"
      ? "AAC"
      : (state.export.audio_codec === "pcm_s24le" ? "PCM 24bit" : "PCM 16bit");
    const srKhz = (state.export.sample_rate / 1000).toFixed(state.export.sample_rate % 1000 === 0 ? 0 : 1);
    $("liveSpecPill").textContent = `${w}×${h} · ${fpsLabel} · ${state.export.aspect_ratio} · ${ac} ${srKhz}kHz`;
  }

  function getMasterClockElement() {
    if (state.audioSource === "separate" && state.audio) return previewAudio;
    if (state.audioSource === "video" && state.background && state.background.media_type === "video") {
      return previewVideo;
    }
    if (state.background && state.background.media_type === "video") return previewVideo;
    return null;
  }

  function getCurrentTime() {
    const master = getMasterClockElement();
    return master ? (master.currentTime || 0) : 0;
  }

  function seekTo(sec) {
    const total = getTargetDuration();
    const t = Math.max(0, Math.min(total || 99999, sec));
    if (state.audioSource === "separate" && state.audio) {
      previewAudio.currentTime = t;
    }
    if (state.background && state.background.media_type === "video") {
      const bgDur = state.background.duration || 0;
      if (bgDur > 0) {
        if (state.durationMode === "match_audio_loop") {
          previewVideo.currentTime = t % bgDur;
        } else {
          previewVideo.currentTime = Math.min(t, Math.max(0, bgDur - 0.05));
        }
      }
    }
    $("seekBar").value = t;
    $("timeCurrent").textContent = formatTime(t);
  }

  function syncPlayState(shouldPlay) {
    const master = getMasterClockElement();
    if (!master) {
      showToast("请先选择音频或背景视频后再播放预览");
      return;
    }

    const useSeparateAudio = state.audioSource === "separate" && Boolean(state.audio);
    const hasBgVideo = Boolean(state.background && state.background.media_type === "video");

    previewVideo.muted = useSeparateAudio;
    previewVideo.loop = hasBgVideo && state.durationMode === "match_audio_loop" && useSeparateAudio;
    previewAudio.volume = Number($("volumeBar").value);
    previewVideo.volume = Number($("volumeBar").value);

    if (shouldPlay) {
      if (useSeparateAudio) previewAudio.play().catch(() => {});
      if (hasBgVideo) {
        const bgDur = state.background.duration || 0;
        const curT = getCurrentTime();
        if (state.durationMode !== "match_audio_freeze" || curT < bgDur) {
          previewVideo.play().catch(() => {});
        }
      }
      state.isPlaying = true;
      $("btnPlayPause").textContent = "⏸";
    } else {
      previewAudio.pause();
      previewVideo.pause();
      state.isPlaying = false;
      $("btnPlayPause").textContent = "▶";
    }
  }

  function refreshTimelineBounds() {
    const dur = getTargetDuration();
    $("seekBar").max = Math.max(1, dur);
    $("timeTotal").textContent = formatTime(dur);
  }

  // Main animation loop for smooth 60fps canvas lyric preview
  function animationLoop() {
    const curT = getCurrentTime();
    const total = getTargetDuration();

    if (state.isPlaying) {
      if (total > 0 && curT >= total) {
        syncPlayState(false);
        seekTo(0);
      } else {
        $("seekBar").value = curT;
        $("timeCurrent").textContent = formatTime(curT);
      }
    }

    const lines = state.lrc ? state.lrc.lines : [];
    renderer.render({
      currentTime: curT,
      lines,
      offsetMs: state.lyricOffsetMs,
      style: state.style,
      bgDim: state.export.bg_dim,
    });

    // Highlight active lyric row in the left panel
    const activeIdx = renderer.findActiveIndex(lines, curT, state.lyricOffsetMs);
    if (activeIdx !== lastActiveLyricIdx) {
      const prevRow = document.querySelector(".lyric-row.active");
      if (prevRow) prevRow.classList.remove("active");
      if (activeIdx >= 0) {
        const curRow = document.querySelector(`.lyric-row[data-idx="${activeIdx}"]`);
        if (curRow) {
          curRow.classList.add("active");
          if (state.isPlaying) {
            curRow.scrollIntoView({ block: "nearest", behavior: "smooth" });
          }
        }
      }
      lastActiveLyricIdx = activeIdx;
    }

    requestAnimationFrame(animationLoop);
  }

  // -------------------------------------------------------------------------
  // Font Management
  // -------------------------------------------------------------------------
  async function loadFontForPreview(fontEntry) {
    if (!fontEntry) return;
    state.style.font_id = fontEntry.id;
    state.style.font_family = fontEntry.family;

    if (state.loadedFonts.has(fontEntry.id)) {
      state.style.loaded_font_family = state.loadedFonts.get(fontEntry.id);
      return;
    }
    try {
      const cssName = `PreviewFont_${fontEntry.id}`;
      const face = new FontFace(cssName, `url(/api/font?id=${encodeURIComponent(fontEntry.id)})`);
      const loaded = await face.load();
      document.fonts.add(loaded);
      state.loadedFonts.set(fontEntry.id, cssName);
      state.style.loaded_font_family = cssName;
    } catch {
      state.style.loaded_font_family = fontEntry.family;
    }
  }

  function populateFontSelect(fonts, selectId = null) {
    const sel = $("fontSelect");
    sel.innerHTML = "";
    fonts.forEach((f) => {
      const opt = document.createElement("option");
      opt.value = f.id;
      opt.textContent = f.label;
      opt.dataset.family = f.family;
      sel.appendChild(opt);
    });
    if (selectId) {
      sel.value = selectId;
    } else if (fonts.length > 0) {
      sel.value = fonts[0].id;
    }
    const chosen = fonts.find((f) => f.id === sel.value) || fonts[0];
    if (chosen) loadFontForPreview(chosen);
  }

  // -------------------------------------------------------------------------
  // Lyric List Rendering
  // -------------------------------------------------------------------------
  function renderLyricList() {
    const container = $("lyricList");
    const lines = state.lrc ? state.lrc.lines : [];
    if (!lines.length) {
      container.innerHTML = `<div class="lyric-empty">导入 LRC 后可在此查看每句歌词，点击任意一句即可跳转预览。</div>`;
      return;
    }
    const frag = document.createDocumentFragment();
    lines.forEach((line, idx) => {
      const row = document.createElement("div");
      row.className = "lyric-row";
      row.dataset.idx = String(idx);
      const subHtml = line.sub_text ? `<span class="lyric-sub">${escapeHtml(line.sub_text)}</span>` : "";
      row.innerHTML = `<span class="lyric-time">${formatTime(line.start)}</span><div class="lyric-txt">${escapeHtml(line.text)}${subHtml}</div>`;
      row.addEventListener("click", () => {
        seekTo(Math.max(0, line.start + state.lyricOffsetMs / 1000));
        if (!state.isPlaying && getMasterClockElement()) {
          syncPlayState(true);
        }
      });
      frag.appendChild(row);
    });
    container.innerHTML = "";
    container.appendChild(frag);
    lastActiveLyricIdx = -1;
  }

  function escapeHtml(str) {
    return String(str)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;");
  }

  // -------------------------------------------------------------------------
  // Audio Codec / Container / Sample Rate Smart Rules
  // -------------------------------------------------------------------------
  function syncAudioCodecRules() {
    const ac = $("audioCodec").value;
    const sr = Number($("sampleRate").value);
    const notice = $("audioNoticeBox");
    const brField = $("audioBitrateField");
    const containerSel = $("containerFormat");

    state.export.audio_codec = ac;
    state.export.sample_rate = sr;

    const isPcm = ac.startsWith("pcm");
    if (isPcm) {
      // PCM is uncompressed: show calculated lossless bitrate, hide AAC bitrate selector
      const bits = ac === "pcm_s24le" ? 24 : 16;
      const kbps = Math.round((sr * bits * 2) / 1000);
      brField.innerHTML = `<span>无损码率 (自动)</span><input type="text" value="${kbps} kbps (立体声无损)" readonly />`;

      if (containerSel.value === ".mp4") {
        containerSel.value = ".mov";
        state.export.container = ".mov";
        updateOutputPathExtension(".mov");
      }
      notice.classList.remove("hidden");
      notice.textContent = `PCM 无损音频支持最高 192kHz 采样率，已自动推荐使用 MOV/MKV 容器以确保完美播放兼容。`;
    } else {
      // AAC mode: restore AAC bitrate selector if needed
      if (!$("audioBitrate")) {
        brField.innerHTML = `
          <span>音频码率</span>
          <select id="audioBitrate">
            <option value="128">128 kbps</option>
            <option value="192">192 kbps</option>
            <option value="256">256 kbps</option>
            <option value="320" selected>320 kbps (高音质)</option>
            <option value="512">512 kbps (极高)</option>
          </select>`;
        $("audioBitrate").value = String(state.export.audio_bitrate_kbps);
        $("audioBitrate").addEventListener("change", (e) => {
          state.export.audio_bitrate_kbps = Number(e.target.value);
        });
      }

      if (sr > 96000) {
        notice.classList.remove("hidden");
        notice.innerHTML = `提示：AAC 编码规范最高支持 96kHz；如需 <b>${sr / 1000}kHz</b> 超高采样率，请将音频编码切换为 <b>PCM 无损</b>（若保持 AAC 将自动限制为 96kHz）。`;
      } else {
        notice.classList.add("hidden");
      }
    }
    updateSpecPill();
  }

  function updateOutputPathExtension(newExt) {
    if (!state.outputPath) return;
    const replaced = state.outputPath.replace(/\.(mp4|mov|mkv)$/i, newExt);
    state.outputPath = replaced;
    $("outputPath").value = replaced;
  }

  // -------------------------------------------------------------------------
  // File Picking Handlers
  // -------------------------------------------------------------------------
  async function pickBackground() {
    try {
      const res = await apiPost("/api/dialog/open", { kind: "background" });
      if (res.cancelled) return;
      const m = res.media;
      state.background = m;
      syncPlayState(false);

      const badge = $("bgFileInfo");
      badge.classList.remove("empty");
      if (m.media_type === "image") {
        badge.textContent = `🖼 ${m.file_name} (${m.width}×${m.height})`;
        previewVideo.classList.add("hidden");
        previewVideo.src = "";
        previewImage.src = mediaUrl(m.file_path);
        previewImage.classList.remove("hidden");
        // Image has no audio track
        setAudioSource("separate");
        $("btnUseVideoAudio").disabled = true;
      } else {
        const audioTag = m.has_audio ? `含音轨(${m.audio_codec})` : "无音轨";
        badge.textContent = `🎬 ${m.file_name} (${m.width}×${m.height} · ${m.fps}fps · ${formatTime(m.duration)} · ${audioTag})`;
        previewImage.classList.add("hidden");
        previewVideo.src = mediaUrl(m.file_path);
        previewVideo.classList.remove("hidden");
        $("btnUseVideoAudio").disabled = !m.has_audio;
        if (m.has_audio && !state.audio) {
          setAudioSource("video");
        }
      }
      stagePlaceholder.classList.add("hidden");
      updateStageLayout();
      refreshTimelineBounds();
      showToast("背景素材已加载");
    } catch (err) {
      showToast(`加载背景失败: ${err.message}`, 4000);
    }
  }

  async function pickAudio() {
    try {
      const res = await apiPost("/api/dialog/open", { kind: "audio" });
      if (res.cancelled) return;
      const m = res.media;
      state.audio = m;
      syncPlayState(false);

      const srTxt = m.sample_rate ? `${(m.sample_rate / 1000).toFixed(1)}kHz` : "";
      const badge = $("audioFileInfo");
      badge.classList.remove("empty");
      badge.textContent = `🎵 ${m.file_name} (${formatTime(m.duration)} · ${m.audio_codec} ${srTxt})`;

      previewAudio.src = mediaUrl(m.file_path);
      setAudioSource("separate");
      refreshTimelineBounds();
      showToast("独立音频已加载");
    } catch (err) {
      showToast(`加载音频失败: ${err.message}`, 4000);
    }
  }

  async function pickLrc() {
    try {
      const res = await apiPost("/api/dialog/open", { kind: "lrc" });
      if (res.cancelled) return;
      state.lrc = res.lrc;

      const tags = [];
      if (state.lrc.has_bilingual) tags.push("双语");
      if (state.lrc.has_word_timing) tags.push("逐字时间");
      const extra = tags.length ? ` · ${tags.join("/")}` : "";

      const badge = $("lrcFileInfo");
      badge.classList.remove("empty");
      badge.textContent = `📝 ${state.lrc.file_name} (共 ${state.lrc.lines.length} 句 · ${state.lrc.encoding}${extra})`;
      renderLyricList();
      showToast(`已导入 ${state.lrc.lines.length} 句歌词`);
    } catch (err) {
      showToast(`导入 LRC 失败: ${err.message}`, 4000);
    }
  }

  async function pickCustomFont() {
    try {
      const res = await apiPost("/api/dialog/open", { kind: "font" });
      if (res.cancelled) return;
      state.system.fonts = res.fonts;
      populateFontSelect(res.fonts, res.font.id);
      showToast(`已导入自定义字体: ${res.font.family}`);
    } catch (err) {
      showToast(`导入字体失败: ${err.message}`, 4000);
    }
  }

  async function pickSavePath() {
    const ext = state.export.container || ".mp4";
    const baseName = state.lrc
      ? state.lrc.file_name.replace(/\.[^.]+$/, "")
      : (state.audio ? state.audio.file_name.replace(/\.[^.]+$/, "") : "lyric_video");
    try {
      const res = await apiPost("/api/dialog/save", {
        default_ext: ext,
        initial_name: `${baseName}_lyric${ext}`,
      });
      if (res.cancelled) return;
      state.outputPath = res.path;
      $("outputPath").value = res.path;
    } catch (err) {
      showToast(`选择保存路径失败: ${err.message}`, 4000);
    }
  }

  function setAudioSource(source) {
    state.audioSource = source;
    document.querySelectorAll("#audioSourceToggle .seg-btn").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.source === source);
    });
    $("separateAudioBox").classList.toggle("hidden", source !== "separate");
    $("videoAudioHint").classList.toggle("hidden", source !== "video");
    refreshTimelineBounds();
  }

  // -------------------------------------------------------------------------
  // Export / Render Workflow
  // -------------------------------------------------------------------------
  async function startRender() {
    if (!state.background) {
      showToast("请先选择背景视频或图片");
      return;
    }
    if (state.audioSource === "separate" && !state.audio) {
      showToast("请先选择独立音频文件，或切换为「背景视频音轨」");
      return;
    }
    if (state.audioSource === "video" && !state.background.has_audio) {
      showToast("当前背景视频不含音轨，请选择独立音频文件");
      return;
    }

    if (!state.outputPath) {
      await pickSavePath();
      if (!state.outputPath) return;
    }

    syncPlayState(false);

    // Open modal
    const modal = $("renderModal");
    modal.classList.remove("hidden");
    $("modalTitle").textContent = "正在生成歌词视频...";
    $("modalMessage").textContent = "正在初始化 FFmpeg 64位渲染引擎...";
    $("progressFill").style.width = "0%";
    $("progressPct").textContent = "0.0%";
    $("progressElapsed").textContent = "已用时 0.0s";
    $("modalError").classList.add("hidden");
    $("btnCancelRender").classList.remove("hidden");
    $("btnOpenOutputFolder").classList.add("hidden");
    $("btnCloseModal").classList.add("hidden");

    const payload = {
      background_path: state.background.file_path,
      audio_source: state.audioSource,
      audio_path: state.audio ? state.audio.file_path : "",
      duration_mode: state.durationMode,
      lyric_offset_ms: state.lyricOffsetMs,
      lyrics: state.lrc ? state.lrc.lines : [],
      style: state.style,
      export: state.export,
      output_path: state.outputPath,
    };

    try {
      const job = await apiPost("/api/render/start", payload);
      state.activeJobId = job.job_id;
      pollRenderStatus();
    } catch (err) {
      $("modalTitle").textContent = "启动渲染失败";
      $("modalError").textContent = err.message;
      $("modalError").classList.remove("hidden");
      $("btnCancelRender").classList.add("hidden");
      $("btnCloseModal").classList.remove("hidden");
    }
  }

  function pollRenderStatus() {
    clearInterval(state.pollTimer);
    state.pollTimer = setInterval(async () => {
      if (!state.activeJobId) return;
      try {
        const job = await apiGet(`/api/render/status?job_id=${encodeURIComponent(state.activeJobId)}`);
        $("progressFill").style.width = `${job.progress}%`;
        $("progressPct").textContent = `${job.progress.toFixed(1)}%`;
        $("progressElapsed").textContent = `已用时 ${job.elapsed_sec.toFixed(1)}s`;
        $("modalMessage").textContent = job.message;

        if (job.status === "done") {
          clearInterval(state.pollTimer);
          state.outputPath = job.output_path;
          $("outputPath").value = job.output_path;
          $("modalTitle").textContent = "✅ 歌词视频生成完成！";
          $("btnCancelRender").classList.add("hidden");
          $("btnOpenOutputFolder").classList.remove("hidden");
          $("btnCloseModal").classList.remove("hidden");
        } else if (job.status === "error" || job.status === "cancelled") {
          clearInterval(state.pollTimer);
          $("modalTitle").textContent = job.status === "cancelled" ? "已取消导出" : "❌ 导出失败";
          if (job.error) {
            $("modalError").textContent = job.error;
            $("modalError").classList.remove("hidden");
          }
          $("btnCancelRender").classList.add("hidden");
          $("btnCloseModal").classList.remove("hidden");
        }
      } catch (err) {
        clearInterval(state.pollTimer);
      }
    }, 350);
  }

  // -------------------------------------------------------------------------
  // Event Wiring & Init
  // -------------------------------------------------------------------------
  function bindEvents() {
    // Tabs
    document.querySelectorAll(".tab-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        document.querySelectorAll(".tab-btn").forEach((b) => b.classList.remove("active"));
        document.querySelectorAll(".tab-pane").forEach((p) => p.classList.remove("active"));
        btn.classList.add("active");
        $(`tab-${btn.dataset.tab}`).classList.add("active");
      });
    });

    // Media pickers
    $("btnPickBg").addEventListener("click", pickBackground);
    $("btnPickAudio").addEventListener("click", pickAudio);
    $("btnPickLrc").addEventListener("click", pickLrc);
    $("btnImportFont").addEventListener("click", pickCustomFont);
    $("btnPickSave").addEventListener("click", pickSavePath);
    $("outputPath").addEventListener("click", pickSavePath);

    // Audio source toggle
    document.querySelectorAll("#audioSourceToggle .seg-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        if (!btn.disabled) setAudioSource(btn.dataset.source);
      });
    });

    // Background controls
    $("bgFit").addEventListener("change", (e) => {
      state.export.bg_fit = e.target.value;
      applyBackgroundCss();
    });
    $("durationMode").addEventListener("change", (e) => {
      state.durationMode = e.target.value;
      refreshTimelineBounds();
    });
    $("bgDim").addEventListener("input", (e) => {
      state.export.bg_dim = Number(e.target.value);
      $("bgDimVal").textContent = `${state.export.bg_dim}%`;
    });
    $("bgBlur").addEventListener("input", (e) => {
      state.export.bg_blur = Number(e.target.value);
      $("bgBlurVal").textContent = String(state.export.bg_blur);
      applyBackgroundCss();
    });

    // Lyric offset
    const setOffset = (val) => {
      state.lyricOffsetMs = Math.max(-15000, Math.min(15000, Number(val) || 0));
      $("lyricOffsetMs").value = state.lyricOffsetMs;
    };
    $("lyricOffsetMs").addEventListener("input", (e) => setOffset(e.target.value));
    $("btnOffsetMinus").addEventListener("click", () => setOffset(state.lyricOffsetMs - 100));
    $("btnOffsetPlus").addEventListener("click", () => setOffset(state.lyricOffsetMs + 100));

    // Transport controls
    $("btnPlayPause").addEventListener("click", () => syncPlayState(!state.isPlaying));
    $("seekBar").addEventListener("input", (e) => seekTo(Number(e.target.value)));
    $("volumeBar").addEventListener("input", (e) => {
      const v = Number(e.target.value);
      previewAudio.volume = v;
      previewVideo.volume = v;
    });
    window.addEventListener("keydown", (e) => {
      if (e.code === "Space" && !["INPUT", "SELECT", "TEXTAREA"].includes(document.activeElement.tagName)) {
        e.preventDefault();
        syncPlayState(!state.isPlaying);
      }
    });

    // Style presets
    document.querySelectorAll("#stylePresets .preset-card").forEach((card) => {
      card.addEventListener("click", () => {
        document.querySelectorAll("#stylePresets .preset-card").forEach((c) => c.classList.remove("active"));
        card.classList.add("active");
        state.style.preset = card.dataset.preset;
      });
    });

    // Style controls
    $("fontSelect").addEventListener("change", (e) => {
      const found = (state.system?.fonts || []).find((f) => f.id === e.target.value);
      if (found) loadFontForPreview(found);
    });
    $("fontSize").addEventListener("input", (e) => {
      state.style.font_size = Number(e.target.value);
      $("fontSizeVal").textContent = String(state.style.font_size);
    });
    $("hAlign").addEventListener("change", (e) => { state.style.h_align = e.target.value; });
    $("fontBold").addEventListener("change", (e) => { state.style.bold = e.target.checked; });
    $("fontItalic").addEventListener("change", (e) => { state.style.italic = e.target.checked; });
    $("bgBoxEnabled").addEventListener("change", (e) => { state.style.bg_box_enabled = e.target.checked; });
    $("marginV").addEventListener("input", (e) => {
      state.style.margin_v = Number(e.target.value);
      $("marginVVal").textContent = String(state.style.margin_v);
    });
    $("fadeMs").addEventListener("input", (e) => {
      state.style.fade_ms = Number(e.target.value);
      $("fadeMsVal").textContent = `${state.style.fade_ms}ms`;
    });
    $("primaryColor").addEventListener("input", (e) => { state.style.primary_color = e.target.value; });
    $("secondaryColor").addEventListener("input", (e) => { state.style.secondary_color = e.target.value; });
    $("outlineColor").addEventListener("input", (e) => { state.style.outline_color = e.target.value; });
    $("outlineWidth").addEventListener("input", (e) => {
      state.style.outline_width = Number(e.target.value);
      $("outlineWidthVal").textContent = state.style.outline_width.toFixed(1);
    });
    $("shadowDepth").addEventListener("input", (e) => {
      state.style.shadow_depth = Number(e.target.value);
      $("shadowDepthVal").textContent = state.style.shadow_depth.toFixed(1);
    });
    $("bgBoxOpacity").addEventListener("input", (e) => {
      state.style.bg_box_opacity = Number(e.target.value) / 100;
      $("bgBoxOpacityVal").textContent = `${e.target.value}%`;
    });

    // Export controls
    $("resolutionTier").addEventListener("change", (e) => {
      state.export.resolution_tier = e.target.value;
      updateStageLayout();
    });
    $("aspectRatio").addEventListener("change", (e) => {
      state.export.aspect_ratio = e.target.value;
      updateStageLayout();
    });
    $("outputFps").addEventListener("change", (e) => {
      state.export.fps = e.target.value === "source" ? "source" : Number(e.target.value);
      updateSpecPill();
    });
    $("videoQuality").addEventListener("change", (e) => {
      state.export.video_quality = e.target.value;
      $("videoBitrateWrap").classList.toggle("hidden", e.target.value !== "bitrate");
    });
    $("videoBitrateMbps").addEventListener("input", (e) => {
      state.export.video_bitrate_mbps = Number(e.target.value);
      $("videoBitrateVal").textContent = `${state.export.video_bitrate_mbps} Mbps`;
    });
    $("videoCodec").addEventListener("change", (e) => { state.export.video_codec = e.target.value; });
    $("containerFormat").addEventListener("change", (e) => {
      state.export.container = e.target.value;
      updateOutputPathExtension(e.target.value);
    });
    $("audioCodec").addEventListener("change", syncAudioCodecRules);
    $("sampleRate").addEventListener("change", syncAudioCodecRules);
    $("audioBitrate").addEventListener("change", (e) => {
      state.export.audio_bitrate_kbps = Number(e.target.value);
    });

    // Export buttons & modal actions
    $("btnTopExport").addEventListener("click", () => {
      document.querySelector('.tab-btn[data-tab="export"]').click();
      startRender();
    });
    $("btnStartRender").addEventListener("click", startRender);

    $("btnCancelRender").addEventListener("click", async () => {
      if (state.activeJobId) {
        await apiPost("/api/render/cancel", { job_id: state.activeJobId });
      }
    });
    $("btnOpenOutputFolder").addEventListener("click", async () => {
      if (state.outputPath) {
        await apiPost("/api/open-folder", { path: state.outputPath });
      }
    });
    $("btnCloseModal").addEventListener("click", () => {
      $("renderModal").classList.add("hidden");
    });

    // Shutdown app cleanly
    $("btnShutdown").addEventListener("click", async () => {
      try {
        await apiPost("/api/shutdown");
      } catch {}
      window.close();
    });

    window.addEventListener("resize", updateStageLayout);
  }

  async function init() {
    bindEvents();
    try {
      const sys = await apiGet("/api/system");
      state.system = sys;
      populateFontSelect(sys.fonts || []);

      // Add detected hardware encoders to videoCodec dropdown
      const vc = $("videoCodec");
      if (sys.encoders?.h264_nvenc) {
        vc.insertAdjacentHTML("beforeend", `<option value="h264_nvenc">H.264 NVIDIA GPU 加速 (极速)</option>`);
      }
      if (sys.encoders?.hevc_nvenc) {
        vc.insertAdjacentHTML("beforeend", `<option value="hevc_nvenc">H.265 NVIDIA GPU 加速 (4K极速)</option>`);
      }
      if (sys.encoders?.h264_qsv) {
        vc.insertAdjacentHTML("beforeend", `<option value="h264_qsv">H.264 Intel QSV 核显加速</option>`);
      }
      if (sys.encoders?.h264_amf) {
        vc.insertAdjacentHTML("beforeend", `<option value="h264_amf">H.264 AMD AMF 显卡加速</option>`);
      }
    } catch (err) {
      showToast(`初始化失败: ${err.message}`, 5000);
    }

    syncAudioCodecRules();
    updateStageLayout();
    requestAnimationFrame(animationLoop);
  }

  init();
})();
