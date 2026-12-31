/**
 * Real-time Lyric Canvas Preview Renderer for Lyric Video Maker by Shawn.
 *
 * Mirrors the exact geometry and style rules of core/ass_generator.py:
 * - Scales sizes relative to a 1080p reference height so preview proportions
 *   match 720p / 1080p / 2K / 4K exports.
 * - Supports all 5 presets: bottom_double, bottom_single, center_scroll,
 *   karaoke (sweep highlight), and minimal_fade.
 * - Draws background dim overlay, translucent lyric box, outline, shadow,
 *   fade-in/out opacity, and bilingual sub-lines in real time.
 */

class LyricPreviewRenderer {
  constructor(canvas) {
    this.canvas = canvas;
    this.ctx = canvas.getContext("2d");
  }

  /**
   * Resize the backing canvas to match the visible preview frame at devicePixelRatio.
   */
  resize(frameWidth, frameHeight) {
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const w = Math.max(2, Math.round(frameWidth * dpr));
    const h = Math.max(2, Math.round(frameHeight * dpr));
    if (this.canvas.width !== w || this.canvas.height !== h) {
      this.canvas.width = w;
      this.canvas.height = h;
    }
  }

  /**
   * Find the active lyric index at the given playback time (seconds).
   */
  findActiveIndex(lines, currentTime, offsetMs) {
    if (!lines || !lines.length) return -1;
    const shift = (offsetMs || 0) / 1000.0;
    for (let i = 0; i < lines.length; i++) {
      const s = lines[i].start + shift;
      const e = lines[i].end + shift;
      if (currentTime >= s && currentTime <= e) {
        return i;
      }
    }
    return -1;
  }

