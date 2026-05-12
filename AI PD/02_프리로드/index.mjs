import {
  contextBridge,
  ipcRenderer,
  webFrame
} from "electron";

function safeClone(obj) {
  const seen = /* @__PURE__ */ new WeakSet();
  return JSON.parse(JSON.stringify(obj, (key, value) => {
    if (typeof value === "object" && value !== null) {
      if (seen.has(value)) return void 0;
      seen.add(value);
    }
    return value;
  }));
}
const api = {
  // ========== 윈도우 컨트롤 ==========
  window: {
    minimize: () => ipcRenderer.send("window:minimize"),
    maximize: () => ipcRenderer.send("window:maximize"),
    close: () => ipcRenderer.send("window:close")
  },
  // ========== 구독 (SaaS) ==========
  subscription: {
    // [2026-04-01] 구글 ID 연동 로그인
    login: (googleIdToken, machineId, deviceName, deviceOs) => ipcRenderer.invoke("subscription:login", googleIdToken, machineId, deviceName, deviceOs),
    getStatus: () => ipcRenderer.invoke("subscription:getStatus"),
    subscribe: (planKey, billingCycle) => ipcRenderer.invoke("subscription:subscribe", planKey, billingCycle),
    changePlan: (newPlanKey, billingCycle) => ipcRenderer.invoke("subscription:changePlan", newPlanKey, billingCycle),
    cancel: () => ipcRenderer.invoke("subscription:cancel"),
    cancelPendingChange: () => ipcRenderer.invoke("subscription:cancelPendingChange"),
    reactivate: () => ipcRenderer.invoke("subscription:reactivate"),
    topup: (amount) => ipcRenderer.invoke("subscription:topup", amount),
    // [2026-04-01] 크레딧 차감 (생성 시 호출)
    useCredit: (modelKey, chars) => ipcRenderer.invoke("subscription:useCredit", modelKey, chars),
    // [2026-04-05] 크레딧 환불 (선차감 후 생성 실패/중단 시)
    refundCredit: (modelKey, chars, reason) => ipcRenderer.invoke("subscription:refundCredit", modelKey, chars, reason),
    getCredits: () => ipcRenderer.invoke("subscription:getCredits"),
    estimateCost: (modelKey, chars) => ipcRenderer.invoke("subscription:estimateCost", {
      modelKey,
      chars
    }),
    // [2026-04-03] 캐시된 서버 모델 목록 (동적 모델 표시용)
    getModels: () => ipcRenderer.invoke("subscription:getModels"),
    // [2026-04-16] 기능 게이트 목록 (Pro 플랜 가드용 — character_consistency, playback_speed 등)
    getFeatures: () => ipcRenderer.invoke("subscription:getFeatures"),
    // [2026-04-01] 크레딧 실시간 동기화: 서버 차감 후 즉시 렌더러에 알림
    onCreditsUpdated: (callback) => {
      const handler = (_, data) => callback(data);
      ipcRenderer.on("credits-updated", handler);
      return () => ipcRenderer.removeListener("credits-updated", handler);
    },
    // [2026-04-15] 계정 정지 감지 — auth:suspended 수신 시 오버레이 표시
    onSuspended: (callback) => {
      const handler = (_, data) => callback(data);
      ipcRenderer.on("auth:suspended", handler);
      return () => ipcRenderer.removeListener("auth:suspended", handler);
    }
  },
  // ========== 인증 (SaaS) ==========
  // [2026-04-05] 보안: 허용 채널만 명시적 노출 (전체 ipcRenderer 노출 제거)
  ipcRenderer: {
    on: (channel, func) => {
      const allowed = ["auth:deepLinkToken", "credits-updated", "youtube:upload:progress", "updater:status", "render:progress", "ai:segmentPromptProgress", "tts:batchPreviewProgress", "auth:suspended", "typography:progress", "typography:whisperProgress"];
      if (!allowed.includes(channel)) return;
      ipcRenderer.on(channel, func);
    },
    removeListener: (channel, func) => ipcRenderer.removeListener(channel, func)
  },
  auth: {
    // [2026-04-01] 구글 로그인 (브라우저 경유)
    openGoogleLogin: () => ipcRenderer.invoke("auth:openGoogleLogin"),
    authenticateWithToken: (token) => ipcRenderer.invoke("auth:authenticateWithToken", token),
    getUserInfo: () => ipcRenderer.invoke("auth:getUserInfo"),
    getSession: () => ipcRenderer.invoke("auth:getSession"),
    logout: () => ipcRenderer.invoke("auth:logout")
  },
  // ========== 설정 ==========
  settings: {
    // 일반 설정 저장/불러오기
    set: (key, value) => ipcRenderer.invoke("settings:set", {
      key,
      value
    }),
    get: (key, defaultValue) => ipcRenderer.invoke("settings:get", {
      key,
      defaultValue
    }),
    saveTheme: (theme) => ipcRenderer.invoke("settings:saveTheme", theme),
    getTheme: () => ipcRenderer.invoke("settings:getTheme"),
    saveSelectedLlm: (llm) => ipcRenderer.invoke("settings:saveSelectedLlm", llm),
    getSelectedLlm: () => ipcRenderer.invoke("settings:getSelectedLlm")
  },
  // ========== YouTube ==========
  youtube: {
    // [2026-04-15] options: { force_brightdata } DEV 전용 Bright Data 강제 크롤링
    analyzeKeyword: (keyword, options = {}) => ipcRenderer.invoke("youtube:analyzeKeyword", keyword, options),
    getVideoInfo: (videoUrl) => ipcRenderer.invoke("youtube:getVideoInfo", videoUrl),
    // [2026-03-18] 리서치 모달 → 개별 영상 상세 분석 데이터 수집 (제목, 설명, 자막, 댓글)
    getVideoDetailForPlan: (videoId) => ipcRenderer.invoke("youtube:getVideoDetailForPlan", videoId),
    // 업로드 관련
    auth: {
      start: () => ipcRenderer.invoke("youtube:auth:start"),
      status: () => ipcRenderer.invoke("youtube:auth:status"),
      logout: () => ipcRenderer.invoke("youtube:auth:logout")
    },
    channels: {
      list: () => ipcRenderer.invoke("youtube:channels:list")
    },
    playlists: {
      list: () => ipcRenderer.invoke("youtube:playlists:list"),
      create: (params) => ipcRenderer.invoke("youtube:playlists:create", params)
    },
    upload: (params) => ipcRenderer.invoke("youtube:upload", safeClone(params)),
    onUploadProgress: (callback) => {
      const handler = (_, data) => callback(data);
      ipcRenderer.on("youtube:upload:progress", handler);
      return () => ipcRenderer.removeListener("youtube:upload:progress", handler);
    },
    generateDescription: (params) => ipcRenderer.invoke("youtube:generateDescription", params),
    translateUploadInfo: (params) => ipcRenderer.invoke("youtube:translateUploadInfo", params)
  },
  // ========== 자막 ==========
  subtitle: {
    translate: (params) => ipcRenderer.invoke("subtitle:translate", params)
  },
  // ========== AI (LLM) ==========
  ai: {
    generateTitleAndTags: (keyword, topVideos, bottomVideos, youtubeTags, customPrompt) => ipcRenderer.invoke("ai:generateTitleAndTags", {
      keyword,
      topVideos,
      bottomVideos,
      youtubeTags,
      customPrompt
    }),
    // [2026-04-07] referenceAnalysis 추가: 스크립트 요약 데이터를 AI 제목 생성에 활용
    generateTitleAndTagsWithReference: (keyword, topVideos, bottomVideos, referenceVideo, youtubeTags, customPrompt, referenceAnalysis) => ipcRenderer.invoke("ai:generateTitleAndTagsWithReference", {
      keyword,
      topVideos,
      bottomVideos,
      referenceVideo,
      youtubeTags,
      customPrompt,
      referenceAnalysis
    }),
    // [2026-03-15] llmOverride: 이번 생성에만 적용할 LLM 모델 ID
    regenerateSingleOption: (keyword, topVideos, bottomVideos, optionLabel, customPrompt, currentOption, llmOverride) => ipcRenderer.invoke("ai:regenerateSingleOption", {
      keyword,
      topVideos,
      bottomVideos,
      optionLabel,
      customPrompt,
      currentOption,
      llmOverride
    }),
    // [2026-03-14] 스타일 기반 이미지 설명 생성
    generateImagePrompt: (keyword, thumbnailText, title, style) => ipcRenderer.invoke("ai:generateImagePrompt", {
      keyword,
      thumbnailText,
      title,
      style
    }),
    generateIntros: (options) => ipcRenderer.invoke("ai:generateIntros", safeClone(options)),
    regenerateIntro: (options) => ipcRenderer.invoke("ai:regenerateIntro", safeClone(options)),
    generateScriptStructure: (options) => ipcRenderer.invoke("ai:generateScriptStructure", safeClone(options)),
    regenerateSingleChapter: (options) => ipcRenderer.invoke("ai:regenerateSingleChapter", safeClone(options)),
    generateChapterScript: (options) => ipcRenderer.invoke("ai:generateChapterScript", safeClone(options)),
    // [2026-03-10] batchSize 파라미터 추가: 씬 분할 시 챕터 전체를 1회 호출로 처리
    // [2026-03-14] characters 파라미터 추가: 캐릭터 시트 배열
    generateSegmentImagePrompts: (segments, videoTitle, videoType, keyword, characterDescription, customPrompt, style, batchSize, characters, feature) => ipcRenderer.invoke("ai:generateSegmentImagePrompts", {
      segments,
      videoTitle,
      videoType,
      keyword,
      characterDescription,
      customPrompt,
      style,
      batchSize,
      characters,
      feature
    }),
    onSegmentPromptProgress: (callback) => {
      const handler = (_, progress) => callback(progress);
      ipcRenderer.on("ai:segmentPromptProgress", handler);
      return () => ipcRenderer.removeListener("ai:segmentPromptProgress", handler);
    },
    // [2026-03-10] style 파라미터 추가: stickman이면 캐릭터 외모 묘사 제거
    // [2026-03-14] characters 파라미터 추가: 캐릭터 시트 배열
    regenerateSingleImagePrompt: (segmentText, videoTitle, videoType, customPrompt, keyword, characterDescription, prevScenes, style, characters, feature) => ipcRenderer.invoke("ai:regenerateSingleImagePrompt", {
      segmentText,
      videoTitle,
      videoType,
      customPrompt,
      keyword,
      characterDescription,
      prevScenes,
      style,
      characters,
      feature
    }),
    generateCharacterDescription: (videoTitle, storyContext, keyword) => ipcRenderer.invoke("ai:generateCharacterDescription", {
      videoTitle,
      storyContext,
      keyword
    }),
    // [2026-03-10] 스토리텔링 TTS 음성 톤 프롬프트 생성
    generateVoiceTone: (videoTitle, synopsis) => ipcRenderer.invoke("ai:generateVoiceTone", {
      videoTitle,
      synopsis
    }),
    // [2026-04-05] 참고 스크립트 요약
    summarizeReferenceScript: (scriptText) => ipcRenderer.invoke("ai:summarizeReferenceScript", {
      scriptText
    }),
    translateScript: (scriptText, targetLanguage) => ipcRenderer.invoke("ai:translateScript", {
      scriptText,
      targetLanguage
    }),
    // [2026-04-17] 씬 배열 번역 (한글 씬 → 영어/일본어, 1:1 매칭)
    translateSegments: (segments, targetLanguage) => ipcRenderer.invoke("ai:translateSegments", {
      segments,
      targetLanguage
    }),
    translateImagePrompt: (prompt) => ipcRenderer.invoke("ai:translateImagePrompt", {
      prompt
    }),
    // [2026-04-15] 영상 프롬프트 생성 — imagePrompt+대본 → 영문 영상 프롬프트
    generateVideoPrompt: (imagePrompt, scriptText, styleHint, customPrompt) => ipcRenderer.invoke("ai:generateVideoPrompt", {
      imagePrompt,
      scriptText,
      styleHint,
      customPrompt
    }),
    // [2026-03-31] SaaS 전환 - testApiKey 제거 (서버 프록시 전용)
    // [2026-04-04] language 파라미터 추가 — 영어/일본어도 AI 줄바꿈 지원
    addLineBreaks: (segments, language) => ipcRenderer.invoke("ai:addLineBreaks", {
      segments,
      language
    }),
    // [2026-03-18] 리서치 모달 → 개별 영상 기반 썸네일 기획 분석
    // [2026-03-19] comments 제거 (속도 개선)
    planFromVideo: (title, description, transcript) => ipcRenderer.invoke("ai:planFromVideo", {
      title,
      description,
      transcript
    }),
    extractKeyword: (title, channelTitle, transcript) => ipcRenderer.invoke("ai:extractKeyword", {
      title,
      channelTitle,
      transcript
    }),
    // [2026-03-26] 레퍼런스 영상 자막 분석 (내용 요약 + 구조)
    analyzeReference: (title, transcript) => ipcRenderer.invoke("ai:analyzeReference", {
      title,
      transcript
    })
  },
  // ========== 화면 확대/축소 ==========
  zoom: {
    getLevel: () => webFrame.getZoomLevel(),
    setLevel: (level) => webFrame.setZoomLevel(level)
  },
  // ========== 앱 정보 ==========
  app: {
    getVersion: () => ipcRenderer.invoke("app:getVersion"),
    getResourcesPath: () => ipcRenderer.invoke("app:getResourcesPath"),
    // 2026-03-27: dev 모드 판별 (동기 — preload 시점에 확정)
    isPackaged: process.env.NODE_ENV !== "development"
  },
  // [2026-03-18] 외부 URL 열기
  openExternal: (url) => ipcRenderer.invoke("shell:openExternal", url),
  // ========== 파일 ==========
  file: {
    saveImage: (imageData, defaultName) => ipcRenderer.invoke("file:saveImage", {
      imageData,
      defaultName
    }),
    readImageAsBase64: (filePath) => ipcRenderer.invoke("file:readImageAsBase64", filePath)
  },
  // ========== 다이얼로그 ==========
  dialog: {
    selectFolder: (defaultPath) => ipcRenderer.invoke("dialog:selectFolder", defaultPath),
    selectFile: (options) => ipcRenderer.invoke("dialog:selectFile", options)
  },
  // ========== 이미지 생성 ==========
  image: {
    generateThumbnail: (projectId, thumbnailText, title, style, customPrompt = null, imagePromptScene = "", imagePromptStyle = "", customReference = null, imageModelId = null) => ipcRenderer.invoke("image:generateThumbnail", {
      projectId,
      thumbnailText,
      title,
      style,
      customPrompt,
      imagePromptScene,
      imagePromptStyle,
      customReference,
      imageModelId
    }),
    analyzeCustomThumbnail: (imageBase64) => ipcRenderer.invoke("image:analyzeCustomThumbnail", {
      imageBase64
    }),
    // [2026-03-14] referenceImage → referenceImages[] 변경: 캐릭터 시트 다중 참조이미지 지원
    generateScene: (projectId, sceneDescription, style, thumbnailStyle, referenceImages, customReferenceImage, overrideModel) => ipcRenderer.invoke("image:generateScene", {
      projectId,
      sceneDescription,
      style,
      thumbnailStyle,
      referenceImages,
      customReferenceImage,
      overrideModel
    }),
    // [2026-04-05] 4등분 그리드 이미지 생성 — 4K 16:9 → 4등분 크롭
    generateQuadScene: (projectId, scenePrompts, style, overrideModel, referenceImages) => ipcRenderer.invoke("image:generateQuadScene", {
      projectId,
      scenePrompts,
      style,
      overrideModel,
      referenceImages
    }),
    readAsBase64: (filePath) => ipcRenderer.invoke("image:readAsBase64", {
      filePath
    }),
    // [2026-03-14] 캐릭터 시트 전신 이미지 생성
    // [2026-03-27] customReferenceImage 파라미터 추가 — 레퍼런스 업로드 스타일 반영
    // [2026-04-02] imageModelId 파라미터 추가 — 렌더러에서 프로젝트별 모델 선택 전달
    generateCharacterSheet: (projectId, name, description, style, customReferenceImage, imageModelId) => ipcRenderer.invoke("image:generateCharacterSheet", {
      projectId,
      name,
      description,
      style,
      customReferenceImage,
      imageModelId
    }),
    // [2026-03-14] 캐릭터 이미지 직접 첨부 (프로젝트 폴더로 복사)
    attachCharacter: (projectId, sourcePath) => ipcRenderer.invoke("image:attachCharacter", {
      projectId,
      sourcePath
    }),
    // [2026-03-14] 진행 중인 이미지 생성 중단
    cancelGenerate: () => ipcRenderer.invoke("image:cancelGenerate")
  },
  // ========== 음성 생성 (TTS) ==========
  tts: {
    generate: (text, provider, options, projectId) => ipcRenderer.invoke("tts:generate", {
      text,
      provider,
      options,
      projectId
    }),
    // [2026-03-10] 진행 중인 TTS 생성 중단
    cancel: () => ipcRenderer.invoke("tts:cancel"),
    getVoices: (provider, language) => ipcRenderer.invoke("tts:getVoices", language ? {
      provider,
      language
    } : provider),
    getPreviewCache: (voiceModelId, voiceId) => ipcRenderer.invoke("tts:getPreviewCache", {
      voiceModelId,
      voiceId
    }),
    // [2026-03-25] 외부 preview URL fetch → data URL 변환
    fetchPreviewUrl: (url) => ipcRenderer.invoke("tts:fetchPreviewUrl", {
      url
    }),
    // [2026-03-24] 일괄 미리듣기 생성
    batchGeneratePreviews: (voiceModelIds) => ipcRenderer.invoke("tts:batchGeneratePreviews", {
      voiceModelIds
    }),
    onBatchPreviewProgress: (callback) => {
      const handler = (_, data) => callback(data);
      ipcRenderer.on("tts:batchPreviewProgress", handler);
      return () => ipcRenderer.removeListener("tts:batchPreviewProgress", handler);
    }
  },
  // ========== 프로젝트 (통합 저장) ==========
  project: {
    save: (data) => ipcRenderer.invoke("project:save", data),
    getList: () => ipcRenderer.invoke("project:getList"),
    get: (id) => ipcRenderer.invoke("project:get", id),
    delete: (id) => ipcRenderer.invoke("project:delete", id),
    recoverImages: (projectId, imageMapping) => ipcRenderer.invoke("project:recoverImages", {
      projectId,
      imageMapping
    }),
    migrateImages: () => ipcRenderer.invoke("project:migrateImages")
  },
  // ========== 라이브러리 ==========
  library: {
    save: (type, data) => ipcRenderer.invoke("library:save", {
      type,
      data
    }),
    getList: (type) => ipcRenderer.invoke("library:getList", type),
    get: (type, id) => ipcRenderer.invoke("library:get", {
      type,
      id
    }),
    delete: (type, id) => ipcRenderer.invoke("library:delete", {
      type,
      id
    })
  },
  // ========== 렌더링 ==========
  render: {
    video: (config) => ipcRenderer.invoke("render:video", config),
    mergeImageAudio: (imagePath, audioPath, outputPath, options) => ipcRenderer.invoke("render:mergeImageAudio", {
      imagePath,
      audioPath,
      outputPath,
      options
    }),
    generateSRT: (subtitles, outputPath) => ipcRenderer.invoke("render:generateSRT", {
      subtitles,
      outputPath
    }),
    cancel: () => ipcRenderer.invoke("render:cancel"),
    openFolder: (filePath, opts) => ipcRenderer.invoke("render:openFolder", filePath, opts),
    getDefaultDir: (projectId) => ipcRenderer.invoke("render:getDefaultDir", projectId),
    exportPremiereXML: (config) => ipcRenderer.invoke("render:exportPremiereXML", config),
    onProgress: (callback) => {
      const handler = (_, progress) => callback(progress);
      ipcRenderer.on("render:progress", handler);
      return () => ipcRenderer.removeListener("render:progress", handler);
    }
  },
  // ========== AI 영상 생성 ==========
  video: {
    generate: (provider, prompt, imageUrl, options, overrideModel, projectId) => ipcRenderer.invoke("video:generate", {
      provider,
      prompt,
      imageUrl,
      options,
      overrideModel,
      projectId
    }),
    buildPrompt: (sceneDescription, options) => ipcRenderer.invoke("video:buildPrompt", {
      sceneDescription,
      options
    }),
    getProviders: () => ipcRenderer.invoke("video:getProviders"),
    saveUploadedVideo: (buffer, filename, projectId) => ipcRenderer.invoke("video:saveUploaded", {
      buffer,
      filename,
      projectId
    }),
    // [2026-03-14] 진행 중인 영상 생성 중단
    cancelGenerate: () => ipcRenderer.invoke("video:cancelGenerate")
  },
  // ========== 타이포그래피 영상 ==========
  // [2026-04-22] 신규 — 타이포그래피 IPC 채널
  typography: {
    listTemplates: () => ipcRenderer.invoke("typography:listTemplates"),
    listFonts: () => ipcRenderer.invoke("typography:listFonts"),
    preview: (payload) => ipcRenderer.invoke("typography:preview", payload),
    cancel: (payload) => ipcRenderer.invoke("typography:cancel", payload),
    ensureWhisperModel: () => ipcRenderer.invoke("typography:ensureWhisperModel"),
    onProgress: (callback) => {
      const handler = (_e, data) => callback(data);
      ipcRenderer.on("typography:progress", handler);
      return () => ipcRenderer.removeListener("typography:progress", handler);
    }
  },
  // ========== 피드백 (의견보내기) ==========
  feedback: {
    collectDiagnostics: () => ipcRenderer.invoke("feedback:collectDiagnostics")
  },
  // ========== 업데이트 ==========
  updater: {
    check: () => ipcRenderer.invoke("updater:check"),
    download: () => ipcRenderer.invoke("updater:download"),
    install: () => ipcRenderer.invoke("updater:install"),
    getInfo: () => ipcRenderer.invoke("updater:getInfo"),
    getPreviousVersions: () => ipcRenderer.invoke("updater:getPreviousVersions"),
    rollback: (version) => ipcRenderer.invoke("updater:rollback", version),
    setAutoUpdate: (enabled) => ipcRenderer.invoke("updater:setAutoUpdate", enabled),
    onStatus: (callback) => {
      const handler = (_, status) => callback(status);
      ipcRenderer.on("updater:status", handler);
      return () => ipcRenderer.removeListener("updater:status", handler);
    }
  }
};
if (process.contextIsolated) {
  try {
    contextBridge.exposeInMainWorld("electron", api);
  } catch (error) {
    console.error("Failed to expose electron API:", error);
  }
} else {
  window.electron = api;
}