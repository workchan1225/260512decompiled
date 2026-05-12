import {
  mkdir,
  writeFile
} from "fs/promises";
import {
  basename,
  dirname
} from "path";
import {
  S as SEGMENT_GAP_SEC,
  g as getEffectForIndex,
  c as createSubtitleEntries,
  K as KEN_BURNS
} from "./index.js";
const FPS = 25;

function toFileUrl(absPath) {
  if (!absPath) return "";
  return "file://localhost/" + absPath.replace(/\\/g, "/");
}

function escapeXml(str) {
  if (!str) return "";
  return str.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;").replace(/'/g, "&apos;");
}

function secToFrames(seconds) {
  return Math.round(seconds * FPS);
}

function buildMotionFilter(effectType, contentFrames, w, indent) {
  const maxZoom = KEN_BURNS.maxZoom * 100;
  const panZoom = KEN_BURNS.panScale * 100;
  const panOffset = KEN_BURNS.panAmountPercent / 100 / 2;
  w(indent, "<filter>");
  w(indent + 1, "<effect>");
  w(indent + 2, "<name>Basic Motion</name>");
  w(indent + 2, "<effectid>basic</effectid>");
  w(indent + 2, "<effectcategory>motion</effectcategory>");
  w(indent + 2, "<effecttype>motion</effecttype>");
  w(indent + 2, "<mediatype>video</mediatype>");
  w(indent + 2, "<parameter>");
  w(indent + 3, "<parameterid>scale</parameterid>");
  w(indent + 3, "<name>Scale</name>");
  w(indent + 3, "<valuemin>0</valuemin>");
  w(indent + 3, "<valuemax>1000</valuemax>");
  if (effectType === "zoom_in") {
    w(indent + 3, "<keyframe>");
    w(indent + 4, "<when>0</when>");
    w(indent + 4, "<value>100</value>");
    w(indent + 3, "</keyframe>");
    w(indent + 3, "<keyframe>");
    w(indent + 4, `<when>${contentFrames}</when>`);
    w(indent + 4, `<value>${maxZoom}</value>`);
    w(indent + 3, "</keyframe>");
  } else if (effectType === "zoom_out") {
    w(indent + 3, "<keyframe>");
    w(indent + 4, "<when>0</when>");
    w(indent + 4, `<value>${maxZoom}</value>`);
    w(indent + 3, "</keyframe>");
    w(indent + 3, "<keyframe>");
    w(indent + 4, `<when>${contentFrames}</when>`);
    w(indent + 4, "<value>100</value>");
    w(indent + 3, "</keyframe>");
  } else {
    w(indent + 3, `<value>${panZoom}</value>`);
  }
  w(indent + 2, "</parameter>");
  w(indent + 2, "<parameter>");
  w(indent + 3, "<parameterid>center</parameterid>");
  w(indent + 3, "<name>Center</name>");
  if (effectType === "pan_left") {
    w(indent + 3, "<keyframe>");
    w(indent + 4, "<when>0</when>");
    w(indent + 4, "<value>");
    w(indent + 5, `<horiz>${0.5 - panOffset}</horiz>`);
    w(indent + 5, "<vert>0.5</vert>");
    w(indent + 4, "</value>");
    w(indent + 3, "</keyframe>");
    w(indent + 3, "<keyframe>");
    w(indent + 4, `<when>${contentFrames}</when>`);
    w(indent + 4, "<value>");
    w(indent + 5, `<horiz>${0.5 + panOffset}</horiz>`);
    w(indent + 5, "<vert>0.5</vert>");
    w(indent + 4, "</value>");
    w(indent + 3, "</keyframe>");
  } else if (effectType === "pan_right") {
    w(indent + 3, "<keyframe>");
    w(indent + 4, "<when>0</when>");
    w(indent + 4, "<value>");
    w(indent + 5, `<horiz>${0.5 + panOffset}</horiz>`);
    w(indent + 5, "<vert>0.5</vert>");
    w(indent + 4, "</value>");
    w(indent + 3, "</keyframe>");
    w(indent + 3, "<keyframe>");
    w(indent + 4, `<when>${contentFrames}</when>`);
    w(indent + 4, "<value>");
    w(indent + 5, `<horiz>${0.5 - panOffset}</horiz>`);
    w(indent + 5, "<vert>0.5</vert>");
    w(indent + 4, "</value>");
    w(indent + 3, "</keyframe>");
  } else {
    w(indent + 3, "<value>");
    w(indent + 4, "<horiz>0.5</horiz>");
    w(indent + 4, "<vert>0.5</vert>");
    w(indent + 3, "</value>");
  }
  w(indent + 2, "</parameter>");
  w(indent + 1, "</effect>");
  w(indent, "</filter>");
}
async function generatePremiereXML(config) {
  const {
    segments,
    sequenceName = "AI-PD Sequence",
    resolution = "1920x1080",
    outputPath,
    // [추가] 자막 스타일 옵션
    fontSize = 48
  } = config;
  try {
    let getOrCreateFileId = function(filePath) {
      if (!filePath) return null;
      if (fileMap.has(filePath)) return fileMap.get(filePath);
      fileCounter++;
      const id = `file-${fileCounter}`;
      fileMap.set(filePath, id);
      return id;
    };
    const [width, height] = resolution.split("x").map(Number);
    const gapFrames = secToFrames(SEGMENT_GAP_SEC);
    const warnings = [];
    const fileMap = /* @__PURE__ */ new Map();
    let fileCounter = 0;
    const timings = [];
    let currentFrame = 0;
    for (let i = 0; i < segments.length; i++) {
      const seg = segments[i];
      const durationSec = seg.audioDuration || 5;
      const contentFrames = secToFrames(durationSec);
      const totalFrames = contentFrames + gapFrames;
      timings.push({
        ...seg,
        index: i,
        startFrame: currentFrame,
        endFrame: currentFrame + contentFrames,
        contentFrames,
        totalFrames,
        durationSec
      });
      currentFrame += totalFrames;
    }
    const totalSequenceFrames = currentFrame;
    const missingVisual = segments.filter((s) => !s.imagePath && !s.videoPath).length;
    const missingAudio = segments.filter((s) => !s.audioPath).length;
    if (missingVisual > 0) warnings.push(`${missingVisual}개 씬에 이미지/영상 파일이 없습니다.`);
    if (missingAudio > 0) warnings.push(`${missingAudio}개 씬에 오디오 파일이 없습니다.`);
    for (const t of timings) {
      const mediaPath = t.videoPath || t.imagePath;
      if (mediaPath) getOrCreateFileId(mediaPath);
      if (t.audioPath) getOrCreateFileId(t.audioPath);
    }
    const lines = [];
    const w = (indent, text) => lines.push("  ".repeat(indent) + text);
    w(0, '<?xml version="1.0" encoding="UTF-8"?>');
    w(0, "<!DOCTYPE xmeml>");
    w(0, '<xmeml version="4">');
    w(1, "<sequence>");
    w(2, `<name>${escapeXml(sequenceName)}</name>`);
    w(2, `<duration>${totalSequenceFrames}</duration>`);
    w(2, "<rate>");
    w(3, `<timebase>${FPS}</timebase>`);
    w(3, "<ntsc>FALSE</ntsc>");
    w(2, "</rate>");
    w(2, "<media>");
    w(3, "<video>");
    w(4, "<format>");
    w(5, "<samplecharacteristics>");
    w(6, `<width>${width}</width>`);
    w(6, `<height>${height}</height>`);
    w(6, "<pixelaspectratio>square</pixelaspectratio>");
    w(6, "<fielddominance>none</fielddominance>");
    w(6, "<rate>");
    w(7, `<timebase>${FPS}</timebase>`);
    w(7, "<ntsc>FALSE</ntsc>");
    w(6, "</rate>");
    w(5, "</samplecharacteristics>");
    w(4, "</format>");
    w(4, "<track>");
    for (const t of timings) {
      const mediaPath = t.videoPath || t.imagePath;
      if (!mediaPath) continue;
      const fileId = getOrCreateFileId(mediaPath);
      const clipId = `clipitem-v-${t.index + 1}`;
      const clipName = `${t.chapterTitle} - ${t.index + 1}`;
      w(5, `<clipitem id="${clipId}">`);
      w(6, `<name>${escapeXml(clipName)}</name>`);
      w(6, `<duration>${t.contentFrames}</duration>`);
      w(6, "<rate>");
      w(7, `<timebase>${FPS}</timebase>`);
      w(7, "<ntsc>FALSE</ntsc>");
      w(6, "</rate>");
      w(6, `<start>${t.startFrame}</start>`);
      w(6, `<end>${t.endFrame}</end>`);
      w(6, "<in>0</in>");
      w(6, `<out>${t.contentFrames}</out>`);
      if (fileMap.get(mediaPath) === fileId) {
        w(6, `<file id="${fileId}">`);
        w(7, `<name>${escapeXml(basename(mediaPath))}</name>`);
        w(7, `<pathurl>${escapeXml(toFileUrl(mediaPath))}</pathurl>`);
        w(7, `<duration>${t.contentFrames}</duration>`);
        w(7, "<rate>");
        w(8, `<timebase>${FPS}</timebase>`);
        w(8, "<ntsc>FALSE</ntsc>");
        w(7, "</rate>");
        w(7, "<media>");
        w(8, "<video>");
        w(9, "<samplecharacteristics>");
        w(10, `<width>${width}</width>`);
        w(10, `<height>${height}</height>`);
        w(9, "</samplecharacteristics>");
        w(8, "</video>");
        w(7, "</media>");
        w(6, "</file>");
      } else {
        w(6, `<file id="${fileId}"/>`);
      }
      if (!t.videoPath && t.imagePath) {
        const kbEffect = getEffectForIndex(t.index);
        buildMotionFilter(kbEffect, t.contentFrames, w, 6);
      }
      w(5, "</clipitem>");
    }
    w(4, "</track>");
    w(4, "<track>");
    for (const t of timings) {
      if (!t.text) continue;
      const startSec = t.startFrame / FPS;
      const subtitleEntries = createSubtitleEntries(t.text, startSec, t.durationSec);
      for (let si = 0; si < subtitleEntries.length; si++) {
        const entry = subtitleEntries[si];
        const subStartFrame = secToFrames(entry.start);
        const subEndFrame = secToFrames(entry.end);
        const subDuration = subEndFrame - subStartFrame;
        const subId = `subtitle-${t.index + 1}-${si + 1}`;
        w(5, `<generatoritem id="${subId}">`);
        w(6, `<name>${escapeXml(entry.text)}</name>`);
        w(6, `<duration>${subDuration}</duration>`);
        w(6, "<rate>");
        w(7, `<timebase>${FPS}</timebase>`);
        w(7, "<ntsc>FALSE</ntsc>");
        w(6, "</rate>");
        w(6, `<start>${subStartFrame}</start>`);
        w(6, `<end>${subEndFrame}</end>`);
        w(6, "<in>0</in>");
        w(6, `<out>${subDuration}</out>`);
        w(6, "<effect>");
        w(7, "<name>Text</name>");
        w(7, "<effectid>Text</effectid>");
        w(7, "<effectcategory>Text</effectcategory>");
        w(7, "<effecttype>generator</effecttype>");
        w(7, "<mediatype>video</mediatype>");
        w(7, "<parameter>");
        w(8, "<parameterid>str</parameterid>");
        w(8, "<name>Text</name>");
        w(8, `<value>${escapeXml(entry.text)}</value>`);
        w(7, "</parameter>");
        w(7, "<parameter>");
        w(8, "<parameterid>font</parameterid>");
        w(8, "<name>Font</name>");
        w(8, "<value>Pretendard</value>");
        w(7, "</parameter>");
        w(7, "<parameter>");
        w(8, "<parameterid>fontsize</parameterid>");
        w(8, "<name>Font Size</name>");
        w(8, `<value>${fontSize}</value>`);
        w(7, "</parameter>");
        w(7, "<parameter>");
        w(8, "<parameterid>fontstyle</parameterid>");
        w(8, "<name>Font Style</name>");
        w(8, "<value>1</value>");
        w(7, "</parameter>");
        w(7, "<parameter>");
        w(8, "<parameterid>fontcolor</parameterid>");
        w(8, "<name>Font Color</name>");
        w(8, "<value>");
        w(9, "<alpha>255</alpha>");
        w(9, "<red>255</red>");
        w(9, "<green>255</green>");
        w(9, "<blue>255</blue>");
        w(8, "</value>");
        w(7, "</parameter>");
        w(7, "<parameter>");
        w(8, "<parameterid>fontalign</parameterid>");
        w(8, "<name>Font Alignment</name>");
        w(8, "<value>2</value>");
        w(7, "</parameter>");
        w(7, "<parameter>");
        w(8, "<parameterid>origin</parameterid>");
        w(8, "<name>Origin</name>");
        w(8, "<value>");
        w(9, "<horiz>0.5</horiz>");
        w(9, "<vert>0.83</vert>");
        w(8, "</value>");
        w(7, "</parameter>");
        w(6, "</effect>");
        w(5, "</generatoritem>");
      }
    }
    w(4, "</track>");
    w(3, "</video>");
    w(3, "<audio>");
    w(4, "<format>");
    w(5, "<samplecharacteristics>");
    w(6, "<samplerate>48000</samplerate>");
    w(6, "<depth>16</depth>");
    w(5, "</samplecharacteristics>");
    w(4, "</format>");
    w(4, "<track>");
    for (const t of timings) {
      if (!t.audioPath) continue;
      const fileId = getOrCreateFileId(t.audioPath);
      const clipId = `clipitem-a-${t.index + 1}`;
      const clipName = `Audio ${t.index + 1}`;
      w(5, `<clipitem id="${clipId}">`);
      w(6, `<name>${escapeXml(clipName)}</name>`);
      w(6, `<duration>${t.contentFrames}</duration>`);
      w(6, "<rate>");
      w(7, `<timebase>${FPS}</timebase>`);
      w(7, "<ntsc>FALSE</ntsc>");
      w(6, "</rate>");
      w(6, `<start>${t.startFrame}</start>`);
      w(6, `<end>${t.endFrame}</end>`);
      w(6, "<in>0</in>");
      w(6, `<out>${t.contentFrames}</out>`);
      w(6, `<file id="${fileId}">`);
      w(7, `<name>${escapeXml(basename(t.audioPath))}</name>`);
      w(7, `<pathurl>${escapeXml(toFileUrl(t.audioPath))}</pathurl>`);
      w(7, `<duration>${t.contentFrames}</duration>`);
      w(7, "<rate>");
      w(8, `<timebase>${FPS}</timebase>`);
      w(8, "<ntsc>FALSE</ntsc>");
      w(7, "</rate>");
      w(7, "<media>");
      w(8, "<audio>");
      w(9, "<samplecharacteristics>");
      w(10, "<samplerate>48000</samplerate>");
      w(10, "<depth>16</depth>");
      w(9, "</samplecharacteristics>");
      w(8, "</audio>");
      w(7, "</media>");
      w(6, "</file>");
      w(5, "</clipitem>");
    }
    w(4, "</track>");
    w(3, "</audio>");
    w(2, "</media>");
    w(1, "</sequence>");
    w(0, "</xmeml>");
    const xmlContent = lines.join("\n");
    await mkdir(dirname(outputPath), {
      recursive: true
    });
    await writeFile(outputPath, xmlContent, "utf-8");
    console.log(`[premiereXml] XML 생성 완료: ${outputPath} (${segments.length}개 세그먼트)`);
    return {
      success: true,
      filePath: outputPath,
      warnings
    };
  } catch (error) {
    console.error("[premiereXml] 에러:", error);
    return {
      success: false,
      error: error.message
    };
  }
}
export {
  generatePremiereXML
};