  /**
   * Draw one frame of background dim overlay + active lyrics.
   */
  render({ currentTime, lines, offsetMs, style, bgDim, samplePreviewWhenEmpty = true }) {
    const ctx = this.ctx;
    const w = this.canvas.width;
    const h = this.canvas.height;
    ctx.clearRect(0, 0, w, h);

    // 1. Background dim overlay
    if (bgDim > 0) {
      ctx.fillStyle = `rgba(0, 0, 0, ${Math.min(0.85, bgDim / 100)})`;
      ctx.fillRect(0, 0, w, h);
    }

    // Prepare sample lyrics if user hasn't imported LRC yet so they can preview styles immediately
    let activeLines = lines;
    let activeIdx = this.findActiveIndex(lines, currentTime, offsetMs);
    let isSample = false;

    if ((!lines || lines.length === 0) && samplePreviewWhenEmpty) {
      isSample = true;
      activeLines = [
        { start: 0, end: 99999, text: "上一句歌词效果示意", sub_text: "", words: [] },
        { start: 0, end: 99999, text: "Lyric Video Maker by Shawn 歌词样式预览", sub_text: "导入 LRC 歌词后将在此同步滚动显示", words: [] },
        { start: 0, end: 99999, text: "下一句歌词预告示意", sub_text: "", words: [] },
      ];
      activeIdx = 1;
    }

    if (activeIdx < 0) return;

    const line = activeLines[activeIdx];
    const shift = isSample ? 0 : (offsetMs || 0) / 1000.0;
    const lineStart = line.start + shift;
    const lineEnd = line.end + shift;
    const lineDur = Math.max(0.2, lineEnd - lineStart);
    const elapsed = Math.max(0, currentTime - lineStart);
    const remaining = Math.max(0, lineEnd - currentTime);

    // Fade opacity
    const fadeSec = Math.max(0, (style.preset === "minimal_fade" ? Math.max(style.fade_ms, 320) : style.fade_ms) / 1000.0);
    let fadeAlpha = 1.0;
    if (!isSample && fadeSec > 0) {
      const fadeIn = Math.min(1, elapsed / fadeSec);
      const fadeOut = Math.min(1, remaining / fadeSec);
      fadeAlpha = Math.max(0, Math.min(fadeIn, fadeOut));
    }

    const scale = h / 1080.0;
    const fontSize = Math.max(12, style.font_size * scale);
    const subFontSize = Math.max(10, fontSize * 0.72);
    const outlineW = style.outline_width * scale * 2.0;
    const shadowD = style.shadow_depth * scale;
    const marginV = style.margin_v * scale;
    const marginH = 72 * scale;
    const fontFamily = style.loaded_font_family || style.font_family || "Microsoft YaHei";
    const weight = style.bold ? "700" : "400";
    const slant = style.italic ? "italic" : "normal";

    const mainFont = `${slant} ${weight} ${fontSize}px "${fontFamily}", "Microsoft YaHei", sans-serif`;
    const subFont = `${slant} 400 ${subFontSize}px "${fontFamily}", "Microsoft YaHei", sans-serif`;

    let textX = w / 2;
    let align = "center";
    if (style.h_align === "left") {
      textX = marginH;
      align = "left";
    } else if (style.h_align === "right") {
      textX = w - marginH;
      align = "right";
    }

    ctx.save();
    ctx.globalAlpha = fadeAlpha;
    ctx.textAlign = align;
    ctx.textBaseline = "middle";
    ctx.lineJoin = "round";

    const drawTextLine = (text, x, y, font, fillColor, extraAlpha = 1.0, karaokeRatio = null) => {
      if (!text) return;
      ctx.save();
      ctx.globalAlpha = fadeAlpha * extraAlpha;
      ctx.font = font;

      // Optional translucent background box
      if (style.bg_box_enabled) {
        const metrics = ctx.measureText(text);
        const padX = fontSize * 0.42;
        const padY = fontSize * 0.28;
        const boxW = metrics.width + padX * 2;
        const boxH = fontSize * 1.15 + padY;
        let boxX = x - boxW / 2;
        if (align === "left") boxX = x - padX;
        else if (align === "right") boxX = x - boxW + padX;
        ctx.fillStyle = `rgba(0, 0, 0, ${style.bg_box_opacity})`;
        ctx.beginPath();
        ctx.roundRect(boxX, y - boxH / 2, boxW, boxH, 6 * scale);
        ctx.fill();
      }

      // Shadow
      if (shadowD > 0) {
        ctx.shadowColor = "rgba(0,0,0,0.75)";
        ctx.shadowOffsetX = shadowD;
        ctx.shadowOffsetY = shadowD;
        ctx.shadowBlur = shadowD * 1.4;
      } else {
        ctx.shadowColor = "transparent";
      }

      // Outline
      if (outlineW > 0) {
        ctx.lineWidth = outlineW;
        ctx.strokeStyle = style.outline_color;
        ctx.strokeText(text, x, y);
      }

      // Fill (normal or karaoke sweep)
      if (karaokeRatio === null) {
        ctx.fillStyle = fillColor;
        ctx.fillText(text, x, y);
      } else {
        // Base unfilled text
        ctx.fillStyle = style.primary_color;
        ctx.fillText(text, x, y);

        // Clipped highlighted sweep
        const metrics = ctx.measureText(text);
        const textW = metrics.width;
        let leftX = x - textW / 2;
        if (align === "left") leftX = x;
        else if (align === "right") leftX = x - textW;

        ctx.save();
        ctx.beginPath();
        ctx.rect(leftX - 4, y - fontSize, textW * Math.max(0, Math.min(1, karaokeRatio)) + 4, fontSize * 2);
        ctx.clip();
        ctx.shadowColor = "transparent";
        ctx.fillStyle = style.secondary_color;
        ctx.fillText(text, x, y);
        ctx.restore();
      }
      ctx.restore();
    };

    const preset = style.preset || "bottom_double";

    if (preset === "bottom_single") {
      const hasSub = Boolean(line.sub_text);
      const mainY = hasSub ? h - marginV - subFontSize * 1.25 : h - marginV - fontSize * 0.5;
      drawTextLine(line.text, textX, mainY, mainFont, style.primary_color, 1.0);
      if (hasSub) {
        drawTextLine(line.sub_text, textX, h - marginV - subFontSize * 0.25, subFont, style.secondary_color, 0.9);
      }
    } else if (preset === "bottom_double") {
      const secondText = line.sub_text || (activeIdx + 1 < activeLines.length ? activeLines[activeIdx + 1].text : "");
      const mainY = secondText ? h - marginV - subFontSize * 1.35 : h - marginV - fontSize * 0.5;
      drawTextLine(line.text, textX, mainY, mainFont, style.primary_color, 1.0);
      if (secondText) {
        const subColor = line.sub_text ? style.secondary_color : style.primary_color;
        const subAlpha = line.sub_text ? 0.9 : 0.48;
        drawTextLine(secondText, textX, h - marginV - subFontSize * 0.2, subFont, subColor, subAlpha);
      }
    } else if (preset === "center_scroll") {
      const cy = h / 2;
      const stepY = fontSize * 1.65;
      if (activeIdx > 0) {
        drawTextLine(activeLines[activeIdx - 1].text, textX, cy - stepY, subFont, style.primary_color, 0.42);
      }
      drawTextLine(line.text, textX, cy, mainFont, style.primary_color, 1.0);
      if (line.sub_text) {
        drawTextLine(line.sub_text, textX, cy + fontSize * 0.95, subFont, style.secondary_color, 0.9);
      }
      if (activeIdx + 1 < activeLines.length) {
        const nextY = line.sub_text ? cy + stepY + subFontSize * 0.7 : cy + stepY;
        drawTextLine(activeLines[activeIdx + 1].text, textX, nextY, subFont, style.primary_color, 0.42);
      }
    } else if (preset === "karaoke") {
      const ratio = isSample ? 0.58 : Math.max(0, Math.min(1, elapsed / lineDur));
      const hasSub = Boolean(line.sub_text);
      const mainY = hasSub ? h - marginV - subFontSize * 1.25 : h - marginV - fontSize * 0.5;
      drawTextLine(line.text, textX, mainY, mainFont, style.primary_color, 1.0, ratio);
      if (hasSub) {
        drawTextLine(line.sub_text, textX, h - marginV - subFontSize * 0.25, subFont, style.secondary_color, 0.9);
      }
    } else {
      // minimal_fade
      const cy = h / 2;
      drawTextLine(line.text, textX, cy, mainFont, style.primary_color, 1.0);
      if (line.sub_text) {
        drawTextLine(line.sub_text, textX, cy + fontSize * 0.95, subFont, style.secondary_color, 0.88);
      }
    }

    ctx.restore();
  }
}

window.LyricPreviewRenderer = LyricPreviewRenderer;
