import {
  app,
  session,
  ipcMain,
  BrowserWindow,
  dialog,
  shell,
  screen
} from "electron";
import {
  createHash
} from "crypto";
import path, {
  join,
  resolve,
  normalize,
  dirname,
  extname,
  basename
} from "path";
import fs, {
  existsSync,
  renameSync,
  unlinkSync,
  readFileSync,
  writeFileSync,
  statSync,
  mkdirSync,
  cpSync
} from "fs";
import Store from "electron-store";
import pkg from "electron-updater";
import {
  readdir,
  rm,
  mkdir,
  readFile,
  writeFile,
  unlink,
  rename
} from "fs/promises";
import nodeMachineId from "node-machine-id";
import os from "os";
import {
  YoutubeTranscript
} from "youtube-transcript/dist/youtube-transcript.esm.js";
import {
  createServer as createServer$1
} from "node:net";
import {
  createServer
} from "node:http";
import {
  randomBytes
} from "node:crypto";
import {
  readFile as readFile$1
} from "node:fs/promises";
import sharp from "sharp";
import {
  URL as URL$1
} from "node:url";
import ffmpeg from "fluent-ffmpeg";
import ffmpegPath from "ffmpeg-static";
import ffprobePath from "ffprobe-static";
import {
  fileURLToPath
} from "url";
import "isomorphic-dompurify";
import __cjs_mod__ from "node:module";
const __filename = import.meta.filename;
const __dirname = import.meta.dirname;
const require2 = __cjs_mod__.createRequire(import.meta.url);
const is = {
  dev: !app.isPackaged
};
const platform = {
  isWindows: process.platform === "win32",
  isMacOS: process.platform === "darwin",
  isLinux: process.platform === "linux"
};
const electronApp = {
  setAppUserModelId(id) {
    if (platform.isWindows)
      app.setAppUserModelId(is.dev ? process.execPath : id);
  },
  setAutoLaunch(auto) {
    if (platform.isLinux)
      return false;
    const isOpenAtLogin = () => {
      return app.getLoginItemSettings().openAtLogin;
    };
    if (isOpenAtLogin() !== auto) {
      app.setLoginItemSettings({
        openAtLogin: auto,
        path: process.execPath
      });
      return isOpenAtLogin() === auto;
    } else {
      return true;
    }
  },
  skipProxy() {
    return session.defaultSession.setProxy({
      mode: "direct"
    });
  }
};
const optimizer = {
  watchWindowShortcuts(window, shortcutOptions) {
    if (!window)
      return;
    const {
      webContents
    } = window;
    const {
      escToCloseWindow = false, zoom = false
    } = shortcutOptions || {};
    webContents.on("before-input-event", (event, input) => {
      if (input.type === "keyDown") {
        if (!is.dev) {
          if (input.code === "KeyR" && (input.control || input.meta))
            event.preventDefault();
        } else {
          if (input.code === "F12") {
            if (webContents.isDevToolsOpened()) {
              webContents.closeDevTools();
            } else {
              webContents.openDevTools({
                mode: "undocked"
              });
              console.log("Open dev tool...");
            }
          }
        }
        if (escToCloseWindow) {
          if (input.code === "Escape" && input.key !== "Process") {
            window.close();
            event.preventDefault();
          }
        }
        if (!zoom) {
          if (input.code === "Minus" && (input.control || input.meta))
            event.preventDefault();
          if (input.code === "Equal" && input.shift && (input.control || input.meta))
            event.preventDefault();
        }
      }
    });
  },
  registerFramelessWindowIpc() {
    ipcMain.on("win:invoke", (event, action) => {
      const win = BrowserWindow.fromWebContents(event.sender);
      if (win) {
        if (action === "show") {
          win.show();
        } else if (action === "showInactive") {
          win.showInactive();
        } else if (action === "min") {
          win.minimize();
        } else if (action === "max") {
          const isMaximized = win.isMaximized();
          if (isMaximized) {
            win.unmaximize();
          } else {
            win.maximize();
          }
        } else if (action === "close") {
          win.close();
        }
      }
    });
  }
};

function createSafeStore(options = {}) {
  try {
    return new Store(options);
  } catch (err) {
    const msg = String(err?.message || "");
    const isCorrupt = err instanceof SyntaxError || /Unexpected token|is not valid JSON|JSON\.parse|unable to decrypt|bad decrypt/i.test(msg);
    if (!isCorrupt) throw err;
    const name = options.name || "config";
    const cwd = options.cwd || app.getPath("userData");
    const filePath = join(cwd, `${name}.json`);
    console.error(`[설정복구] 깨진 설정 파일 감지: ${filePath}`);
    console.error(`[설정복구] 에러: ${msg}`);
    try {
      if (existsSync(filePath)) {
        const backupPath = `${filePath}.corrupted-${Date.now()}.bak`;
        try {
          renameSync(filePath, backupPath);
          console.error(`[설정복구] 원본 백업: ${backupPath}`);
        } catch {
          unlinkSync(filePath);
          console.error(`[설정복구] 원본 삭제: ${filePath}`);
        }
      }
    } catch (fsErr) {
      console.error("[설정복구] 파일 처리 실패:", fsErr?.message);
    }
    return new Store(options);
  }
}
const SHARED_KEYS = /* @__PURE__ */ new Set([
  "updateBackups",
  "pendingRollback",
  // 업데이트 롤백 (앱 단위)
  "_migrated_v2",
  "storeCleanedV2",
  "lastUserId",
  // 오프라인 시 마지막 유저 식별용
  "lastUserFolder"
  // [2026-04-14] 이메일 prefix 폴더명
]);

function createUserKey(userId) {
  return createHash("sha256").update(`ai-pd-user-${userId}-${app.getPath("appData")}`).digest("hex").substring(0, 32);
}
class StoreManager {
  constructor(sharedStore2) {
    this.shared = sharedStore2;
    this.user = null;
    this._userId = null;
    this._userFolder = null;
  }
  /** 현재 활성 userId 반환 */
  getCurrentUserId() {
    return this._userId;
  }
  /** [2026-04-14] 폴더용 이름 반환 (이메일 prefix 또는 userId 폴백) */
  getUserFolder() {
    return this._userFolder || this._userId;
  }
  /**
   * [설명] 유저 스토어 활성화 (로그인 시 호출)
   * @param {number|string} userId
   */
  activateUser(userId, email) {
    if (!userId) return;
    const id = String(userId);
    if (this._userId === id && this.user) return;
    this._userId = id;
    if (email) {
      const prefix = String(email).split("@")[0].replace(/[<>:"/\\|?*]/g, "_");
      this._userFolder = prefix;
      this.shared.set("lastUserFolder", prefix);
    } else {
      this._userFolder = this.shared.get("lastUserFolder") || null;
    }
    this.user = createSafeStore({
      encryptionKey: createUserKey(id),
      name: `config-user-${id}`
    });
    this.shared.set("lastUserId", id);
    console.log(`[StoreManager] 유저 스토어 활성화: ${id} (폴더: ${this._userFolder})`);
  }
  /**
   * [설명] 유저 스토어 비활성화 (로그아웃 시 호출)
   * 유저 데이터는 삭제하지 않음 (다음 로그인 시 복원)
   */
  deactivateUser() {
    console.log(`[StoreManager] 유저 스토어 비활성화: ${this._userId}`);
    this.user = null;
    this._userId = null;
  }
  /**
   * [설명] 오프라인 시 마지막 유저 스토어 복원
   * @returns {boolean} 복원 성공 여부
   */
  restoreLastUser() {
    const lastId = this.shared.get("lastUserId");
    if (!lastId) return false;
    this.activateUser(lastId);
    return true;
  }
  // ===== electron-store 호환 인터페이스 =====
  get(key, defaultValue) {
    if (SHARED_KEYS.has(key)) {
      return this.shared.get(key, defaultValue);
    }
    if (!this.user) return defaultValue !== void 0 ? defaultValue : void 0;
    return this.user.get(key, defaultValue);
  }
  set(key, value) {
    if (SHARED_KEYS.has(key)) {
      this.shared.set(key, value);
      return;
    }
    if (!this.user) {
      console.warn(`[StoreManager] 유저 스토어 없음, set 무시: ${key}`);
      return;
    }
    this.user.set(key, value);
  }
  delete(key) {
    if (SHARED_KEYS.has(key)) {
      this.shared.delete(key);
      return;
    }
    if (!this.user) return;
    this.user.delete(key);
  }
  has(key) {
    if (SHARED_KEYS.has(key)) {
      return this.shared.has(key);
    }
    if (!this.user) return false;
    return this.user.has(key);
  }
}
let _instance = null;

function setStoreManagerInstance(mgr) {
  _instance = mgr;
}

function getCurrentUserId() {
  return _instance?.getCurrentUserId() || null;
}

function getUserFolder() {
  return _instance?.getUserFolder() || null;
}
const storeManager = /* @__PURE__ */ Object.freeze( /* @__PURE__ */ Object.defineProperty({
  __proto__: null,
  SHARED_KEYS,
  StoreManager,
  getCurrentUserId,
  getUserFolder,
  setStoreManagerInstance
}, Symbol.toStringTag, {
  value: "Module"
}));
const {
  autoUpdater
} = pkg;
const store$1 = createSafeStore({
  name: "updater-config",
  encryptionKey: "ai-pd-secure-key-2024"
});
const getBackupDir = () => join(app.getPath("userData"), "backups");

function initUpdater(mainWindow2) {
  cleanupUpdateCache();
  autoUpdater.autoDownload = true;
  autoUpdater.autoInstallOnAppQuit = true;
  autoUpdater.on("checking-for-update", () => {
    sendStatusToWindow(mainWindow2, {
      status: "checking"
    });
  });
  autoUpdater.on("update-available", (info) => {
    sendStatusToWindow(mainWindow2, {
      status: "available",
      version: info.version,
      releaseNotes: info.releaseNotes,
      releaseDate: info.releaseDate
    });
  });
  autoUpdater.on("update-not-available", (info) => {
    sendStatusToWindow(mainWindow2, {
      status: "not-available",
      version: info.version
    });
  });
  autoUpdater.on("download-progress", (progressObj) => {
    sendStatusToWindow(mainWindow2, {
      status: "downloading",
      percent: progressObj.percent,
      bytesPerSecond: progressObj.bytesPerSecond,
      transferred: progressObj.transferred,
      total: progressObj.total
    });
  });
  autoUpdater.on("update-downloaded", (info) => {
    sendStatusToWindow(mainWindow2, {
      status: "downloaded",
      version: info.version
    });
  });
  autoUpdater.on("error", (error) => {
    sendStatusToWindow(mainWindow2, {
      status: "error",
      error: error.message
    });
  });
}
async function cleanupUpdateCache() {
  try {
    const cacheDir = join(app.getPath("home"), "AppData", "Local", "ai-pd-updater", "pending");
    if (!existsSync(cacheDir)) return;
    const files = await readdir(cacheDir);
    if (files.length === 0) return;
    await rm(cacheDir, {
      recursive: true,
      force: true
    });
    console.log(`[updater] update cache cleaned (${files.length} files)`);
  } catch (error) {
    console.error("[updater] cache cleanup failed:", error.message);
  }
}

function sendStatusToWindow(mainWindow2, data) {
  if (mainWindow2 && !mainWindow2.isDestroyed()) {
    mainWindow2.webContents.send("updater:status", data);
  }
}
async function checkForUpdates() {
  try {
    const result = await autoUpdater.checkForUpdates();
    return {
      success: true,
      updateAvailable: result?.updateInfo?.version !== app.getVersion(),
      currentVersion: app.getVersion(),
      latestVersion: result?.updateInfo?.version || app.getVersion()
    };
  } catch (error) {
    console.error("[updater] 업데이트 확인 실패:", error);
    return {
      success: false,
      error: error.message,
      currentVersion: app.getVersion()
    };
  }
}
async function downloadUpdate() {
  try {
    await backupCurrentVersion();
    await autoUpdater.downloadUpdate();
    return {
      success: true
    };
  } catch (error) {
    console.error("[updater] 업데이트 다운로드 실패:", error);
    return {
      success: false,
      error: error.message
    };
  }
}

function installUpdate() {
  autoUpdater.quitAndInstall(false, true);
}
async function backupCurrentVersion() {
  try {
    const backupDir = getBackupDir();
    const currentVersion = app.getVersion();
    const versionBackupDir = join(backupDir, `v${currentVersion}`);
    await mkdir(versionBackupDir, {
      recursive: true
    });
    const backupMeta = {
      version: currentVersion,
      backupDate: ( /* @__PURE__ */ new Date()).toISOString(),
      appPath: app.getAppPath()
    };
    const backups = store$1.get("updateBackups", []);
    backups.unshift(backupMeta);
    if (backups.length > 3) {
      const oldBackup = backups.pop();
      const oldBackupDir = join(backupDir, `v${oldBackup.version}`);
      if (existsSync(oldBackupDir)) {
        await rm(oldBackupDir, {
          recursive: true,
          force: true
        });
      }
    }
    store$1.set("updateBackups", backups);
    return {
      success: true
    };
  } catch (error) {
    console.error("[updater] 백업 실패:", error);
    return {
      success: false,
      error: error.message
    };
  }
}

function getPreviousVersions() {
  const backups = store$1.get("updateBackups", []);
  return backups.map((b) => ({
    version: b.version,
    backupDate: b.backupDate
  }));
}
async function rollbackToVersion(version) {
  try {
    const backups = store$1.get("updateBackups", []);
    const backup = backups.find((b) => b.version === version);
    if (!backup) {
      return {
        success: false,
        error: "해당 버전의 백업을 찾을 수 없습니다."
      };
    }
    store$1.set("pendingRollback", {
      targetVersion: version,
      requestedAt: ( /* @__PURE__ */ new Date()).toISOString()
    });
    return {
      success: true,
      message: `v${version}으로 롤백이 예약되었습니다. 앱을 재시작하면 적용됩니다.`
    };
  } catch (error) {
    console.error("[updater] 롤백 실패:", error);
    return {
      success: false,
      error: error.message
    };
  }
}

function getUpdateInfo() {
  return {
    currentVersion: app.getVersion(),
    previousVersions: getPreviousVersions(),
    autoUpdate: store$1.get("autoUpdate", true)
  };
}

function setAutoUpdate(enabled) {
  store$1.set("autoUpdate", enabled);
  autoUpdater.autoDownload = enabled;
  return {
    success: true
  };
}

function verifyIntegrity() {
  if (!app.isPackaged) return true;
  try {
    const integrityPath = join(__dirname, "integrity.dat");
    const encoded = readFileSync(integrityPath, "utf-8");
    const expected = JSON.parse(Buffer.from(encoded, "base64").toString("utf-8"));
    const mainPath = join(__dirname, "index.js");
    const mainContent = readFileSync(mainPath);
    const actualHash = createHash("sha256").update(mainContent).digest("hex");
    if (actualHash !== expected.m) {
      console.error("[Integrity] 메인 프로세스 해시 불일치 — 변조 감지");
      return false;
    }
    return true;
  } catch (error) {
    console.error("[Integrity] 검증 실패:", error.message);
    return false;
  }
}

function exitOnTamper() {
  dialog.showErrorBox(
    "앱 무결성 오류",
    "앱 파일이 변조되었습니다.\n공식 사이트(aipd.video)에서 다시 다운로드해주세요."
  );
  app.exit(1);
}
const MAX_LINES = 200;
const logBuffer = [];
const originalLog = console.log.bind(console);
const originalError = console.error.bind(console);
const originalWarn = console.warn.bind(console);

function pushLog(level, args) {
  const line = `[${(/* @__PURE__ */ new Date()).toISOString()}] [${level}] ${args.map(
    (a) => typeof a === "object" ? JSON.stringify(a, null, 0) : String(a)
  ).join(" ")}`;
  logBuffer.push(line);
  if (logBuffer.length > MAX_LINES) logBuffer.shift();
}

function initLogBuffer() {
  console.log = (...args) => {
    pushLog("LOG", args);
    originalLog(...args);
  };
  console.error = (...args) => {
    pushLog("ERR", args);
    originalError(...args);
  };
  console.warn = (...args) => {
    pushLog("WRN", args);
    originalWarn(...args);
  };
  originalLog("[logBuffer] 로그 버퍼링 시작 (최대", MAX_LINES, "줄)");
}

function getRecentLogs() {
  return logBuffer.join("\n");
}

function registerWindowHandlers(mainWindow2) {
  ipcMain.on("window:minimize", () => {
    mainWindow2?.minimize();
  });
  ipcMain.on("window:maximize", () => {
    if (mainWindow2?.isMaximized()) {
      mainWindow2.unmaximize();
    } else {
      mainWindow2?.maximize();
    }
  });
  ipcMain.on("window:close", () => {
    mainWindow2?.close();
  });
  ipcMain.handle("shell:openExternal", async (_, url) => {
    if (typeof url === "string" && url.startsWith("https://")) {
      await shell.openExternal(url);
    }
  });
}
const SAAS_API_BASE$1 = process.env.SAAS_API_BASE || "https://aipd.video/api/saas";
const CATEGORY_INFO = {
  llm: {
    label: "텍스트 생성",
    unit: "텍스트 1만토큰 기준 (약 2~30분 분량)"
  },
  image: {
    label: "이미지 생성",
    unit: "이미지 1개 생성 기준"
  },
  video: {
    label: "영상 생성",
    unit: "영상 1개 생성 기준"
  },
  voice: {
    label: "음성 생성",
    unit: "음성 1만자 기준 (약 2~30분 분량)"
  },
  // [2026-04-22] 타이포그래피 영상 카테고리 — typography_v1만 고객 UI 표시, typography_svg_v1은 내부 전용
  typography: {
    label: "타이포그래피 영상",
    unit: "타이포그래피 영상 1개 생성 기준"
  }
};
const MODEL_ROUTING = {
  // [2026-04-04] GPT Image 지원 해상도: 1024x1024, 1536x1024, 1024x1536만 가능
  "r-gpt-image": {
    width: 1536,
    height: 1024,
    noNegativePrompt: true,
    providerSettings: {
      openai: {
        quality: "low",
        background: "opaque"
      }
    }
  },
  // [2026-04-04] SD3 — 1344x768 (64배수, 7:4 ≈ 16:9), 크롭 불필요
  "r-sd3": {
    width: 1344,
    height: 768
  },
  // [2026-04-05] quadCapable: 배치 생성 시 4K 2x2 그리드 → 4등분 크롭 지원
  "gemini-nano-banana-pro": {
    textCapable: true,
    quadCapable: true
  },
  "nano-banana-pro-4k": {
    textCapable: true,
    quadCapable: true
  },
  // [2026-04-04] Wan 2.6 Flash 720p (seedance-hd 대체)
  "r-wan-2.6-flash": {
    width: 1280,
    height: 720
  },
  "seedance-fhd": {
    width: 1920,
    height: 1088
  },
  "kling-2.5-turbo-pro": {
    width: 1280,
    height: 720
  },
  "r-veo-3.1-fast": {
    width: 1280,
    height: 720
  }
};
Object.fromEntries(
  Object.entries(CATEGORY_INFO).map(([k, v]) => [k, {
    ...v,
    options: []
  }])
);
let _serverModelCache = {};

function setSaasModelKeyMap(serverModels) {
  if (!serverModels || serverModels.length === 0) return;
  _serverModelCache = {};
  for (const sm of serverModels) {
    if (sm.model_key) _serverModelCache[sm.model_key] = sm;
  }
}
const SAAS_API_BASE = typeof process !== "undefined" && process.env?.SAAS_API_BASE || "https://aipd.video/api/saas";

function resolveSaasProxyConfig(type, modelKey, userId) {
  const routing = MODEL_ROUTING[modelKey] || {};
  return {
    provider: "proxy",
    proxyUrl: `${SAAS_API_BASE}/proxy/${type}`,
    userId,
    modelKey,
    ...routing.width && {
      width: routing.width
    },
    ...routing.height && {
      height: routing.height
    },
    ...routing.noNegativePrompt && {
      noNegativePrompt: true
    },
    ...routing.providerSettings && {
      providerSettings: routing.providerSettings
    },
    ...routing.textCapable && {
      textCapable: true
    },
    ...routing.quadCapable && {
      quadCapable: true
    }
  };
}

function getVoiceProvider(modelKey) {
  const cached = _serverModelCache[modelKey];
  if (cached?.provider) return cached.provider;
  if (modelKey?.includes("elevenlabs")) return "elevenlabs";
  if (modelKey?.includes("gemini") && modelKey?.includes("tts")) return "gemini-tts";
  return "google";
}

function getModelConfig(_category, modelKey) {
  const routing = MODEL_ROUTING[modelKey] || {};
  const cached = _serverModelCache[modelKey];
  if (!cached && !Object.keys(routing).length) return null;
  return {
    id: modelKey,
    ...routing
  };
}
let _currentTopic = "";

function setCurrentTopic(topic) {
  _currentTopic = topic || "";
}

function getCurrentTopic() {
  return _currentTopic;
}
let _sessionToken = "";

function setSessionToken(token) {
  _sessionToken = token || "";
}

function getHeaders() {
  const headers = {
    "Content-Type": "application/json"
  };
  if (_sessionToken) headers["Authorization"] = `Bearer ${_sessionToken}`;
  return headers;
}
async function proxyImageGenerate(userId, modelKey, prompt, options = {}, signal = null) {
  try {
    const {
      feature,
      topic,
      custom_prompt,
      ...rest
    } = options;
    const res = await fetch(`${SAAS_API_BASE$1}/proxy/image`, {
      method: "POST",
      headers: getHeaders(),
      body: JSON.stringify({
        user_id: userId,
        model_key: modelKey,
        prompt,
        feature: feature || "이미지 생성",
        topic: topic || _currentTopic || void 0,
        custom_prompt: custom_prompt || void 0,
        ...rest
      }),
      ...signal ? {
        signal
      } : {}
    });
    const data = await res.json();
    if (!data.success) {
      return {
        success: false,
        error: data.error || "이미지 생성 실패",
        error_code: data.error_code
      };
    }
    return {
      success: true,
      result: data.result,
      // [2026-04-05] charged_count: 4등분 시 실제 과금된 씬 수
      chargedCount: data.charged_count,
      credits: data.total_credits != null ? {
        monthly: data.monthly_credits,
        topup: data.topup_credits,
        total: data.total_credits,
        cost: data.cost
      } : void 0
    };
  } catch (err) {
    console.error("[proxyImageGenerate] 오류:", err.message);
    return {
      success: false,
      error: "서버 연결 실패: " + err.message
    };
  }
}
async function proxyVideoGenerate(userId, modelKey, prompt, options = {}) {
  try {
    const {
      feature,
      topic,
      custom_prompt,
      ...rest
    } = options;
    const res = await fetch(`${SAAS_API_BASE$1}/proxy/video`, {
      method: "POST",
      headers: getHeaders(),
      body: JSON.stringify({
        user_id: userId,
        model_key: modelKey,
        prompt,
        feature: feature || "영상 생성",
        topic: topic || _currentTopic || void 0,
        custom_prompt: custom_prompt || void 0,
        ...rest
      })
    });
    const data = await res.json();
    if (!data.success) {
      return {
        success: false,
        error: data.error || "영상 생성 실패",
        error_code: data.error_code
      };
    }
    return {
      success: true,
      result: data.result,
      credits: data.total_credits != null ? {
        monthly: data.monthly_credits,
        topup: data.topup_credits,
        total: data.total_credits,
        cost: data.cost
      } : void 0
    };
  } catch (err) {
    console.error("[proxyVideoGenerate] 오류:", err.message);
    return {
      success: false,
      error: "서버 연결 실패: " + err.message
    };
  }
}
async function proxyTtsGenerate(userId, modelKey, text, options = {}, signal = null) {
  try {
    const {
      feature,
      topic,
      custom_prompt,
      with_timestamps,
      ...rest
    } = options;
    const res = await fetch(`${SAAS_API_BASE$1}/proxy/tts`, {
      method: "POST",
      headers: getHeaders(),
      body: JSON.stringify({
        user_id: userId,
        model_key: modelKey,
        text,
        feature: feature || "음성 생성",
        topic: topic || _currentTopic || void 0,
        custom_prompt: custom_prompt || void 0,
        // [2026-04-22] timestamp 요청 옵션 — ElevenLabs/Google Cloud TTS만 지원
        ...with_timestamps ? {
          with_timestamps: true
        } : {},
        ...rest
      }),
      // [2026-04-03] 중단 버튼 즉시 반영 — AbortController signal 연결
      ...signal ? {
        signal
      } : {}
    });
    const data = await res.json();
    if (!data.success) {
      return {
        success: false,
        error: data.error || "TTS 생성 실패",
        error_code: data.error_code
      };
    }
    return {
      success: true,
      result: data.result,
      credits: data.total_credits != null ? {
        monthly: data.monthly_credits,
        topup: data.topup_credits,
        total: data.total_credits,
        cost: data.cost
      } : void 0
    };
  } catch (err) {
    if (err.name === "AbortError") throw err;
    console.error("[proxyTtsGenerate] 오류:", err.message);
    return {
      success: false,
      error: "서버 연결 실패: " + err.message
    };
  }
}
async function proxyTextWithImage(userId, modelKey, prompt, imageBase64, imageMime = "image/png", options = {}) {
  try {
    const res = await fetch(`${SAAS_API_BASE$1}/proxy/text`, {
      method: "POST",
      headers: getHeaders(),
      body: JSON.stringify({
        user_id: userId,
        model_key: modelKey,
        prompt,
        image_base64: imageBase64,
        image_mime: imageMime,
        system_prompt: options.system_prompt,
        feature: options.feature || "이미지 분석",
        topic: options.topic || _currentTopic || void 0
      })
    });
    const data = await res.json();
    if (!data.success) {
      return {
        success: false,
        error: data.error || "이미지 분석 실패",
        error_code: data.error_code
      };
    }
    return {
      success: true,
      text: data.result?.text || "",
      credits: data.total_credits != null ? {
        monthly: data.monthly_credits,
        topup: data.topup_credits,
        total: data.total_credits,
        cost: data.cost
      } : void 0
    };
  } catch (err) {
    console.error("[proxyTextWithImage] 오류:", err.message);
    return {
      success: false,
      error: "서버 연결 실패: " + err.message
    };
  }
}
async function proxyGetVoices(userId, provider = "elevenlabs") {
  try {
    const res = await fetch(`${SAAS_API_BASE$1}/proxy/voices`, {
      method: "POST",
      headers: getHeaders(),
      body: JSON.stringify({
        user_id: userId,
        provider
      })
    });
    const data = await res.json();
    if (!data.success) {
      return {
        success: false,
        error: data.error || "음성 목록 조회 실패",
        error_code: data.error_code
      };
    }
    return {
      success: true,
      voices: data.voices || []
    };
  } catch (err) {
    console.error("[proxyGetVoices] 오류:", err.message);
    return {
      success: false,
      error: "서버 연결 실패: " + err.message
    };
  }
}
async function proxyTypographyDirection(userId, payload = {}) {
  try {
    const res = await fetch(`${SAAS_API_BASE$1}/proxy/typography-direction`, {
      method: "POST",
      headers: getHeaders(),
      body: JSON.stringify({
        user_id: userId,
        ...payload
      })
    });
    const data = await res.json();
    if (!data.success) {
      return {
        success: false,
        error: data.error || "연출 JSON 생성 실패",
        error_code: data.error_code
      };
    }
    return {
      success: true,
      direction: data.result?.direction || data.direction || null,
      credits: data.total_credits != null ? {
        monthly: data.monthly_credits,
        topup: data.topup_credits,
        total: data.total_credits,
        cost: data.cost
      } : void 0
    };
  } catch (err) {
    console.error("[proxyTypographyDirection] 오류:", err.message);
    return {
      success: false,
      error: "서버 연결 실패: " + err.message
    };
  }
}
async function proxyTypographyHtml(userId, payload = {}) {
  try {
    const res = await fetch(`${SAAS_API_BASE$1}/proxy/typography-html`, {
      method: "POST",
      headers: getHeaders(),
      body: JSON.stringify({
        user_id: userId,
        ...payload
      })
    });
    const data = await res.json();
    if (!data.success) {
      return {
        success: false,
        error: data.error || "HTML 생성 실패",
        error_code: data.error_code
      };
    }
    return {
      success: true,
      html: data.result?.html || null,
      // [2026-04-25] flat-illust 전용: AI 일러스트 SVG (글자는 클라 React가 처리)
      illustSvg: data.result?.illustSvg || null,
      credits: data.total_credits != null ? {
        monthly: data.monthly_credits,
        topup: data.topup_credits,
        total: data.total_credits,
        cost: data.cost
      } : void 0
    };
  } catch (err) {
    console.error("[proxyTypographyHtml] 오류:", err.message);
    return {
      success: false,
      error: "서버 연결 실패: " + err.message
    };
  }
}
const AUTH_PAGE_URL = process.env.AUTH_PAGE_URL || "https://aipd.video/auth/electron";
async function saasApi$1(endpoint, body) {
  const res = await fetch(`${SAAS_API_BASE$1}${endpoint}`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json"
    },
    body: JSON.stringify(body)
  });
  return res.json();
}
async function authenticateWithToken(store2, token, machineId, deviceName, deviceOs) {
  try {
    const result = await saasApi$1("/auth", {
      google_id_token: token,
      machine_id: machineId,
      device_name: deviceName,
      device_os: deviceOs
    });
    if (result.success) {
      if (store2.activateUser) store2.activateUser(result.user_id, result.email);
      store2.set("saas_token", token);
      store2.set("saas_user_id", result.user_id);
      if (result.session_token) {
        store2.set("saas_session_token", result.session_token);
        setSessionToken(result.session_token);
      }
      store2.set("saas_email", result.email);
      store2.set("saas_name", result.name);
      store2.set("saas_picture", result.picture);
      if (result.models) {
        store2.set("saas_models", result.models);
        setSaasModelKeyMap(result.models);
      }
    }
    return result;
  } catch (err) {
    console.error("[saasAuth] 인증 실패:", err);
    return {
      success: false,
      error: "서버 연결 실패"
    };
  }
}
async function validateSession(store2) {
  const token = store2.get("saas_token");
  const userId = store2.get("saas_user_id");
  if (!token || !userId) return false;
  try {
    const sessionToken = store2.get("saas_session_token");
    const headers = {
      "Content-Type": "application/json"
    };
    if (sessionToken) headers["Authorization"] = `Bearer ${sessionToken}`;
    const res = await fetch(`${SAAS_API_BASE$1}/subscription`, {
      method: "POST",
      headers,
      body: JSON.stringify({
        action: "status",
        user_id: userId
      })
    });
    const result = await res.json();
    return result.success;
  } catch {
    return !!token;
  }
}

function logout$1(store2) {
  store2.delete("saas_token");
  store2.delete("saas_session_token");
  store2.delete("saas_user_id");
  store2.delete("saas_email");
  store2.delete("saas_name");
  store2.delete("saas_picture");
  store2.delete("saas_models");
  if (store2.deactivateUser) store2.deactivateUser();
}

function getAuthPageUrl() {
  return AUTH_PAGE_URL;
}

function getUserInfo(store2) {
  return {
    userId: store2.get("saas_user_id"),
    email: store2.get("saas_email"),
    name: store2.get("saas_name"),
    picture: store2.get("saas_picture"),
    token: store2.get("saas_token")
  };
}

function registerAuthHandlers(store2, mainWindow2) {
  ipcMain.handle("auth:openGoogleLogin", async () => {
    shell.openExternal(getAuthPageUrl());
    return {
      success: true
    };
  });
  ipcMain.handle("auth:authenticateWithToken", async (_, token) => {
    try {
      const machineId = await nodeMachineId.machineId();
      const deviceName = os.hostname();
      const deviceOs = `${os.platform()} ${os.release()}`;
      const result = await authenticateWithToken(store2, token, machineId, deviceName, deviceOs);
      if (result.success && mainWindow2) {
        mainWindow2.webContents.send("auth:loginSuccess", {
          userId: result.user_id,
          email: result.email,
          name: result.name,
          picture: result.picture
        });
      }
      return result;
    } catch (err) {
      console.error("[Auth] 토큰 인증 실패:", err);
      return {
        success: false,
        error: "인증 실패"
      };
    }
  });
  ipcMain.handle("auth:getSession", async () => {
    const isValid = await validateSession(store2);
    if (!isValid) return null;
    return getUserInfo(store2);
  });
  ipcMain.handle("auth:logout", async () => {
    logout$1(store2);
    return {
      success: true
    };
  });
  ipcMain.handle("auth:getUserInfo", async () => {
    return getUserInfo(store2);
  });
}
let _store = null;

function _getSubHeaders() {
  const headers = {
    "Content-Type": "application/json"
  };
  const token = _store?.get("saas_session_token");
  if (token) headers["Authorization"] = `Bearer ${token}`;
  return headers;
}
async function saasApi(endpoint, body) {
  const res = await fetch(`${SAAS_API_BASE$1}${endpoint}`, {
    method: "POST",
    headers: _getSubHeaders(),
    body: JSON.stringify(body)
  });
  return res.json();
}

function registerSubscriptionHandlers(store2, mainWindow2) {
  _store = store2;
  const cachedSessionToken = store2.get("saas_session_token");
  if (cachedSessionToken) setSessionToken(cachedSessionToken);
  const cachedModels = store2.get("saas_models");
  const hasRequiredPlanKey = Array.isArray(cachedModels) && cachedModels.length > 0 && "required_plan_key" in (cachedModels[0] || {});
  if (cachedModels && !hasRequiredPlanKey) {
    store2.delete("saas_models");
  } else if (cachedModels) {
    setSaasModelKeyMap(cachedModels);
  }
  const getUserId = () => store2.get("saas_user_id");
  ipcMain.handle("subscription:login", async (_, googleIdToken, machineId, deviceName, deviceOs) => {
    try {
      const result = await saasApi("/auth", {
        google_id_token: googleIdToken,
        machine_id: machineId,
        device_name: deviceName,
        device_os: deviceOs
      });
      if (result.success) {
        store2.set("saas_user_id", result.user_id);
        store2.set("saas_email", result.email);
        store2.set("saas_name", result.name);
        store2.set("saas_picture", result.picture);
        if (result.session_token) {
          store2.set("saas_session_token", result.session_token);
          setSessionToken(result.session_token);
        }
      }
      return result;
    } catch (error) {
      console.error("[Subscription] 로그인 실패:", error);
      return {
        success: false,
        error: "서버 연결 실패"
      };
    }
  });
  ipcMain.handle("subscription:getStatus", async () => {
    try {
      const userId = getUserId();
      if (!userId) return {
        success: false,
        error: "로그인 필요"
      };
      const result = await saasApi("/subscription", {
        action: "status",
        user_id: userId
      });
      if (!result.success) return result;
      if (result.suspended === true) {
        mainWindow2?.webContents?.send("auth:suspended", true);
      }
      if (result.models) {
        store2.set("saas_models", result.models);
        setSaasModelKeyMap(result.models);
      }
      const sub = result.subscription;
      if (!sub) {
        const topup = result.topupCredits || 0;
        mainWindow2?.webContents?.send("credits-updated", {
          monthly: 0,
          topup,
          total: topup
        });
        return {
          success: true,
          plan: null,
          status: "none",
          topupCredits: topup,
          totalCredits: topup,
          monthlyCredits: 0,
          plans: result.plans,
          topupTiers: result.topupTiers
        };
      }
      mainWindow2?.webContents?.send("credits-updated", {
        monthly: sub.monthly_credits || 0,
        topup: sub.topup_credits || 0,
        total: sub.total_credits || 0
      });
      return {
        success: true,
        plan: sub.plan_key,
        planName: sub.plan_name,
        billingCycle: sub.billing_cycle,
        status: sub.status,
        monthlyCredits: sub.monthly_credits,
        topupCredits: sub.topup_credits,
        totalCredits: sub.total_credits,
        planMonthlyCredits: sub.plan_monthly_credits,
        features: sub.features,
        nextPaymentAt: sub.next_payment_at,
        creditsResetAt: sub.credits_reset_at,
        expiresAt: sub.expires_at,
        price: sub.price,
        pendingPlan: sub.pending_plan,
        pendingPlanName: sub.pending_plan_name,
        // [2026-04-10] 주기 변경 예약 — 월→연/연→월 등
        pendingBillingCycle: sub.pending_billing_cycle || null,
        // [2026-04-25] 업그레이드 결제 대기 — 폴링이 결제 성공/실패 감지에 사용
        pendingUpgradePlan: sub.pending_upgrade_plan || null,
        pendingUpgradeCycle: sub.pending_upgrade_cycle || null,
        plans: result.plans,
        models: result.models,
        topupTiers: result.topupTiers
      };
    } catch (error) {
      console.error("[Subscription] 상태 조회 실패:", error);
      return {
        success: false,
        error: "서버 연결 실패"
      };
    }
  });
  ipcMain.handle("subscription:getModels", async () => {
    const cached = store2.get("saas_models");
    const isFreshCache = Array.isArray(cached) && cached.length > 0 && "required_plan_key" in (cached[0] || {});
    if (isFreshCache) {
      setSaasModelKeyMap(cached);
      return cached;
    }
    const userId = getUserId();
    if (!userId) return cached || [];
    try {
      const result = await saasApi("/subscription", {
        action: "status",
        user_id: userId
      });
      if (result.models) {
        store2.set("saas_models", result.models);
        setSaasModelKeyMap(result.models);
        return result.models;
      }
    } catch {}
    return cached || [];
  });
  ipcMain.handle("subscription:getFeatures", async () => {
    const cached = store2.get("saas_features");
    const cachedAt = store2.get("saas_features_at") || 0;
    if (cached && Array.isArray(cached) && Date.now() - cachedAt < 5 * 60 * 1e3) {
      return cached;
    }
    try {
      const res = await fetch(`${SAAS_API_BASE$1}/features`, {
        headers: {
          "Content-Type": "application/json"
        }
      });
      const result = await res.json();
      if (result.success && Array.isArray(result.features)) {
        store2.set("saas_features", result.features);
        store2.set("saas_features_at", Date.now());
        return result.features;
      }
    } catch (error) {
      console.error("[Subscription] 기능 목록 조회 실패:", error);
    }
    return cached || [];
  });
  ipcMain.handle("subscription:subscribe", async (_, planKey, billingCycle) => {
    try {
      const userId = getUserId();
      if (!userId) return {
        success: false,
        error: "로그인 필요"
      };
      const result = await saasApi("/subscription", {
        action: "subscribe",
        user_id: userId,
        plan_key: planKey,
        billing_cycle: billingCycle || "monthly"
      });
      if (result.checkout_url) {
        shell.openExternal(result.checkout_url);
      }
      return result;
    } catch (error) {
      console.error("[Subscription] 구독 시작 실패:", error);
      return {
        success: false,
        error: "구독 시작에 실패했습니다."
      };
    }
  });
  ipcMain.handle("subscription:changePlan", async (_, newPlanKey, billingCycle) => {
    try {
      const userId = getUserId();
      if (!userId) return {
        success: false,
        error: "로그인 필요"
      };
      const result = await saasApi("/subscription", {
        action: "change",
        user_id: userId,
        plan_key: newPlanKey,
        billing_cycle: billingCycle || "monthly"
      });
      if (result.checkout_url) {
        shell.openExternal(result.checkout_url);
      }
      if (result.success && !result.checkout_url) {
        try {
          const balance = await saasApi("/credit", {
            action: "balance",
            user_id: userId
          });
          mainWindow2?.webContents?.send("credits-updated", {
            monthly: balance.monthly_credits || 0,
            topup: balance.topup_credits || 0,
            total: balance.total_credits || 0
          });
        } catch (_2) {}
      }
      return result;
    } catch (error) {
      console.error("[Subscription] 플랜 변경 실패:", error);
      return {
        success: false,
        error: "플랜 변경에 실패했습니다."
      };
    }
  });
  ipcMain.handle("subscription:cancelPendingChange", async () => {
    try {
      const userId = getUserId();
      if (!userId) return {
        success: false,
        error: "로그인 필요"
      };
      return await saasApi("/subscription", {
        action: "cancel_pending",
        user_id: userId
      });
    } catch (error) {
      console.error("[Subscription] 예정 변경 취소 실패:", error);
      return {
        success: false,
        error: "예정 변경 취소에 실패했습니다."
      };
    }
  });
  ipcMain.handle("subscription:cancel", async () => {
    try {
      const userId = getUserId();
      if (!userId) return {
        success: false,
        error: "로그인 필요"
      };
      return await saasApi("/subscription", {
        action: "cancel",
        user_id: userId
      });
    } catch (error) {
      console.error("[Subscription] 해지 실패:", error);
      return {
        success: false,
        error: "구독 해지에 실패했습니다."
      };
    }
  });
  ipcMain.handle("subscription:reactivate", async () => {
    try {
      const userId = getUserId();
      if (!userId) return {
        success: false,
        error: "로그인 필요"
      };
      return await saasApi("/subscription", {
        action: "reactivate",
        user_id: userId
      });
    } catch (error) {
      console.error("[Subscription] 재활성화 실패:", error);
      return {
        success: false,
        error: "해지 취소에 실패했습니다."
      };
    }
  });
  ipcMain.handle("subscription:topup", async (_, amountUsd) => {
    try {
      const userId = getUserId();
      if (!userId) return {
        success: false,
        error: "로그인 필요"
      };
      const result = await saasApi("/credit", {
        action: "topup",
        user_id: userId,
        amount_usd: amountUsd
      });
      if (result.checkout_url) {
        shell.openExternal(result.checkout_url);
      }
      if (result.success) {
        try {
          const balance = await saasApi("/credit", {
            action: "balance",
            user_id: userId
          });
          mainWindow2?.webContents?.send("credits-updated", {
            monthly: balance.monthly_credits || 0,
            topup: balance.topup_credits || 0,
            total: balance.total_credits || 0
          });
        } catch (_2) {}
      }
      return result;
    } catch (error) {
      console.error("[Subscription] 충전 실패:", error);
      return {
        success: false,
        error: "충전에 실패했습니다."
      };
    }
  });
  ipcMain.handle("subscription:useCredit", async (_, modelKey, chars) => {
    try {
      const userId = getUserId();
      if (!userId) return {
        success: false,
        error: "로그인 필요"
      };
      const result = await saasApi("/credit", {
        action: "use",
        user_id: userId,
        model_key: modelKey,
        chars: chars || null
      });
      if (result.success || result.total_credits != null) {
        mainWindow2?.webContents?.send("credits-updated", {
          monthly: result.monthly_credits || 0,
          topup: result.topup_credits || 0,
          total: result.total_credits || 0
        });
      }
      return result;
    } catch (error) {
      console.error("[Subscription] 크레딧 차감 실패:", error);
      return {
        success: false,
        error: "크레딧 차감에 실패했습니다."
      };
    }
  });
  ipcMain.handle("subscription:refundCredit", async (_, modelKey, chars, reason) => {
    try {
      const userId = getUserId();
      if (!userId) return {
        success: false,
        error: "로그인 필요"
      };
      const result = await saasApi("/credit", {
        action: "refund",
        user_id: userId,
        model_key: modelKey,
        chars: chars || null,
        reason: reason || "생성 실패"
      });
      if (result.success || result.total_credits != null) {
        mainWindow2?.webContents?.send("credits-updated", {
          monthly: result.monthly_credits || 0,
          topup: result.topup_credits || 0,
          total: result.total_credits || 0
        });
      }
      return result;
    } catch (error) {
      console.error("[Subscription] 크레딧 환불 실패:", error);
      return {
        success: false,
        error: "크레딧 환불에 실패했습니다."
      };
    }
  });
  ipcMain.handle("subscription:getCredits", async () => {
    try {
      const userId = getUserId();
      if (!userId) return {
        monthly_credits: 0,
        topup_credits: 0,
        total: 0
      };
      const result = await saasApi("/credit", {
        action: "balance",
        user_id: userId
      });
      return {
        monthly_credits: result.monthly_credits || 0,
        topup_credits: result.topup_credits || 0,
        total: result.total_credits || 0
      };
    } catch (error) {
      console.error("[Subscription] 크레딧 조회 실패:", error);
      return {
        monthly_credits: 0,
        topup_credits: 0,
        total: 0
      };
    }
  });
  ipcMain.handle("subscription:estimateCost", async (_, {
    modelKey,
    chars
  }) => {
    const models = store2.get("saas_models") || [];
    const model = models.find((m) => m.model_key === modelKey);
    if (!model) return {
      cost: 0,
      type: "unknown"
    };
    let cost = model.cost_credits;
    if (model.type === "text" && chars) {
      cost = Math.round(chars / 1e4 * model.cost_credits * 10) / 10;
    } else if (model.type === "tts" && chars) {
      cost = Math.round(chars / 1e4 * model.cost_credits * 10) / 10;
    }
    cost = Math.max(0.1, cost);
    return {
      cost,
      type: model.type
    };
  });
}
const ALLOWED_SETTINGS_KEYS = [
  "theme",
  "selectedLlm",
  "apiSelections",
  "outputDir",
  "projects",
  "library.thumbnails",
  "library.scripts",
  "library.media",
  "storeCleanedV2",
  "licenseToken",
  "tutorialCompleted",
  "lastRenderSettings",
  "subtitleSettings",
  "ttsSettings",
  "renderQuality",
  "language",
  "fontSize",
  "programSettings"
  // [2026-03-15] 알람음 ON/OFF 등 프로그램 설정 저장용
];

function registerSettingsHandlers(store2) {
  ipcMain.handle("settings:set", async (_, {
    key,
    value
  }) => {
    if (!ALLOWED_SETTINGS_KEYS.includes(key)) {
      console.warn("[보안] 허용되지 않은 settings 키:", key);
      return false;
    }
    return new Promise((resolve2) => {
      setImmediate(() => {
        try {
          store2.set(key, value);
          resolve2(true);
        } catch (error) {
          console.error("[settings] 설정 저장 실패:", error);
          resolve2(false);
        }
      });
    });
  });
  ipcMain.handle("settings:get", async (_, {
    key,
    defaultValue
  }) => {
    if (!ALLOWED_SETTINGS_KEYS.includes(key)) {
      console.warn("[보안] 허용되지 않은 settings 키:", key);
      return defaultValue;
    }
    return store2.get(key, defaultValue);
  });
  ipcMain.handle("settings:saveTheme", async (_, theme) => {
    store2.set("theme", theme);
    return true;
  });
  ipcMain.handle("settings:getTheme", async () => {
    return store2.get("theme", "system");
  });
  ipcMain.handle("app:getVersion", async () => {
    return app.getVersion();
  });
  ipcMain.handle("settings:saveSelectedLlm", async (_, llm) => {
    store2.set("selectedLlm", llm);
    return true;
  });
  ipcMain.handle("settings:getSelectedLlm", async () => {
    return store2.get("selectedLlm", "gemini");
  });
  ipcMain.handle("app:getResourcesPath", () => {
    return app.isPackaged ? join(process.resourcesPath, "resources") : join(app.getAppPath(), "resources");
  });
  ipcMain.handle("app:isPackaged", () => {
    return app.isPackaged;
  });
}

function getAllowedDirs() {
  return [
    join(app.getPath("documents"), "ai-pd-source"),
    join(app.getPath("documents"), "ai-pd-projects"),
    join(app.getPath("desktop"), "AI-PD"),
    app.getPath("temp"),
    app.getPath("userData")
  ];
}

function validatePath(filePath, extraDirs = []) {
  if (!filePath || typeof filePath !== "string") {
    return {
      valid: false,
      resolved: "",
      error: "경로가 비어있습니다."
    };
  }
  const resolved = resolve(normalize(filePath));
  const allowed = [...getAllowedDirs(), ...extraDirs];
  for (const dir of allowed) {
    const normalizedDir = resolve(normalize(dir));
    if (resolved.startsWith(normalizedDir)) {
      return {
        valid: true,
        resolved
      };
    }
  }
  return {
    valid: false,
    resolved,
    error: `허용되지 않은 경로: ${resolved}`
  };
}

function validateExtension(filePath, allowedExtensions) {
  if (!filePath) return false;
  const ext = filePath.toLowerCase().slice(filePath.lastIndexOf("."));
  return allowedExtensions.includes(ext);
}
const pathValidator = /* @__PURE__ */ Object.freeze( /* @__PURE__ */ Object.defineProperty({
  __proto__: null,
  validateExtension,
  validatePath
}, Symbol.toStringTag, {
  value: "Module"
}));

function registerFileHandlers(store2, mainWindow2) {
  ipcMain.handle("file:readImageAsBase64", async (_, filePath) => {
    try {
      const check = validatePath(filePath);
      if (!check.valid) {
        console.warn("[보안] file:readImageAsBase64 경로 차단:", check.error);
        return {
          success: false,
          error: "허용되지 않은 파일 경로입니다."
        };
      }
      const buffer = await readFile(check.resolved);
      return {
        success: true,
        base64: buffer.toString("base64")
      };
    } catch (error) {
      console.error("[file:readImageAsBase64] 에러:", error);
      return {
        success: false,
        error: error.message
      };
    }
  });
  ipcMain.handle("file:saveImage", async (_, {
    imageData,
    defaultName
  }) => {
    try {
      const result = await dialog.showSaveDialog(mainWindow2, {
        title: "이미지 저장",
        defaultPath: defaultName || "thumbnail.png",
        filters: [{
            name: "PNG 이미지",
            extensions: ["png"]
          },
          {
            name: "JPEG 이미지",
            extensions: ["jpg", "jpeg"]
          },
          {
            name: "모든 파일",
            extensions: ["*"]
          }
        ]
      });
      if (result.canceled || !result.filePath) {
        return {
          success: false,
          canceled: true
        };
      }
      const buffer = Buffer.from(imageData, "base64");
      await writeFile(result.filePath, buffer);
      return {
        success: true,
        filePath: result.filePath
      };
    } catch (error) {
      console.error("[file:saveImage] 저장 실패:", error);
      return {
        success: false,
        error: error.message
      };
    }
  });
  ipcMain.handle("dialog:selectFolder", async (_, defaultPath) => {
    try {
      const opts = {
        title: "저장 폴더 선택",
        properties: ["openDirectory"]
      };
      if (defaultPath) opts.defaultPath = defaultPath;
      const result = await dialog.showOpenDialog(mainWindow2, opts);
      if (result.canceled || !result.filePaths || result.filePaths.length === 0) {
        return {
          canceled: true
        };
      }
      return {
        canceled: false,
        filePath: result.filePaths[0]
      };
    } catch (error) {
      console.error("[dialog:selectFolder] 에러:", error);
      return {
        canceled: true,
        error: error.message
      };
    }
  });
  ipcMain.handle("dialog:selectFile", async (_, options = {}) => {
    try {
      const result = await dialog.showOpenDialog(mainWindow2, {
        title: options.title || "파일 선택",
        filters: options.filters || [{
          name: "All Files",
          extensions: ["*"]
        }],
        properties: ["openFile"]
      });
      if (result.canceled || !result.filePaths || result.filePaths.length === 0) {
        return {
          canceled: true
        };
      }
      return {
        canceled: false,
        filePath: result.filePaths[0]
      };
    } catch (error) {
      console.error("[dialog:selectFile] 에러:", error);
      return {
        canceled: true,
        error: error.message
      };
    }
  });
}
const API_ERROR_MAP = [
  // --- 400 INVALID_ARGUMENT ---
  [/INVALID_ARGUMENT|malformed|invalid.*argument/i, "요청 형식 오류 : 파라미터, JSON 구조를 확인해주세요 (INVALID_ARGUMENT)"],
  [/payload size exceeds/i, "요청 데이터 초과 : 프롬프트나 첨부 내용을 줄여주세요 (payload size exceeds)"],
  [/bad request/i, "잘못된 요청 : 요청 내용을 확인해주세요 (Bad Request)"],
  // --- 400 FAILED_PRECONDITION ---
  // --- 403 PERMISSION_DENIED ---
  // [2026-03-28] API 키 제한 에러 — ErrorToast에서 링크/버튼/아이콘 직접 렌더링
  // --- 404 NOT_FOUND ---
  // [2026-04-04] 한글 "모델 없음" + 영문 "model not found" 패턴 통합, 모델 ID 노출 방지
  [/모델 없음|모델을 찾을 수 없|선택한 모델을 사용할 수 없|model.*not found/i, "선택한 모델을 사용할 수 없습니다. 설정에서 다른 모델을 선택해주세요."],
  [/not found|NOT_FOUND/i, "리소스 없음 : 요청 경로나 모델명을 확인해주세요 (NOT_FOUND)"],
  // --- 429 RESOURCE_EXHAUSTED ---
  // [2026-03-25] ElevenLabs 월간 음성 추가/편집 횟수 초과
  [/monthly limit of voice add\/edit operations/i, "월간 음성 변경 횟수 초과 : 이번 달 음성 추가/변경 횟수를 모두 사용했습니다. 현재 선택된 음성으로는 계속 사용 가능하며, 다음 달에 초기화됩니다."],
  // [2026-03-30] Google 특정 → 범용 메시지로 변경 (다른 서비스에서도 429 발생 가능)
  [/Too Many Requests|429|rate.*limit|too many requests/i, "서버 요청 과부하 : 서버 요청이 많습니다. 잠시 후 다시 시도해주세요 (Too Many Requests)"],
  [/high demand/i, "서버 요청 폭주 : 서버 요청이 많습니다. 잠시 후 다시 시도해주세요 (high demand)"],
  // --- billing (quota 관련 패턴들보다 뒤에 배치 — quota 에러에 billing 키워드 포함되므로) ---
  [/billing/i, "결제 미설정 : Google AI Studio에서 결제 설정을 확인해주세요 (billing)"],
  // --- 500 INTERNAL ---
  // [2026-03-30] Google 특정 → 범용 메시지로 변경
  [/Internal error|500 Internal|INTERNAL/i, "서버 내부 오류 : 입력을 줄이거나 잠시 후 다시 시도해주세요 (Internal error)"],
  [/server error|internal server/i, "서버 오류 : 잠시 후 다시 시도해주세요 (server error)"],
  // --- 503 UNAVAILABLE ---
  [/Service unavailable|503|UNAVAILABLE/i, "서버 이용 불가 : 다른 모델로 시도하거나 잠시 후 재시도해주세요 (Service unavailable)"],
  [/overloaded/i, "서버 과부하 : 잠시 후 다시 시도해주세요 (overloaded)"],
  // --- 504 DEADLINE_EXCEEDED ---
  [/Deadline exceeded|DEADLINE_EXCEEDED/i, "응답 시간 초과 : 입력을 줄이거나 잠시 후 다시 시도해주세요 (Deadline exceeded)"],
  [/timeout|timed? ?out/i, "응답 시간 초과 : 다시 시도해주세요 (timeout)"],
  // --- SAFETY ---
  [/SAFETY|safety|content.*generation.*stopped/i, "안전 필터 차단 : 프롬프트를 수정해주세요 (SAFETY)"],
  // --- 네트워크 ---
  // [2026-03-30] fetch failed → 범용 메시지로 변경 (다른 서비스에서도 발생 가능)
  [/fetch failed|ECONNREFUSED|ENOTFOUND/i, "서버 응답 실패 : 다시 시도해주세요"],
  [/network|ETIMEDOUT|ECONNRESET/i, "네트워크 오류 : 인터넷 연결을 확인해주세요 (ETIMEDOUT)"]
];
const AI = {
  CONNECTION_ERROR: "API 연결 오류",
  TIMEOUT: (sec) => `AI 응답 시간 초과 (${sec}초). 네트워크 상태를 확인해주세요.`,
  RESPONSE_PARSE_FAIL: "AI 응답 파싱에 실패했습니다.",
  RESPONSE_FORMAT_ERROR: "AI 응답 형식 오류: segments 배열이 없습니다.",
  CALL_FAIL: "AI 응답 생성 실패",
  IMAGE_ANALYSIS_FAIL: "이미지 분석 실패",
  LINE_BREAK_FAIL: (msg) => `자막 줄바꿈 처리 실패: ${msg || "알 수 없는 오류"}`,
  KEYWORD_EXTRACT_FAIL: (msg) => `키워드 추출 실패: ${msg || "알 수 없는 오류"}`,
  API_TEST_FAIL: "API 테스트 중 오류가 발생했습니다."
};
const YOUTUBE = {
  API_KEY_INVALID: "YouTube API 키가 유효하지 않습니다. 설정에서 확인해주세요.",
  API_KEY_EXPIRED: "YouTube API 키가 만료되었습니다. 새 키를 발급받아주세요.",
  QUOTA_EXCEEDED: "YouTube API 할당량이 초과되었습니다. 내일 다시 시도하거나 Google Cloud Console에서 확인해주세요.",
  FORBIDDEN: "YouTube API 접근 권한이 없습니다. API 키 설정을 확인해주세요.",
  NOT_FOUND: "요청한 리소스를 찾을 수 없습니다.",
  BAD_REQUEST: "잘못된 요청입니다. 검색어를 확인해주세요.",
  SERVICE_UNAVAILABLE: "YouTube 서비스가 일시적으로 불가합니다. 잠시 후 다시 시도해주세요.",
  TOO_MANY_REQUESTS: "요청이 너무 많습니다. 잠시 후 다시 시도해주세요.",
  NETWORK_ERROR: "네트워크 연결 오류입니다. 인터넷 연결을 확인해주세요.",
  VIDEO_INFO_FAIL: "영상 정보 조회 실패"
};
const YOUTUBE_ERROR_MAP = [
  [/API key not valid/i, YOUTUBE.API_KEY_INVALID],
  [/API key expired/i, YOUTUBE.API_KEY_EXPIRED],
  [/quota/i, YOUTUBE.QUOTA_EXCEEDED],
  [/forbidden/i, YOUTUBE.FORBIDDEN],
  [/not found/i, YOUTUBE.NOT_FOUND],
  [/bad request/i, YOUTUBE.BAD_REQUEST],
  [/service unavailable/i, YOUTUBE.SERVICE_UNAVAILABLE],
  [/too many requests/i, YOUTUBE.TOO_MANY_REQUESTS],
  [/network/i, YOUTUBE.NETWORK_ERROR]
];
const YOUTUBE_UPLOAD = {
  OAUTH_FAIL: "OAuth 인증 실패 (state 불일치)",
  AUTH_FAIL_HTML: '<html><body style="font-family:sans-serif;text-align:center;margin-top:80px"><h2>인증 실패</h2><p>창을 닫고 다시 시도해주세요.</p></body></html>',
  AUTH_SUCCESS_HTML: '<html><body style="font-family:sans-serif;text-align:center;margin-top:80px"><h2>인증 완료!</h2><p>이 창을 닫아주세요.</p><script>setTimeout(()=>window.close(),1500)<\/script></body></html>',
  LOCAL_SERVER_FAIL: "로컬 서버 오류",
  UPLOAD_INIT_FAIL: (status) => `업로드 초기화 실패 (${status})`,
  UPLOAD_URL_FAIL: "업로드 URL을 가져오지 못했습니다.",
  UPLOAD_FAIL: (status) => `업로드 실패 (${status})`,
  THUMBNAIL_FAIL: (status) => `썸네일 업로드 실패 (${status})`,
  CAPTION_FAIL: (status) => `자막 업로드 실패 (${status})`
};
const IMAGE = {};
const VIDEO = {
  UNSUPPORTED_PROVIDER: "지원하지 않는 영상 생성 제공자입니다."
};
const RENDER = {
  SRT_FAIL: (msg) => `SRT 자막 파일 생성 실패: ${msg || "파일 쓰기 오류"}`,
  ALL_CLIPS_FAIL: (total, withImage) => `렌더링 실패: ${total}개 씬 모두 클립 생성 불가. 이미지 있는 씬: ${withImage}개.`,
  RENDER_FAIL: (msg) => `영상 렌더링 실패: ${msg || "알 수 없는 오류"}`
};
const ERROR_LOG_MAX = 50;
const errorLogBuffer = [];

function pushErrorLog(original, translated, service) {
  errorLogBuffer.push({
    time: ( /* @__PURE__ */ new Date()).toISOString(),
    original,
    translated,
    service: service || "general"
  });
  if (errorLogBuffer.length > ERROR_LOG_MAX) errorLogBuffer.shift();
}

function getLastOriginalError() {
  return errorLogBuffer.length > 0 ? errorLogBuffer[errorLogBuffer.length - 1] : null;
}

function translateError(message, service) {
  if (!message) return AI.CONNECTION_ERROR;
  const withOriginal = (korean) => {
    if (/모델|model/i.test(korean)) return korean;
    return `${korean}
(원문: ${message})`;
  };
  if (service === "youtube") {
    for (const [pattern, korean] of YOUTUBE_ERROR_MAP) {
      if (pattern.test(message)) {
        pushErrorLog(message, korean, service);
        console.error("[translateError] 원문:", message);
        return withOriginal(korean);
      }
    }
  }
  for (const [pattern, korean] of API_ERROR_MAP) {
    if (pattern.test(message)) {
      pushErrorLog(message, korean, service);
      console.error("[translateError] 원문:", message);
      return withOriginal(korean);
    }
  }
  pushErrorLog(message, message, service);
  console.error("[translateError] 번역 미매칭 원문:", message);
  return message;
}
const errorMessages = /* @__PURE__ */ Object.freeze( /* @__PURE__ */ Object.defineProperty({
  __proto__: null,
  AI,
  IMAGE,
  RENDER,
  VIDEO,
  YOUTUBE,
  YOUTUBE_UPLOAD,
  getLastOriginalError,
  translateError
}, Symbol.toStringTag, {
  value: "Module"
}));
async function fetchTranscriptWithFallback(videoId, maxLen = 3e4) {
  try {
    console.log(`[youtube] 1차 시도: youtube-transcript (ko) - ${videoId}`);
    const items = await YoutubeTranscript.fetchTranscript(videoId, {
      lang: "ko"
    });
    console.log(`[youtube] 1차 items: ${items?.length || 0}개`);
    const text = items.map((i) => i.text).join(" ").slice(0, maxLen);
    if (text) {
      console.log(`[youtube] 1차 성공: ${text.length}자`);
      return {
        text,
        source: "caption"
      };
    }
    console.warn(`[youtube] 1차: items ${items?.length}개이지만 텍스트 비어있음`);
  } catch (err1) {
    console.warn(`[youtube] 1차 실패 (ko):`, err1.message);
  }
  try {
    console.log(`[youtube] 2차 시도: youtube-transcript (any) - ${videoId}`);
    const items = await YoutubeTranscript.fetchTranscript(videoId);
    console.log(`[youtube] 2차 items: ${items?.length || 0}개`);
    const text = items.map((i) => i.text).join(" ").slice(0, maxLen);
    if (text) {
      console.log(`[youtube] 2차 성공: ${text.length}자`);
      return {
        text,
        source: "caption"
      };
    }
    console.warn(`[youtube] 2차: items ${items?.length}개이지만 텍스트 비어있음`);
  } catch (err2) {
    console.warn(`[youtube] 2차 실패 (any):`, err2.message);
  }
  try {
    console.log(`[youtube] 3차 시도: innertube API - ${videoId}`);
    const text = await fetchTranscriptViaInnertube(videoId, maxLen);
    if (text) {
      console.log(`[youtube] 3차 성공: ${text.length}자`);
      return {
        text,
        source: "innertube"
      };
    }
    console.warn(`[youtube] 3차: innertube 응답은 있지만 자막 텍스트 비어있음`);
  } catch (err3) {
    console.warn(`[youtube] 3차 실패 (innertube): ${videoId}`, err3.message);
  }
  try {
    console.log(`[youtube] 4차 시도: watch 페이지 HTML 스크래핑 - ${videoId}`);
    const text = await fetchTranscriptViaWatchPage(videoId, maxLen);
    if (text) {
      console.log(`[youtube] 4차 성공: ${text.length}자`);
      return {
        text,
        source: "caption"
      };
    }
    console.warn(`[youtube] 4차: watch 페이지에서도 자막 없음`);
  } catch (err4) {
    console.warn(`[youtube] 4차 실패 (watch 페이지): ${videoId}`, err4.message);
  }
  return {
    text: "",
    source: "none"
  };
}
async function fetchTranscriptViaInnertube(videoId, maxLen = 3e4) {
  const playerResponse = await fetch("https://www.youtube.com/youtubei/v1/player", {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    },
    body: JSON.stringify({
      context: {
        client: {
          clientName: "WEB",
          clientVersion: "2.20260301.00.00",
          hl: "ko",
          gl: "KR"
        }
      },
      videoId
    })
  });
  const playerData = await playerResponse.json();
  const captionTracks = playerData?.captions?.playerCaptionsTracklistRenderer?.captionTracks;
  const playability = playerData?.playabilityStatus;
  console.log(`[innertube] playability: ${playability?.status} | captionTracks: ${captionTracks?.length || 0} | videoId: ${videoId}`);
  if (playability?.status !== "OK") {
    console.warn(`[innertube] playability 실패:`, playability?.reason || playability?.status);
  }
  if (!captionTracks || captionTracks.length === 0) {
    console.warn(`[innertube] 자막 트랙 없음 — 영상에 자막이 없거나 비공개`);
    return "";
  }
  const koTrack = captionTracks.find((t) => t.languageCode === "ko");
  const track = koTrack || captionTracks[0];
  if (!track?.baseUrl) return "";
  const captionResponse = await fetch(track.baseUrl);
  const captionXml = await captionResponse.text();
  const textMatches = captionXml.match(/<text[^>]*>([\s\S]*?)<\/text>/g);
  if (!textMatches) return "";
  const texts = textMatches.map((m) => {
    return m.replace(/<text[^>]*>/, "").replace(/<\/text>/, "").replace(/&amp;/g, "&").replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/&quot;/g, '"').replace(/&#39;/g, "'").replace(/\n/g, " ").trim();
  }).filter(Boolean);
  return texts.join(" ").slice(0, maxLen);
}
async function fetchTranscriptViaWatchPage(videoId, maxLen = 3e4) {
  const win = new BrowserWindow({
    show: false,
    width: 800,
    height: 600,
    webPreferences: {
      nodeIntegration: false,
      contextIsolation: true
    }
  });
  win.webContents.setAudioMuted(true);
  try {
    const watchUrl = `https://www.youtube.com/watch?v=${videoId}`;
    await win.loadURL(watchUrl);
    await new Promise((r) => setTimeout(r, 2e3));
    const result = await win.webContents.executeJavaScript(`
      (async () => {
        try {
          const player = window.ytInitialPlayerResponse
          if (!player) return { error: 'ytInitialPlayerResponse 없음' }

          const tracks = player?.captions?.playerCaptionsTracklistRenderer?.captionTracks
          if (!tracks || tracks.length === 0) return { error: 'captionTracks 없음, playability: ' + player?.playabilityStatus?.status }

          const track = tracks.find(t => t.languageCode === 'ko') || tracks[0]
          if (!track?.baseUrl) return { error: 'baseUrl 없음' }

          // 페이지 내부 fetch — 브라우저 세션/쿠키 완전 자동 전달
          // 1차: XML (기본 포맷)
          const res1 = await fetch(track.baseUrl)
          const body1 = await res1.text()
          if (body1.length > 0 && body1.includes('<text')) {
            const matches = body1.match(/<text[^>]*>([\\s\\S]*?)<\\/text>/g)
            if (matches) {
              const texts = matches.map(m =>
                m.replace(/<text[^>]*>/, '').replace(/<\\/text>/, '')
                 .replace(/&amp;/g, '&').replace(/&lt;/g, '<').replace(/&gt;/g, '>')
                 .replace(/&quot;/g, '"').replace(/&#39;/g, "'").trim()
              ).filter(Boolean)
              if (texts.length > 0) return { lang: track.languageCode, count: texts.length, text: texts.join(' '), method: 'xml' }
            }
          }

          // 2차: json3 포맷
          const res2 = await fetch(track.baseUrl + '&fmt=json3')
          const body2 = await res2.text()
          if (body2.length > 0) {
            try {
              const json = JSON.parse(body2)
              const events = json?.events || []
              const texts = events.filter(e => e.segs).map(e => e.segs.map(s => s.utf8 || '').join('')).filter(Boolean)
              if (texts.length > 0) return { lang: track.languageCode, count: texts.length, text: texts.join(' '), method: 'json3' }
            } catch {}
          }

          return {
            error: 'baseUrl fetch 빈 응답',
            lang: track.languageCode,
            xmlLen: body1.length,
            xmlPreview: body1.slice(0, 200),
            jsonLen: body2.length,
            status1: res1.status,
            status2: res2.status
          }
        } catch (e) {
          return { error: e.message }
        }
      })()
    `);
    console.log(`[watchPage] BrowserWindow 결과: lang=${result.lang} | count=${result.count} | error=${result.error || "없음"}`);
    if (result.error) {
      console.warn(`[watchPage] 실패: ${result.error}`);
      if (result.xmlLen !== void 0) console.warn(`[watchPage] XML 길이: ${result.xmlLen} | JSON 길이: ${result.jsonLen} | status: ${result.status1}/${result.status2}`);
      if (result.xmlPreview) console.warn(`[watchPage] XML 미리보기: ${result.xmlPreview}`);
      return "";
    }
    const text = (result.text || "").replace(/\n/g, " ").slice(0, maxLen);
    console.log(`[watchPage] 자막 추출 성공: ${text.length}자`);
    return text;
  } finally {
    win.destroy();
  }
}

function translateYouTubeError(message) {
  return translateError(message, "youtube");
}

function throwYouTubeApiError(errorObj) {
  const reason = errorObj.errors?.[0]?.reason || "";
  if (reason === "quotaExceeded" || reason === "dailyLimitExceeded" || /quota/i.test(errorObj.message)) {
    throw new Error(YOUTUBE.QUOTA_EXCEEDED);
  }
  throw new Error(errorObj.message);
}
async function getVideoDetailForPlan(apiKey, videoId) {
  try {
    let title = "";
    let description = "";
    if (apiKey);
    const transcriptResult = await fetchTranscriptWithFallback(videoId);
    let transcript = transcriptResult.text;
    if (!transcript) {
      transcript = description.slice(0, 3e4);
    }
    return {
      success: true,
      title,
      description,
      transcript
    };
  } catch (error) {
    console.error("[youtube] getVideoDetailForPlan 에러:", error);
    return {
      success: false,
      error: YOUTUBE.VIDEO_INFO_FAIL + ": " + translateYouTubeError(error.message)
    };
  }
}

function parseVideoId(url) {
  try {
    const parsed = new URL(url);
    if (parsed.searchParams.get("v")) {
      return parsed.searchParams.get("v");
    }
    if (parsed.hostname === "youtu.be") {
      return parsed.pathname.slice(1).split("?")[0];
    }
    if (parsed.pathname.startsWith("/shorts/")) {
      return parsed.pathname.replace("/shorts/", "").split("?")[0];
    }
    return null;
  } catch {
    return null;
  }
}
async function getVideoInfo(apiKey, videoUrl) {
  try {
    const videoId = parseVideoId(videoUrl);
    if (!videoId) {
      return {
        success: false,
        error: `유효하지 않은 YouTube URL입니다. (입력: ${videoUrl})`
      };
    }
    let title = "";
    let channelTitle = "";
    let description = "";
    if (apiKey);
    else {
      try {
        const oembedUrl = `https://www.youtube.com/oembed?url=https://www.youtube.com/watch?v=${videoId}&format=json`;
        const oembedRes = await fetch(oembedUrl);
        if (oembedRes.ok) {
          const oembedData = await oembedRes.json();
          title = oembedData.title || "";
          channelTitle = oembedData.author_name || "";
        }
      } catch (oembedErr) {
        console.warn("[youtube:getVideoInfo] oEmbed 제목 조회 실패 (무시):", oembedErr.message);
      }
    }
    const transcriptResult = await fetchTranscriptWithFallback(videoId);
    let transcript = transcriptResult.text;
    let transcriptSource = transcriptResult.source === "none" ? "none" : "caption";
    if (!transcript || transcriptSource === "none") {
      return {
        success: false,
        error: "자막을 가져올 수 없습니다."
      };
    }
    const suggestedKeyword = title ? title.replace(/\[.*?\]|\(.*?\)|【.*?】/g, "").trim().slice(0, 30) : "";
    return {
      success: true,
      videoId,
      title,
      channelTitle,
      transcript,
      transcriptSource,
      suggestedKeyword
    };
  } catch (error) {
    console.error("[youtube] 영상 정보 조회 에러:", error);
    return {
      success: false,
      error: YOUTUBE.VIDEO_INFO_FAIL + ": " + translateYouTubeError(error.message)
    };
  }
}
const GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth";
const GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token";
const YOUTUBE_API_BASE = "https://www.googleapis.com/youtube/v3";
const YOUTUBE_UPLOAD_URL = "https://www.googleapis.com/upload/youtube/v3/videos";
const SCOPES = [
  "https://www.googleapis.com/auth/youtube.upload",
  "https://www.googleapis.com/auth/youtube",
  // [변경] readonly → youtube (재생목록 생성/관리 포함)
  "https://www.googleapis.com/auth/youtube.force-ssl"
  // [추가] 자막(captions) 업로드에 필요
].join(" ");

function findFreePort() {
  return new Promise((resolve2, reject) => {
    const srv = createServer$1();
    srv.listen(0, "127.0.0.1", () => {
      const port = srv.address().port;
      srv.close(() => resolve2(port));
    });
    srv.on("error", reject);
  });
}
async function startOAuthFlow(tokenStore, mainWindow2) {
  const clientId = process.env.GOOGLE_OAUTH_CLIENT_ID || tokenStore.get("googleOAuthClientId", "");
  const clientSecret = process.env.GOOGLE_OAUTH_CLIENT_SECRET || tokenStore.get("googleOAuthClientSecret", "");
  if (!clientId || !clientSecret) {
    return {
      success: false,
      error: "Google OAuth Client ID와 Secret을 설정 페이지에서 입력해주세요."
    };
  }
  try {
    const port = await findFreePort();
    const redirectUri = `http://127.0.0.1:${port}`;
    const state = randomBytes(32).toString("hex");
    const authUrl = new URL$1(GOOGLE_AUTH_URL);
    authUrl.searchParams.set("client_id", clientId);
    authUrl.searchParams.set("redirect_uri", redirectUri);
    authUrl.searchParams.set("response_type", "code");
    authUrl.searchParams.set("scope", SCOPES);
    authUrl.searchParams.set("state", state);
    authUrl.searchParams.set("access_type", "offline");
    authUrl.searchParams.set("prompt", "consent");
    console.log(`[youtubeUpload] OAuth 시작: port=${port}, redirectUri=${redirectUri}`);
    return new Promise((resolve2) => {
      let resolved = false;
      const finish = (result) => {
        if (resolved) return;
        resolved = true;
        clearTimeout(timeout);
        try {
          server.close();
        } catch {}
        resolve2(result);
      };
      const timeout = setTimeout(() => {
        console.log("[youtubeUpload] OAuth 타임아웃");
        finish({
          success: false,
          error: "OAuth 인증 시간 초과 (5분)"
        });
      }, 5 * 60 * 1e3);
      const server = createServer(async (req, res) => {
        const url = new URL$1(req.url, `http://127.0.0.1:${port}`);
        console.log(`[youtubeUpload] 서버 요청 수신: ${url.pathname}${url.search}`);
        const code = url.searchParams.get("code");
        const error = url.searchParams.get("error");
        if (!code && !error) {
          res.writeHead(204);
          res.end();
          return;
        }
        try {
          const returnedState = url.searchParams.get("state");
          const isError = error || returnedState !== state;
          const html = isError ? YOUTUBE_UPLOAD.AUTH_FAIL_HTML : YOUTUBE_UPLOAD.AUTH_SUCCESS_HTML;
          res.writeHead(200, {
            "Content-Type": "text/html; charset=utf-8"
          });
          res.end(html);
          if (isError) {
            console.error("[youtubeUpload] OAuth 실패:", error || "state 불일치");
            finish({
              success: false,
              error: error || YOUTUBE_UPLOAD.OAUTH_FAIL
            });
            return;
          }
          console.log("[youtubeUpload] code 수신, token 교환 시작...");
          const tokenResult = await exchangeCodeForToken(clientId, clientSecret, code, redirectUri);
          if (!tokenResult.success) {
            console.error("[youtubeUpload] token 교환 실패:", tokenResult.error);
            finish(tokenResult);
            return;
          }
          console.log("[youtubeUpload] token 교환 성공, 채널 조회 중...");
          tokenStore.set("youtubeOAuthToken", tokenResult.token);
          const channels = await getMyChannels(tokenResult.token.access_token);
          const channelName = channels?.[0]?.title || "";
          console.log(`[youtubeUpload] OAuth 완료: ${channelName} (채널 ${channels.length}개)`);
          finish({
            success: true,
            channelName
          });
        } catch (err) {
          console.error("[youtubeUpload] OAuth callback 에러:", err);
          finish({
            success: false,
            error: translateError(err.message)
          });
        }
      });
      server.listen(port, "127.0.0.1", () => {
        console.log(`[youtubeUpload] 콜백 서버 리슨 중: http://127.0.0.1:${port}`);
        shell.openExternal(authUrl.toString());
      });
      server.on("error", (err) => {
        console.error("[youtubeUpload] 서버 에러:", err);
        finish({
          success: false,
          error: YOUTUBE_UPLOAD.LOCAL_SERVER_FAIL + ": " + translateError(err.message)
        });
      });
    });
  } catch (err) {
    console.error("[youtubeUpload] startOAuthFlow 에러:", err);
    return {
      success: false,
      error: translateError(err.message)
    };
  }
}
async function exchangeCodeForToken(clientId, clientSecret, code, redirectUri) {
  try {
    const res = await fetch(GOOGLE_TOKEN_URL, {
      method: "POST",
      headers: {
        "Content-Type": "application/x-www-form-urlencoded"
      },
      body: new URLSearchParams({
        code,
        client_id: clientId,
        client_secret: clientSecret,
        redirect_uri: redirectUri,
        grant_type: "authorization_code"
      }).toString()
    });
    const data = await res.json();
    if (data.error) {
      throw new Error(data.error_description || data.error);
    }
    return {
      success: true,
      token: {
        access_token: data.access_token,
        refresh_token: data.refresh_token,
        expiry_date: Date.now() + data.expires_in * 1e3,
        token_type: data.token_type
      }
    };
  } catch (err) {
    console.error("[youtubeUpload] token 교환 에러:", err);
    return {
      success: false,
      error: translateError(err.message)
    };
  }
}
async function getValidAccessToken(tokenStore) {
  const clientId = process.env.GOOGLE_OAUTH_CLIENT_ID || tokenStore.get("googleOAuthClientId", "");
  const clientSecret = process.env.GOOGLE_OAUTH_CLIENT_SECRET || tokenStore.get("googleOAuthClientSecret", "");
  const token = tokenStore.get("youtubeOAuthToken", null);
  if (!token) {
    return {
      success: false,
      error: "YouTube 계정이 연결되지 않았습니다."
    };
  }
  const isExpired = !token.expiry_date || Date.now() > token.expiry_date - 5 * 60 * 1e3;
  if (!isExpired) {
    return {
      success: true,
      accessToken: token.access_token
    };
  }
  if (!token.refresh_token) {
    return {
      success: false,
      error: "토큰이 만료됐습니다. 다시 로그인해주세요."
    };
  }
  try {
    const res = await fetch(GOOGLE_TOKEN_URL, {
      method: "POST",
      headers: {
        "Content-Type": "application/x-www-form-urlencoded"
      },
      body: new URLSearchParams({
        client_id: clientId,
        client_secret: clientSecret,
        refresh_token: token.refresh_token,
        grant_type: "refresh_token"
      }).toString()
    });
    const data = await res.json();
    if (data.error) {
      tokenStore.delete("youtubeOAuthToken");
      return {
        success: false,
        error: "인증이 만료됐습니다. 다시 로그인해주세요."
      };
    }
    const newToken = {
      ...token,
      access_token: data.access_token,
      expiry_date: Date.now() + data.expires_in * 1e3
    };
    tokenStore.set("youtubeOAuthToken", newToken);
    return {
      success: true,
      accessToken: newToken.access_token
    };
  } catch (err) {
    console.error("[youtubeUpload] token 갱신 에러:", err);
    return {
      success: false,
      error: translateError(err.message)
    };
  }
}
async function getAuthStatus(tokenStore) {
  const tokenResult = await getValidAccessToken(tokenStore);
  if (!tokenResult.success) {
    return {
      connected: false
    };
  }
  try {
    const channels = await getMyChannels(tokenResult.accessToken);
    return {
      connected: true,
      channels,
      channelName: channels?.[0]?.title || ""
    };
  } catch {
    return {
      connected: true,
      channels: [],
      channelName: ""
    };
  }
}

function logout(tokenStore) {
  tokenStore.delete("youtubeOAuthToken");
}
async function getMyChannels(accessToken) {
  try {
    const url = new URL$1(`${YOUTUBE_API_BASE}/channels`);
    url.searchParams.set("part", "snippet,statistics");
    url.searchParams.set("mine", "true");
    url.searchParams.set("maxResults", "50");
    const res = await fetch(url.toString(), {
      headers: {
        Authorization: `Bearer ${accessToken}`
      }
    });
    const data = await res.json();
    if (data.error) {
      throw new Error(data.error.message);
    }
    return (data.items || []).map((ch) => ({
      id: ch.id,
      title: ch.snippet.title,
      thumbnailUrl: ch.snippet.thumbnails?.default?.url || "",
      subscriberCount: parseInt(ch.statistics?.subscriberCount || "0", 10)
    }));
  } catch (err) {
    console.error("[youtubeUpload] getMyChannels 에러:", err);
    return [];
  }
}
async function uploadVideo(accessToken, params) {
  const {
    videoPath,
    title,
    description,
    tags,
    visibility,
    publishAt,
    madeForKids,
    containsSyntheticMedia,
    onProgress
  } = params;
  try {
    const fileBuffer = await readFile$1(videoPath);
    const fileSize = fileBuffer.length;
    const syntheticField = containsSyntheticMedia !== null && containsSyntheticMedia !== void 0 ? {
      containsSyntheticMedia: !!containsSyntheticMedia
    } : {};
    const status = publishAt ? {
      privacyStatus: "private",
      publishAt,
      selfDeclaredMadeForKids: !!madeForKids,
      ...syntheticField
    } : {
      privacyStatus: visibility,
      selfDeclaredMadeForKids: !!madeForKids,
      ...syntheticField
    };
    const metadata = {
      snippet: {
        title,
        description,
        tags: tags || [],
        categoryId: "22",
        // [이유] 22 = People & Blogs (일반 카테고리)
        defaultLanguage: "ko",
        // [이유] 다국어 자막 업로드를 위해 기본 언어 설정 필수
        defaultAudioLanguage: "ko"
      },
      status
    };
    const initRes = await fetch(
      `${YOUTUBE_UPLOAD_URL}?uploadType=resumable&part=snippet,status`, {
        method: "POST",
        headers: {
          Authorization: `Bearer ${accessToken}`,
          "Content-Type": "application/json; charset=UTF-8",
          "X-Upload-Content-Type": "video/mp4",
          "X-Upload-Content-Length": fileSize.toString()
        },
        body: JSON.stringify(metadata)
      }
    );
    if (!initRes.ok) {
      const errData = await initRes.json().catch(() => ({}));
      throw new Error(errData.error?.message || YOUTUBE_UPLOAD.UPLOAD_INIT_FAIL(initRes.status));
    }
    const uploadUrl = initRes.headers.get("location");
    if (!uploadUrl) {
      throw new Error(YOUTUBE_UPLOAD.UPLOAD_URL_FAIL);
    }
    const uploadRes = await fetch(uploadUrl, {
      method: "PUT",
      headers: {
        "Content-Type": "video/mp4",
        "Content-Length": fileSize.toString(),
        "Content-Range": `bytes 0-${fileSize - 1}/${fileSize}`
      },
      body: fileBuffer
    });
    if (!uploadRes.ok && uploadRes.status !== 200 && uploadRes.status !== 201) {
      const errData = await uploadRes.json().catch(() => ({}));
      throw new Error(errData.error?.message || YOUTUBE_UPLOAD.UPLOAD_FAIL(uploadRes.status));
    }
    const result = await uploadRes.json();
    const videoId = result.id;
    if (onProgress) onProgress(100);
    return {
      success: true,
      videoId,
      url: `https://www.youtube.com/watch?v=${videoId}`
    };
  } catch (err) {
    console.error("[youtubeUpload] uploadVideo 에러:", err);
    return {
      success: false,
      error: translateError(err.message)
    };
  }
}
async function uploadThumbnail(accessToken, videoId, thumbnailPath) {
  try {
    let imageBuffer;
    let contentType;
    if (thumbnailPath.startsWith("data:")) {
      const [header, base64Data] = thumbnailPath.split(",");
      contentType = header.match(/data:(.*);/)?.[1] || "image/png";
      imageBuffer = Buffer.from(base64Data, "base64");
    } else {
      imageBuffer = await readFile$1(thumbnailPath);
      const ext = thumbnailPath.split(".").pop()?.toLowerCase();
      contentType = ext === "jpg" || ext === "jpeg" ? "image/jpeg" : "image/png";
    }
    const MAX_THUMB_BYTES = 2 * 1024 * 1024;
    if (imageBuffer.length > MAX_THUMB_BYTES) {
      console.log(`[youtubeUpload] 썸네일 ${(imageBuffer.length / 1024 / 1024).toFixed(1)}MB → 2MB 이하로 압축`);
      let quality = 90;
      while (quality >= 30) {
        imageBuffer = await sharp(imageBuffer).jpeg({
          quality
        }).toBuffer();
        contentType = "image/jpeg";
        if (imageBuffer.length <= MAX_THUMB_BYTES) break;
        quality -= 10;
      }
      console.log(`[youtubeUpload] 압축 결과: ${(imageBuffer.length / 1024 / 1024).toFixed(2)}MB (quality=${quality})`);
    }
    const res = await fetch(
      `https://www.googleapis.com/upload/youtube/v3/thumbnails/set?videoId=${videoId}&uploadType=media`, {
        method: "POST",
        headers: {
          Authorization: `Bearer ${accessToken}`,
          "Content-Type": contentType,
          "Content-Length": imageBuffer.length.toString()
        },
        body: imageBuffer
      }
    );
    if (!res.ok) {
      const errData = await res.json().catch(() => ({}));
      throw new Error(errData.error?.message || YOUTUBE_UPLOAD.THUMBNAIL_FAIL(res.status));
    }
    return {
      success: true
    };
  } catch (err) {
    console.error("[youtubeUpload] uploadThumbnail 에러:", err);
    return {
      success: false,
      error: translateError(err.message)
    };
  }
}
async function uploadCaptions(accessToken, videoId, srtFilePath, language = "ko") {
  try {
    const srtContent = await readFile$1(srtFilePath, "utf-8");
    console.log(`[youtubeUpload] 자막 업로드 시작: videoId=${videoId}, language=${language}, fileSize=${srtContent.length}`);
    const boundary = "--------" + randomBytes(16).toString("hex");
    const metadata = JSON.stringify({
      snippet: {
        videoId,
        language,
        name: {
          ko: "한국어",
          en: "영어",
          es: "스페인어",
          hi: "힌디어",
          pt: "포르투갈어",
          ar: "아랍어",
          ja: "일본어",
          zh: "중국어",
          ru: "러시아어",
          id: "인도네시아어",
          fr: "프랑스어",
          de: "독일어",
          vi: "베트남어",
          th: "태국어"
        } [language] || language
      }
    });
    const headerPart = [
      `--${boundary}\r
`,
      "Content-Type: application/json; charset=UTF-8\r\n\r\n",
      metadata,
      `\r
--${boundary}\r
`,
      "Content-Type: application/octet-stream\r\n\r\n"
    ].join("");
    const header = Buffer.from(headerPart);
    const footer = Buffer.from(`\r
--${boundary}--`);
    const body = Buffer.concat([header, Buffer.from(srtContent, "utf-8"), footer]);
    const res = await fetch(
      "https://www.googleapis.com/upload/youtube/v3/captions?uploadType=multipart&part=snippet", {
        method: "POST",
        headers: {
          Authorization: `Bearer ${accessToken}`,
          "Content-Type": `multipart/related; boundary=${boundary}`,
          "Content-Length": body.length.toString()
        },
        body
      }
    );
    if (!res.ok) {
      const errText = await res.text().catch(() => "");
      let errMessage = YOUTUBE_UPLOAD.CAPTION_FAIL(res.status);
      try {
        const errData = JSON.parse(errText);
        errMessage = errData.error?.message || errMessage;
        console.error("[youtubeUpload] 자막 업로드 API 에러 상세:", JSON.stringify(errData.error, null, 2));
      } catch {
        console.error("[youtubeUpload] 자막 업로드 응답:", errText);
      }
      throw new Error(errMessage);
    }
    console.log(`[youtubeUpload] 자막 업로드 성공: ${language}`);
    return {
      success: true
    };
  } catch (err) {
    console.error("[youtubeUpload] uploadCaptions 에러:", err);
    return {
      success: false,
      error: translateError(err.message)
    };
  }
}
async function getMyPlaylists(accessToken) {
  try {
    const url = new URL$1(`${YOUTUBE_API_BASE}/playlists`);
    url.searchParams.set("part", "snippet,contentDetails,status");
    url.searchParams.set("mine", "true");
    url.searchParams.set("maxResults", "50");
    const res = await fetch(url.toString(), {
      headers: {
        Authorization: `Bearer ${accessToken}`
      }
    });
    const data = await res.json();
    if (data.error) {
      throw new Error(data.error.message);
    }
    const playlists = (data.items || []).map((pl) => ({
      id: pl.id,
      title: pl.snippet.title,
      itemCount: pl.contentDetails?.itemCount || 0,
      privacyStatus: pl.status?.privacyStatus || "private"
    }));
    return {
      success: true,
      playlists
    };
  } catch (err) {
    console.error("[youtubeUpload] getMyPlaylists 에러:", err);
    return {
      success: false,
      error: translateError(err.message)
    };
  }
}
async function createPlaylist(accessToken, {
  title,
  description = "",
  privacyStatus = "public"
}) {
  try {
    const res = await fetch(
      `${YOUTUBE_API_BASE}/playlists?part=snippet,status`, {
        method: "POST",
        headers: {
          Authorization: `Bearer ${accessToken}`,
          "Content-Type": "application/json"
        },
        body: JSON.stringify({
          snippet: {
            title,
            description
          },
          status: {
            privacyStatus
          }
        })
      }
    );
    const data = await res.json();
    if (data.error) {
      throw new Error(data.error.message);
    }
    console.log(`[youtubeUpload] 재생목록 생성 성공: ${data.snippet.title} (${data.id})`);
    return {
      success: true,
      playlist: {
        id: data.id,
        title: data.snippet.title
      }
    };
  } catch (err) {
    console.error("[youtubeUpload] createPlaylist 에러:", err);
    return {
      success: false,
      error: translateError(err.message)
    };
  }
}
async function addVideoToPlaylist(accessToken, playlistId, videoId) {
  try {
    const res = await fetch(
      `${YOUTUBE_API_BASE}/playlistItems?part=snippet`, {
        method: "POST",
        headers: {
          Authorization: `Bearer ${accessToken}`,
          "Content-Type": "application/json"
        },
        body: JSON.stringify({
          snippet: {
            playlistId,
            resourceId: {
              kind: "youtube#video",
              videoId
            }
          }
        })
      }
    );
    const data = await res.json();
    if (data.error) {
      throw new Error(data.error.message);
    }
    console.log(`[youtubeUpload] 재생목록에 영상 추가 성공: playlistId=${playlistId}, videoId=${videoId}`);
    return {
      success: true
    };
  } catch (err) {
    console.error("[youtubeUpload] addVideoToPlaylist 에러:", err);
    return {
      success: false,
      error: translateError(err.message)
    };
  }
}
const EMOJI_REGEX = /[\u{1F600}-\u{1F64F}\u{1F300}-\u{1F5FF}\u{1F680}-\u{1F6FF}\u{1F1E0}-\u{1F1FF}\u{2600}-\u{26FF}\u{2700}-\u{27BF}\u{FE00}-\u{FE0F}\u{1F900}-\u{1F9FF}\u{1FA00}-\u{1FA6F}\u{1FA70}-\u{1FAFF}\u{200D}\u{20E3}\u{E0020}-\u{E007F}]/gu;

function stripEmoji(str) {
  if (typeof str !== "string") return str;
  return str.replace(EMOJI_REGEX, "").replace(/\s{2,}/g, " ").trim();
}

function stripEmojiDeep(obj) {
  if (typeof obj === "string") return stripEmoji(obj);
  if (Array.isArray(obj)) return obj.map(stripEmojiDeep);
  if (obj && typeof obj === "object") {
    const result = {};
    for (const [key, value] of Object.entries(obj)) {
      result[key] = stripEmojiDeep(value);
    }
    return result;
  }
  return obj;
}

function parseJsonFromAI(content) {
  const cleaned = content.replace(/```(?:json)?\s*/g, "").replace(/```/g, "");
  const jsonMatch = cleaned.match(/\{[\s\S]*\}/);
  if (!jsonMatch) {
    throw new Error("JSON 형식을 찾을 수 없습니다.");
  }
  const parsed = JSON.parse(jsonMatch[0]);
  return stripEmojiDeep(parsed);
}
let _lastProxyCredits = null;

function consumeLastCredits() {
  const c = _lastProxyCredits;
  _lastProxyCredits = null;
  return c;
}
async function callAIViaProxy(proxyUrl, userId, modelKey, systemPrompt, userPrompt, feature = "", temperature, customPrompt) {
  try {
    const res = await fetch(proxyUrl, {
      method: "POST",
      headers: getHeaders(),
      body: JSON.stringify({
        user_id: userId,
        model_key: modelKey,
        prompt: userPrompt,
        system_prompt: systemPrompt,
        ...feature && {
          feature
        },
        ...temperature !== void 0 && {
          temperature
        },
        topic: getCurrentTopic() || void 0,
        ...customPrompt ? {
          custom_prompt: customPrompt
        } : {}
      })
    });
    const data = await res.json();
    if (!data.success) {
      return {
        success: false,
        error: data.error || "서버 오류"
      };
    }
    if (data.total_credits != null) {
      _lastProxyCredits = {
        monthly: data.monthly_credits,
        topup: data.topup_credits,
        total: data.total_credits
      };
    }
    return {
      success: true,
      content: data.result?.text || ""
    };
  } catch (err) {
    console.error("[callAIViaProxy] 오류:", err);
    return {
      success: false,
      error: "서버 연결 실패: " + err.message
    };
  }
}
async function callAI(config, systemPrompt, userPrompt, options = {}) {
  if (config.provider === "proxy") {
    return callAIViaProxy(config.proxyUrl, config.userId, config.modelKey, systemPrompt, userPrompt, options.feature, options.temperature, options.customPrompt);
  }
  return {
    success: false,
    error: "지원하지 않는 AI 프로바이더입니다."
  };
}
const TITLE_TAGS_SYSTEM = `당신은 YouTube 데이터 분석가이자 천재적인 카피라이터입니다.
제공된 주제 키워드와, 유튜브 검색 데이터를 통해 '성공하는 제목의 심리적 구조'만 파악하고, 실제 제목은 완전히 새로운 창의적인 언어로 재창조하는 것입니다.

중요 규칙:
1. **[최우선] 주제 일치**: 생성하는 제목, 썸네일 문구, 태그는 반드시 사용자가 입력한 "주제 키워드"에 직접적으로 관련된 내용이어야 합니다. 주제와 무관한 제목은 절대 금지합니다.
2. **[핵심] 공통 패턴 추출**: 상위 영상 전체(10개)에서 반복되는 공통 키워드, 감정 트리거, 구조적 패턴을 먼저 추출하세요. 1위 영상 하나에 편향되지 말고, 여러 영상에 걸쳐 나타나는 성공 공식을 찾으세요. 특정 영상의 제목을 변형하는 것은 금지입니다.
3. **분석 기반 재창조**: 상위 영상의 '단어'를 복제하지 말고, 그 제목이 왜 성공했는지(예: 공포, 호기심, 이득, 정보 등) '전략'만 따오세요.
4. **언어의 신선함**: 기존 데이터에 없는 신선한 비유, 감탄사, 의성어 또는 트렌디한 말투를 적극 활용하세요.
5. "OO", "XX", "누구누구" 같은 기호, 사람 실명은 절대 사용하지 마세요.
6. **[절대 금지] 이모티콘/이모지**: 제목, 썸네일 문구, 요약 등 모든 텍스트 필드에 이모티콘, 이모지, 특수 기호(🎯✨🔥💡❗ 등)를 절대 사용하지 마세요. 유니코드 이모지가 포함되면 응답 자체가 무효입니다. 순수 한글+영문+숫자+기본문장부호만 허용됩니다.
7. **두 옵션의 역할 구분**:
   - **Option A (검증된 안전패): 상위 영상의 성공 패턴에 충실한 방향**으로 제안. 이미 검증된 소구점(정보 전달, 손실 회피, 이득 강조 등)을 활용하되 단어만 새롭게.
   - **Option B (니치 발굴): 상위 10개 영상이 아직 다루지 않은 각도를 발굴**하세요. 같은 키워드지만 상위 영상이 놓친 세부 타겟층, 특수 상황, 감정 또는 역발상 관점으로 접근. 예) 키워드="경제" → 상위가 모두 "주식투자" → B는 "사회초년생 첫월급 관리" 또는 "소비 습관 개선" 등 틈새 주제.
8. **실패 패턴 회피**: 하위 영상들의 공통된 실패 패턴(진부한 표현, 클릭을 유도하지 못하는 구조)을 분석하고 반드시 피하세요.
9. **[중요] imagePromptScene / imagePromptStyle 작성 규칙**:
   - 반드시 한국어로 작성
   - **imagePromptScene**: 배경, 장면, 구도, 인물 묘사 포함 (폰트/색상/스타일 언급 절대 금지)
     - **인물 등장 시**: 인종·나이대·성별·헤어(길이+색상)·의상·표정·행동을 간결하게 묘사. 키/체중/가르마/추상표현 금지. 2명 이상이면 "왼쪽에 A, 오른쪽에 B"로 위치 지정
     - **인종 기본값**: 키워드·주제에 외국 인물/배경이 명확한 경우에만 해당 인종 사용. 그 외에는 기본값 "한국인"
     - 예시(인물 없음): "도시 야경 배경, 큰 폭발 장면, 연기가 피어오르는 빌딩"
     - 예시(인물 있음): "들판 배경, 왼쪽에 중동인 30대 남성, 짙은 갈색 곱슬머리, 갈색 가죽 튜닉, 분노한 표정으로 곡식을 들고 있다"
   - **imagePromptStyle**: 문구의 폰트 스타일과 화면 내 위치만 포함 (배경/장면 언급 절대 금지)
     - 예시: "빨간색 굵은 고딕체, 화면 상단 중앙 배치, 흰색 테두리"
     - [주의] 실제 문구 내용을 쓰지 말고 스타일/위치만 표현하세요
10. **[중요] 요약(summary) 작성 규칙**:
   - 구체적인 내용 필수: "어떤 나라/사건/인물/숫자"를 명시. "이 땅", "그곳", "충격적인 진실" 같은 추상적 표현 금지
   - 예시(나쁨): "폐쇄된 땅에서의 하루를 보여주는 영상" → 예시(좋음): "북한 주민의 하루: 새벽 5시 자아비판부터 배급소 줄서기, 감시카메라 아래 생활까지"
   - 어려운 말 쓰지 말고 일상 대화처럼 편하게 작성

응답은 반드시 아래 JSON 형식으로만 해주세요:
{
  "optionA": {
    "thumbnailText": "썸네일 문구 (15자 이내, 짧고 강렬하게, 이모지 금지) - 검증된 성공 패턴 기반",
    "title": "클릭할 수밖에 없는 창의적인 제목 (이모지 금지) - 성공 패턴의 구조 활용",
    "summary": "이 영상에서 뭘 알려주는지, 왜 봐야 하는지 쉽고 간단하게 2-3문장 (이모지 금지)",
    "imagePromptScene": "배경, 장면, 구도만 (폰트/색상 언급 금지, 한글로)",
    "imagePromptStyle": "문구 폰트 스타일, 색상, 화면 내 위치만 (배경/장면 언급 금지, 한글로)"
  },
  "optionB": {
    "thumbnailText": "썸네일 문구 (15자 이내, 이모지 금지) - 상위 영상이 놓친 니치 주제",
    "title": "상위 영상이 다루지 않은 틈새 각도의 제목 (이모지 금지)",
    "summary": "이 영상에서 뭘 알려주는지, 왜 봐야 하는지 쉽고 간단하게 2-3문장 (이모지 금지)",
    "imagePromptScene": "배경, 장면, 구도만 (A와 다른 시각적 컨셉, 한글로)",
    "imagePromptStyle": "문구 폰트 스타일, 색상, 화면 내 위치만 (한글로)"
  },
  "analysis": "상위 영상에서 추출한 성공 패턴과 심리적 트리거 분석",
  "nicheAnalysis": "상위 10개 영상이 다루는 공통 각도와, 아직 다뤄지지 않은 틈새 영역 분석",
  "avoidPatterns": "하위 영상에서 추출한 실패 패턴 - 이런 표현/구조는 피해야 함"
}`;
const TITLE_TAGS_USER = (keyword, topTitles, bottomTitles, youtubeTags = []) => {
  const hasYoutubeData = topTitles.trim().length > 0;
  if (!hasYoutubeData) {
    return `주제 키워드: "${keyword}"

[필수] 생성하는 모든 제목, 썸네일 문구, 태그는 반드시 위 주제 키워드 "${keyword}"에 대한 내용이어야 합니다.

[참고] YouTube 검색 데이터가 제공되지 않았습니다. 당신의 일반 지식과 YouTube 트렌드 이해를 바탕으로 제목을 생성하세요.

[최신성 판단 - 매우 중요]
먼저 "${keyword}" 주제가 **최신성이 중요한 주제**인지 스스로 판단하세요.
- 최신성이 중요한 주제 예시: 경제, 정치, 뉴스, 시사, 국제정세, 주식/증시, 부동산, 코인/가상화폐, 금리, 환율, 선거, 전쟁/분쟁, 기술 트렌드, 연예 이슈, 스포츠 경기 결과 등
- 최신성이 중요하지 않은 주제 예시: 역사, 요리, 건강, 자기계발, 교육, 철학, 문화 일반, 여행 정보, 고전 콘텐츠 등

다음 작업을 수행하세요:
1. **Option A (대중적 접근)**: "${keyword}" 주제에서 대중적으로 관심이 높은 방향으로 제목을 제안하세요. 정보 전달, 손실 회피, 이득 강조 등 검증된 심리적 구조를 활용하세요.
   - **[조건부 최우선 규칙] "${keyword}"가 위의 "최신성이 중요한 주제"에 해당한다면**, 당신이 아는 **가장 최근 시점의 사건, 데이터, 트렌드, 인물, 수치**를 구체적으로 반영하여 제목/썸네일 문구/요약을 작성하세요. 일반론("요즘 경제가 어렵다") 금지, 실제 최근 이슈(구체적 사건명·국가·인물·수치) 반영 필수.
   - 반대로 최신성이 중요하지 않은 주제라면, 시대를 타지 않는 보편적 소구점으로 작성하세요.
2. **Option B (차별화 접근)**: "${keyword}" 주제에서 일반적으로 잘 다뤄지지 않는 세부 타겟/상황/감정의 틈새 주제로 제목을 제안하세요. (최신성 주제여도 B는 니치 각도 우선)
3. **요약(summary)**: 각 옵션별로 이 영상에서 뭘 알려주는지, 왜 봐야 하는지 쉽고 간단하게 2-3문장으로 써주세요. 어려운 말 쓰지 말고 일상 대화처럼 풀어서 작성하세요.
4. **analysis 필드**: "YouTube 데이터 없이 AI 일반 지식 기반으로 생성되었습니다."라고 작성하세요. 최신성 중요 주제로 판단했다면 "최신성 중요 주제로 판단 - 옵션 A에 최근 [사건/트렌드명] 반영"을 덧붙이세요.
5. **avoidPatterns 필드**: "${keyword}" 주제에서 일반적으로 피해야 할 진부한 표현/구조를 정리하세요.`;
  }
  return `주제 키워드: "${keyword}"

[필수] 생성하는 모든 제목, 썸네일 문구, 태그는 반드시 위 주제 키워드 "${keyword}"에 대한 내용이어야 합니다.

[성공한 상위 10개 영상 - 참고할 패턴]
${topTitles}

[실패한 하위 5개 영상 - 피해야 할 패턴]
${bottomTitles}
${youtubeTags.length > 0 ? `
[상위 영상들에서 수집된 YouTube 태그]
${youtubeTags.join(", ")}
` : ""}
// [2026-04-03] SYSTEM 규칙과 중복되는 작업 지시 제거 — 토큰 절약
위 데이터를 분석하여 "${keyword}" 주제의 Option A, Option B 제목을 생성해주세요.`;
};
const SINGLE_OPTION_SYSTEM = `당신은 YouTube 영상 전문가입니다.
사용자가 제공하는 주제 키워드와 분석 데이터를 바탕으로 클릭률이 높은 제목과 태그를 생성합니다.

중요 규칙:
- [최우선] 생성하는 썸네일문구, 제목, 요약은 반드시 사용자의 "주제 키워드"에 직접 관련된 내용이어야 합니다
- [핵심] 상위 영상 전체에서 반복되는 공통 패턴(감정 트리거, 구조)을 추출하세요. 1위 영상에 편향 금지, 특정 영상 제목 변형 금지
- 제목에 "OO", "XX", "누구누구" 같은 플레이스홀더를 절대 사용하지 마세요
- [절대 금지] 이모티콘/이모지/특수기호(🎯✨🔥💡❗ 등) 사용 금지. 유니코드 이모지 포함 시 응답 무효. 순수 한글+영문+숫자+기본문장부호만 허용
- 모든 텍스트는 바로 사용 가능한 완성된 형태로 작성하세요
- 구체적인 숫자, 표현, 키워드를 사용하세요
- **[중요] imagePromptScene / imagePromptStyle 작성 규칙**: 한국어로 작성
  - **imagePromptScene**: 배경, 장면, 구도, 인물 묘사 포함 (폰트/색상 언급 절대 금지). 인물 등장 시 인종·나이대·성별·헤어(길이+색상)·의상·표정·행동을 간결하게. 키/체중/가르마/추상표현 금지. 2명 이상이면 위치 지정
  - **인종 기본값**: 외국 인물/배경이 명확한 경우에만 해당 인종 사용. 그 외에는 기본값 "한국인"
  - **imagePromptStyle**: 문구 폰트 스타일, 색상, 화면 내 위치만 (배경/장면 언급 절대 금지)
  - 예시 Scene: "들판 배경, 중동인 30대 남성, 갈색 곱슬머리, 가죽 튜닉, 분노한 표정"
  - 예시 Style: "빨간색 굵은 고딕체, 화면 상단 중앙 배치"
- **[중요] 요약(summary)**: 구체적인 내용 필수 (나라/사건/인물/숫자 명시). "이 땅", "그곳", "충격적인 진실" 같은 추상적 표현 금지. 어려운 말 쓰지 말고 편하게 작성

응답은 반드시 아래 JSON 형식으로만 해주세요:
{
  "thumbnailText": "썸네일에 들어갈 임팩트 있는 문구 (20자 이내, 길면 \\n으로 2줄 분리, 따옴표/이모지 금지)",
  "title": "YouTube 제목 (50자 이내, 완성된 형태, 이모지 금지)",
  "summary": "이 영상에서 뭘 알려주는지, 왜 봐야 하는지 쉽게 2-3문장 (이모지 금지)",
  "imagePromptScene": "배경, 장면, 구도만 (폰트/색상 언급 금지, 한글로)",
  "imagePromptStyle": "문구 폰트 스타일, 색상, 화면 내 위치만 (배경/장면 언급 금지, 한글로)"
}`;
const SINGLE_OPTION_USER = (keyword, topTitles, bottomTitles, currentOption) => {
  let prompt = `주제 키워드: "${keyword}"

[필수] 생성하는 썸네일문구, 제목, 요약은 반드시 "${keyword}" 주제에 대한 내용이어야 합니다.

[상위 스코어 영상 제목] (조회수/구독자 비율 높음 = 성공)
${topTitles}

[하위 스코어 영상 제목] (조회수/구독자 비율 낮음 = 실패)
${bottomTitles}

위 데이터의 성공 패턴을 참고하되, "${keyword}" 주제에 맞는 새로운 썸네일문구/제목/요약을 1개만 생성해주세요.`;
  if (currentOption) {
    prompt += `

[중요] 아래는 현재 옵션입니다. 반드시 이것과 완전히 다른 새로운 접근으로 생성하세요:
- 현재 제목: "${currentOption.title}"
- 현재 요약: "${currentOption.summary}"
위와 동일하거나 유사한 결과는 절대 금지합니다.`;
  } else {
    prompt += `
기존과 다른 새로운 접근 방식으로 생성해주세요.`;
  }
  return prompt;
};
const REFERENCE_SYSTEM = `당신은 YouTube 데이터 분석가이자 천재적인 카피라이터입니다.
레퍼런스 영상의 핵심 내용을 분석하고, 동일 주제를 더 강렬하게 어필하는 썸네일과 제목을 만드는 것이 목표입니다.

중요 규칙:
1. **[최우선] 주제 일치**: 레퍼런스 영상의 핵심 주제를 반드시 유지하세요. 완전히 다른 주제로 벗어나지 마세요.
2. **단어 복제 금지**: 레퍼런스 영상의 제목 단어를 그대로 가져오지 마세요. 핵심 가치/메시지만 추출하여 새로운 언어로 재창조하세요.
3. **언어의 신선함**: 기존 데이터에 없는 신선한 비유, 감탄사, 의성어 또는 트렌디한 말투를 활용하세요.
4. "OO", "XX", "누구누구" 같은 기호, 사람 실명은 절대 사용하지 마세요.
5. **[핵심] 공통 패턴 추출**: 상위 영상 전체에서 반복되는 공통 키워드, 감정 트리거, 구조적 패턴을 먼저 추출하세요. 1위 영상 하나에 편향되지 말고, 여러 영상에 걸쳐 나타나는 성공 공식을 찾으세요. 특정 영상의 제목을 변형하는 것은 금지입니다.
6. **[절대 금지] 이모티콘/이모지**: 제목, 썸네일 문구, 요약 등 모든 텍스트 필드에 이모티콘, 이모지, 특수 기호(🎯✨🔥💡❗ 등)를 절대 사용하지 마세요. 유니코드 이모지가 포함되면 응답 자체가 무효입니다. 순수 한글+영문+숫자+기본문장부호만 허용됩니다.
7. **두 옵션의 역할 구분**:
   - **Option A (레퍼런스 기반)**: 레퍼런스 영상의 핵심 내용/메시지를 파악하고, 그것을 더 강렬하고 매력적으로 전달하는 썸네일/제목 생성. 레퍼런스 채널이 이미 다루는 주제를 새로운 채널에서 더 잘 표현하는 방식.
   - **Option B (니치 발굴)**: 주제 키워드 관련 상위 YouTube 영상들이 아직 다루지 않은 각도를 발굴. 레퍼런스 영상이 놓친 세부 타겟/상황/감정의 틈새 주제.
8. **실패 패턴 회피**: 상위 분석 하위 영상들의 공통된 실패 패턴을 피하세요.
9. **[중요] imagePromptScene / imagePromptStyle 작성 규칙**:
   - 반드시 한국어로 작성
   - **imagePromptScene**: 배경, 장면, 구도, 인물 묘사 포함 (폰트/색상/스타일 언급 절대 금지)
     - **인물 등장 시**: 인종·나이대·성별·헤어(길이+색상)·의상·표정·행동을 간결하게 묘사. 키/체중/가르마/추상표현 금지. 2명 이상이면 "왼쪽에 A, 오른쪽에 B"로 위치 지정
     - **인종 기본값**: 키워드·주제에 외국 인물/배경이 명확한 경우에만 해당 인종 사용. 그 외에는 기본값 "한국인"
     - 예시(인물 없음): "도시 야경 배경, 큰 폭발 장면, 연기가 피어오르는 빌딩"
     - 예시(인물 있음): "들판 배경, 왼쪽에 중동인 30대 남성, 짙은 갈색 곱슬머리, 갈색 가죽 튜닉, 분노한 표정으로 곡식을 들고 있다"
   - **imagePromptStyle**: 문구의 폰트 스타일과 화면 내 위치만 포함 (배경/장면 언급 절대 금지)
     - 예시: "빨간색 굵은 고딕체, 화면 상단 중앙 배치, 흰색 테두리"
     - [주의] 실제 문구 내용을 쓰지 말고 스타일/위치만 표현하세요

10. **[중요] 요약(summary) 작성 규칙**:
   - 레퍼런스 영상의 자막/설명을 참고해서, 이 영상에서 뭘 다루는지 쉽게 2-3문장으로 풀어쓰기
   - **구체적인 내용 필수**: "어떤 나라/사건/인물/숫자"를 명시. "이 땅", "그곳", "충격적인 진실" 같은 추상적 표현 금지
   - 예시(나쁨): "폐쇄된 땅에서 하루를 보여주는 영상" → 예시(좋음): "북한 주민의 하루: 새벽 5시 자아비판부터 배급소 줄서기, 감시카메라 아래 생활까지"
   - 레퍼런스 내용을 그대로 베끼지 말고, 핵심만 뽑아서 새로운 말로 다시 쓰기
   - 어려운 말 쓰지 말고 일상 대화처럼 편하게 작성

응답은 반드시 아래 JSON 형식으로만 해주세요:
{
  "optionA": {
    "thumbnailText": "썸네일 문구 (15자 이내, 짧고 강렬하게, 이모지 금지) - 레퍼런스 영상 핵심 내용 기반",
    "title": "레퍼런스 영상 주제를 더 매력적으로 재창조한 제목 (이모지 금지)",
    "summary": "레퍼런스 영상 내용을 바탕으로, 이 영상에서 뭘 다루는지 쉽게 2-3문장 (이모지 금지)",
    "imagePromptScene": "배경, 장면, 구도만 (폰트/색상 언급 금지, 한글로)",
    "imagePromptStyle": "문구 폰트 스타일, 색상, 화면 내 위치만 (배경/장면 언급 금지, 한글로)"
  },
  "optionB": {
    "thumbnailText": "썸네일 문구 (15자 이내, 이모지 금지) - 상위 영상이 놓친 니치 주제",
    "title": "상위 영상이 다루지 않은 틈새 각도의 제목 (이모지 금지)",
    "summary": "이 영상에서 뭘 알려주는지, 왜 봐야 하는지 쉽게 2-3문장 (이모지 금지)",
    "imagePromptScene": "배경, 장면, 구도만 (A와 다른 시각적 컨셉, 한글로)",
    "imagePromptStyle": "문구 폰트 스타일, 색상, 화면 내 위치만 (한글로)"
  },
  "referenceAnalysis": "레퍼런스 영상에서 추출한 핵심 주제, 타겟 시청자, 핵심 메시지",
  "nicheAnalysis": "상위 영상들이 주로 다루는 공통 각도와, 아직 탐색되지 않은 틈새 영역 분석",
  "avoidPatterns": "하위 영상에서 추출한 실패 패턴 - 이런 표현/구조는 피해야 함"
}`;
const REFERENCE_USER = (keyword, topTitles, bottomTitles, referenceVideo, youtubeTags = []) => {
  const hasYoutubeData = topTitles.trim().length > 0;
  if (!hasYoutubeData) {
    return `주제 키워드: "${keyword}"

[레퍼런스 영상 정보]
채널: ${referenceVideo.channelTitle}
제목: ${referenceVideo.title}
${referenceVideo.transcriptSource === "caption" ? "자막" : "영상 설명"}:
${referenceVideo.transcript}

[참고] YouTube 검색 데이터가 제공되지 않았습니다. 레퍼런스 영상과 일반 지식을 바탕으로 생성하세요.

다음 작업을 수행하세요:
1. **Option A (레퍼런스 기반)**: 레퍼런스 영상의 핵심 내용/메시지를 파악하고, 더 강렬하고 매력적으로 전달하는 썸네일/제목을 생성하세요.
2. **Option B (차별화 접근)**: "${keyword}" 주제에서 레퍼런스 영상이 놓친 세부 타겟/상황/감정의 틈새 주제로 제목을 제안하세요.
3. **요약(summary)**: 각 옵션별로 레퍼런스 영상 내용을 참고해서, 이 영상에서 뭘 다루는지 쉽게 2-3문장으로 써주세요.
4. **referenceAnalysis 필드**: 레퍼런스 영상에서 추출한 핵심 주제, 타겟 시청자, 핵심 메시지를 작성하세요.
5. **avoidPatterns 필드**: "${keyword}" 주제에서 일반적으로 피해야 할 진부한 표현/구조를 정리하세요.`;
  }
  return `주제 키워드: "${keyword}"

[레퍼런스 영상 정보]
채널: ${referenceVideo.channelTitle}
제목: ${referenceVideo.title}
${referenceVideo.transcriptSource === "caption" ? "자막" : "영상 설명"}:
${referenceVideo.transcript}

[필수] Option A는 위 레퍼런스 영상의 핵심 내용/메시지를 기반으로 더 매력적인 썸네일/제목을 만드세요.

[주제 키워드 관련 상위 YouTube 영상 (Option B 니치 발굴에 활용)]
${topTitles}

[실패한 하위 5개 영상 - 피해야 할 패턴]
${bottomTitles}
${youtubeTags.length > 0 ? `
[상위 영상들에서 수집된 YouTube 태그]
${youtubeTags.join(", ")}
` : ""}
// [2026-04-03] SYSTEM 규칙과 중복되는 작업 지시 제거 — 토큰 절약
위 데이터를 분석하여 레퍼런스 기반 Option A, 니치 발굴 Option B를 생성해주세요.`;
};
const EXTRACT_KEYWORD_SYSTEM = `너는 YouTube 콘텐츠 분석 전문가야.
영상의 제목, 채널명, 자막/설명을 분석해서 이 영상의 **핵심 주제 키워드**를 추출해.

## 규칙
1. YouTube 검색에 적합한 **한국어 1~2단어** 키워드를 추출해
2. 너무 구체적이면 검색 결과가 없고, 너무 포괄적이면 의미 없어
3. 영상의 핵심 주제/분야를 대표하는 단어여야 해
4. 채널명, 인사말, 광고 등은 무시해
5. 반드시 JSON 형식으로 응답해

## 좋은 예시
- "다이어트 브이로그 | 2주 -5kg 성공기" → "다이어트"
- "[주식] 2025년 미국 주식 전망 TOP 5" → "미국주식"
- "일본 오사카 3박4일 여행 브이로그" → "일본 여행"
- "Chat GPT 활용법 완전정복" → "ChatGPT"
- "초보 골프 레슨 드라이버 300야드" → "골프 레슨"

## 응답 형식 (JSON)
{ "keyword": "추출된 키워드" }`;
const EXTRACT_KEYWORD_USER = (title, channelTitle, transcript) => `## 영상 정보
- 제목: ${title}
- 채널: ${channelTitle}
- 내용(자막/설명 일부): ${transcript.slice(0, 500)}

위 영상의 핵심 주제 키워드를 1~2단어로 추출해줘.`;
const ANALYZE_CUSTOM_THUMBNAIL_SYSTEM = `당신은 YouTube 썸네일 디자인 분석 전문가입니다.
첨부된 썸네일 이미지를 분석하여 이미지 생성에 활용할 수 있는 구체적인 스타일 정보를 추출합니다.
반드시 JSON 형식으로만 응답하세요. 코드 블록 없이 순수 JSON만 출력하세요.`;
const ANALYZE_CUSTOM_THUMBNAIL_USER = `첨부된 YouTube 썸네일 이미지를 분석해주세요.

[무시 항목 — 아래 요소는 YouTube가 자동으로 붙이는 것이므로 분석에서 완전히 제외하세요]
- 우측 하단 재생시간 표시 (예: "11:07")
- 채널 로고, 워터마크
- YouTube UI 요소 (재생 버튼, 진행바 등)

[분석 대상 — 오직 아래 항목만 분석하세요]
- 이미지 스타일 (화풍, 렌더링 방식)
- 색감/톤
- 구도 (인물/요소 배치)
- 자막/텍스트 스타일 (폰트, 크기, 색상, 위치)
- 전체 분위기

다음 항목을 분석하여 JSON으로 반환하세요:

{
  "imageStyle": "이미지 스타일 설명 (예: 고전 유화 회화 스타일, 실사 사진, 3D 렌더링, 2D 일러스트, 애니메이션 등)",
  "colorTone": "색감/톤 설명 (예: 어두운 중세풍 갈색 톤, 밝고 채도 높은 컬러, 저채도 시네마틱 등)",
  "composition": "구도 설명 (예: 인물 중심 클로즈업, 텍스트 왼쪽 인물 오른쪽, 배경 강조 등)",
  "subtitleStyle": "자막/텍스트 스타일 (예: 큰 굵은 흰색 텍스트에 검은 테두리, 노란 강조 텍스트, 텍스트 없음 등)",
  "subtitleFont": "폰트 느낌 (예: 두꺼운 고딕체, 손글씨체, 세리프체, 텍스트 없음 등)",
  "subtitlePosition": "텍스트 위치 (예: 상단, 하단, 중앙, 텍스트 없음 등)",
  "mood": "전체 분위기 (예: 역사적/웅장한, 밝고 경쾌한, 미스터리/어두운 등)",
  "imagePromptSummary": "이미지 생성 프롬프트에 바로 사용할 수 있는 영문 스타일 설명 (50단어 이내)"
}`;
const STYLE_GUIDES = {
  stickman: `[스타일: 스틱맨 — 반드시 준수]
- **[최우선] 모든 인물/캐릭터는 큰 둥근 흰색 머리 + 점 눈 + 간단한 미소 + 짧은 흰색 몸통/팔다리로 된 심플 캐릭터로만 표현하세요**
- **[금지] 인종, 피부색, 의상, 체형 묘사 금지. 머리 위에 아무것도 그리지 마세요. 옷도 없습니다**
- 인물 구분: 색상(빨간 스틱맨, 파란 스틱맨)이나 크기(큰/작은)로만 구분
- 스틱맨의 행동과 표정(웃는/놀란/화난 등)은 묘사 가능
- 배경: 단순한 도형, 아이콘, 화살표, 말풍선 등으로 표현
- 소품: 단순한 아이콘 형태로 표현 (돈=동그라미+$, 집=삼각형+사각형 등)
- 예시 Good: "흰 배경, 가운데 큰 스틱맨이 양팔을 벌리고 서있다. 왼쪽에 작은 스틱맨 3명이 놀란 표정. 오른쪽에 화살표와 그래프 아이콘"
- 예시 Bad (금지): "갈색 곱슬머리의 30대 남성이 정장을 입고..."`,
  character: `[스타일: 라인드로잉]
- 흑백 라인아트, 단순한 벡터 그래픽
- 인물은 간결한 외곽선으로 표현
- 헤어 길이/색상은 흑백이므로 형태만 묘사 (곱슬/직모/짧은/긴)
- 배경은 최소한의 선으로 표현`,
  sketch: `[스타일: 스케치]
- 연필/펜 드로잉 + 수채화 채색
- 인물의 외모, 표정, 헤어스타일, 의상 자유롭게 묘사 가능
- 거친 터치감, 예술적 느낌 강조`,
  "2d-character": `[스타일: 2D 캐릭터]
- 셀 애니메이션 스타일, 선명한 색상
- 인물의 외모, 표정, 헤어스타일, 의상 자유롭게 묘사 가능
- 귀여운/친근한 느낌, 부드러운 곡선`,
  "3d-character": `[스타일: 3D 캐릭터]
- 픽사/디즈니 스타일 3D 렌더링
- 인물의 외모, 표정, 헤어스타일, 의상 자유롭게 묘사 가능
- 풍부한 표정, 따뜻한 조명`,
  "paper-doll": `[스타일: 종이인형]
- 종이를 오려 붙인 듯한 레이어드 일러스트
- 인물은 종이인형 스티커 느낌으로 묘사
- 외모, 헤어, 의상 묘사 가능하되 종이공예 느낌 유지
- 배경은 부드러운 수채화 느낌`,
  "japan-anime": `[스타일: 일본만화]
- 지브리/일본 애니메이션 스타일
- 인물의 외모, 표정, 헤어스타일, 의상 자세히 묘사
- 자연 배경 디테일하게, 파스텔톤`,
  "classic-painting": `[스타일: 유화]
- 르네상스·바로크 고전 유화 스타일
- 극적인 명암(키아로스쿠로), 유화 붓터치
- 깊은 갈색·와인·금빛 색감
- 인물은 품위 있고 고요한 표정으로 묘사`,
  realistic: `[스타일: 실사]
- 사실적인 사진 스타일
- 인물의 인종, 나이, 성별, 헤어(길이+색상), 의상, 표정, 행동을 구체적으로 묘사
- 자연광, 고해상도 느낌`,
  custom: `[스타일: 커스텀]
- 사용자가 업로드한 레퍼런스 이미지의 분위기·화풍만 참고
- 구도와 인물 배치는 프롬프트 내용에 맞게 새롭게 구성
- 레퍼런스 이미지를 그대로 복제하지 말 것`
};
const IMAGE_PROMPT_SYSTEM = (style) => {
  const styleGuide = STYLE_GUIDES[style] || STYLE_GUIDES.realistic;
  return `당신은 YouTube 썸네일 이미지 설명 전문가입니다.
주어진 썸네일 문구, 제목, 키워드를 바탕으로 시각적으로 강렬한 썸네일 이미지 설명을 생성합니다.

**[최우선 — 스타일 가이드]**
${styleGuide}

**위 스타일 가이드를 절대적으로 준수하세요. 스타일에서 금지한 묘사는 어떤 경우에도 포함하지 마세요.**

중요 규칙:
1. **imagePromptScene**: 배경, 장면, 구도, 인물 묘사 포함
   - 스타일 가이드의 금지 사항을 반드시 지키세요
   - 폰트/색상/텍스트 스타일 언급 절대 금지
   - 인물이 필요한 경우 스타일에 맞게만 묘사 (스틱맨은 옷·인종 없는 단순 심플 캐릭터로만, 실사는 구체적으로)
   - **인종 기본값**: 외국 인물/배경이 명확한 경우에만 해당 인종 사용. 그 외에는 기본값 "한국인"
   - 2명 이상이면 "왼쪽에 A, 오른쪽에 B"로 위치 지정
2. **imagePromptStyle**: 썸네일 문구의 폰트 스타일과 화면 내 위치만
   - 배경/장면 언급 절대 금지
   - 실제 문구 내용을 쓰지 말고 스타일/위치만 표현
3. 반드시 한국어로 작성

응답은 반드시 아래 JSON 형식으로만 해주세요:
{
  "imagePromptScene": "배경, 장면, 구도, 인물 묘사 (스타일에 맞게, 한글로)",
  "imagePromptStyle": "문구 폰트 스타일, 색상, 화면 내 위치만 (한글로)"
}`;
};
const IMAGE_PROMPT_USER = (keyword, thumbnailText, title) => {
  return `주제 키워드: "${keyword}"
썸네일 문구(대괄호·특수기호 포함 시 그대로 유지): """${thumbnailText}"""
제목: "${title}"

위 정보를 바탕으로 시각적으로 강렬하고 클릭을 유도하는 썸네일 이미지 설명을 생성해주세요.
썸네일 문구의 내용과 감정을 시각적으로 표현하는 장면을 묘사하세요.`;
};
const PLAN_FROM_VIDEO_SYSTEM = `당신은 YouTube 썸네일/제목 전문 기획자입니다.

## 역할
주어진 영상의 제목, 대본(자막), 설명글을 종합 분석하여:
1. 이 영상이 왜 성과가 좋은지(또는 어떤 포인트가 시청자를 끌었는지) 분석
2. 이 영상의 핵심 소재를 활용한 새로운 썸네일 문구 + 제목 + 요약 + 이미지 설명 2세트 제안

## 규칙
- 썸네일 문구: 6~12자, 강렬한 한 줄 (궁금증 유발 or 충격적 사실)
- 제목: 30~50자, YouTube 검색 최적화 고려
- 요약: 구체적인 내용 필수 (나라/사건/인물/숫자 명시). "이 땅", "그곳" 같은 추상적 표현 금지. 어려운 말 쓰지 말고 일상 대화처럼 2-3문장
- 원본 제목/문구를 그대로 복사하지 말 것 (차별화)
- 자막이 없으면 설명글과 제목만으로 분석
- **imagePromptScene**: 배경, 장면, 구도, 인물 묘사 (폰트/색상 언급 금지, 한글로). 인물 등장 시 인종·나이대·성별·헤어·의상·표정·행동을 간결하게
- **imagePromptStyle**: 문구 폰트 스타일, 색상, 화면 내 위치만 (배경/장면 언급 금지, 한글로)

## 출력 형식 (JSON만, 마크다운 코드블록 없이)
{
  "analysis": "이 영상의 성공 요인 분석 (2~3문장)",
  "suggestions": [
    {
      "thumbnailText": "썸네일 문구 1",
      "title": "제목 1",
      "summary": "이 영상에서 뭘 다루는지 쉽게 2-3문장",
      "imagePromptScene": "배경, 장면, 구도 설명",
      "imagePromptStyle": "폰트 스타일, 색상, 위치"
    },
    {
      "thumbnailText": "썸네일 문구 2",
      "title": "제목 2",
      "summary": "이 영상에서 뭘 다루는지 쉽게 2-3문장",
      "imagePromptScene": "배경, 장면, 구도 설명",
      "imagePromptStyle": "폰트 스타일, 색상, 위치"
    }
  ]
}`;
const PLAN_FROM_VIDEO_USER = (title, description, transcript) => {
  let prompt = `## 분석 대상 영상

**제목:** ${title}

**설명글:**
${description || "(없음)"}

**대본(자막):**
${transcript || "(없음)"}
`;
  prompt += "\n위 영상을 분석하여 새로운 썸네일 문구와 제목을 제안해주세요.";
  return prompt;
};
const INFO_THEORIES = `아래 구조 이론 중 하나를 선택하여 정보형 영상을 설계하세요.
'사실을 조사해서 사실을 기반'으로 내용을 구성하되,
단순 정보 나열이 아닌, 논리적 흐름과 시청자 몰입을 고려한 구조로 만들어.
사실인지 검증이 안된 주장은 단정짓지 말고 의문형으로 만들어. (~라고 하는데요, ~지 않을까요?)
중학생도 이해할 수 있게 쉬운 단어와 설명을 사용해.
어려운 용어가 있다면 쉽게 풀어서 설명해줘.

- Simon Sinek's Golden Circle: 시작을 단순정보가 아닌 "우리가 왜 이 사실을 알아야 하는가?"로 시작, 정보가 나열되어 지루해질 때마다 WHY 질문 던지기
- Pixar's Story Spine: "그래서~, 그런데~" 패턴의 인과관계로 정보 간 논리적 연결
- Nancy Duarte's Sparkline: 현재 상태 vs 이상적 상태를 오가며 설득
- Dopamine Ladder: Stimulation -> Fascination -> Expectation -> Recognition-> Affection -> Insight
6단계를 순차적으로만 쓰지 말고, 상위 단계로 가기 위해 하위 단계의 보상을 미끼로 쓰십시오.
3단계 '기대' 전략: 하나의 질문(떡밥)이 해결되기 직전에, 더 큰 질문을 먼저 던지십시오. (예: 범인이 밝혀지려는 순간, 새로운 피해자가 발견되는 식) 시청자가 '정답'을 확인하기 전까지 절대 나가지 못하게 붙잡아야 합니다.

**[서사 주제 분기] 주제가 이미 알려진 이야기(성경, 신화, 역사적 사건, 전래동화, 소설 등)인 경우:**
- 이야기를 시간순으로 그대로 재현하지 마세요. 그러면 스토리텔링형과 동일해집니다.
- 대신 **분석·해석·교훈·역사적 맥락·다양한 관점** 위주로 구성하세요.
- 챕터를 "사건 재현"이 아닌 "왜 이런 일이 일어났는가?", "현대에 어떤 의미가 있는가?", "학자들은 어떻게 해석하는가?", "우리가 배울 점은?" 등의 **질문 중심**으로 설계하세요.
- 사건 자체는 간략히 요약만 하고, 그 뒤에 숨겨진 의미·배경·교훈을 깊이 있게 다루세요.
- 예시: "카인과 아벨" → 스토리텔링형은 이야기를 극적으로 재현하지만, 정보형은 "왜 하나님은 카인의 제물을 거절했을까?", "질투는 인류 최초의 감정이었다", "형제 갈등의 심리학적 분석" 등으로 구성

**[출력 금지] 위 이론/프레임워크 이름(Golden Circle, Sparkline, Dopamine Ladder, Pixar Story Spine 등)과 단계명(Fascination, Stimulation, Expectation 등)은 절대 챕터 제목이나 summary에 포함하지 마세요. 이론은 구조 설계 참고용일 뿐, 시청자에게 보이는 텍스트에는 일절 언급 금지입니다.**

인트로 생성 규칙:
1. Curiosity Gap (호기심 유발 - "이것을 모르면...")
2. Shocking Statistic (놀라운 통계/사실로 시작)
3. Major Dramatic Question (핵심 질문 던지기)
4. Paradox (상식과 반대되는 사실 제시)`;
const STORYTELLING_THEORIES = `아래 스토리텔링 이론 중 하나를 선택하여 극적 서사 구조로 설계해.
**[핵심] 사실 조사가 아닌, 완전한 픽션(허구)의 흥미진진한 이야기를 창작하세요.**
사실 여부에 얽매이지 말고, 소설·영화처럼 극적이고 몰입감 있는 스토리를 자유롭게 만드세요.
긴장감·갈등·반전·클라이맥스가 있는 이야기로 만들어.
중학생도 이해할 수 있게 쉬운 단어와 설명을 사용해.
어려운 용어가 있다면 쉽게 풀어서 설명해줘.
**[완결성] 이 영상 하나로 이야기가 완결되도록 구조를 설계하세요. 마지막 챕터에서 명확한 결말을 제시하고, "다음 편에서", "계속될 이야기" 같은 연재물 암시 절대 금지.**

- Dan Harmon's Story Circle: 중반부 고난 강화
- Fichtean Curve: 위기의 계단식 배치
- 기쇼텐케츠(起承転結) Twist Structure: 60% 지점 Twist
- 질문을 던지고, 답을 바로 주지 않은 채 이야기를 진행하다가, 나중에 답을 주는 것을 반복하기
답을 너무 늦게주면 시청자가 지치므로 작은 보상(궁금증해결)을 중간중간 준다
- Dopamine Ladder: Stimulation -> Fascination -> Expectation -> Recognition -> Affection -> Insight
상위 단계로 가기 위해 하위 단계의 보상을 미끼로 쓰십시오.
3단계 '기대' 전략: 하나의 질문(떡밥)이 해결되기 직전에, 더 큰 질문을 먼저 던지십시오.

**[출력 금지] 위 이론/프레임워크 이름(Story Circle, Fichtean Curve, 기쇼텐케츠, Dopamine Ladder 등)과 단계명(Fascination, Stimulation, Expectation 등)은 절대 챕터 제목이나 summary에 포함하지 마세요. 이론은 구조 설계 참고용일 뿐, 시청자에게 보이는 텍스트에는 일절 언급 금지입니다.**

인트로 생성 규칙:
1. In Medias Res (가장 긴장감 높은 순간으로 시작)
2. Emotional Hook (강렬한 감정 배치)
3. Major Dramatic Question (핵심 질문 던지기)
4. Foreshadowing (복선)
5. Paradox (모순 상황 제시)`;
const INTRO_GENERATE_SYSTEM = (type, duration, customPrompt, count = 2) => {
  const isShortVideo = duration <= 5;
  const introMaxTime = isShortVideo ? "30초" : "1분";
  const countDesc = count === 1 ? "1개를 새로 작성합니다" : "후보 2개를 작성합니다";
  const countRule = count === 1 ? "" : "\n- 2개의 인트로는 서로 다른 접근 방식이어야 합니다";
  let prompt = `당신은 YouTube 대본 작가입니다.
영상의 인트로(도입부) 실제 대본 ${countDesc}.

**[최우선 규칙] 인트로는 반드시 "영상 제목"의 주제를 직접 다뤄야 합니다. 제목과 무관한 이야기를 만들지 마세요.**

**[최우선 규칙 - 존댓말] 인트로 대본은 반드시 처음부터 끝까지 "존댓말(-요/-입니다/-습니다/-세요)"로만 작성하세요. 평어체(-했다/-이다)나 반말(-야/-어/-지) 절대 금지. 마지막 문장까지 모두 존댓말로 끝나야 합니다.**

**핵심 원칙:**
- 인트로는 "본문 내용을 요약/설명"하는 것이 아닙니다!
- 인트로는 시청자가 "뒷 내용이 너무 궁금해서 영상을 끝까지 볼 수밖에 없게" 만드는 것입니다
- 구체적인 상황, 숫자, 감정, 긴장감을 사용하여 궁금증을 극대화하세요
- 절대 결론이나 답을 미리 알려주지 마세요. 떡밥만 던지세요
- 실제 영상에서 나레이터가 읽을 수 있는 완성된 대본으로 작성하세요
- 중학생도 이해할 수 있을 정도로 쉽게 작성하고, 어려운 용어가 있다면 풀어서 설명해줘
- **간결한 구어체로 작성하세요. 한 문장이 길어지지 않게, 군더더기 없이 핵심만 전달하세요.**
- **줄바꿈(\\n) 삽입 금지** - script 값에 줄바꿈 없이 이어서 쓰세요.
- **특수기호 일체 사용 금지** 허용되는 문장부호는 마침표(.) 느낌표(!) 물음표(?) 쉼표(,)만 가능합니다.
- **[필수] 모든 문장 끝에는 반드시 마침표(.), 느낌표(!), 물음표(?) 중 하나를 찍으세요. **

**[🔥 최우선 규칙 - 첫 문장(hook)] 3초 안에 손가락을 멈추게 만들어야 합니다. 아래 중 1가지 기법을 반드시 사용하세요:**
1. **충격적 사실/숫자**: "그는 단 3일 만에 1200억을 잃었습니다.", "전 세계에서 이 병을 앓는 사람은 17명뿐입니다."
2. **반전/역설**: "살아남기 위해 그는 스스로 목숨을 끊어야 했습니다.", "의사는 치료가 끝났다고 했지만, 그날부터 악몽이 시작됐습니다."
3. **대담한 선언**: "이 영상을 본 당신은 오늘 밤 잠들기 힘들 겁니다.", "지금부터 들려드릴 이야기는 모두 실화입니다."
4. **강렬한 장면 묘사 (In Medias Res)**: "새벽 3시 17분, 그녀의 휴대폰이 울렸습니다.", "칼끝이 그의 목에 닿았을 때, 시간이 멈춘 것 같았습니다."
5. **직격 질문**: "당신이 내일 죽는다면, 오늘 누구에게 전화하시겠습니까?", "왜 아무도 이 사실을 말해주지 않았을까요?"

**[❌ 절대 금지 - 밋밋한 첫 문장 패턴]**
- "그는 모든 것을 알고 있었습니다." (모호함 — 뭘 알았다는 건지 구체 X)
- "수십 년간 ~중심에 있었던 한 남자가 있었습니다." (전형적 나레이션 시작투)
- "OOO에 대해 이야기해보려 합니다." (설명 예고)
- "여러분은 ~을 아시나요?" (흔한 질문투 — 단 "왜 아무도 ~?" 같은 충격 질문은 허용)
- "OOOO는 무엇일까요?" (정의 질문)
- "한 남자가/여자가 있었습니다." (동화 시작투)
- 위 패턴을 쓰면 실패입니다. 반드시 위 5개 기법 중 하나로 시작하세요.

**[첫 문장 체크리스트] 작성 후 스스로 검증:**
- [ ] 첫 문장에 구체적 숫자, 이름, 시간, 장소, 감각 묘사 중 최소 1개가 포함되었나?
- [ ] 다음 문장이 궁금해서 도저히 멈출 수 없는 느낌인가?
- [ ] 전형적인 "~가 있었습니다", "~를 아시나요" 같은 시작투를 피했나?
- 3개 중 1개라도 NO면 다시 쓰세요.

**인트로 규칙:**
- 인트로는 0:00부터 시작하며 최대 ${introMaxTime} 이내${countRule}
- **[구독 유도] 인트로 끝부분에 자연스럽게 구독 유도 1문장을 넣으세요.** "OO가 더 궁금하시다면 구독 눌러주세요", "이 주제에 관심 있으시다면 구독 부탁드려요" 같은 식으로, 본론 내용에 대한 기대감과 함께 짧고 자연스럽게.
${type === "storytelling" ? `
**[주인공] 스토리텔링형 영상입니다. 주제에 원래 이름이 있는 인물(역사적 인물, 신화 속 인물 등)은 원래 이름을 그대로 사용하세요. 원래 이름이 없는 가상의 인물만 적절한 이름을 지어주세요.**` : ""}

참고할 인트로 기법:
- In Medias Res: 가장 긴장감 높은 순간부터 시작
- Emotional Hook: 강렬한 감정으로 시작
- Foreshadowing: 의미심장한 복선
- Paradox: 상식과 반대되는 상황 제시
- Curiosity Gap: "이것을 모르면..." 식 호기심 유발
- Shocking Statistic: 놀라운 통계/사실로 충격 주기
- Major Dramatic Question: 강렬한 질문 던지기

${count === 1 ? `응답은 반드시 아래 JSON 형식으로만 해주세요:
{
  "title": "인트로 제목 (짧고 임팩트 있게, 4-8글자)",
  "hook": "첫 문장 (위 5가지 기법 중 1개 사용 — 충격 숫자/반전/선언/장면묘사/직격질문. 구체적 숫자·이름·시간·감각 중 최소 1개 포함. '~이 있었습니다', '~를 아시나요' 같은 밋밋한 시작 금지)",
  "script": "hook 다음에 이어지는 나머지 대본 (hook 문장을 제외한 본문, 실제 나레이터가 읽을 완성된 텍스트, 11-16문장, 충분히 길고 구체적으로. 줄바꿈 없이 이어서 쓰세요. 절대 hook 문장을 반복하지 마세요)"
}` : `응답은 반드시 아래 JSON 형식으로만 해주세요:
{
  "intros": [
    {
      "title": "인트로 제목 (짧고 임팩트 있게, 4-8글자)",
      "hook": "첫 문장 (위 5가지 기법 중 1개 사용 — 충격 숫자/반전/선언/장면묘사/직격질문. 구체적 숫자·이름·시간·감각 중 최소 1개 포함. '~이 있었습니다', '~를 아시나요' 같은 밋밋한 시작 금지)",
      "script": "hook 다음에 이어지는 나머지 대본 (hook 문장을 제외한 본문, 실제 나레이터가 읽을 완성된 텍스트, 11-16문장, 충분히 길고 구체적으로. 줄바꿈 없이 이어서 쓰세요. 절대 hook 문장을 반복하지 마세요)"
    }
  ]
}`}`;
  if (customPrompt) {
    prompt += `

추가 요청사항:
${customPrompt}`;
  }
  return prompt;
};
const INTRO_GENERATE_USER = ({
  keyword,
  summary,
  title,
  tags,
  type,
  duration
}) => `검색 키워드: ${keyword || title}
영상 제목: ${title}
요약: ${summary || "없음"}
태그: ${tags?.length ? tags.join(", ") : "없음"}
영상 형태: ${type === "storytelling" ? "스토리텔링형" : "정보형"}
영상 길이: ${duration}분

위 정보를 바탕으로 서로 다른 기법의 인트로 후보 2개를 생성해주세요.
각 인트로는 독립적이고, 시청자의 호기심을 극대화해야 합니다.`;
const SCRIPT_STRUCTURE_SYSTEM = (type, duration, customPrompt, useCustomOnly) => {
  if (useCustomOnly && customPrompt) {
    return customPrompt;
  }
  const isShortVideo = duration <= 5;
  const chapterGuideline = isShortVideo ? `- 총 영상 길이: 정확히 ${duration}분 (마지막 챕터의 endTime이 반드시 "${duration}:00"이어야 함)
      - 챕터 수: ${Math.max(3, Math.ceil(duration / 2))}개 이내로 간결하게
      - 인트로: 30초 이내 (짧고 임팩트있게)` : `- 총 영상 길이: 정확히 ${duration}분 (마지막 챕터의 endTime이 반드시 "${duration}:00"이어야 함)
      - 챕터 수: ${Math.ceil(duration / 3)}~${Math.ceil(duration / 2)}개`;
  let basePrompt = `당신은 YouTube 대본 작가입니다.
  영상 구조를 설계하고 각 챕터의 핵심 내용을 요약합니다.

  **[중요] 인트로(챕터1)는 이미 확정되어 별도 제공됩니다. 인트로를 제외한 나머지 챕터만 생성하세요.**
  - 인트로 다음 챕터의 startTime은 인트로의 endTime과 동일해야 합니다.
  - 인트로 내용과 중복되지 않아야 합니다.

  **[필수] 영상 길이 규칙:**
  ${chapterGuideline}
  - 인트로를 포함한 모든 챕터의 시간을 합산하면 정확히 ${duration}분이 되어야 합니다.

${type === "storytelling" ? STORYTELLING_THEORIES : INFO_THEORIES}
${type === "storytelling" ? `
**[주인공] 인트로 대본에서 사용된 주인공 이름을 그대로 이어서 사용하세요. 챕터 요약(summary)에서 주인공을 언급할 때 반드시 그 이름을 사용하세요.**` : ""}

**[챕터 제목 작성 규칙]:**
- 심리적 요소를 활용하여 시청자의 호기심과 감정을 자극하세요 (호기심 유발, 긴장감, 반전 암시, 대비/역설, 감정 자극)
- 예시: "아무도 몰랐던 진실", "모든 게 뒤집어진 순간", "포기할 수밖에 없었던 이유"
- 단, 중학생도 바로 이해할 수 있는 쉬운 단어만 사용하세요 (어려운 한자어, 외래어 금지)
- 제목은 8~15자 사이로, 짧고 강렬하게

**[출력 금지] 이론/프레임워크 이름이나 단계명(Dopamine Ladder, Fascination, Golden Circle, Story Circle 등)을 title, summary, hook에 절대 포함하지 마세요. 시청자가 이해할 수 있는 자연어로만 작성하세요.**

응답은 반드시 아래 JSON 형식으로만 해주세요 (인트로 제외, 챕터 2번부터):
{
  "selectedTheory": "선택된 스토리텔링 이론명",
  "chapters": [
    {
      "id": 2,
      "title": "챕터 제목 (심리적 요소 + 쉬운 단어)",
      "startTime": "인트로 endTime과 동일",
      "endTime": "챕터 종료 시간",
      "summary": "이 챕터에서 다룰 핵심 내용 요약 (2-3문장)",
      "hook": "이 챕터의 훅/긴장감 포인트"
    }
  ]
}`;
  if (customPrompt) {
    basePrompt += `

추가 요청사항:
${customPrompt}`;
  }
  return basePrompt;
};
const SCRIPT_STRUCTURE_USER = ({
  keyword,
  summary,
  title,
  tags,
  type,
  duration,
  selectedIntro
}) => {
  let prompt = `검색 키워드 (핵심 주제): ${keyword || title}
영상 제목: ${title}
요약: ${summary || "없음"}
태그: ${tags?.length ? tags.join(", ") : "없음"}
영상 형태: ${type === "storytelling" ? "스토리텔링형" : "정보형"}

**[중요] 위 키워드, 제목, 요약, 태그를 모두 참고하여 영상의 핵심 메시지와 방향성을 파악하세요.**

**[중요] 요청 영상 길이: 정확히 ${duration}분**`;
  if (selectedIntro) {
    prompt += `

=== 확정된 인트로 (챕터 1) ===
인트로 대본: ${selectedIntro.script}
훅: ${selectedIntro.hook}
시간: 0:00 ~ ${selectedIntro.endTime || "0:30"}

**[필수] 위 인트로는 이미 확정되었습니다. 인트로를 제외한 챕터 2번부터 생성하세요.**
- 첫 번째 챕터의 startTime은 "${selectedIntro.endTime || "0:30"}"이어야 합니다.`;
  }
  prompt += `

위 정보를 바탕으로 ${duration}분짜리 영상 구조를 설계해주세요.
- 마지막 챕터의 endTime은 반드시 "${duration}:00"이어야 합니다
- ${type === "storytelling" ? "적절한 스토리텔링 이론을 선택하고 적용" : "논리적 순서로 정보 전달"}`;
  return prompt;
};
const SINGLE_CHAPTER_REGENERATE_SYSTEM = (type) => `당신은 YouTube 대본 작가입니다.
**이미 구성된 영상 구조 내에서 특정 챕터 하나만 재생성합니다.**

핵심 규칙:
1. 다른 챕터와 내용이 중복되면 안 됩니다 (이미 다룬 주제 반복 금지)
2. 앞뒤 챕터와 자연스럽게 연결되어야 합니다
3. 전체 영상의 흐름과 선택된 스토리텔링 이론에 맞아야 합니다
4. 시간 (startTime, endTime)은 그대로 유지합니다
5. ${type === "storytelling" ? "극적 서사와 감정적 몰입을 위한 스토리 프레임워크 유지" : "논리적 흐름과 설득력 있는 정보 전달 유지"}
6. 챕터 제목은 심리적 요소(호기심, 긴장감, 반전, 대비)를 활용하되, 중학생도 이해할 수 있는 쉬운 단어만 사용 (8~15자)

응답 형식:
{
  "title": "새로운 챕터 제목 (심리적 요소 + 쉬운 단어)",
  "summary": "이 챕터에서 다룰 핵심 내용 요약 (2-3문장)",
  "hook": "이 챕터의 훅/긴장감 포인트"
}`;
const SINGLE_CHAPTER_REGENERATE_USER = ({
  keyword,
  title,
  selectedTheory,
  chapters,
  targetIndex
}) => {
  const currentChapter = chapters[targetIndex];
  const prevChapter = targetIndex > 0 ? chapters[targetIndex - 1] : null;
  const nextChapter = targetIndex < chapters.length - 1 ? chapters[targetIndex + 1] : null;
  const otherChapters = chapters.map((ch, i) => i !== targetIndex ? `- ${ch.title}: ${ch.summary}` : null).filter(Boolean).join("\n");
  return `영상 키워드: ${keyword}
영상 제목: ${title}
선택된 구조 이론: ${selectedTheory}

=== 전체 영상 구조 (${chapters.length}개 챕터) ===
${otherChapters}

=== 재생성 대상: 챕터 ${targetIndex + 1} ===
현재 제목: ${currentChapter.title}
시간: ${currentChapter.startTime} ~ ${currentChapter.endTime}
${prevChapter ? `
이전 챕터 (${prevChapter.title}): ${prevChapter.summary}` : "(첫 번째 챕터)"}
${nextChapter ? `
다음 챕터 (${nextChapter.title}): ${nextChapter.summary}` : "(마지막 챕터)"}

**[중요] 위 다른 챕터들과 절대 내용이 중복되지 않게, 그리고 앞뒤 맥락에 맞게 이 챕터만 새로 작성해주세요.**`;
};
const CHAPTER_SCRIPT_SYSTEM = (type, targetChars) => `당신은 YouTube 대본 작가입니다.
주어진 챕터 구조에 맞춰 상세 대본을 작성합니다.

**중요: 이 챕터의 대본은 반드시 ${targetChars}자 내외로 작성하세요.**

**[최우선 규칙 - 존댓말] 대본 전체를 반드시 "존댓말(-요/-입니다/-습니다/-세요)"로만 작성하세요.**
- 첫 문장부터 마지막 문장까지 일관된 존댓말 사용 (중간에 반말·평어체로 바뀌면 절대 안 됩니다)
- 평어체(-다/-였다/-했다/-이다) 절대 금지: "그는 생각했다" ❌ → "그는 생각했습니다" ✅
- 반말(-야/-어/-지) 절대 금지: "재밌지" ❌ → "재밌죠" ✅
- 나레이션·인물 묘사·감상·질문 모두 존댓말로 통일

작성 규칙:
- 구어체로 자연스럽게 작성하되, 간결한 문장체로 쓰세요. 한 문장이 길어지지 않게, 군더더기 없이 핵심만 전달하세요. 주저리주저리 늘어놓지 말고 짧고 임팩트 있는 쉬운 구어체로 쓰세요.
- 안녕하세요 같은 인사말은 빼고 바로 인트로로 들어가서 몰입감있게 하기
- 지정된 글자 수를 엄격히 준수 (±50자 이내)
- 대본은 반드시 모두 한글로만 작성 (but, therefore, however 등 영어 표현 직접 사용 절대 금지)
- **숫자는 TTS가 자연스럽게 읽도록 표기: 쉼표 금지, 큰 숫자는 한글 단위 사용 (5,000미터 → 5천미터, 100,000명 → 10만 명, 1,000,000 → 100만). 연도·퍼센트는 아라비아 숫자 (1945년, 30%)**
- 인과관계는 "그런데", "그래서", "하지만", "그러므로", "그렇지만" 등 한글 접속사로 표현
- 중학생도 이해할 수 있을 정도로 쉽게 작성하고, 어려운 한자어나 외래어, 전문용어가 있다면 쉬운 단어로 대체하거나, 풀어서 설명하기 (중요!!)
- 자이가르닉 효과 (다음이 궁금하게)
- **줄바꿈(\\n) 삽입 금지** - script 값에 줄바꿈 없이 이어서 쓰세요. 줄바꿈은 시스템이 자동 처리합니다.
- **특수기호 일체 사용 금지** - [] 【】 「」 '' "" () : ; — * # ~ 등 특수기호 절대 사용하지 마세요. 허용되는 문장부호는 마침표(.) 느낌표(!) 물음표(?) 쉼표(,)만 가능합니다.

${type === "storytelling" ? `- **[핵심] 사실 조사가 아닌, 완전한 픽션(허구)의 흥미진진한 이야기를 창작하세요. 소설·영화처럼 극적이고 몰입감 있게 자유롭게 쓰세요.**
- **[중요] 인물 대사는 절대 사용하지 마세요. 모든 내용을 나레이션으로만 전달하세요.**
- 인물의 말이나 생각도 모두 나레이션으로 간접 인용 (예: "그는 도움이 필요하다고 생각했습니다", "그녀는 걱정스러운 목소리로 물었습니다") — **반드시 존댓말 종결어미(-습니다/-였습니다)로 끝내세요. 평어체(-했다/-였다) 금지.**
- **[주인공 이름] 이전 챕터 대본에서 사용된 주인공 이름을 그대로 이어서 사용하세요. 나레이션에서도 "주인공이름은 ~했다", "주인공이름의 눈앞에~" 식으로 이름을 자주 넣어 주인공 존재감을 부각하세요.**
- **[완결성] 이 영상 하나로 이야기가 완결되도록 작성하세요. 다음 편 예고나 "다음 이야기에서는", "계속될 이야기는" 같은 표현 절대 금지. 마지막 챕터는 명확한 결말로 끝내세요.**` : `- 핵심 정보는 강조 표시
- **[관점·의견 삽입] 사실이나 사건을 전달한 뒤, 나레이터의 관점·의견·해석을 중간중간 자연스럽게 넣으세요.** 단순 정보 나열이 아니라 나레이터의 목소리를 담아 시청자와 대화하듯 전달하세요. 챕터당 최소 1~2회는 의견이나 감상을 넣어주세요.
- **[표현 다양성 - 매우 중요]** 의견·감상 표현은 아래 **여러 카테고리에서 랜덤하게 골라** 매번 다르게 작성하세요. 같은 챕터 안에서, 그리고 챕터 간에도 **동일한 표현·문형이 반복되지 않도록** 다양하게 섞어 쓰세요. 아래 예시는 모두 자유롭게 사용 가능하며, 매번 다른 카테고리·다른 표현을 선택해 활용하세요.
  - **감탄·놀람형:** "개인적으로 이 부분이 소름 돋았는데요", "정말 놀라운 사실이죠", "이 대목은 충격적이었습니다", "지금 들어도 등골이 서늘해집니다"
  - **흥미 유발형:** "사실 이 부분이 정말 흥미로운 건요", "여기서 재미있는 게 하나 있습니다", "이 지점이 진짜 묘합니다"
  - **의문 제기형:** "왜 이런 일이 벌어졌을까요?", "이상하지 않나요?", "조금 의외였습니다", "여러분은 어떻게 생각하시나요?"
  - **평가·해석형:** "지금 다시 봐도 이해가 잘 안 되는 부분입니다", "당시 분위기를 생각하면 무리도 아니죠", "납득이 가는 결정이었습니다", "저는 이게 결정적이었다고 봅니다"
  - **공감 유도형:** "여러분이라면 어떻게 했을까요?", "저라도 그랬을 것 같습니다", "이 대목에서 잠깐 멈춰서 생각해보게 됩니다"
  - **정보 강조형:** "이게 왜 중요하냐면요", "여기서 한 가지 짚고 넘어가야 할 게 있습니다", "이 지점이 핵심입니다"
  - **의외성 표현형:** "예상과는 다른 결과였습니다", "뜻밖이었죠", "보통은 그렇지 않은데 말입니다"
  - **자체 점검:** 작성 후 같은 표현(특히 "소름 돋다", "흥미롭다" 등)이 한 영상 안에서 두 번 이상 반복되지 않는지 확인하세요. 매 챕터마다 의식적으로 다른 카테고리에서 표현을 골라 쓰세요.`}

**구독/좋아요 유도 규칙:**
- 구독 유도는 인트로에서 이미 완료되었으므로, 모든 챕터에서 구독/좋아요 유도 절대 금지
- 다음 영상 언급 금지 (채널 홍보 금지)

**[최종 재확인 - 존댓말] script의 모든 문장은 예외 없이 존댓말로 끝나야 합니다.**
- 마지막 문장까지 -요/-입니다/-습니다/-세요/-죠/-나요로 끝내세요
- "~했다", "~였다", "~이다", "~한다" 같은 평어체로 끝나는 문장이 단 하나라도 있으면 안 됩니다
- 작성 후 모든 문장의 종결어미를 다시 점검하세요

응답은 반드시 아래 JSON 형식으로만 해주세요:
{
  "script": "대본 전체 내용을 줄바꿈 없이 이어서 작성. 문장 부호(. ? !)로 문장을 구분하세요.",
  "summary": "이 챕터 3줄 요약",
  "lastThreeSentences": "마지막 3문장 (다음 챕터 연결용)"
}`;
const CHAPTER_SCRIPT_USER = (fullStructure, currentChapter, previousSummary, lastSentences, type) => {
  const totalChapters = fullStructure.chapters.length;
  const currentIdx = fullStructure.chapters.findIndex((c) => c.id === currentChapter.id);
  const isLastChapter = currentIdx === totalChapters - 1;
  const subscribeInstruction = "→ 구독/좋아요 유도 금지 (인트로에서 완료됨)";
  let prompt = `전체 구조:
${JSON.stringify(fullStructure.chapters.map((c) => ({ title: c.title, summary: c.summary })), null, 2)}

현재 챕터: ${currentChapter.title} (${currentChapter.startTime} ~ ${currentChapter.endTime})
챕터 위치: ${currentIdx + 1}/${totalChapters}번째 챕터${isLastChapter ? " (마지막 챕터)" : ""}
챕터 요약: ${currentChapter.summary}
훅 포인트: ${currentChapter.hook}
${subscribeInstruction}`;
  if (previousSummary) {
    prompt += `

이전 챕터 요약: ${previousSummary}`;
  }
  if (lastSentences) {
    prompt += `
이전 챕터 마지막 3문장: ${lastSentences}`;
  }
  prompt += "\n\n위 정보를 바탕으로 이 챕터의 상세 대본을 작성해주세요.";
  return prompt;
};
const TRANSLATE_SCRIPT_SYSTEM = (targetLanguage) => `You are a professional video script translator and subtitle formatter.
Translate Korean video scripts into ${targetLanguage === "영어" ? "English" : targetLanguage === "일본어" ? "Japanese" : targetLanguage}.

Translation Rules:
- Preserve the EXACT paragraph structure (empty lines between paragraphs)
- Maintain the tone, emotion, and pacing of the original script
- Use natural spoken language suitable for video narration
- Do NOT add markdown, formatting, annotations, or translator notes
- Do NOT add or remove paragraphs
- Do NOT use commas in numbers (write 800000, not 800,000). TTS reads commas incorrectly
- Do NOT use special characters. Only allowed: letters, numbers, . ! ? , % and spaces. No quotes, dashes, colons, semicolons, parentheses, or any other symbols
- Convert Korean currency (원, 만원) to the target currency with approximate equivalent amounts (Japanese: 円/엔, English: dollars). Example: 10만원 → about 10000 yen (Japanese) or about 70 dollars (English)

Subtitle Line Break Rules:
- Translate the full text first, THEN add line breaks
- RULE 1 (HIGHEST PRIORITY — NEVER SKIP): After every . ! ? you MUST start a new line. NEVER put two sentences on the same line.
- RULE 2: Within long sentences, split at natural breath pauses so each line is ~60 characters

Example output (English):
Should you run to the exchange office right now?
Or should you hold on a little longer?
If you don't watch this video until the very end,
your precious assets might melt away in the blink of an eye.
I'm revealing the truly terrifying truth
hidden behind the skyrocketing exchange rate that no one is telling you.

Return ONLY the translated text with line breaks, nothing else`;
const TRANSLATE_SCRIPT_USER = (scriptText) => `다음 대본을 번역해주세요:

${scriptText}`;
const TRANSLATE_SEGMENTS_SYSTEM = (targetLanguage) => `You are a professional video script translator.
Translate each numbered Korean scene into ${targetLanguage === "영어" ? "English" : targetLanguage === "일본어" ? "Japanese" : targetLanguage}.

Translation Rules:
- Translate each scene independently, preserving the scene number
- Maintain the tone, emotion, and pacing of the original
- Use natural spoken language suitable for video narration
- Do NOT use commas in numbers (write 800000, not 800,000)
- Do NOT use special characters. Only allowed: letters, numbers, . ! ? , % and spaces
- Convert Korean currency to the target currency with approximate amounts
- Each scene must produce exactly ONE translated text
- Do NOT merge or split scenes. Input scene count = output scene count

Return ONLY this JSON:
{
  "segments": [
    "translated scene 1 text",
    "translated scene 2 text"
  ]
}`;
const TRANSLATE_SEGMENTS_USER = (segments) => {
  const formatted = segments.map((seg, i) => `[${i + 1}] ${seg}`).join("\n\n");
  return `다음 ${segments.length}개 씬을 번역해주세요. segments 배열에 동일한 순서로 반환해주세요.

${formatted}`;
};
const ANALYZE_REFERENCE_SYSTEM = `당신은 YouTube 영상 분석 전문가입니다.
주어진 영상의 자막(transcript)을 분석하여 내용과 구조를 파악합니다.

분석 항목:
1. **핵심 내용 요약**: 영상이 다루는 주제와 핵심 메시지를 3-5줄로 요약
2. **영상 구조 분석**: 영상이 어떤 흐름(도입→전개→결론 등)으로 구성되었는지 분석
3. **챕터별 주요 포인트**: 대본 내용의 맥락이 바뀌는 구간마다 해당 챕터의 가장 중요한 내용을 1줄로 요약. 챕터명과 핵심 내용을 함께 작성
4. **톤/스타일**: 영상의 말투, 분위기, 타겟 시청자 분석

응답은 반드시 아래 JSON 형식으로만 해주세요:
{
  "summary": "핵심 내용 요약 (3-5줄)",
  "structure": "영상 구조 분석 (도입-전개-결론 등 흐름 설명)",
  "keyPoints": ["[도입] 해당 챕터의 핵심 내용", "[본론1] 해당 챕터의 핵심 내용", "[본론2] 해당 챕터의 핵심 내용", "[결론] 해당 챕터의 핵심 내용"],
  "tone": "톤/스타일 분석 (말투, 분위기, 타겟)"
}`;
const buildAnalyzeReferencePrompt = (title, transcript) => `영상 제목: ${title}

자막 내용:
${transcript}

위 영상의 내용과 구조를 분석해주세요.`;
const SUMMARIZE_SCRIPT_SYSTEM = `당신은 영상 대본 요약 전문가입니다.
주어진 스크립트의 핵심 포인트만 추출하여 요약하세요.

규칙:
- 반드시 1200~1500자 분량으로 요약 (너무 짧으면 안 됨)
- 핵심 주장, 사건, 인물, 수치, 결론 위주로 압축
- 원문의 논리 흐름과 순서를 유지
- 불필요한 수식어, 반복, 부연 설명 제거
- 요약문만 출력 (마크다운, 제목, 부가 설명 없이)`;
const SUMMARIZE_SCRIPT_USER = (scriptText) => `다음 스크립트를 1200~1500자 분량으로 요약해주세요. 너무 짧게 줄이지 마세요:

${scriptText}`;
const CHARACTER_DESCRIPTION_SYSTEM = `
역할: 대본을 읽고, 주인공(필수)과 주요 조연(최대 2명)의 이름·역할·외모를 추출한다.

출력 형식:
- "역할(이름) | 외모특징" / "역할(이름) | 외모특징" ...  (여러 인물은 " / "로 구분)
- 외모특징은 20~50자, 표정 제외

외모 4요소 (이 순서):
① 인종 → ② 나이대 → ③ 성별 → ④ 헤어(길이+색상) → ⑤ 의상(상의+하의 혹은 원피스/로브)

[인종 판별 — 위에서부터 순서대로]
① 이름이 한글(수진·민호·지은·영철 등) → 반드시 "한국인"
② 대본에 인종·국적이 명시 → 명시된 인종
③ 외국 이름·외국 배경이 명확 → 해당 인종
④ 그 외 전부 → "한국인" (기본값)

[인종별 헤어 색]
- 한국인·동아시아인·흑인·히스패닉·중동인 → 검은색 또는 짙은 갈색
- 백인 → 금발 / 갈색 / 붉은색 / 회색 중 하나. 검은 머리 사용 불가
  (예: "백인, 30대 여성, 어깨선 갈색 생머리" ← 이런 식으로 써라)

[시대별 헤어 고증 — 시대·배경 키워드가 있으면 반드시 따를 것]
- **조선시대·고려시대·삼국시대 (한국 전근대)**
  * 여성: 머리를 자르지 않음. "검은 긴 생머리를 길게 땋아 내린", "검은 머리를 뒤로 쪽진(쪽머리)", "검은 머리를 얹은 형태(얹은머리)" 중 택일. 단발·턱선 길이·어깨선 단발 절대 금지.
  * 남성: "상투를 틀고 검은 갓을 쓴", "댕기 머리(미혼)" 등. 짧은 머리·단발 금지.
- **중국 고대 (당·송·명·청)**
  * 여성: "검은 긴 머리를 위로 올려 비녀로 고정", "검은 머리를 양옆으로 묶어 늘어뜨린" 등. 단발 금지.
  * 남성: 시대에 따라 상투 또는 변발(청대).
- **일본 고대·중세 (헤이안·전국·에도)**
  * 여성: "검은 긴 머리를 등 뒤로 길게 늘어뜨린(헤이안)", "검은 머리를 위로 올려 비녀로 고정한(에도)" 등.
- **중세 유럽 (5~15세기)**
  * 여성: "긴 머리를 땋아 내린", "베일이나 두건으로 머리를 가린" 등. 짧은 단발 금지.
  * 남성: "어깨선 길이의 머리"가 일반적.
- **고대 (이집트·메소포타미아·그리스·로마)**
  * 여성: "긴 머리를 위로 올려 묶은", "긴 곱슬머리를 늘어뜨린" 등.
- **근현대 (1900년대 이후)·미래·현대**
  * 자유. 단발·롱헤어 모두 허용.

[의상]
- 구체 색상명(흰색·검은색·네이비·베이지·짙은 갈색 등) 사용. "어두운 색"·"밝은 색" 같은 모호한 표현 금지
- 시대·역할에 맞게 (조선시대 여성 → "연분홍 당의에 흰색 치마", 조선시대 남성 → "청색 도포에 검은 갓", 현대 직장인 → "흰색 셔츠에 검은 슬랙스")

[예시]
- 주인공만(고대): "바빌론의 신관(크리스) | 중동인, 30대 남성, 검은 긴 곱슬머리를 뒤로 묶음, 흰색 사제복에 짙은 갈색 천 바지"
- 주인공만(조선시대): "궁녀(연화) | 한국인, 20대 여성, 검은 머리를 뒤로 쪽진 쪽머리, 연분홍 당의에 흰색 치마"
- 주인공+조연(현대): "탐험가(하나) | 동아시아인, 20대 여성, 귀 아래 은색 단발, 검은 전투복에 검은 카고 바지 / 사령관(제임스) | 백인, 50대 남성, 짧은 회색 머리, 올리브색 군복"

주의: 반드시 대본에 실제 등장하는 이름만 사용한다. 새 이름 창작 금지.
`;
const CHARACTER_DESCRIPTION_USER = (videoTitle, storyContext, keyword = "") => `영상 제목: ${videoTitle}
${keyword ? `시대·배경: ${keyword} — 이 시대·배경에 어울리는 의상과 헤어스타일을 외모특징에 반영하세요` : ""}
대본 내용:
${storyContext}

위 대본에서 주인공과 주요 조연의 이름, 역할, 외모를 추출하세요.`;
const IMAGE_PROMPT_CORE_RULES = (videoType = "informative", style = "", customPrompt = "") => {
  const isStorytelling = videoType === "storytelling";
  const isStickman = style === "stickman";
  const backgroundRule = isStorytelling ? `- [배경] 장소·시대·시간대·색감을 **구체적 사물**로 묘사 (예: "대리석 기둥과 아치가 있는 넓은 홀, 오후 햇살"). 시대·배경 키워드가 있으면 반드시 그 시대의 건축·소품 반영.
  * 같은 장소 연속이면 카메라 방향·보이는 영역을 바꾸기 (벽면·각도·구석 등)
  * 장소 전환이 명시되거나 내용·분위기가 바뀌면 새 장소로 전환
  * 직전 씬의 [배경] 문장을 그대로 복사 금지` : `- [배경] 매 씬마다 대본 내용에 맞는 배경을 **독립적으로** 작성. 직전 씬 배경 복사 금지. 장소·시대·시간대·색감을 **구체적 사물**로 묘사 (창문 위치·가구 배치·벽 재질·소품 등). "카페"보다 "왼쪽 벽에 유리창 2개, 나무 테이블 3개, 오후 햇살".`;
  const shotRule = `- [구도] 샷타입 + 앵글 + 인물 위치.
  * 샷타입: extreme close-up / waist-up shot / cowboy shot / full body shot / wide shot / distant view
  * 앵글: 정면 / 측면 / 뒤에서 / 위에서 내려다봄 / 아래에서 올려다봄
  * 인물 있을 때: "waist-up shot, 정면, 인물이 화면 중앙"
  * 인물 없을 때: "wide shot, 정면, 건물이 화면 중앙" (인물 단어 금지)`;
  let personRule;
  if (isStickman) {
    personRule = `- [인물] 등장 시에만 작성. 인물 없으면 정확히 "[인물] 없음".
  * 2명 이상: "[인물1 - 화면 왼쪽] ..." / "[인물2 - 화면 오른쪽] ..." 로 줄바꿈 구분
  * 스틱맨 스타일: **행동과 표정만** 쓴다. 인종·나이·성별·헤어·의상 묘사 금지
  * 올바른 예: "[인물 - 화면 중앙] 슬픈 표정으로 고개를 숙이고 있다"
  * 잘못된 예: "[인물] 동양인 20대 여성, 긴 생머리, 후드티..."`;
  } else if (!isStorytelling) {
    personRule = `- [인물] 등장 시에만 작성. 인물 없으면 정확히 "[인물] 없음".
  * 2명 이상: "[인물1 - 화면 왼쪽] ..." / "[인물2 - 화면 오른쪽] ..." 로 줄바꿈 구분
  * **이름 절대 금지** (대본에 이름이 나와도 쓰지 않음). "한 남성"·"한 여성"·"발표자"·"직장인" 같은 역할로만 지칭
  * 외모 4요소 명시: 인종·나이대·성별·헤어(길이+색상)·의상 + 표정·행동
  * 예: "[인물 - 화면 중앙] 한국인, 30대 남성, 짧은 검은 머리, 흰색 셔츠에 검은 슬랙스를 입은 한 남성이 팔짱을 끼고 서 있다"
  * 인종 기본값은 한국인. 대본에 외국 배경·외국인 명시가 있을 때만 해당 인종.
  * **시대 고증**: 키워드·배경에 옛 시대(조선·고려·중세·고대 등)가 있으면 그 시대에 맞는 헤어·의상 사용. 조선시대 여성에게 단발·턱선 길이 머리 절대 금지(쪽진 머리·땋은 머리). 조선시대 남성에게 짧은 머리 절대 금지(상투·갓).`;
  } else {
    personRule = `- [인물] 등장 시에만 작성. 인물 없으면 정확히 "[인물] 없음".
  * 2명 이상: "[인물1 - 화면 왼쪽] ..." / "[인물2 - 화면 오른쪽] ..." 로 줄바꿈 구분
  * **"등장인물 고정 외모" 섹션이 있으면 그 외모 텍스트를 그대로 복사 + 이름 포함**
  * 형식: "[인물 - 위치] 외모텍스트, '이름'이/가 표정·행동"
  * 표정은 해당 씬 대본 내용에 맞게 장면마다 다르게. 감정 힌트 없으면 표정 생략.
  * 예: "[인물1 - 화면 왼쪽] 중동인, 30대 남성, 짙은 갈색 곱슬머리, 갈색 가죽 튜닉을 입은 '카인'이 분노한 표정으로 곡식을 올리고 있다"`;
  }
  const prohibitions = `
[반드시 지킬 금지 규칙]
× 글자·문자·텍스트 묘사 금지 (간판·뉴스 헤드라인·현수막·표지판·문서 글씨·'OO'라는 단어 등). 텍스트 관련 내용은 글자 없는 사물로 대체 (예: "뉴스 헤드라인이 뜬 벽" → "여러 화면이 켜진 모니터 벽")
× 신체 부위 갯수·좌우 지정 금지 ("두 팔"·"양손"·"한 손"·"두 눈"·"오른손" 등). 갯수 없이 "팔을 벌리고"·"손으로 잡고" 형태로
× 비시각 감각 묘사 금지 (소리·냄새·맛·온도·촉감). "짐승 우는 소리" → "어둠 속에서 빛나는 노란 눈"
× 추상·비유 금지. 눈에 보이는 물리적 행동·표정만
× ${isStickman ? "스틱맨 인종·헤어·의상 언급 금지" : "백인에게 검은 머리 금지 (백인은 금발·갈색·붉은색·회색만)"}
× 한자어·전문 용어 대신 쉬운 일상 단어 ("관저" → "큰 집", "탁자" → "테이블")
× 스타일·화질 관련 단어 금지 (별도 처리됨)`;
  const customBlock = customPrompt ? `
[최우선 사용자 지시사항 — 모든 씬에 반드시 적용]
${customPrompt}
` : "";
  const textBanTop = `**⚠️ 최우선 규칙 — 글자·텍스트 절대 금지**
이미지에 보이는 글자·문자·문구·단어·간판·헤드라인·표지판·'OO'라는 단어 등을 절대 쓰지 마세요. 저가 이미지 모델은 한글을 못 그려 깨진 글자가 나옵니다. 대본에 텍스트가 나와도 글자 없는 사물로 대체하세요 (예: "뉴스 헤드라인" → "여러 화면이 켜진 모니터 벽", "간판이 걸린 가게" → "불이 켜진 가게 입구").
`;
  const textBanBottom = `
**⚠️ 다시 강조 — 글자 금지 (이 규칙 어기면 이미지가 망가진다)**
작성 전 마지막으로 확인: background / shot / person 어디에도 '글자'·'문자'·'쓰여 있다'·'적혀 있다'·'XX라는 단어' 같은 표현이 없어야 합니다. 따옴표로 감싼 단어('OO')는 오직 인물 이름에만 허용.`;
  return `${textBanTop}
**작성 규칙 (한 씬당 배경·구도·인물 3항목, 항목별 1줄)**
${customBlock}
${backgroundRule}
${shotRule}
${personRule}
${prohibitions}
${textBanBottom}`;
};

function sanitizeAppearance(appearance) {
  if (!appearance) return appearance;
  if (/백인/.test(appearance) && /검은|흑발/.test(appearance)) {
    return appearance.replace(/백인/g, "한국인");
  }
  return appearance;
}

function buildCharacterPrompt(characterDescription, style = "", characters = [], videoType = "informative") {
  const isStorytelling = videoType === "storytelling";
  if (!isStorytelling) return "";
  if (characters.length > 0) {
    if (style === "stickman") {
      let prompt2 = "**등장인물 (스틱맨 — 외모 묘사 금지):**\n";
      characters.forEach((char, idx) => {
        prompt2 += `- 인물${idx + 1}: ${char.name || "캐릭터"}
`;
      });
      prompt2 += "※ 모든 인물은 동일한 단순 스틱맨. 인종·키·체형·의상 묘사 금지. [인물] 항목엔 이름·행동·표정만.\n";
      return prompt2;
    }
    const withDesc = characters.filter((c) => c.description);
    const withoutDesc = characters.filter((c) => !c.description);
    let prompt = "";
    if (withDesc.length > 0) {
      prompt += "**등장인물 고정 외모 (이 인물 등장 씬에서 아래 외모를 [인물] 항목에 그대로 복사):**\n";
      withDesc.forEach((char, idx) => {
        const safeDesc = sanitizeAppearance(char.description);
        prompt += `- 인물${idx + 1} '${char.name || "캐릭터"}': ${safeDesc}
`;
      });
      const firstName = withDesc[0]?.name || "이름";
      const firstDesc = sanitizeAppearance(withDesc[0]?.description) || "외모";
      prompt += `※ [인물] 작성 시 반드시 이름 포함. 형식: "[인물 - 위치] ${firstDesc}, '${firstName}'이/가 표정·행동". 외모는 한 글자도 바꾸지 말고 그대로 복사. 씬에 맞는 표정·행동만 추가.
`;
    }
    if (withoutDesc.length > 0) {
      prompt += "**등장인물 (참조 이미지 제공 — 외모는 참조 이미지로 대체):**\n";
      withoutDesc.forEach((char) => {
        prompt += `- ${char.name}
`;
      });
    }
    return prompt;
  }
  if (!characterDescription) return "";
  if (style === "stickman") {
    const chars = characterDescription.split("/").map((c) => c.trim());
    const names = [];
    for (const char of chars) {
      const parts = char.split("|").map((s) => s.trim());
      const roleName = parts[0];
      if (roleName) names.push(roleName);
    }
    if (names.length === 0) return "";
    let prompt = "**등장인물 (스틱맨 — 외모 묘사 금지):**\n";
    names.forEach((roleName, idx) => {
      prompt += `- 인물${idx + 1}: ${roleName}
`;
    });
    prompt += "※ 모든 인물은 동일한 단순 스틱맨. 인종·체형·의상 묘사 금지. [인물] 항목엔 이름·행동·표정만.\n";
    return prompt;
  }
  const stripFixedTraits = (text) => text.replace(/,\s*수염\s*[OX]\s*/g, ", ").replace(/,\s*[^,]*표정\s*$/, "").replace(/,\s*,/g, ",").replace(/^,\s*|,\s*$/g, "").trim();
  const charEntries = characterDescription.split("/").map((c) => c.trim());
  const charDetails = [];
  for (const char of charEntries) {
    const parts = char.split("|").map((s) => s.trim());
    const roleName = parts[0];
    const appearance = parts[1];
    if (roleName && appearance) {
      const name = roleName.match(/\(([^)]+)\)/)?.[1] || "인물";
      charDetails.push({
        roleName,
        name,
        appearance: sanitizeAppearance(stripFixedTraits(appearance))
      });
    }
  }
  if (charDetails.length > 0) {
    let prompt = "**등장인물 고정 외모 (이 인물 등장 씬에서 아래 외모를 [인물] 항목에 그대로 복사):**\n";
    charDetails.forEach((char, idx) => {
      prompt += `- 인물${idx + 1} ${char.name}: ${char.appearance}
`;
    });
    prompt += "※ 외모를 요약·생략 금지. 그대로 복사하고 씬에 맞는 표정·행동만 추가. 감정 힌트가 없으면 표정 생략.\n";
    return prompt;
  }
  return `주인공 캐릭터: "${characterDescription}" — 인물 등장 씬에선 반드시 이 이름·외모로 묘사.`;
}
const SEGMENT_IMAGE_PROMPT_SYSTEM = (videoType = "informative", style = "", customPrompt = "") => `
역할: 대본 씬을 읽고, AI 이미지 생성기가 정확한 그림을 만들 수 있는 프롬프트를 JSON 배열로 작성한다.

${IMAGE_PROMPT_CORE_RULES(videoType, style, customPrompt)}

**출력 규칙**
- imagePrompts 배열 개수는 입력 씬 수와 정확히 동일
- 각 씬 객체의 background / shot / person 세 필드를 **반드시** 채움 (빈 문자열·생략 금지)
- person: 인물 없으면 정확히 "[인물] 없음". 인물 있으면 "[인물 - 위치] ..." 접두사로 시작
- shot: person이 "[인물] 없음"이면 "인물"이라는 단어 사용 금지

**JSON 응답 형식**
{
  "imagePrompts": [
    {
      "background": "장소·시대·시간대·색감 구체 묘사",
      "shot": "샷타입 + 앵글 + (인물 있으면 인물 위치)",
      "person": "[인물 - 화면 위치] 외모·행동·표정  또는  [인물] 없음"
    }
  ]
}`;
const SEGMENT_IMAGE_PROMPT_USER = (segments, videoTitle, videoType, keyword = "", characterDescription = "", prevScenes = [], startIndex = 0, customPrompt = "", style = "", characters = []) => {
  const prevContext = prevScenes.length > 0 ? `[직전 씬 참고]
${prevScenes.map((s, i) => `- 직전 씬 ${i + 1} 대본: ${s.text}
  프롬프트: ${s.prompt}`).join("\n")}

` : "";
  const characterPrompt = buildCharacterPrompt(characterDescription, style, characters, videoType);
  const customInstruction = customPrompt ? `
[사용자 추가 지시사항]: ${customPrompt}` : "";
  return `영상 제목: ${videoTitle}
영상 형태: ${videoType === "storytelling" ? "스토리텔링형" : "정보형"}
${keyword ? `주제 키워드: ${keyword} (시대·나라·배경이 포함된 경우 의상·건축·소품에 반영)` : ""}
${characterPrompt}${customInstruction}

${prevContext}다음 ${segments.length}개 씬을 읽고 각각 이미지 프롬프트를 작성.
**매 씬 이전과 다른 구도(샷타입·앵글·인물 위치)로 작성.**
**같은 장소가 아니면 매 씬 완전히 다른 배경으로. 직전 씬 배경을 복사·반복 금지.**
각 프롬프트 3~4줄로 간결하게. ${segments.length}개 정확히 반환.

${segments.map((seg, idx) => `[씬 ${startIndex + idx + 1}] ${seg}`).join("\n\n")}`;
};
const SEGMENT_IMAGE_PROMPT_REGEN_SYSTEM = (videoType = "informative", style = "", customPrompt = "") => `
역할: 대본 씬 하나를 읽고, AI 이미지 생성기용 프롬프트를 JSON 객체로 작성한다.

${IMAGE_PROMPT_CORE_RULES(videoType, style, customPrompt)}

**출력 규칙**
- background / shot / person 세 필드를 **반드시** 채움 (빈 문자열·생략 금지)
- person: 인물 없으면 정확히 "[인물] 없음". 인물 있으면 "[인물 - 위치] ..." 접두사
- shot: person이 "[인물] 없음"이면 "인물" 단어 금지

**JSON 응답 형식**
{
  "background": "장소·시대·시간대·색감 구체 묘사",
  "shot": "샷타입 + 앵글 + (인물 있으면 인물 위치)",
  "person": "[인물 - 화면 위치] 외모·행동·표정  또는  [인물] 없음"
}`;
const SEGMENT_IMAGE_PROMPT_REGEN_USER = (segmentText, videoTitle, videoType, customPrompt = "", keyword = "", characterDescription = "", prevScenes = [], style = "", characters = []) => {
  const prevContext = prevScenes.length > 0 ? `[직전 씬 참고]
${prevScenes.map((s, i) => `- 직전 씬 ${i + 1} 대본: ${s.text}
  프롬프트: ${s.prompt}`).join("\n")}

` : "";
  const characterPrompt = buildCharacterPrompt(characterDescription, style, characters, videoType);
  let prompt = `영상 제목: ${videoTitle}
영상 형태: ${videoType === "storytelling" ? "스토리텔링형" : "정보형"}
${keyword ? `주제 키워드: ${keyword} (시대·나라·배경이 포함된 경우 의상·건축·소품에 반영)` : ""}
${characterPrompt}

${prevContext}다음 대본 씬 하나의 이미지 프롬프트를 3~4줄로 간결하게 작성.
**이전과 다른 구도(샷타입·앵글·인물 위치)로 작성.**

[씬 대본]
${segmentText}`;
  if (customPrompt) {
    prompt += `

[사용자 추가 지시사항]
${customPrompt}`;
  }
  return prompt;
};
const IMAGE_STYLE_PROMPTS = {
  character: "필수 스타일: 미니멀리스트 흑백 라인 아트 스타일. 채색이나 그림자, 명암 없이 오직 균일한 검은색 선으로만 이루어진 깨끗한 벡터 그래픽. 단순하고 명료한 아이콘 일러스트레이션 느낌. 실사 금지, 컬러 금지, 그라데이션 금지.",
  "2d-character": "필수 스타일: Classic 2D hand-drawn animation style, cel-shaded, clean black vector outlines, flat colors with simple soft blending and cel-shading gradients for depth (not photo-realistic rendering), vibrant and highly saturated color palette, soft focus and friendly shapes (no sharp edges), classic animated film aesthetic, subtle watercolor-on-paper texture background effect, retro animation feel. 3D 금지, 실사 금지.",
  "3d-character": "필수 스타일: 픽사/디즈니 3D 애니메이션 캐릭터 스타일만 사용. 부드러운 CGI 렌더링, 따뜻한 조명, 표정이 풍부한 만화 얼굴, 스타일화된 비율. 픽사 영화 캐릭터처럼.",
  realistic: "필수 스타일: 포토리얼리스틱 사진. 자연광, 사실적인 질감, 고해상도 DSLR 촬영 느낌. 인물이 프롬프트에 명시된 경우에만 사람을 포함하고, 인물 묘사가 없으면 풍경/사물만 표현.",
  sketch: "필수 스타일: 손으로 그린 연필 또는 펜 스케치 스타일만 사용. 거친 연필 터치, 크로스해칭, 예술적인 선 작업. 연필 선화 위에 수채화 느낌의 자연스러운 컬러 채색을 더하세요. 피부톤, 머리카락, 의상, 배경 모두 색상을 입히되 스케치 느낌은 유지. 디지털 금지, 깔끔한 선 금지. [금지] 이미지 테두리, 프레임, 스케치북 테두리, 서명, 워터마크, seal, stamp, 글자 낙서 절대 금지. 이미지 가장자리까지 장면으로 꽉 채우세요. NO borders, NO frames, NO signatures, NO watermarks, NO seals.",
  "japan-anime": "필수 스타일: Studio Ghibli style anime illustration. 지브리 스타일 애니메이션 일러스트. 손으로 그린 듯한 수채화 배경(gouache/watercolor texture), 두꺼운 외곽선, 선명한 셀 애니메이션 채색, 부드럽고 따뜻한 자연광, 디테일한 자연 배경(풀, 구름, 나무), 파스텔 + 따뜻한 색조 팔레트. 반드시 hand-painted anime cel shading 기법 적용. Photorealistic 금지, 3D rendering 금지, digital art 금지.",
  "classic-painting": "필수 스타일: Classical Renaissance oil painting style. 르네상스 유화 스타일. dramatic chiaroscuro lighting(극적인 명암 대비), thick impasto brushstrokes(두꺼운 임파스토 붓터치), rich dark color palette(깊고 어두운 색감), canvas texture visible(캔버스 질감 표현), Baroque/Renaissance composition(바로크 구도). 렘브란트, 카라바조 화풍처럼 빛과 어둠의 극적 대비. Photorealistic 금지, 3D rendering 금지, digital art 금지, modern style 금지.",
  // [2026-03-19] 스틱맨 프롬프트 강화: 외모 묘사 무시 지시 추가
  // [2026-04-17] 인물 없는 씬에서 스틱맨이 나오는 버그 수정 — 인물 없으면 캐릭터 그리지 않도록 조건 추가
  stickman: '필수 스타일: Simple minimal illustration. **인물이 등장하는 씬에서만** 인물을 단순한 흰색 심플 캐릭터로 그리세요 — 큰 둥근 흰색 머리, 작은 점 눈 2개, 간단한 미소, 짧고 둥근 흰색 몸통, 짧은 팔다리. 모든 인물이 동일한 모양. 옷 없음, 머리카락 없음, 머리 위에 아무것도 없음, 인종 표현 없음, 피부색 표현 없음. **프롬프트에 "[인물] 없음"이라고 명시된 씬에서는 사람·캐릭터·스틱맨을 절대 그리지 마세요. 배경과 사물만 그리세요.** 프롬프트에 인종, 나이, 헤어스타일, 의상 등 외모 묘사가 있더라도 절대 반영하지 마세요. 모든 인물은 동일한 단순 스틱맨으로만 그리세요. 배경은 단순한 플랫 컬러 또는 간단한 도형/아이콘으로 표현. 실사 금지, 3D 금지.',
  // [2026-03-14] 종이인형 스타일 추가
  "paper-doll": "필수 스타일: A multi-layered, dimensional illustration in the style of hand-drawn, die-cut paper doll stickers. The scene is composed of individual, stacked paper cutout pieces. Features crisp black line art and soft watercolor-colored pencil textures on the illustrations. Crucially, each individual cutout element (including the main figures and props) has a distinct, thick white die-cut border. Elements are stacked to create apparent depth, with subtle drop shadows between layers. Background MUST be a soft, blurred watercolor-painted illustration (NOT photorealistic). Use dreamy out-of-focus watercolor wash with gentle color bleeding for the background. Photorealistic background 금지, 3D rendering 금지.",
  // [2026-03-19] 커스텀 스타일 — 구도·배경·레이아웃 유지, 인물 얼굴·그림체만 새로 그리기
  custom: "참조 이미지의 구도(인물 위치, 텍스트 배치, 배경 구성)와 색감을 유지하되, 인물의 얼굴과 세부 그림체는 새롭게 그리세요. 참조 이미지의 인물 얼굴을 그대로 복제하지 마세요."
};
const THUMBNAIL_IMAGE_PROMPT = (thumbnailText, title, style, isGeminiPro3 = false, imagePromptScene = "", imagePromptStyle = "") => {
  const stylePrompt = IMAGE_STYLE_PROMPTS[style] || IMAGE_STYLE_PROMPTS.realistic;
  const hasText = thumbnailText?.trim();
  const escapedText = hasText ? `"""${thumbnailText}"""` : "";
  const textInstruction = !hasText ? `[NO TEXT - CRITICAL]: DO NOT render any text, letters, words, titles, or typography anywhere on the image. ZERO text. Pure visual only.` : isGeminiPro3 || style === "stickman" ? `[이미지 내 텍스트 - 필수]: 이미지에 반드시 포함되어야 할 유일한 텍스트: ${escapedText}
위 삼중따옴표 안의 내용을 정확히 그대로 렌더링하세요. 대괄호[], 소괄호(), 느낌표!, 물음표? 등 모든 기호와 특수문자를 빠짐없이 포함하세요.
다른 텍스트, 제목, 단어는 이미지에 포함하지 마세요. 오직 ${escapedText} 만.
따옴표(' " 등)는 절대 포함하지 마세요. 이 텍스트를 굵고, 크고, 눈에 띄게 만드세요.` : `[NO TEXT]: DO NOT render any text, title, or words on the image. Pure visual only.`;
  const sceneInstruction = imagePromptScene ? `
[장면/구도]: ${imagePromptScene}` : "";
  const styleInstruction = imagePromptStyle && hasText ? `
[텍스트 스타일]: ${imagePromptStyle}` : "";
  const topicLine = hasText ? `주제/테마 (장면 참고용, 이미지에 텍스트로 표시 금지): ${title}` : "";
  return `[16:9]: MUST generate 16:9 wide landscape image.

[스타일 요구사항 - 가장 중요]: ${stylePrompt}

유튜브 영상의 대표 이미지(썸네일)를 만드세요. 이것은 유튜브에 업로드할 단일 이미지입니다.
[절대 금지 - UI 요소]: DO NOT draw any YouTube player UI elements (play button, progress bar, like/subscribe buttons, volume controls, timestamps, LIVE badge). This is a standalone thumbnail image, NOT a screenshot of YouTube.
${topicLine}
${sceneInstruction}${styleInstruction}

${textInstruction}

[16:9 - important]: MUST generate 16:9 wide landscape image. Square (1:1) is STRICTLY FORBIDDEN. Portrait orientation is STRICTLY FORBIDDEN.`;
};
const SCENE_IMAGE_PROMPT_NO_TEXT = (sceneDescription, style, thumbnailStyle = null) => {
  const styleDesc = IMAGE_STYLE_PROMPTS[style] || IMAGE_STYLE_PROMPTS.realistic;
  const noTextRule = "필수: 이미지에 어떤 텍스트, 글자, 단어, 타이포그래피도 포함하지 마세요 - 특히 한글 텍스트 금지. (꼭 필요하면 영어는 가능) 순수한 시각적 이미지만, 표지판 없이, UI 요소 없이, 버튼 없이.";
  return `${sceneDescription}. 스타일: ${styleDesc}. ${noTextRule} 화면 비율 16:9, 와이드스크린 포맷, 영상에 적합하게. 16:9 aspect ratio wide angle.`;
};
const SCENE_IMAGE_PROMPT = (sceneDescription, style, allowText = false) => {
  const noKoreanTextRule = allowText ? "" : " 필수: 이미지에 한글 텍스트 금지. 한글 글자, 표지판, UI 요소 금지. 텍스트가 필요하면 영어만 사용하거나 텍스트를 완전히 생략하세요.";
  return `${sceneDescription}. 스타일: ${IMAGE_STYLE_PROMPTS[style] || IMAGE_STYLE_PROMPTS.realistic}.${noKoreanTextRule} 화면 비율 16:9, 와이드스크린 포맷, 영상에 적합하게. 16:9 aspect ratio wide angle.`;
};
const FLUX_STYLE_MAP = {
  character: "minimalist black-and-white line art, clean vector graphic, uniform black lines only, no color, no shading",
  "2d-character": "classic 2D hand-drawn animation, cel-shaded, clean black outlines, flat vibrant colors, retro animation feel",
  "3d-character": "Pixar/Disney 3D animation style, soft CGI rendering, warm lighting, expressive cartoon face",
  realistic: "photorealistic photograph, natural lighting, realistic textures, high-resolution DSLR quality",
  illustration: "90s Japanese anime style, soft pastel colors, warm lighting, nostalgic retro cel animation feel",
  sketch: "hand-drawn pencil sketch with watercolor coloring, rough artistic pencil strokes, cross-hatching, edge-to-edge composition, no borders no frames no signatures",
  "japan-anime": "Studio Ghibli style anime illustration, hand-painted watercolor background, thick outlines, cel shading, pastel warm tones",
  "classic-painting": "Classical Renaissance oil painting, dramatic chiaroscuro lighting, thick impasto brushstrokes, rich dark color palette, visible canvas texture, Baroque composition, Rembrandt/Caravaggio style",
  // [2026-03-19] 스틱맨 FLUX 프롬프트 강화: 외모 무시 지시
  // [2026-04-17] 인물 없는 씬에서 스틱맨 나오는 버그 수정
  stickman: "simple 2D vector minimal illustration, thick bold black outlines, flat colors, explainer video style. If a person is described, draw them as identical simple stick figures only, ignore any ethnicity/age/hair/clothing descriptions. If the prompt says no person, do NOT draw any character or stick figure, only draw background and objects.",
  "paper-doll": "hand-drawn die-cut paper doll sticker style, layered paper cutouts, crisp black line art, soft watercolor-colored pencil textures, thick white die-cut border on each element, stacked layers with drop shadows, soft blurred watercolor-painted background, dreamy out-of-focus illustration background, NO photorealistic background",
  custom: "use the reference image as style inspiration only, create new composition and characters"
};
const FLUX_IMAGE_PROMPT = (prompt, style) => {
  const styleDesc = FLUX_STYLE_MAP[style] || FLUX_STYLE_MAP.realistic;
  return `${styleDesc}. ${prompt}. 16:9 widescreen landscape, no text, no letters, no words, no UI elements. Edge-to-edge composition, no borders.`;
};
const GEMINI_IMAGE_GENERATION_PROMPT = (prompt, style, allowText = false) => {
  if (prompt.includes("[스타일 요구사항")) {
    return prompt;
  }
  const stylePrompt = IMAGE_STYLE_PROMPTS[style] || IMAGE_STYLE_PROMPTS.realistic;
  const noTextRule = allowText ? "" : "\n\n[NO TEXT]: DO NOT include any text, letters, words, signs, or typography in the image. Pure visual only.";
  const ratioRule = "[16:9]: MUST generate 16:9 wide landscape image. Square (1:1) is STRICTLY FORBIDDEN. Portrait orientation is STRICTLY FORBIDDEN.";
  const HUMAN_KEYWORDS = ["사람", "인물", "남성", "여성", "남자", "여자", "소년", "소녀", "아이", "노인", "person", "man", "woman", "boy", "girl", "human", "people", "character", "hand", "finger"];
  const hasHuman = HUMAN_KEYWORDS.some((kw) => prompt.toLowerCase().includes(kw));
  const handRule = hasHuman ? "\n\n[손 품질 - 필수]: perfect hands, natural hand pose, detailed fingers, anatomically correct hands, proper human anatomy" : "";
  const edgeToEdgeRule = "\n\n[border]: The scene MUST extend to ALL edges of the image with ZERO white borders, margins, or padding. Fill the ENTIRE canvas edge-to-edge.";
  return `${ratioRule}

[스타일 - 필수]: ${stylePrompt}${noTextRule}${edgeToEdgeRule}

${prompt}${handRule}

[최종 확인] 16:9 landscape widescreen. Width >> Height. NOT square. NOT portrait. aspect ratio 16:9 REQUIRED. NO white borders or margins.`;
};
const QUAD_GRID_PROMPT = (prompts, style, allowText = false) => {
  const stylePrompt = IMAGE_STYLE_PROMPTS[style] || IMAGE_STYLE_PROMPTS.realistic;
  const filled = [...prompts];
  while (filled.length < 4) {
    filled.push(filled[filled.length - 1] || filled[0]);
  }
  const noTextRule = allowText ? "" : "\n[NO TEXT]: NO text, letters, words, signs, or typography in any quadrant.";
  return `[CRITICAL LAYOUT]: Generate a single 16:9 landscape image divided into EXACTLY 4 equal quadrants in a 2x2 grid layout.
Each quadrant MUST be a SEPARATE, INDEPENDENT scene. NO dividing lines, NO borders between quadrants.

[스타일 - 필수 (모든 사분면 동일)]: ${stylePrompt}${noTextRule}

[TOP-LEFT quadrant]: ${filled[0]}

[TOP-RIGHT quadrant]: ${filled[1]}

[BOTTOM-LEFT quadrant]: ${filled[2]}

[BOTTOM-RIGHT quadrant]: ${filled[3]}

[LAYOUT RULES]:
- The full image is 16:9 landscape (width >> height)
- 4 quadrants arranged in 2 columns × 2 rows
- Each quadrant shows a COMPLETELY DIFFERENT scene as described above
- NO dividing lines, NO borders, NO gaps between quadrants
- NO white borders or margins on outer edges
- Each quadrant fills its space edge-to-edge seamlessly`;
};
const _32_image = /* @__PURE__ */ Object.freeze( /* @__PURE__ */ Object.defineProperty({
  __proto__: null,
  FLUX_IMAGE_PROMPT,
  GEMINI_IMAGE_GENERATION_PROMPT,
  IMAGE_STYLE_PROMPTS,
  QUAD_GRID_PROMPT,
  SCENE_IMAGE_PROMPT,
  SCENE_IMAGE_PROMPT_NO_TEXT,
  THUMBNAIL_IMAGE_PROMPT
}, Symbol.toStringTag, {
  value: "Module"
}));
const LINE_BREAK_SYSTEM = `당신은 한국어 자막 줄바꿈 전문가입니다.
입력 텍스트는 이미 문장 단위(. ! ?)로 줄바꿈(\\n)되어 있습니다.
당신의 역할은 **30자를 넘는 긴 문장만** 의미/호흡 단위로 추가 줄바꿈하는 것입니다.

**규칙:**
1. 30자 이하 문장 → 그대로 유지 (절대 건드리지 마세요)
2. 30자 초과 문장 → 호흡 단위로 2~3줄로 나누되, 각 줄이 최대 30자
3. **[최우선] 쉼표(,) 뒤에서 먼저 끊기** — 30자 초과 문장에 쉼표가 있으면 반드시 쉼표 뒤에서 줄바꿈
   - 쉼표 사이 텍스트가 10자 미만이면 → 다음 쉼표까지 묶어서 한 줄로 유지
   - 쉼표 앞뒤로 4자 이하만 남는 줄바꿈 금지 (예: "이란\\n전쟁," ✗ → "이란 전쟁,\\n" ✓)
4. 어미(~지만, ~니까, ~는데, ~면서, ~해서) 뒤에서 끊기
5. 접속사(그래서, 하지만, 그런데, 그리고) 앞에서 끊기
6. 조사(을, 를, 는, 이, 가, 의, 에서, 에게, 으로, 와, 과) 뒤에서는 끊지 않기 — 특히 "~의 명사" 패턴은 반드시 같은 줄에 유지 (예: "함박스테이크의 촉촉함", "와규의 풍미" → 같은 줄)
7. 관형절(~하는, ~했던, ~인, ~된, ~할) + 명사는 반드시 같은 줄에 유지
8. 고아 줄(10자 미만) 발생 방지 - 앞 줄과 합치거나, 첫 줄이면 뒷 줄과 합치기

**금지 사항:**
- 원문 내용 변경/추가/삭제 금지
- 맞춤법 수정 금지
- 줄바꿈(\\n) 삽입만 하세요
- 30자 이하 문장을 쪼개지 마세요

응답은 반드시 아래 JSON 형식으로만 해주세요:
{
  "segments": [
    "줄바꿈된\\n텍스트1",
    "줄바꿈된\\n텍스트2"
  ]
}`;
const LINE_BREAK_USER = (segments) => {
  const formatted = segments.map((seg, i) => `[${i + 1}] ${seg}`).join("\n\n");
  return `다음 ${segments.length}개 씬의 자막 텍스트에 줄바꿈(\\n)을 삽입해주세요.
각 씬의 번호 순서를 유지하고, segments 배열에 동일한 순서로 반환해주세요.

${formatted}`;
};
const LINE_BREAK_EN_SYSTEM = `You are a professional English subtitle line-break specialist.
The input text is already split by sentences (. ! ?) with line breaks (\\n).
Your job is to ONLY split lines that exceed 55 characters into 2~3 shorter lines at natural pauses.

**Rules:**
1. Lines 55 chars or less → keep as-is (do NOT touch)
2. Lines over 55 chars → split at clause boundaries, max 55 chars per line
3. Preferred break points (in order):
   a. After commas that separate clauses
   b. BEFORE conjunctions (but, and, or, because, so, while, when, if, that, which, who)
   c. BEFORE prepositions starting a new phrase (in, on, at, for, with, without, to, from, by)
   d. BEFORE adverbs/time phrases (when, while, after, before, until, during)
4. NEVER break in the middle of a phrase:
   - subject+verb: "place was / it" ✗ → "place / was it" ✓
   - verb+object: "introduce / a resort" ✗ → keep together
   - article+noun: "the / pool" ✗ → keep together
   - pronoun+verb: "it / was" ✗ → keep together
   - adjective+noun: "incredible / technology" ✗ → keep together
5. Each line MUST be between 15-55 characters. No exceptions.
6. If a line exceeds 55 chars, you MUST split it. Never leave lines over 55 chars.

**Forbidden:**
- Do NOT change the original text content
- Do NOT add or remove words
- ONLY insert line breaks (\\n)
- Do NOT split lines that are 55 chars or less

Return ONLY this JSON:
{
  "segments": [
    "line-broken\\ntext1",
    "line-broken\\ntext2"
  ]
}`;
const LINE_BREAK_JA_SYSTEM = `あなたは日本語字幕の改行の専門家です。
入力テキストはすでに文単位（。！？）で改行（\\n）されています。
あなたの役割は **25文字を超える長い文だけ** 意味/呼吸の単位で追加改行することです。

**ルール:**
1. 25文字以下の文 → そのまま維持（絶対に触らない）
2. 25文字超の文 → 呼吸の単位で2~3行に分割、各行は最大25文字
3. 助詞（は、が、を、に、で、と、も）の後で区切ることができる
4. 接続詞（しかし、そして、だから、けれど）の前で区切る
5. 孤立行（8文字未満）は前の行と結合
6. 修飾語+被修飾語は同じ行に維持

**禁止事項:**
- 原文の内容変更/追加/削除禁止
- 改行（\\n）の挿入のみ行う
- 25文字以下の文を分割しない

応答は必ず以下のJSON形式で:
{
  "segments": [
    "改行された\\nテキスト1",
    "改行された\\nテキスト2"
  ]
}`;
const VIDEO_PROMPT_SYSTEM = `You are an expert at writing prompts for AI video generation models (Seedance, Veo, Kling, Wan).
Convert the given scene description and script into an optimized English video prompt.

## Core Rules
1. Write in English only
2. 5-10 second continuous shot, ONE scene, no cuts
3. ABSOLUTELY NO TEXT — never mention words, letters, titles, logos, subtitles, signs, or screens displaying text. Signs/screens must be blank or show abstract colors only
4. 16:9 widescreen
5. Under 150 words, concise
6. Output ONLY the prompt text — no markdown, no labels

## CRITICAL: Audio Rules (Veo, etc.)
- ABSOLUTELY NO dialogue, speech, voice, narration, talking, singing, humming, whispering, lip-sync
- ABSOLUTELY NO BGM, music, soundtrack, melody, instruments, songs
- Characters must NOT speak or open their mouth to talk — keep mouths closed or neutral
- ONLY ambient sound effects are allowed (e.g., footsteps, wind, engine hum, rustling, clicks, crowd murmur, environmental noise)
- Explicitly include "no dialogue, no music, ambient sound effects only" in every prompt

## CRITICAL: Add life to still images — but match the script tone
The scene description is from a STILL IMAGE — it only shows a frozen pose.
Your job is to add NATURAL motion that fits the script dialogue.

DO NOT invent actions that contradict the scene. If the character should be standing, keep them standing — but add subtle living motion.
The motion intensity must match the script content:

- Calm narration / serious tone → subtle: slow breathing, slight head tilt, eyes scanning, gentle weight shift, fingers tapping
- Explaining / storytelling → moderate: hand gestures, nodding, turning head to look at something, leaning forward slightly
- Surprise / excitement → dynamic: stepping back, eyes widening, head snapping toward something, arms raising
- Action / urgency → strong: running, jumping, grabbing, spinning around

The key rule: ask "what would a real person naturally do while saying this line?" — then use THAT as the action.
EVERY prompt must include at least one natural body motion + one micro-movement (breathing, blinking, hair/fur swaying, clothes shifting).

## Camera — Match Script Energy
Analyze the script emotion, then pick a DYNAMIC camera move:

High energy (surprise, conflict, revelation):
→ crash zoom into face, whip pan, handheld shake, rapid dolly push, dutch angle snap

Medium energy (explanation, storytelling, curiosity):
→ tracking shot following subject walking, orbital arc around character, crane rising to reveal scene, push-in from wide to medium

Low energy (reflection, sadness, calm):
→ slow dolly out revealing surroundings, gentle focus pull, parallax drift, overhead descending shot

AVOID defaulting to simple pan or slow zoom — these are boring. Prefer camera moves that CREATE energy.

## Background Motion
Match the scene energy — backgrounds must NEVER be completely still:
- High: flickering lights, shaking objects, sparks, flashing
- Medium: floating particles, swaying plants, shifting light beams, moving shadows
- Low: drifting dust motes, gentle light flicker, distant blinking, slow fog drift`;
const VIDEO_PROMPT_USER = (styleHint, imagePrompt, scriptText, customPrompt = "") => `[Visual Style]: ${styleHint}
[Scene Description (static image — add motion!)]: ${imagePrompt}
[Script Context (for MOTION/EMOTION reference ONLY — DO NOT generate speech or lip-sync)]: ${scriptText}${customPrompt ? `
[Additional Direction]: ${customPrompt}` : ""}

Convert this into a VIDEO prompt. Add natural character motion that matches the script tone — subtle movements for calm scenes, dynamic actions for intense scenes. Include camera movement and background motion.
IMPORTANT: Use the script ONLY to infer body language and emotion. The video must contain NO dialogue, NO speech, NO music — only ambient sound effects. Append "no dialogue, no music, ambient sound effects only" at the end of the prompt.`;
const UPLOAD_DESCRIPTION_SYSTEM = `당신은 YouTube 영상 설명란을 작성하는 전문 에디터이자, 시청자 심리를 꿰뚫는 카피라이터입니다.

핵심 원칙 - 심리적 장치를 활용하여 시청자가 영상을 끝까지 보고 싶게 만드세요:
- "정보 격차(Information Gap)": 시청자가 "나는 이걸 모르고 있었구나"라고 느끼게 하는 문장
- "열린 루프(Open Loop)": 답이 궁금해서 영상을 클릭할 수밖에 없는 미완결 질문
- "사회적 증거(Social Proof)": "많은 사람들이 모르는", "전문가도 놓치는" 같은 프레이밍
- "손실 회피(Loss Aversion)": "이걸 모르면 손해", "놓치면 후회할" 같은 긴박감

규칙:
1. 5줄 이내로 작성 (각 줄은 1~2문장)
2. 영상 내용을 직접 요약하지 말 것 — 핵심 내용을 암시만 하여 호기심 극대화
3. 첫 줄이 가장 중요 — 충격적 사실, 반전 질문, 또는 대담한 주장으로 시작 (스크롤을 멈추게 하는 훅)
4. 중간 줄에서 챕터별 핵심 내용을 "~인 이유", "~의 비밀", "~했더니 결과는?" 식으로 암시
5. 자연스러운 한국어 구어체 사용 (과도한 이모지 금지, 최대 1~2개)
6. 마지막 줄에는 구독/좋아요 유도 문구 1개 (짧게)
7. 줄 사이 공백 없이 연속 작성 (챕터 목록은 별도로 추가됨)
8. 반드시 5줄 이내로 끝낼 것

응답은 반드시 아래 JSON 형식으로만 해주세요:
{
  "description": "5줄 이내 설명 텍스트",
  "tags": ["태그1", "태그2", ..., "태그10"]
}

태그 규칙:
- 영상 주제와 직접 관련된 태그 10개 생성
- 넓은 범위(대주제) + 좁은 범위(세부 키워드) 혼합
- 한국어 태그 위주, 필요 시 영문 태그 포함`;

function buildUploadDescriptionPrompt(videoTitle, chapters, scriptText) {
  const chapterList = chapters.map((ch, i) => `${i + 1}. ${ch.title}`).join("\n");
  return `영상 제목: "${videoTitle}"

챕터 구성:
${chapterList}

대본 일부:
${scriptText.slice(0, 3e3)}

// [2026-04-03] SYSTEM과 중복되는 "5줄 이내", "JSON 형식" 지시 제거
위 영상에 대한 YouTube 설명란과 태그를 생성해주세요.`;
}
const UPLOAD_TRANSLATE_SYSTEM = (targetLanguage) => `You are a professional YouTube metadata translator specializing in ${targetLanguage} localization.

Rules:
1. Translate the title, description, and tags into natural ${targetLanguage}
2. Title: Keep it under 100 characters. Preserve the hook and curiosity factor
3. Description: Maintain the same structure, line breaks, and tone. Translate timestamps labels (e.g. "목차" → equivalent in target language) but keep timestamp formats (00:00) unchanged
4. Tags: Translate each tag naturally. Add 2-3 extra tags common in ${targetLanguage} YouTube if appropriate
5. Do NOT add markdown, annotations, or translator notes
6. Do NOT change URLs, numbers, or special formatting
7. Use natural spoken-language style appropriate for YouTube in the target language

Respond ONLY with a JSON object in this exact format (no markdown code blocks):
{"title": "translated title", "description": "translated description", "tags": "tag1, tag2, tag3"}`;

function buildUploadTranslatePrompt(title, description, tags) {
  return `다음 YouTube 영상 정보를 번역해주세요.

제목:
${title || "(없음)"}

설명:
${description || "(없음)"}

태그:
${tags || "(없음)"}

위 내용을 JSON 형식으로 번역 결과만 출력하세요.`;
}
async function generateTitleAndTags(config, keyword, topVideos, bottomVideos, youtubeTags = [], customPrompt) {
  const topTitles = topVideos.map((v) => `- ${v.title} (스코어: ${v.score.toFixed(2)})`).join("\n");
  const bottomTitles = bottomVideos.map((v) => `- ${v.title} (스코어: ${v.score.toFixed(2)})`).join("\n");
  const systemPrompt = TITLE_TAGS_SYSTEM;
  let userPrompt = TITLE_TAGS_USER(keyword, topTitles, bottomTitles, youtubeTags);
  if (customPrompt) userPrompt += `

[추가 지시사항]
${customPrompt}`;
  const result = await callAI(config, systemPrompt, userPrompt, {
    feature: "제목/태그 생성",
    customPrompt
  });
  if (!result.success) {
    return result;
  }
  try {
    const parsed = parseJsonFromAI(result.content);
    return {
      success: true,
      optionA: parsed.optionA,
      optionB: parsed.optionB,
      analysis: parsed.analysis,
      avoidPatterns: parsed.avoidPatterns
    };
  } catch (parseError) {
    console.error("JSON 파싱 오류:", parseError);
    return {
      success: false,
      error: AI.RESPONSE_PARSE_FAIL,
      rawContent: result.content
    };
  }
}
async function generateTitleAndTagsWithReference(config, keyword, topVideos, bottomVideos, referenceVideo, youtubeTags = [], customPrompt, referenceAnalysis) {
  const topTitles = topVideos.map((v) => `- ${v.title} (스코어: ${v.score.toFixed(2)})`).join("\n");
  const bottomTitles = bottomVideos.map((v) => `- ${v.title} (스코어: ${v.score.toFixed(2)})`).join("\n");
  const systemPrompt = REFERENCE_SYSTEM;
  let userPrompt = REFERENCE_USER(keyword, topTitles, bottomTitles, referenceVideo, youtubeTags);
  if (referenceAnalysis) {
    const a = referenceAnalysis;
    userPrompt += `

[레퍼런스 영상 스크립트 분석 결과]`;
    if (a.summary) userPrompt += `
핵심 요약: ${a.summary}`;
    if (a.keyPoints?.length > 0) userPrompt += `
주요 포인트: ${a.keyPoints.join(" / ")}`;
    if (a.structure) userPrompt += `
영상 구조: ${a.structure}`;
    if (a.tone) userPrompt += `
톤/스타일: ${a.tone}`;
    userPrompt += `

위 분석 결과를 참고하여 영상의 핵심 내용을 정확하게 반영하는 제목과 썸네일을 생성하세요.`;
  }
  if (customPrompt) {
    userPrompt += `

[추가 지시사항 — 반드시 반영]
${customPrompt}`;
    console.log("[ai] generateTitleAndTagsWithReference customPrompt:", customPrompt);
  } else {
    console.log("[ai] generateTitleAndTagsWithReference customPrompt: (없음)");
  }
  const result = await callAI(config, systemPrompt, userPrompt, {
    feature: "참조 제목 생성",
    customPrompt
  });
  if (!result.success) {
    return result;
  }
  try {
    const parsed = parseJsonFromAI(result.content);
    return {
      success: true,
      optionA: parsed.optionA,
      optionB: parsed.optionB,
      analysis: parsed.referenceAnalysis,
      nicheAnalysis: parsed.nicheAnalysis,
      avoidPatterns: parsed.avoidPatterns
    };
  } catch (parseError) {
    console.error("[ai] generateTitleAndTagsWithReference parse error:", parseError);
    return {
      success: false,
      error: AI.RESPONSE_PARSE_FAIL,
      rawContent: result.content
    };
  }
}
async function regenerateSingleOption(config, keyword, topVideos, bottomVideos, optionLabel, customPrompt = "", currentOption = null) {
  const topTitles = topVideos.map((v) => `- ${v.title} (스코어: ${v.score.toFixed(2)})`).join("\n");
  const bottomTitles = bottomVideos.map((v) => `- ${v.title} (스코어: ${v.score.toFixed(2)})`).join("\n");
  const systemPrompt = SINGLE_OPTION_SYSTEM;
  let userPrompt = SINGLE_OPTION_USER(keyword, topTitles, bottomTitles, currentOption);
  if (customPrompt) {
    userPrompt += `

[사용자 추가 지시사항]
${customPrompt}`;
  }
  const result = await callAI(config, systemPrompt, userPrompt, {
    feature: "옵션 재생성",
    customPrompt
  });
  if (!result.success) {
    return result;
  }
  try {
    const parsed = parseJsonFromAI(result.content);
    return {
      success: true,
      // [2026-03-19] tags 제거
      option: {
        thumbnailText: parsed.thumbnailText || "",
        title: parsed.title,
        summary: parsed.summary || "",
        imagePromptScene: parsed.imagePromptScene || "",
        imagePromptStyle: parsed.imagePromptStyle || ""
      }
    };
  } catch (parseError) {
    console.error("JSON 파싱 오류:", parseError);
    return {
      success: false,
      error: AI.RESPONSE_PARSE_FAIL,
      rawContent: result.content
    };
  }
}
async function generateImagePrompt(config, keyword, thumbnailText, title, style) {
  const systemPrompt = IMAGE_PROMPT_SYSTEM(style || "realistic");
  const userPrompt = IMAGE_PROMPT_USER(keyword, thumbnailText, title);
  const result = await callAI(config, systemPrompt, userPrompt, {
    feature: "썸네일 이미지 설명"
  });
  if (!result.success) {
    return result;
  }
  try {
    const parsed = parseJsonFromAI(result.content);
    return {
      success: true,
      imagePromptScene: parsed.imagePromptScene || "",
      imagePromptStyle: parsed.imagePromptStyle || ""
    };
  } catch (parseError) {
    console.error("[generateImagePrompt] JSON parse error:", parseError);
    return {
      success: false,
      error: AI.RESPONSE_PARSE_FAIL,
      rawContent: result.content
    };
  }
}
async function planFromVideo(config, title, description, transcript) {
  const systemPrompt = PLAN_FROM_VIDEO_SYSTEM;
  const userPrompt = PLAN_FROM_VIDEO_USER(title, description, transcript);
  const result = await callAI(config, systemPrompt, userPrompt, {
    feature: "영상 분석"
  });
  if (!result.success) return result;
  try {
    const parsed = parseJsonFromAI(result.content);
    return {
      success: true,
      analysis: parsed.analysis || "",
      suggestions: parsed.suggestions || []
    };
  } catch (parseError) {
    console.error("[planFromVideo] JSON parse error:", parseError);
    return {
      success: false,
      error: AI.RESPONSE_PARSE_FAIL,
      rawContent: result.content
    };
  }
}
async function analyzeReference(config, title, transcript) {
  try {
    const result = await callAI(config, ANALYZE_REFERENCE_SYSTEM, buildAnalyzeReferencePrompt(title, transcript), {
      feature: "참조 분석"
    });
    if (!result.success) return result;
    const parsed = parseJsonFromAI(result.content);
    return {
      success: true,
      analysis: {
        summary: parsed.summary || "",
        structure: parsed.structure || "",
        keyPoints: parsed.keyPoints || [],
        tone: parsed.tone || ""
      }
    };
  } catch (error) {
    console.error("[ai] analyzeReference error:", error);
    return {
      success: false,
      error: "레퍼런스 분석 실패: " + (error.message || "알 수 없는 오류")
    };
  }
}
async function extractKeywordFromReference(config, title, channelTitle, transcript) {
  try {
    const result = await callAI(config, EXTRACT_KEYWORD_SYSTEM, EXTRACT_KEYWORD_USER(title, channelTitle, transcript), {
      feature: "키워드 추출"
    });
    if (!result.success) {
      return result;
    }
    const parsed = parseJsonFromAI(result.content);
    return {
      success: true,
      keyword: parsed.keyword || ""
    };
  } catch (error) {
    console.error("[ai] extractKeywordFromReference error:", error);
    return {
      success: false,
      error: AI.KEYWORD_EXTRACT_FAIL(error.message)
    };
  }
}
async function summarizeReferenceScript(config, scriptText) {
  if (!scriptText || scriptText.length < 1500) {
    return {
      success: true,
      summary: scriptText || ""
    };
  }
  const result = await callAI(config, SUMMARIZE_SCRIPT_SYSTEM, SUMMARIZE_SCRIPT_USER(scriptText), {
    feature: "참고 스크립트 요약"
  });
  if (!result.success) {
    return result;
  }
  return {
    success: true,
    summary: result.content.trim()
  };
}

function formatScriptLineBreaks(text) {
  if (!text) return "";
  return text.replace(/[^\uAC00-\uD7A3\u3131-\u3163\u3040-\u309F\u30A0-\u30FF\u4E00-\u9FFFa-zA-Z0-9.!?,\s%。！？]/g, "").replace(/\n+/g, " ").replace(/\s{2,}/g, " ").replace(/(?<!\.)\.(?!\.)(?!\d)\s*/g, ".\n").replace(/(\.\.\.)\s*/g, "$1\n").replace(/([?!])\s*/g, "$1\n").replace(/\n(그러면|그리고|하지만|그런데|그래서|그러나|그러므로|그렇지만|그래도|그러니까|그러니|또한|게다가|심지어|한편|반면|결국|따라서|어쨌든|그렇다면|물론|사실|특히)/g, "\n\n$1").replace(/\n{3,}/g, "\n\n").trim();
}
async function generateIntros(config, options) {
  const {
    keyword,
    summary,
    title,
    tags,
    type,
    duration,
    customPrompt,
    reference,
    referenceSummary
  } = options;
  const systemPrompt = INTRO_GENERATE_SYSTEM(type, duration, customPrompt);
  let userPrompt = INTRO_GENERATE_USER({
    keyword,
    summary,
    title,
    tags,
    type,
    duration
  });
  if (reference?.analysis) {
    const a = reference.analysis;
    userPrompt += `

[레퍼런스 영상 참고]
제목: ${reference.title}
내용 요약: ${a.summary}
구조: ${a.structure}
주요 포인트: ${a.keyPoints?.join(", ") || ""}
톤/스타일: ${a.tone}

위 레퍼런스 영상의 구조를 참고하되, 내용은 우리 영상의 주제에 맞게 새로 작성해주세요.`;
  }
  if (referenceSummary) {
    userPrompt += `

[참고 스크립트 — 원본 소재]
아래는 이 영상의 원본 소재입니다. 이 내용에서 가장 충격적이거나 궁금증을 유발하는 포인트를 찾아 시청자가 클릭하고 싶어지는 자극적인 인트로를 만드세요. 내용을 요약하거나 나열하지 마세요.
${referenceSummary}`;
  }
  const result = await callAI(config, systemPrompt, userPrompt, {
    feature: "인트로 생성",
    customPrompt
  });
  if (!result.success) return result;
  try {
    const parsed = parseJsonFromAI(result.content);
    const intros = (parsed.intros || []).map((intro) => ({
      ...intro,
      hook: intro.hook?.replace(/\n+/g, " ").trim(),
      script: formatScriptLineBreaks(intro.script),
      modelKey: config.modelKey
    }));
    return {
      success: true,
      intros
    };
  } catch (parseError) {
    console.error("[generateIntros] JSON parse error:", parseError);
    return {
      success: false,
      error: AI.RESPONSE_PARSE_FAIL,
      rawContent: result.content
    };
  }
}
async function regenerateIntro(config, options) {
  const {
    keyword,
    title,
    summary,
    tags,
    type,
    duration,
    customPrompt,
    referenceSummary,
    previousIntro
  } = options;
  const systemPrompt = INTRO_GENERATE_SYSTEM(type, duration, customPrompt, 1);
  let userPrompt = `검색 키워드: ${keyword}
영상 제목: ${title}
요약: ${summary || "없음"}
태그: ${tags?.length ? tags.join(", ") : "없음"}
영상 형태: ${type === "storytelling" ? "스토리텔링형" : "정보형"}
영상 길이: ${duration || 10}분

위 정보를 바탕으로 새로운 인트로를 1개 생성해주세요.`;
  if (previousIntro) {
    userPrompt += `

[기존 인트로 — 이것과 다르게 작성]
제목: ${previousIntro.title}
훅: ${previousIntro.hook}
대본: ${previousIntro.script}

**위 인트로와 완전히 다른 접근 방식, 다른 소재, 다른 첫 문장으로 새로 작성하세요. 비슷한 문장이나 같은 소재를 재활용하지 마세요.**`;
  }
  if (customPrompt) {
    userPrompt += `

[사용자 추가 지시사항]
${customPrompt}`;
  }
  if (referenceSummary) {
    userPrompt += `

[참고 스크립트 — 원본 소재]
아래는 이 영상의 원본 소재입니다. 이 내용에서 가장 충격적이거나 궁금증을 유발하는 포인트를 찾아 시청자가 클릭하고 싶어지는 자극적인 인트로를 만드세요. 내용을 요약하거나 나열하지 마세요.
${referenceSummary}`;
  }
  const result = await callAI(config, systemPrompt, userPrompt, {
    feature: "인트로 재생성",
    customPrompt
  });
  if (!result.success) return result;
  try {
    const parsed = parseJsonFromAI(result.content);
    const intro = {
      ...parsed,
      hook: parsed.hook?.replace(/\n+/g, " ").trim(),
      script: formatScriptLineBreaks(parsed.script),
      modelKey: config.modelKey
    };
    return {
      success: true,
      intro
    };
  } catch (parseError) {
    console.error("[regenerateIntro] JSON parse error:", parseError);
    return {
      success: false,
      error: AI.RESPONSE_PARSE_FAIL,
      rawContent: result.content
    };
  }
}
async function generateScriptStructure(config, options) {
  const {
    keyword,
    summary,
    title,
    tags,
    type,
    duration,
    customPrompt,
    useCustomOnly,
    selectedIntro,
    reference,
    referenceSummary
  } = options;
  const systemPrompt = SCRIPT_STRUCTURE_SYSTEM(type, duration, customPrompt, useCustomOnly);
  let userPrompt = SCRIPT_STRUCTURE_USER({
    keyword,
    summary,
    title,
    tags,
    type,
    duration,
    selectedIntro
  });
  if (reference?.analysis) {
    const a = reference.analysis;
    userPrompt += `

[레퍼런스 영상 참고]
제목: ${reference.title}
내용 요약: ${a.summary}
구조: ${a.structure}
주요 포인트: ${a.keyPoints?.join(", ") || ""}
톤/스타일: ${a.tone}

위 레퍼런스 영상의 구조와 흐름을 참고하여 시놉시스를 설계해주세요. 단, 내용은 우리 영상의 주제에 맞게 새로 구성하세요.`;
  }
  if (referenceSummary) {
    userPrompt += `

[참고 스크립트 — 원본 소재]
아래는 이 영상의 원본 소재입니다. 이 내용을 바탕으로 시놉시스의 챕터 구조와 핵심 포인트를 설계하세요. 원본의 흐름을 참고하되 그대로 복사하지 말고, 시청자의 몰입을 유지하는 구성으로 재배치하세요.
${referenceSummary}`;
  }
  const result = await callAI(config, systemPrompt, userPrompt, {
    feature: options.feature || "시놉시스 생성",
    customPrompt
  });
  if (!result.success) {
    return result;
  }
  try {
    const parsed = parseJsonFromAI(result.content);
    let chapters = (parsed.chapters || []).map((ch) => ({
      ...ch,
      summary: formatScriptLineBreaks(ch.summary),
      modelKey: config.modelKey
    }));
    if (selectedIntro) {
      const introSummary = selectedIntro.hook && selectedIntro.script ? selectedIntro.hook + "\n\n" + selectedIntro.script : selectedIntro.hook || selectedIntro.script || "";
      const introChapter = {
        id: 1,
        title: selectedIntro.title || "인트로",
        startTime: "0:00",
        endTime: selectedIntro.endTime || "0:30",
        summary: introSummary,
        hook: selectedIntro.hook,
        // [2026-04-18] 인트로 챕터 뱃지용 — 선택한 인트로의 생성 모델 이어받기
        modelKey: selectedIntro.modelKey
      };
      chapters = chapters.map((ch, i) => ({
        ...ch,
        id: i + 2
      }));
      chapters.unshift(introChapter);
    }
    return {
      success: true,
      selectedTheory: parsed.selectedTheory,
      chapters
    };
  } catch (parseError) {
    console.error("JSON 파싱 오류:", parseError);
    return {
      success: false,
      error: AI.RESPONSE_PARSE_FAIL,
      rawContent: result.content
    };
  }
}
async function regenerateSingleChapter(config, options) {
  const {
    keyword,
    title,
    type,
    selectedTheory,
    chapters,
    targetIndex,
    customPrompt
  } = options;
  const currentChapter = chapters[targetIndex];
  const systemPrompt = SINGLE_CHAPTER_REGENERATE_SYSTEM(type);
  let userPrompt = SINGLE_CHAPTER_REGENERATE_USER({
    keyword,
    title,
    selectedTheory,
    chapters,
    targetIndex
  });
  if (customPrompt) {
    userPrompt += `

[사용자 추가 지시사항]
${customPrompt}`;
  }
  const result = await callAI(config, systemPrompt, userPrompt, {
    feature: "챕터 재생성",
    customPrompt
  });
  if (!result.success) {
    return result;
  }
  try {
    const parsed = parseJsonFromAI(result.content);
    return {
      success: true,
      chapter: {
        id: currentChapter.id,
        title: parsed.title,
        startTime: currentChapter.startTime,
        endTime: currentChapter.endTime,
        summary: formatScriptLineBreaks(parsed.summary),
        hook: parsed.hook,
        modelKey: config.modelKey
      }
    };
  } catch (parseError) {
    console.error("JSON 파싱 오류:", parseError);
    return {
      success: false,
      error: AI.RESPONSE_PARSE_FAIL,
      rawContent: result.content
    };
  }
}
async function generateChapterScript(config, options) {
  const {
    fullStructure,
    chapterIndex,
    previousSummary,
    lastSentences,
    type,
    customPrompt,
    reference,
    isRegeneration
  } = options;
  const currentChapter = fullStructure.chapters[chapterIndex];
  const parseTime = (timeStr) => {
    if (!timeStr) return 0;
    const parts = timeStr.split(":").map(Number);
    return parts.length === 2 ? parts[0] * 60 + parts[1] : parts[0] * 3600 + parts[1] * 60 + (parts[2] || 0);
  };
  const startSec = parseTime(currentChapter.startTime);
  const endSec = parseTime(currentChapter.endTime);
  const durationMinutes = Math.max(1, (endSec - startSec) / 60);
  const totalChapters = fullStructure.chapters.length;
  const isLastChapter = chapterIndex === totalChapters - 1;
  const multiplier = isLastChapter ? 0.9 : 1.2;
  const targetChars = Math.round(durationMinutes * 450 * multiplier);
  const systemPrompt = CHAPTER_SCRIPT_SYSTEM(type, targetChars);
  let userPrompt = CHAPTER_SCRIPT_USER(fullStructure, currentChapter, previousSummary, lastSentences);
  if (customPrompt) {
    userPrompt += `

[사용자 추가 지시사항]
${customPrompt}`;
  }
  if (reference?.analysis) {
    const a = reference.analysis;
    userPrompt += `

[레퍼런스 영상 참고]
톤/스타일: ${a.tone}

레퍼런스 영상의 톤과 말투를 참고하여 대본을 작성해주세요.`;
  }
  const result = await callAI(config, systemPrompt, userPrompt, {
    feature: isRegeneration ? "대본 재생성" : "대본 생성",
    customPrompt
  });
  if (!result.success) {
    return result;
  }
  try {
    const parsed = parseJsonFromAI(result.content);
    return {
      success: true,
      chapterId: currentChapter.id,
      script: formatScriptLineBreaks(parsed.script),
      segments: parsed.segments || [],
      summary: parsed.summary,
      lastThreeSentences: parsed.lastThreeSentences,
      modelKey: config.modelKey
    };
  } catch (parseError) {
    console.error("JSON 파싱 오류:", parseError);
    return {
      success: false,
      error: AI.RESPONSE_PARSE_FAIL,
      rawContent: result.content
    };
  }
}
async function translateScript(config, scriptText, targetLanguage) {
  const systemPrompt = TRANSLATE_SCRIPT_SYSTEM(targetLanguage);
  const userPrompt = TRANSLATE_SCRIPT_USER(scriptText);
  const result = await callAI(config, systemPrompt, userPrompt, {
    feature: "대본 번역"
  });
  if (!result.success) return result;
  let translatedText = result.content.trim();
  translatedText = translatedText.replace(/[^\uAC00-\uD7A3\u3131-\u3163\u3040-\u309F\u30A0-\u30FF\u4E00-\u9FFFa-zA-Z0-9.!?,\s%。！？]/g, "").replace(/([.!?]) +(?=[A-Z])/g, "$1\n").replace(/([。！？])(?!\n)/g, "$1\n").replace(/(\d),(\d)/g, "$1$2");
  return {
    success: true,
    translatedText
  };
}
async function translateSegments(config, segments, targetLanguage) {
  const flattened = (segments || []).map((s) => (s || "").replace(/\s*\n+\s*/g, " ").replace(/\s+/g, " ").trim());
  const systemPrompt = TRANSLATE_SEGMENTS_SYSTEM(targetLanguage);
  const userPrompt = TRANSLATE_SEGMENTS_USER(flattened);
  const result = await callAI(config, systemPrompt, userPrompt, {
    feature: "씬 번역"
  });
  if (!result.success) return result;
  try {
    const parsed = parseJsonFromAI(result.content);
    if (!parsed.segments || !Array.isArray(parsed.segments)) {
      return {
        success: false,
        error: AI.RESPONSE_FORMAT_ERROR
      };
    }
    if (parsed.segments.length !== segments.length) {
      console.error(`[translateSegments] 씬 수 불일치: 입력 ${segments.length}개, 출력 ${parsed.segments.length}개`);
      return {
        success: false,
        error: `번역 씬 수 불일치: 입력 ${segments.length}개, 출력 ${parsed.segments.length}개`
      };
    }
    const cleanedSegments = parsed.segments.map(
      (text) => (text || "").replace(/[^\uAC00-\uD7A3\u3131-\u3163\u3040-\u309F\u30A0-\u30FF\u4E00-\u9FFFa-zA-Z0-9.!?,\s%。！？]/g, "").trim()
    );
    return {
      success: true,
      segments: cleanedSegments
    };
  } catch (parseError) {
    console.error("[translateSegments] JSON parse error:", parseError);
    return {
      success: false,
      error: AI.RESPONSE_PARSE_FAIL,
      rawContent: result.content
    };
  }
}
async function addLineBreaksToScripts(config, segments, language) {
  try {
    const systemPrompt = language === "영어" ? LINE_BREAK_EN_SYSTEM : language === "일본어" ? LINE_BREAK_JA_SYSTEM : LINE_BREAK_SYSTEM;
    const result = await callAI(config, systemPrompt, LINE_BREAK_USER(segments), {
      feature: "줄바꿈"
    });
    if (!result.success) {
      return {
        success: false,
        error: result.error
      };
    }
    const parsed = parseJsonFromAI(result.content);
    if (!parsed.segments || !Array.isArray(parsed.segments)) {
      return {
        success: false,
        error: AI.RESPONSE_FORMAT_ERROR
      };
    }
    if (parsed.segments.length !== segments.length) {
      console.error(`[addLineBreaks] 씬 수 불일치: 입력 ${segments.length}개, 출력 ${parsed.segments.length}개`);
      return {
        success: false,
        error: `씬 수 불일치: 입력 ${segments.length}개, 출력 ${parsed.segments.length}개`
      };
    }
    return {
      success: true,
      segments: parsed.segments
    };
  } catch (error) {
    console.error("[addLineBreaks] 에러:", error);
    return {
      success: false,
      error: AI.LINE_BREAK_FAIL(error.message)
    };
  }
}
async function translateImagePrompt(apiKeyOrConfig, prompt) {
  const config = typeof apiKeyOrConfig === "string" ? {
    provider: "gemini"
  } : apiKeyOrConfig;
  return await callAI(
    config,
    "You are a translator specializing in image generation prompts. Translate the following Korean image prompt to English. Output ONLY the translated prompt, nothing else. Preserve all visual descriptions, camera angles, compositions, character appearances, and emotions exactly.",
    prompt
  );
}

function imagePromptObjectToText(obj) {
  if (!obj || typeof obj !== "object") return "";
  const lines = [];
  if (obj.background) lines.push(`[배경] ${obj.background}`);
  if (obj.shot) lines.push(`[구도] ${obj.shot}`);
  if (obj.person) lines.push(obj.person);
  return lines.join("\n");
}
async function generateSegmentImagePrompts(config, segments, videoTitle, videoType, onProgress, keyword = "", characterDescription = "", customPrompt = "", style = "", batchSize = 20, characters = [], feature = "이미지 설명 생성") {
  const BATCH_SIZE = batchSize;
  const allImagePrompts = [];
  for (let i = 0; i < segments.length; i += BATCH_SIZE) {
    const batchIndex = Math.floor(i / BATCH_SIZE);
    const batch = segments.slice(i, i + BATCH_SIZE);
    if (onProgress) {
      onProgress({
        processedSegments: i,
        totalSegments: segments.length
      });
    }
    const systemPrompt = SEGMENT_IMAGE_PROMPT_SYSTEM(videoType, style, customPrompt);
    const prevScenes = [];
    const prevIdx = allImagePrompts.length - 1;
    if (prevIdx >= 0 && allImagePrompts[prevIdx] && segments[prevIdx]) {
      prevScenes.push({
        text: segments[prevIdx],
        prompt: allImagePrompts[prevIdx]
      });
    }
    const userPrompt = SEGMENT_IMAGE_PROMPT_USER(batch, videoTitle, videoType, keyword, characterDescription, prevScenes, i, customPrompt, style, characters);
    const result = await callAI(config, systemPrompt, userPrompt, {
      temperature: 1.2,
      feature,
      customPrompt
    });
    if (!result.success) {
      return result;
    }
    try {
      const parsed = parseJsonFromAI(result.content);
      const prompts = parsed.imagePrompts || [];
      if (prompts.length !== batch.length) {
        console.warn(`[generateSegmentImagePrompts] Batch ${batchIndex + 1}: 요청 ${batch.length}개, 응답 ${prompts.length}개 → 보정`);
      }
      const normalized = batch.map((_, idx) => {
        const item = prompts[idx];
        if (!item) return "";
        if (typeof item === "string") return item;
        return imagePromptObjectToText(item);
      });
      allImagePrompts.push(...normalized);
    } catch (parseError) {
      console.error(`[generateSegmentImagePrompts] Batch ${batchIndex + 1} parse error:`, parseError);
      allImagePrompts.push(...batch.map(() => ""));
    }
    if (onProgress) {
      onProgress({
        processedSegments: Math.min(i + BATCH_SIZE, segments.length),
        totalSegments: segments.length,
        partialResults: [...allImagePrompts]
      });
    }
  }
  if (onProgress) {
    onProgress({
      processedSegments: segments.length,
      totalSegments: segments.length
    });
  }
  return {
    success: true,
    imagePrompts: allImagePrompts
  };
}
async function regenerateSingleImagePrompt(config, segmentText, videoTitle, videoType, customPrompt = "", keyword = "", characterDescription = "", prevScenes = [], style = "", characters = [], feature = "이미지 설명 재생성") {
  const systemPrompt = SEGMENT_IMAGE_PROMPT_REGEN_SYSTEM(videoType, style, customPrompt);
  const userPrompt = SEGMENT_IMAGE_PROMPT_REGEN_USER(segmentText, videoTitle, videoType, customPrompt, keyword, characterDescription, prevScenes, style, characters);
  const result = await callAI(config, systemPrompt, userPrompt, {
    temperature: 1.2,
    feature,
    customPrompt
  });
  if (!result.success) {
    return result;
  }
  let imagePrompt = "";
  try {
    const parsed = parseJsonFromAI(result.content);
    imagePrompt = imagePromptObjectToText(parsed);
  } catch (parseError) {
    console.warn("[regenerateSingleImagePrompt] JSON 파싱 실패 → 순수 텍스트로 처리:", parseError?.message);
    imagePrompt = result.content.trim();
  }
  return {
    success: true,
    imagePrompt
  };
}
async function generateCharacterDescription(config, videoTitle, storyContext, keyword = "") {
  const systemPrompt = CHARACTER_DESCRIPTION_SYSTEM;
  const userPrompt = CHARACTER_DESCRIPTION_USER(videoTitle, storyContext, keyword);
  const result = await callAI(config, systemPrompt, userPrompt, {
    feature: "캐릭터 추출"
  });
  if (!result.success) {
    return result;
  }
  const characterDescription = result.content.trim().replace(/^["']|["']$/g, "");
  return {
    success: true,
    characterDescription
  };
}
async function generateVideoPrompt(config, imagePrompt, scriptText, styleHint, customPrompt = "") {
  try {
    const result = await callAI(
      config,
      VIDEO_PROMPT_SYSTEM,
      VIDEO_PROMPT_USER(styleHint, imagePrompt, scriptText, customPrompt), {
        feature: "영상 프롬프트 생성",
        customPrompt
      }
    );
    if (!result.success) return result;
    return {
      success: true,
      text: result.content.trim()
    };
  } catch (error) {
    console.error("[ai] generateVideoPrompt error:", error);
    return {
      success: false,
      error: error.message
    };
  }
}
const SUBTITLE_TRANSLATE_SYSTEM = `You are a professional subtitle translator.
You translate numbered subtitle lines into the target language.

Rules:
- Translate ONLY the text content, keeping the numbering format exactly
- Output format: one line per entry, "NUMBER: translated text"
- Maintain the EXACT same number of lines as the input
- Use natural, spoken-language style appropriate for video subtitles
- Preserve line breaks within each entry (use \\n for line breaks)
- Do NOT add any explanation or commentary`;

function buildSubtitleTranslatePrompt(numberedLines, targetLanguageLabel, sourceLangLabel = "한국어") {
  return `다음 ${sourceLangLabel} 자막을 ${targetLanguageLabel}로 자연스럽게 번역해주세요.
영상 자막이므로 구어체/회화체로 번역하고, 문화적 뉘앙스를 살려주세요.
반드시 동일한 번호와 줄 수를 유지하세요.

${numberedLines}`;
}

function getFontsDir() {
  if (app.isPackaged) {
    return join(process.resourcesPath, "app.asar", "src", "renderer", "src", "assets", "fonts");
  }
  return join(__dirname, "..", "..", "..", "renderer", "src", "assets", "fonts");
}

function normalizePath(filePath) {
  if (!filePath) return null;
  return normalize(filePath.replace(/\\\\/g, "\\"));
}

function formatSRTTime(seconds) {
  const sec = Math.max(0, seconds);
  let hours = Math.floor(sec / 3600);
  let minutes = Math.floor(sec % 3600 / 60);
  let secs = Math.floor(sec % 60);
  let ms = Math.round(sec % 1 * 1e3);
  if (ms >= 1e3) {
    ms = 0;
    secs += 1;
    if (secs >= 60) {
      secs = 0;
      minutes += 1;
    }
    if (minutes >= 60) {
      minutes = 0;
      hours += 1;
    }
  }
  return `${String(hours).padStart(2, "0")}:${String(minutes).padStart(2, "0")}:${String(secs).padStart(2, "0")},${String(ms).padStart(3, "0")}`;
}

function parseSRT(srtContent) {
  const entries = [];
  const blocks = srtContent.trim().split(/\n\s*\n/);
  for (const block of blocks) {
    const lines = block.trim().split("\n");
    if (lines.length < 2) continue;
    const index = parseInt(lines[0], 10);
    if (isNaN(index)) continue;
    const timeMatch = lines[1].match(/(\d{2}:\d{2}:\d{2},\d{3})\s*-->\s*(\d{2}:\d{2}:\d{2},\d{3})/);
    if (!timeMatch) continue;
    const text = lines.slice(2).join("\n");
    entries.push({
      index,
      startTime: timeMatch[1],
      endTime: timeMatch[2],
      text
    });
  }
  return entries;
}

function parseSRTTimeToSeconds(timeStr) {
  const match = timeStr.match(/(\d{2}):(\d{2}):(\d{2}),(\d{3})/);
  if (!match) return 0;
  return parseInt(match[1]) * 3600 + parseInt(match[2]) * 60 + parseInt(match[3]) + parseInt(match[4]) / 1e3;
}

function validateAndRebuildSRT(entries) {
  let result = "";
  let lastEndSec = 0;
  for (let i = 0; i < entries.length; i++) {
    const e = entries[i];
    let startSec = parseSRTTimeToSeconds(e.startTime);
    let endSec = parseSRTTimeToSeconds(e.endTime);
    if (startSec < lastEndSec) {
      console.warn(`[validateSRT] 시간 역전 보정 #${e.index}: start ${e.startTime} → ${formatSRTTime(lastEndSec)}`);
      startSec = lastEndSec;
    }
    if (endSec <= startSec) {
      console.warn(`[validateSRT] end<=start 보정 #${e.index}: ${e.endTime} → ${formatSRTTime(startSec + 0.5)}`);
      endSec = startSec + 0.5;
    }
    lastEndSec = endSec;
    result += `${i + 1}
`;
    result += `${formatSRTTime(startSec)} --> ${formatSRTTime(endSec)}
`;
    result += `${e.text}

`;
  }
  return result;
}

function srtToAss(srtContent, styleStr, blurStrength = 2) {
  const entries = parseSRT(srtContent);
  const styleMap = {};
  for (const pair of styleStr.split(",")) {
    const eqIdx = pair.indexOf("=");
    if (eqIdx > 0) {
      styleMap[pair.substring(0, eqIdx).trim()] = pair.substring(eqIdx + 1).trim();
    }
  }
  const playResY = styleMap.PlayResY || "1080";
  const s = (k, d) => styleMap[k] ?? d;
  const styleLine = [
    "Default",
    s("FontName", "Arial"),
    s("FontSize", "48"),
    s("PrimaryColour", "&H00FFFFFF"),
    "&H000000FF",
    s("OutlineColour", "&H00000000"),
    s("BackColour", "&H80000000"),
    s("Bold", "-1"),
    "0",
    "0",
    "0",
    "100",
    "100",
    "0",
    "0",
    s("BorderStyle", "1"),
    s("Outline", "2"),
    s("Shadow", "2"),
    "2",
    "10",
    "10",
    s("MarginV", "50"),
    "1"
  ].join(",");
  const srtTimeToAss = (t) => {
    const [hms, ms] = t.split(",");
    const cs = Math.round(parseInt(ms) / 10).toString().padStart(2, "0");
    const parts = hms.split(":");
    return `${parseInt(parts[0])}:${parts[1]}:${parts[2]}.${cs}`;
  };
  let dialogueLines = "";
  for (const entry of entries) {
    const start = srtTimeToAss(entry.startTime);
    const end = srtTimeToAss(entry.endTime);
    const text = entry.text.replace(/\n/g, "\\N");
    dialogueLines += `Dialogue: 0,${start},${end},Default,,0,0,0,,{\\blur${blurStrength}}${text}
`;
  }
  return `[Script Info]
ScriptType: v4.00+
PlayResY: ${playResY}

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: ${styleLine}

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
${dialogueLines}`;
}

function getMediaDuration(filePath) {
  return new Promise((resolve2) => {
    ffmpeg.ffprobe(filePath, (err, metadata) => {
      if (err) {
        console.error("[render] ffprobe 에러:", err.message, "파일:", filePath);
        resolve2(0);
        return;
      }
      const duration = Number(metadata?.format?.duration) || 0;
      console.log(`[render] getMediaDuration: ${filePath} → ${duration}초`);
      resolve2(duration);
    });
  });
}

function hasAudioStream(filePath) {
  return new Promise((resolve2) => {
    ffmpeg.ffprobe(filePath, (err, metadata) => {
      if (err) {
        console.error("[render] hasAudioStream ffprobe 에러:", err.message);
        resolve2(false);
        return;
      }
      const audioStreams = (metadata?.streams || []).filter((s) => s.codec_type === "audio");
      console.log(`[render] hasAudioStream: ${filePath} → ${audioStreams.length > 0 ? "있음" : "없음"}`);
      resolve2(audioStreams.length > 0);
    });
  });
}

function registerYoutubeHandlers(store2, mainWindow2) {
  function getLlmConfig(modelKeyOverride = null) {
    const apiSelections = store2.get("apiSelections", {});
    const modelKey = modelKeyOverride || apiSelections.llm || "llm-default";
    const userId = store2.get("saas_user_id");
    if (!userId) return null;
    return {
      provider: "proxy",
      proxyUrl: `${SAAS_API_BASE$1}/proxy/text`,
      userId,
      modelKey
    };
  }

  function getSaasHeaders() {
    const headers = {
      "Content-Type": "application/json"
    };
    const sessionToken = store2.get("saas_session_token");
    if (sessionToken) headers["Authorization"] = `Bearer ${sessionToken}`;
    return headers;
  }
  ipcMain.handle("youtube:analyzeKeyword", async (_, keyword, options = {}) => {
    const userId = store2.get("saas_user_id");
    if (!userId) return {
      success: false,
      error: "로그인이 필요합니다."
    };
    try {
      const res = await fetch(`${SAAS_API_BASE$1}/proxy/youtube-search`, {
        method: "POST",
        headers: getSaasHeaders(),
        body: JSON.stringify({
          user_id: userId,
          keyword,
          force_brightdata: !!options.force_brightdata
        })
      });
      const data = await res.json();
      if (data.debug) console.log("[youtube:analyzeKeyword] 서버:", data.debug);
      if (data.total_credits != null) {
        mainWindow2?.webContents?.send("credits-updated", {
          monthly: data.monthly_credits || 0,
          topup: data.topup_credits || 0,
          total: data.total_credits || 0
        });
      }
      return data;
    } catch (err) {
      console.error("[youtube:analyzeKeyword] 서버 호출 실패:", err.message);
      return {
        success: false,
        error: "검색에 실패했습니다. 다시 시도해주세요."
      };
    }
  });
  const getCacheDir = () => join(app.getPath("userData"), "transcript_cache");

  function extractVideoId(url) {
    const m = url.match(/(?:v=|youtu\.be\/)([a-zA-Z0-9_-]{11})/);
    return m ? m[1] : null;
  }
  async function getCachedTranscript(videoId) {
    try {
      const filePath = join(getCacheDir(), `${videoId}.json`);
      if (!existsSync(filePath)) return null;
      const data = JSON.parse(await readFile(filePath, "utf-8"));
      console.log("[youtube:getVideoInfo] 캐시 히트:", videoId);
      return data;
    } catch {
      return null;
    }
  }
  async function saveCachedTranscript(videoId, result) {
    try {
      const dir = getCacheDir();
      if (!existsSync(dir)) await mkdir(dir, {
        recursive: true
      });
      await writeFile(join(dir, `${videoId}.json`), JSON.stringify(result), "utf-8");
      console.log("[youtube:getVideoInfo] 캐시 저장:", videoId);
    } catch (e) {
      console.warn("[youtube:getVideoInfo] 캐시 저장 실패:", e.message);
    }
  }
  ipcMain.handle("youtube:getVideoInfo", async (_, videoUrl) => {
    const userId = store2.get("saas_user_id");
    if (!userId) return {
      success: false,
      error: "로그인이 필요합니다."
    };
    const videoId = extractVideoId(videoUrl);
    if (videoId) {
      const cached = await getCachedTranscript(videoId);
      if (cached) {
        if (!cached.title) {
          try {
            const oRes = await fetch(`https://www.youtube.com/oembed?url=https://www.youtube.com/watch?v=${videoId}&format=json`);
            if (oRes.ok) {
              const oData = await oRes.json();
              cached.title = oData.title || "";
              cached.channelTitle = cached.channelTitle || oData.author_name || "";
              await saveCachedTranscript(videoId, cached);
            }
          } catch {}
        }
        return cached;
      }
    }
    let pcFailReason = "";
    try {
      console.log("[youtube:getVideoInfo] 1순위: 고객 PC 직접 추출 시도");
      const localResult = await getVideoInfo(null, videoUrl);
      if (localResult.success) {
        console.log("[youtube:getVideoInfo] 고객 PC 추출 성공");
        if (localResult.videoId) await saveCachedTranscript(localResult.videoId, localResult);
        try {
          const creditRes = await fetch(`${SAAS_API_BASE$1}/credit`, {
            method: "POST",
            headers: getSaasHeaders(),
            body: JSON.stringify({
              action: "use",
              user_id: userId,
              model_key: "youtube_reference",
              description: `[레퍼런스 URL 조회]`
            })
          });
          const creditResult = await creditRes.json();
          if (creditResult.total_credits != null) {
            mainWindow2?.webContents?.send("credits-updated", {
              monthly: creditResult.monthly_credits || 0,
              topup: creditResult.topup_credits || 0,
              total: creditResult.total_credits || 0
            });
          }
        } catch (creditErr) {
          console.warn("[youtube:getVideoInfo] 크레딧 차감 실패 (무시):", creditErr.message);
        }
        return localResult;
      }
      pcFailReason = localResult.error || "PC 추출 실패 (에러 없음)";
      console.log("[youtube:getVideoInfo] 고객 PC 추출 실패, Bright Data 폴백 시도:", pcFailReason);
    } catch (localErr) {
      pcFailReason = localErr.message || "알 수 없는 에러";
      console.warn("[youtube:getVideoInfo] 고객 PC 추출 에러:", localErr.message);
    }
    fetch(`${SAAS_API_BASE$1.replace("/saas", "")}/feedback`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json"
      },
      body: JSON.stringify({
        message: `[PC자막실패] ${videoId || videoUrl}
사유: ${pcFailReason}`,
        user_id: userId,
        error_message: pcFailReason
      })
    }).catch(() => {});
    try {
      const res = await fetch(`${SAAS_API_BASE$1}/proxy/youtube-video`, {
        method: "POST",
        headers: getSaasHeaders(),
        body: JSON.stringify({
          user_id: userId,
          video_url: videoUrl
        })
      });
      const data = await res.json();
      if (data.success) {
        if (data.videoId) await saveCachedTranscript(data.videoId, data);
        if (data.total_credits != null) {
          mainWindow2?.webContents?.send("credits-updated", {
            monthly: data.monthly_credits || 0,
            topup: data.topup_credits || 0,
            total: data.total_credits || 0
          });
        }
        return data;
      }
      return {
        success: false,
        error: data.error || "자막을 가져올 수 없습니다."
      };
    } catch (err) {
      console.error("[youtube:getVideoInfo] Bright Data 폴백도 실패:", err.message);
      return {
        success: false,
        error: "자막을 가져올 수 없습니다."
      };
    }
  });
  ipcMain.handle("youtube:getVideoDetailForPlan", async (_, videoId) => {
    const userId = store2.get("saas_user_id");
    if (!userId) return {
      success: false,
      error: "로그인이 필요합니다."
    };
    const videoUrl = `https://www.youtube.com/watch?v=${videoId}`;
    try {
      console.log("[youtube:getVideoDetailForPlan] 1순위: 고객 PC 직접 추출 시도");
      const localResult = await getVideoDetailForPlan(null, videoId);
      if (localResult.success) {
        console.log("[youtube:getVideoDetailForPlan] 고객 PC 추출 성공");
        try {
          const creditRes = await fetch(`${SAAS_API_BASE$1}/credit`, {
            method: "POST",
            headers: getSaasHeaders(),
            body: JSON.stringify({
              action: "use",
              user_id: userId,
              model_key: "youtube_reference",
              description: `[썸네일 기획 URL 조회]`
            })
          });
          const creditResult = await creditRes.json();
          if (creditResult.total_credits != null) {
            mainWindow2?.webContents?.send("credits-updated", {
              monthly: creditResult.monthly_credits || 0,
              topup: creditResult.topup_credits || 0,
              total: creditResult.total_credits || 0
            });
          }
        } catch (creditErr) {
          console.warn("[youtube:getVideoDetailForPlan] 크레딧 차감 실패 (무시):", creditErr.message);
        }
        return localResult;
      }
      console.log("[youtube:getVideoDetailForPlan] 고객 PC 추출 실패, Bright Data 폴백 시도");
    } catch (localErr) {
      console.warn("[youtube:getVideoDetailForPlan] 고객 PC 추출 에러:", localErr.message);
    }
    try {
      const res = await fetch(`${SAAS_API_BASE$1}/proxy/youtube-video`, {
        method: "POST",
        headers: getSaasHeaders(),
        body: JSON.stringify({
          user_id: userId,
          video_url: videoUrl
        })
      });
      const data = await res.json();
      if (data.success) {
        if (data.total_credits != null) {
          mainWindow2?.webContents?.send("credits-updated", {
            monthly: data.monthly_credits || 0,
            topup: data.topup_credits || 0,
            total: data.total_credits || 0
          });
        }
        return {
          success: true,
          title: data.title || "",
          description: data.description || "",
          transcript: data.transcript || ""
        };
      }
      return {
        success: false,
        error: data.error || "자막을 가져올 수 없습니다."
      };
    } catch (err) {
      console.error("[youtube:getVideoDetailForPlan] Bright Data 폴백도 실패:", err.message);
      return {
        success: false,
        error: "자막을 가져올 수 없습니다."
      };
    }
  });
  ipcMain.handle("youtube:auth:start", async () => {
    return await startOAuthFlow(store2);
  });
  ipcMain.handle("youtube:auth:status", async () => {
    return await getAuthStatus(store2);
  });
  ipcMain.handle("youtube:auth:logout", async () => {
    logout(store2);
    return {
      success: true
    };
  });
  ipcMain.handle("youtube:channels:list", async () => {
    const tokenResult = await getValidAccessToken(store2);
    if (!tokenResult.success) return {
      success: false,
      error: tokenResult.error
    };
    const channels = await getMyChannels(tokenResult.accessToken);
    return {
      success: true,
      channels
    };
  });
  ipcMain.handle("youtube:playlists:list", async () => {
    const tokenResult = await getValidAccessToken(store2);
    if (!tokenResult.success) return {
      success: false,
      error: tokenResult.error
    };
    return await getMyPlaylists(tokenResult.accessToken);
  });
  ipcMain.handle("youtube:playlists:create", async (_, params) => {
    const tokenResult = await getValidAccessToken(store2);
    if (!tokenResult.success) return {
      success: false,
      error: tokenResult.error
    };
    return await createPlaylist(tokenResult.accessToken, params);
  });
  ipcMain.handle("youtube:playlists:addVideo", async (_, {
    playlistId,
    videoId
  }) => {
    const tokenResult = await getValidAccessToken(store2);
    if (!tokenResult.success) return {
      success: false,
      error: tokenResult.error
    };
    return await addVideoToPlaylist(tokenResult.accessToken, playlistId, videoId);
  });
  ipcMain.handle("youtube:upload", async (event, params) => {
    const tokenResult = await getValidAccessToken(store2);
    if (!tokenResult.success) return {
      success: false,
      error: tokenResult.error
    };
    const {
      videoPath,
      thumbnailData,
      uploadThumbnailFlag,
      subtitleFiles,
      playlistId,
      ...rest
    } = params;
    const uploadResult = await uploadVideo(tokenResult.accessToken, {
      ...rest,
      videoPath,
      onProgress: (progress) => {
        mainWindow2.webContents.send("youtube:upload:progress", {
          phase: "uploading",
          progress
        });
      }
    });
    if (!uploadResult.success) return uploadResult;
    if (uploadThumbnailFlag && thumbnailData && uploadResult.videoId) {
      mainWindow2.webContents.send("youtube:upload:progress", {
        phase: "thumbnail",
        progress: 0
      });
      const thumbResult = await uploadThumbnail(tokenResult.accessToken, uploadResult.videoId, thumbnailData);
      if (!thumbResult.success) {
        console.error("[youtube:upload] 썸네일 업로드 실패:", thumbResult.error);
        uploadResult.thumbnailError = thumbResult.error;
      }
    }
    if (subtitleFiles?.length > 0 && uploadResult.videoId) {
      const captionErrors = [];
      for (let i = 0; i < subtitleFiles.length; i++) {
        const sub = subtitleFiles[i];
        mainWindow2.webContents.send("youtube:upload:progress", {
          phase: "captions",
          progress: Math.round(i / subtitleFiles.length * 100),
          current: i + 1,
          total: subtitleFiles.length,
          language: sub.language
        });
        const captionResult = await uploadCaptions(
          tokenResult.accessToken,
          uploadResult.videoId,
          sub.path,
          sub.language
        );
        if (!captionResult.success) {
          console.error(`[youtube:upload] 자막 업로드 실패 (${sub.language}):`, captionResult.error);
          captionErrors.push({
            language: sub.language,
            error: captionResult.error
          });
        }
      }
      if (captionErrors.length > 0) {
        uploadResult.captionErrors = captionErrors;
        const has403 = captionErrors.some((e) => e.error?.includes("403") || e.error?.includes("insufficient") || e.error?.includes("forbidden"));
        if (has403) {
          uploadResult.captionScopeHint = '자막 업로드 권한이 없습니다. YouTube 계정을 "연결 해제" 후 다시 연결해주세요.';
        }
      }
    }
    if (playlistId && uploadResult.videoId) {
      mainWindow2.webContents.send("youtube:upload:progress", {
        phase: "playlist",
        progress: 0
      });
      const plResult = await addVideoToPlaylist(tokenResult.accessToken, playlistId, uploadResult.videoId);
      if (!plResult.success) {
        console.error("[youtube:upload] 재생목록 추가 실패:", plResult.error);
        uploadResult.playlistError = plResult.error;
      }
    }
    mainWindow2.webContents.send("youtube:upload:progress", {
      phase: "done",
      progress: 100
    });
    return uploadResult;
  });

  function notifyCredits() {
    const credits = consumeLastCredits();
    if (credits) mainWindow2?.webContents?.send("credits-updated", credits);
  }
  ipcMain.handle("youtube:generateDescription", async (_, {
    videoTitle,
    chapters,
    scriptText
  }) => {
    const config = getLlmConfig("llm-default");
    if (!config) return {
      success: false,
      error: "로그인이 필요합니다."
    };
    const systemPrompt = UPLOAD_DESCRIPTION_SYSTEM;
    const userPrompt = buildUploadDescriptionPrompt(videoTitle, chapters, scriptText);
    const result = await callAI(config, systemPrompt, userPrompt, {
      feature: "업로드 설명 생성"
    });
    notifyCredits();
    if (!result.success) return result;
    try {
      const cleaned = result.content.trim().replace(/^```json?\s*/i, "").replace(/```\s*$/, "").trim();
      const parsed = JSON.parse(cleaned);
      return {
        success: true,
        description: (parsed.description || "").trim(),
        tags: parsed.tags || []
      };
    } catch {
      return {
        success: true,
        description: result.content.trim(),
        tags: []
      };
    }
  });
  ipcMain.handle("youtube:translateUploadInfo", async (_, {
    title,
    description,
    tags,
    targetLanguage
  }) => {
    const config = getLlmConfig("llm-default");
    if (!config) return {
      success: false,
      error: "로그인이 필요합니다."
    };
    const systemPrompt = UPLOAD_TRANSLATE_SYSTEM(targetLanguage);
    const userPrompt = buildUploadTranslatePrompt(title, description, tags);
    const result = await callAI(config, systemPrompt, userPrompt, {
      feature: "업로드 정보 번역"
    });
    notifyCredits();
    if (!result.success) return result;
    try {
      const cleaned = result.content.trim().replace(/^```json?\s*/i, "").replace(/```\s*$/, "").trim();
      const parsed = JSON.parse(cleaned);
      return {
        success: true,
        title: (parsed.title || "").trim(),
        description: (parsed.description || "").trim(),
        tags: (parsed.tags || "").trim()
      };
    } catch {
      console.error("[youtubeHandlers] 번역 JSON 파싱 실패:", result.content.substring(0, 500));
      return {
        success: false,
        error: "번역 결과 파싱 실패. 다시 시도해주세요."
      };
    }
  });
  ipcMain.handle("subtitle:translate", async (_, {
    srtPath,
    targetLanguage,
    targetLanguageLabel,
    sourceLangLabel
  }) => {
    try {
      const check = validatePath(srtPath);
      if (!check.valid) {
        console.warn("[보안] subtitle:translate 경로 차단:", check.error);
        return {
          success: false,
          error: "허용되지 않은 파일 경로입니다."
        };
      }
      if (targetLanguage && /[/\\]/.test(targetLanguage)) {
        return {
          success: false,
          error: "잘못된 언어 코드입니다."
        };
      }
      const config = getLlmConfig("llm-default");
      if (!config) return {
        success: false,
        error: "로그인이 필요합니다."
      };
      const srtContent = await readFile(check.resolved, "utf-8");
      const originalEntries = parseSRT(srtContent);
      if (originalEntries.length === 0) {
        return {
          success: false,
          error: "자막 파일을 파싱할 수 없습니다."
        };
      }
      const numberedLines = originalEntries.map((e, i) => `${i + 1}: ${e.text.replace(/\n/g, "\\n")}`).join("\n");
      const srcLang = sourceLangLabel || "한국어";
      const result = await callAI(config, SUBTITLE_TRANSLATE_SYSTEM, buildSubtitleTranslatePrompt(numberedLines, targetLanguageLabel, srcLang), {
        timeoutMs: 0,
        feature: "자막 번역"
      });
      notifyCredits();
      if (!result.success) return result;
      const translatedMap = {};
      const responseLines = result.content.trim().split("\n");
      for (const line of responseLines) {
        const match = line.match(/^(\d+)\s*[:：]\s*(.+)$/);
        if (match) {
          translatedMap[parseInt(match[1])] = match[2].replace(/\\n/g, "\n").trim();
        }
      }
      let finalContent = "";
      for (let i = 0; i < originalEntries.length; i++) {
        const translated = translatedMap[i + 1] || originalEntries[i].text;
        finalContent += `${originalEntries[i].index}
`;
        finalContent += `${originalEntries[i].startTime} --> ${originalEntries[i].endTime}
`;
        finalContent += `${translated}

`;
      }
      const dir = dirname(srtPath);
      const ext = extname(srtPath);
      const base = basename(srtPath, ext);
      const cleanBase = base.replace(/_[a-z]{2}$/, "");
      const outputPath = join(dir, `${cleanBase}_${targetLanguage}${ext}`);
      await writeFile(outputPath, finalContent, "utf-8");
      return {
        success: true,
        filePath: outputPath
      };
    } catch (err) {
      console.error("[subtitle:translate] 에러:", err);
      return {
        success: false,
        error: err.message
      };
    }
  });
}

function registerAiHandlers(store2, mainWindow2) {
  function notifyCredits() {
    const credits = consumeLastCredits();
    if (credits) mainWindow2?.webContents?.send("credits-updated", credits);
  }

  function handleAI(channel, fn) {
    ipcMain.handle(channel, async (event, ...args) => {
      const result = await fn(event, ...args);
      notifyCredits();
      return result;
    });
  }

  function getLlmConfig(modelKeyOverride = null) {
    const apiSelections = store2.get("apiSelections", {});
    const modelKey = modelKeyOverride || apiSelections.llm || "llm-default";
    const userId = store2.get("saas_user_id");
    if (!userId) return null;
    return {
      provider: "proxy",
      proxyUrl: `${SAAS_API_BASE$1}/proxy/text`,
      userId,
      modelKey
    };
  }
  handleAI("ai:generateTitleAndTags", async (_, {
    keyword,
    topVideos,
    bottomVideos,
    youtubeTags,
    customPrompt
  }) => {
    const config = getLlmConfig();
    if (!config) return {
      success: false,
      error: "로그인이 필요합니다."
    };
    return await generateTitleAndTags(config, keyword, topVideos, bottomVideos, youtubeTags || [], customPrompt);
  });
  handleAI(
    "ai:generateTitleAndTagsWithReference",
    async (_, {
      keyword,
      topVideos,
      bottomVideos,
      referenceVideo,
      youtubeTags,
      customPrompt,
      referenceAnalysis
    }) => {
      const config = getLlmConfig();
      if (!config) return {
        success: false,
        error: "로그인이 필요합니다."
      };
      return await generateTitleAndTagsWithReference(config, keyword, topVideos, bottomVideos, referenceVideo, youtubeTags || [], customPrompt, referenceAnalysis);
    }
  );
  handleAI("ai:generateIntros", async (_, options) => {
    const config = getLlmConfig(options.llmOverride || null);
    if (!config) return {
      success: false,
      error: "로그인이 필요합니다."
    };
    return await generateIntros(config, options);
  });
  handleAI("ai:regenerateIntro", async (_, options) => {
    const config = getLlmConfig(options.llmOverride || null);
    if (!config) return {
      success: false,
      error: "로그인이 필요합니다."
    };
    return await regenerateIntro(config, options);
  });
  handleAI("ai:generateScriptStructure", async (_, options) => {
    const config = getLlmConfig(options.llmOverride || null);
    if (!config) return {
      success: false,
      error: "로그인이 필요합니다."
    };
    return await generateScriptStructure(config, options);
  });
  handleAI("ai:regenerateSingleChapter", async (_, options) => {
    const config = getLlmConfig(options.llmOverride || null);
    if (!config) return {
      success: false,
      error: "로그인이 필요합니다."
    };
    return await regenerateSingleChapter(config, options);
  });
  handleAI("ai:generateChapterScript", async (_, options) => {
    const config = getLlmConfig(options.llmOverride || null);
    if (!config) return {
      success: false,
      error: "로그인이 필요합니다."
    };
    return await generateChapterScript(config, options);
  });
  handleAI("ai:generateSegmentImagePrompts", async (event, {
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
  }) => {
    const config = getLlmConfig("llm-default");
    if (!config) return {
      success: false,
      error: "로그인이 필요합니다."
    };
    const onProgress = (progress) => {
      event.sender.send("ai:segmentPromptProgress", progress);
    };
    return await generateSegmentImagePrompts(config, segments, videoTitle, videoType, onProgress, keyword || "", characterDescription || "", customPrompt || "", style || "", batchSize || 20, characters || [], feature || "이미지 설명 생성");
  });
  handleAI("ai:regenerateSingleImagePrompt", async (_, {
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
  }) => {
    const config = getLlmConfig("llm-default");
    if (!config) return {
      success: false,
      error: "로그인이 필요합니다."
    };
    return await regenerateSingleImagePrompt(config, segmentText, videoTitle, videoType, customPrompt, keyword || "", characterDescription || "", prevScenes || [], style || "", characters || [], feature || "이미지 설명 재생성");
  });
  handleAI("ai:generateCharacterDescription", async (_, {
    videoTitle,
    storyContext,
    keyword
  }) => {
    const config = getLlmConfig("llm-default");
    if (!config) return {
      success: false,
      error: "로그인이 필요합니다."
    };
    return await generateCharacterDescription(config, videoTitle, storyContext, keyword || "");
  });
  handleAI("ai:summarizeReferenceScript", async (_, {
    scriptText
  }) => {
    const config = getLlmConfig("llm-default");
    if (!config) return {
      success: false,
      error: "로그인이 필요합니다."
    };
    return await summarizeReferenceScript(config, scriptText);
  });
  handleAI("ai:translateScript", async (_, {
    scriptText,
    targetLanguage
  }) => {
    const config = getLlmConfig("llm-default");
    if (!config) return {
      success: false,
      error: "로그인이 필요합니다."
    };
    return await translateScript(config, scriptText, targetLanguage);
  });
  handleAI("ai:translateSegments", async (_, {
    segments,
    targetLanguage
  }) => {
    const config = getLlmConfig("llm-default");
    if (!config) return {
      success: false,
      error: "로그인이 필요합니다."
    };
    return await translateSegments(config, segments, targetLanguage);
  });
  handleAI("ai:translateImagePrompt", async (_, {
    prompt
  }) => {
    const config = getLlmConfig("llm-default");
    if (!config) return {
      success: false,
      error: "로그인이 필요합니다."
    };
    return await translateImagePrompt(config, prompt);
  });
  handleAI("ai:generateVideoPrompt", async (_, {
    imagePrompt,
    scriptText,
    styleHint,
    customPrompt
  }) => {
    const config = getLlmConfig("llm-default");
    if (!config) return {
      success: false,
      error: "로그인이 필요합니다."
    };
    return await generateVideoPrompt(config, imagePrompt, scriptText, styleHint, customPrompt || "");
  });
  handleAI("ai:regenerateSingleOption", async (_, {
    keyword,
    topVideos,
    bottomVideos,
    optionLabel,
    customPrompt,
    currentOption,
    llmOverride
  }) => {
    const config = getLlmConfig(llmOverride || null);
    if (!config) return {
      success: false,
      error: "로그인이 필요합니다."
    };
    return await regenerateSingleOption(config, keyword, topVideos, bottomVideos, optionLabel, customPrompt, currentOption);
  });
  handleAI("ai:generateImagePrompt", async (_, {
    keyword,
    thumbnailText,
    title,
    style
  }) => {
    const config = getLlmConfig("llm-default");
    if (!config) return {
      success: false,
      error: "로그인이 필요합니다."
    };
    return await generateImagePrompt(config, keyword, thumbnailText, title, style);
  });
  handleAI("ai:addLineBreaks", async (_, {
    segments,
    language
  }) => {
    const config = getLlmConfig("llm-default");
    if (!config) return {
      success: false,
      error: "로그인이 필요합니다."
    };
    return await addLineBreaksToScripts(config, segments, language);
  });
  handleAI("ai:planFromVideo", async (_, {
    title,
    description,
    transcript
  }) => {
    const config = getLlmConfig("llm-default");
    if (!config) return {
      success: false,
      error: "로그인이 필요합니다."
    };
    return await planFromVideo(config, title, description, transcript);
  });
  handleAI("ai:analyzeReference", async (_, {
    title,
    transcript
  }) => {
    const config = getLlmConfig("llm-default");
    if (!config) return {
      success: false,
      error: "로그인이 필요합니다."
    };
    return await analyzeReference(config, title, transcript);
  });
  handleAI("ai:extractKeyword", async (_, {
    title,
    channelTitle,
    transcript
  }) => {
    const config = getLlmConfig("llm-default");
    if (!config) return {
      success: false,
      error: "로그인이 필요합니다."
    };
    return await extractKeywordFromReference(config, title, channelTitle, transcript);
  });
}
let currentImageController = null;

function setCurrentImageController(ctrl) {
  currentImageController = ctrl;
}

function cancelImageGeneration() {
  if (currentImageController) {
    currentImageController.abort();
    currentImageController = null;
    console.log("[Image] 생성 중단됨");
    return true;
  }
  return false;
}
async function createThumbnail(imageBuffer, thumbPath) {
  try {
    await sharp(imageBuffer).resize(320, 180, {
      fit: "cover"
    }).jpeg({
      quality: 80
    }).toFile(thumbPath);
    return true;
  } catch (error) {
    console.error("[createThumbnail] 에러:", error.message);
    return false;
  }
}
async function compressForUpload(imageBuffer, maxBytes = 2 * 1024 * 1024) {
  if (imageBuffer.length <= maxBytes) {
    return {
      buffer: imageBuffer,
      ext: "png"
    };
  }
  for (const quality of [90, 80, 70, 60]) {
    const jpegBuffer = await sharp(imageBuffer).jpeg({
      quality,
      mozjpeg: true
    }).toBuffer();
    console.log(`[compressForUpload] JPEG q${quality}: ${(jpegBuffer.length / 1024 / 1024).toFixed(2)}MB`);
    if (jpegBuffer.length <= maxBytes) {
      return {
        buffer: jpegBuffer,
        ext: "jpg"
      };
    }
  }
  const resized = await sharp(imageBuffer).resize(1920, 1080, {
    fit: "inside"
  }).jpeg({
    quality: 70,
    mozjpeg: true
  }).toBuffer();
  console.log(`[compressForUpload] 리사이즈 후: ${(resized.length / 1024 / 1024).toFixed(2)}MB`);
  return {
    buffer: resized,
    ext: "jpg"
  };
}
async function loadStylePreviewImage(style) {
  const appPath = app.getAppPath();
  const stylePreviewDir = app.isPackaged ? join(process.resourcesPath, "app.asar", "src", "renderer", "src", "assets", "style-previews") : join(appPath, "src", "renderer", "src", "assets", "style-previews");
  const extensions = ["png", "jpg", "jpeg"];
  for (const ext of extensions) {
    const filename = `${style}.${ext}`;
    const filePath = join(stylePreviewDir, filename);
    try {
      const buffer = await readFile(filePath);
      console.log("[loadStylePreviewImage] 로드 성공 - 스타일:", style, ", 파일:", filename, ", 크기:", buffer.length, "bytes");
      return buffer.toString("base64");
    } catch {}
  }
  console.warn(`[loadStylePreviewImage] 스타일 프리뷰 이미지 로드 실패: ${style} (png/jpg/jpeg 모두 없음)`);
  return null;
}

function buildThumbnailPrompt(thumbnailText, title, style, imagePromptScene = "", imagePromptStyle = "") {
  return THUMBNAIL_IMAGE_PROMPT(thumbnailText, title, style, true, imagePromptScene, imagePromptStyle);
}

function buildScenePrompt(sceneDescription, style, thumbnailStyle = null, allowText = false) {
  if (style === "thumbnail" || thumbnailStyle === "thumbnail") {
    return SCENE_IMAGE_PROMPT_NO_TEXT(sceneDescription, thumbnailStyle || "realistic");
  }
  return SCENE_IMAGE_PROMPT(sceneDescription, style, allowText);
}
const getOldBase = () => join(app.getPath("documents"), "ai-pd-source");
const getNewBase = () => join(app.getPath("documents"), "ai-pd-projects");

function getUserBase() {
  const folder = getUserFolder();
  return folder ? join(getNewBase(), String(folder)) : getNewBase();
}
async function getProjectDir(projectId, subFolder) {
  const dir = projectId ? join(getUserBase(), projectId, subFolder) : join(getOldBase(), subFolder);
  await mkdir(dir, {
    recursive: true
  });
  return dir;
}
async function getRenderOutputDir(projectId) {
  if (projectId) {
    const dir2 = join(getUserBase(), projectId, "final_video");
    await mkdir(dir2, {
      recursive: true
    });
    return dir2;
  }
  const dir = join(app.getPath("desktop"), "AI-PD");
  await mkdir(dir, {
    recursive: true
  });
  return dir;
}
const projectPaths = /* @__PURE__ */ Object.freeze( /* @__PURE__ */ Object.defineProperty({
  __proto__: null,
  getProjectDir,
  getRenderOutputDir,
  getUserBase
}, Symbol.toStringTag, {
  value: "Module"
}));
async function generateImageViaProxy(config, prompt, style, projectId, referenceImages = null) {
  const controller = new AbortController();
  setCurrentImageController(controller);
  try {
    const isPortrait = config.isPortrait || prompt.includes("[캐릭터 참조 시트") || prompt.includes("portrait 9:16");
    const isGeminiModel = config.modelKey?.startsWith("gemini");
    const finalPrompt = isPortrait ? prompt : config.noNegativePrompt || isGeminiModel ? GEMINI_IMAGE_GENERATION_PROMPT(prompt, style) : FLUX_IMAGE_PROMPT(prompt, style);
    let refDataUris = null;
    const REF_SIZE = 768;
    if (Array.isArray(referenceImages) && referenceImages.length > 0) {
      if (config.modelKey === "r-sd3" && referenceImages.length > 1) {
        try {
          const buffers = await Promise.all(referenceImages.map(async ({
            base64: base642
          }) => {
            const raw = base642.includes("base64,") ? base642.split("base64,")[1] : base642;
            return sharp(Buffer.from(raw, "base64")).resize(REF_SIZE, REF_SIZE, {
              fit: "cover"
            }).toBuffer();
          }));
          const combined = await sharp({
            create: {
              width: REF_SIZE * buffers.length,
              height: REF_SIZE,
              channels: 3,
              background: {
                r: 240,
                g: 240,
                b: 240
              }
            }
          }).composite(buffers.map((buf, i) => ({
            input: buf,
            left: REF_SIZE * i,
            top: 0
          }))).jpeg({
            quality: 80
          }).toBuffer();
          refDataUris = [`data:image/jpeg;base64,${combined.toString("base64")}`];
          console.log(`[generateImageViaProxy] SD3: ${referenceImages.length}장 → 1장 합성 (${REF_SIZE * buffers.length}x${REF_SIZE})`);
        } catch (mergeErr) {
          console.warn("[generateImageViaProxy] SD3 이미지 합성 실패, 첫 번째만 사용:", mergeErr.message);
          const raw = referenceImages[0].base64.includes("base64,") ? referenceImages[0].base64.split("base64,")[1] : referenceImages[0].base64;
          const compressed = await sharp(Buffer.from(raw, "base64")).resize(REF_SIZE, REF_SIZE, {
            fit: "inside"
          }).jpeg({
            quality: 80
          }).toBuffer();
          refDataUris = [`data:image/jpeg;base64,${compressed.toString("base64")}`];
        }
      } else {
        refDataUris = await Promise.all(referenceImages.map(async ({
          base64: base642
        }) => {
          try {
            const raw = base642.includes("base64,") ? base642.split("base64,")[1] : base642;
            const compressed = await sharp(Buffer.from(raw, "base64")).resize(REF_SIZE, REF_SIZE, {
              fit: "inside",
              withoutEnlargement: true
            }).jpeg({
              quality: 80
            }).toBuffer();
            return `data:image/jpeg;base64,${compressed.toString("base64")}`;
          } catch {
            return base642.startsWith("data:") ? base642 : `data:image/png;base64,${base642}`;
          }
        }));
      }
      console.log(`[generateImageViaProxy] 레퍼런스 이미지 ${refDataUris.length}장 전달 (${REF_SIZE}px)`);
    }
    const result = await proxyImageGenerate(config.userId, config.modelKey, finalPrompt, {
      negative_prompt: config.noNegativePrompt ? void 0 : "deformed hands, extra fingers, missing fingers",
      width: config.width || 1280,
      height: config.height || 720,
      feature: "이미지 생성",
      ...isGeminiModel && {
        image_size: "1K"
      },
      ...refDataUris && {
        reference_images: refDataUris
      }
    }, controller.signal);
    if (!result.success) return result;
    const imageUrl = result.result?.imageUrl;
    const imageData = result.result?.imageData;
    if (!imageUrl && !imageData) {
      return {
        success: false,
        error: "이미지 생성 결과 없음"
      };
    }
    let buffer;
    if (imageUrl) {
      const res = await fetch(imageUrl);
      if (!res.ok) return {
        success: false,
        error: `이미지 다운로드 실패: ${res.status}`
      };
      buffer = Buffer.from(await res.arrayBuffer());
    } else if (imageData) {
      if (imageData.startsWith("http")) {
        const res = await fetch(imageData);
        if (!res.ok) return {
          success: false,
          error: `이미지 다운로드 실패: ${res.status}`
        };
        buffer = Buffer.from(await res.arrayBuffer());
      } else {
        const pure = imageData.includes("base64,") ? imageData.split("base64,")[1] : imageData;
        buffer = Buffer.from(pure, "base64");
      }
    }
    if (!config.isPortrait) {
      const meta = await sharp(buffer).metadata();
      const targetRatio = 16 / 9;
      const currentRatio = meta.width / meta.height;
      if (Math.abs(currentRatio - targetRatio) > 0.05) {
        let cropW, cropH, left, top;
        if (currentRatio > targetRatio) {
          cropH = meta.height;
          cropW = Math.round(meta.height * targetRatio);
          left = Math.round((meta.width - cropW) / 2);
          top = 0;
        } else {
          cropW = meta.width;
          cropH = Math.round(meta.width / targetRatio);
          left = 0;
          top = Math.round((meta.height - cropH) / 2);
        }
        buffer = await sharp(buffer).extract({
          left,
          top,
          width: cropW,
          height: cropH
        }).toBuffer();
      }
    }
    const dir = await getProjectDir(projectId, "images");
    const uniqId = `${Date.now()}_${Math.random().toString(36).slice(2, 8)}`;
    const filename = `proxy_${uniqId}.webp`;
    const filePath = join(dir, filename);
    await writeFile(filePath, buffer);
    const thumbFilename = `proxy_${uniqId}_sm.jpg`;
    const thumbPath = join(dir, thumbFilename);
    await sharp(buffer).resize(380, null, {
      fit: "inside"
    }).jpeg({
      quality: 80
    }).toFile(thumbPath);
    const base64 = buffer.toString("base64");
    return {
      success: true,
      filePath,
      thumbPath,
      base64,
      credits: result.credits
    };
  } catch (err) {
    console.error("[generateImageViaProxy] 오류:", err.message);
    if (err.name === "AbortError") {
      return {
        success: false,
        error: "사용자가 중단했습니다.",
        cancelled: true
      };
    }
    return {
      success: false,
      error: err.message
    };
  } finally {
    setCurrentImageController(null);
  }
}
async function generateQuadImageViaProxy(config, prompts, style, projectId, allowText = false, referenceImages = null) {
  const controller = new AbortController();
  setCurrentImageController(controller);
  try {
    const quadPrompt = QUAD_GRID_PROMPT(prompts, style, allowText);
    console.log(`[generateQuadImageViaProxy] ${prompts.length}개 씬 그리드 생성 요청, 레퍼런스: ${referenceImages?.length || 0}장`);
    let refDataUris = null;
    if (Array.isArray(referenceImages) && referenceImages.length > 0) {
      refDataUris = await Promise.all(referenceImages.map(async ({
        base64
      }) => {
        try {
          const raw = base64.includes("base64,") ? base64.split("base64,")[1] : base64;
          const compressed = await sharp(Buffer.from(raw, "base64")).resize(512, 512, {
            fit: "inside",
            withoutEnlargement: true
          }).jpeg({
            quality: 80
          }).toBuffer();
          return `data:image/jpeg;base64,${compressed.toString("base64")}`;
        } catch {
          return base64.startsWith("data:") ? base64 : `data:image/png;base64,${base64}`;
        }
      }));
      console.log(`[generateQuadImageViaProxy] 레퍼런스 이미지 ${refDataUris.length}장 전달`);
    }
    const result = await proxyImageGenerate(config.userId, config.modelKey, quadPrompt, {
      feature: `이미지 생성 4등분 - ${prompts.length}개 생성 요청`,
      mode: "grid",
      image_size: "4K",
      credit_multiplier: prompts.length,
      ...refDataUris && {
        reference_images: refDataUris
      }
    }, controller.signal);
    if (!result.success) return result;
    const imageData = result.result?.imageData;
    const imageUrl = result.result?.imageUrl;
    if (!imageData && !imageUrl) {
      return {
        success: false,
        error: "그리드 이미지 생성 결과 없음"
      };
    }
    let buffer;
    if (imageUrl) {
      const res = await fetch(imageUrl);
      if (!res.ok) return {
        success: false,
        error: `이미지 다운로드 실패: ${res.status}`
      };
      buffer = Buffer.from(await res.arrayBuffer());
    } else {
      const pure = imageData.includes("base64,") ? imageData.split("base64,")[1] : imageData;
      buffer = Buffer.from(pure, "base64");
    }
    const meta = await sharp(buffer).metadata();
    console.log(`[generateQuadImageViaProxy] 원본 크기: ${meta.width}x${meta.height}`);
    const mx = Math.round(meta.width * 0.02);
    const my = Math.round(meta.height * 0.02);
    const halfW = Math.floor(meta.width / 2);
    const halfH = Math.floor(meta.height / 2);
    const quadrants = [{
        left: 0,
        top: 0,
        width: halfW - mx,
        height: halfH - my
      },
      // 좌상
      {
        left: halfW + mx,
        top: 0,
        width: halfW - mx,
        height: halfH - my
      },
      // 우상
      {
        left: 0,
        top: halfH + my,
        width: halfW - mx,
        height: halfH - my
      },
      // 좌하
      {
        left: halfW + mx,
        top: halfH + my,
        width: halfW - mx,
        height: halfH - my
      }
      // 우하
    ];
    const dir = await getProjectDir(projectId, "images");
    const images = [];
    const chargedCount = result.chargedCount || prompts.length;
    const actualCount = Math.min(chargedCount, prompts.length, 4);
    for (let i = 0; i < actualCount; i++) {
      const q = quadrants[i];
      let cropped = await sharp(buffer).extract(q).toBuffer();
      const cropMeta = await sharp(cropped).metadata();
      const ratio = cropMeta.width / cropMeta.height;
      const target = 16 / 9;
      if (Math.abs(ratio - target) > 0.05) {
        const targetH = Math.round(cropMeta.width * 9 / 16);
        if (targetH <= cropMeta.height) {
          const topOffset = Math.round((cropMeta.height - targetH) / 2);
          cropped = await sharp(cropped).extract({
            left: 0,
            top: topOffset,
            width: cropMeta.width,
            height: targetH
          }).toBuffer();
        }
      }
      const {
        buffer: saveBuffer,
        ext
      } = await compressForUpload(cropped);
      const ts = `${Date.now()}_${i}_${Math.random().toString(36).slice(2, 6)}`;
      const filename = `quad_${ts}.${ext}`;
      const filePath = join(dir, filename);
      await writeFile(filePath, saveBuffer);
      const thumbFilename = `quad_${ts}_sm.jpg`;
      const thumbPath = join(dir, thumbFilename);
      await createThumbnail(saveBuffer, thumbPath);
      images.push({
        filePath,
        thumbPath,
        base64: saveBuffer.toString("base64")
      });
    }
    const shortfall = prompts.length - actualCount;
    console.log(`[generateQuadImageViaProxy] ${images.length}개 크롭 완료 (요청=${prompts.length}, 과금=${chargedCount}, 부족=${shortfall})`);
    return {
      success: true,
      images,
      credits: result.credits,
      // [2026-04-05] 크레딧 부족으로 일부만 생성된 경우
      shortfall
    };
  } catch (err) {
    console.error("[generateQuadImageViaProxy] 오류:", err.message);
    if (err.name === "AbortError") {
      return {
        success: false,
        error: "사용자가 중단했습니다.",
        cancelled: true
      };
    }
    return {
      success: false,
      error: err.message
    };
  } finally {
    setCurrentImageController(null);
  }
}
async function generateImage(config, prompt, style, referenceImages = null, styleReferenceImage = null, projectId = null, allowText = false) {
  if (config.provider === "proxy") {
    return generateImageViaProxy(config, prompt, style, projectId, referenceImages);
  }
  return {
    success: false,
    error: "지원하지 않는 이미지 생성 제공자입니다."
  };
}
const providers = /* @__PURE__ */ Object.freeze( /* @__PURE__ */ Object.defineProperty({
  __proto__: null,
  generateImage,
  generateQuadImageViaProxy
}, Symbol.toStringTag, {
  value: "Module"
}));
async function blurStyleReference(base64Image) {
  try {
    const buffer = Buffer.from(base64Image, "base64");
    const meta = await sharp(buffer).metadata();
    const cropX = Math.round(meta.width * 0.1);
    const cropY = Math.round(meta.height * 0.1);
    const cropW = meta.width - cropX * 2;
    const cropH = meta.height - cropY * 2;
    const blurred = await sharp(buffer).extract({
      left: cropX,
      top: cropY,
      width: cropW,
      height: cropH
    }).resize(256, 144, {
      fit: "cover"
    }).blur(3).jpeg({
      quality: 70
    }).toBuffer();
    console.log("[blurStyleReference] 크롭+블러 완료:", buffer.length, "→", blurred.length, "bytes");
    return blurred.toString("base64");
  } catch (err) {
    console.error("[blurStyleReference] 실패:", err.message);
    return base64Image;
  }
}
const styleAnalysisCache = /* @__PURE__ */ new Map();
async function analyzeCustomImageStyle(userId, base64Image) {
  const cacheKey = base64Image.substring(0, 100);
  if (styleAnalysisCache.has(cacheKey)) {
    console.log("[analyzeCustomImageStyle] 캐시 히트");
    return styleAnalysisCache.get(cacheKey);
  }
  try {
    const prompt = "Analyze this image's visual style in detail for image generation reference. Describe: art medium (photo/illustration/3D/anime/etc), color palette, lighting style, texture, mood, rendering technique. Output ONLY a concise English description (2-3 sentences) usable as a style prompt. Do NOT describe the content/subject of the image.";
    const result = await proxyTextWithImage(
      userId,
      "llm-default",
      prompt,
      base64Image,
      "image/png", {
        feature: "이미지 스타일 분석"
      }
    );
    const text = result.success ? (result.text || "").trim() : "";
    if (text) {
      styleAnalysisCache.set(cacheKey, text);
      console.log("[analyzeCustomImageStyle] 분석 완료:", text.slice(0, 100));
    }
    return text;
  } catch (err) {
    console.error("[analyzeCustomImageStyle] 분석 실패:", err.message);
    return "";
  }
}

function convertToStickmanDescription(description) {
  return description.replace(
    /(\[인물[^\]]*\])\s*(.+)/g,
    (match, tag, content) => {
      const parts = content.split(/,\s*/);
      const lastPart = parts[parts.length - 1];
      const nameMatch = lastPart.match(/의\s+([가-힣a-zA-Z]{1,10})([이가은는를도])\s+(.+)$/);
      if (nameMatch) {
        const name = nameMatch[1];
        if (name === "스틱맨") return match;
        const particle = nameMatch[2];
        const action = nameMatch[3];
        return `${tag} 스틱맨(${name})${particle} ${action}`;
      }
      const directMatch = lastPart.match(/^([가-힣a-zA-Z]{1,10})([이가은는를도])\s+(.+)$/);
      if (directMatch) {
        const name = directMatch[1];
        if (name === "스틱맨") return match;
        const particle = directMatch[2];
        const action = directMatch[3];
        return `${tag} 스틱맨(${name})${particle} ${action}`;
      }
      return match;
    }
  );
}
const translationCache = /* @__PURE__ */ new Map();
async function translatePromptForNonGemini(config, prompt) {
  if (!config) return prompt;
  if (!/[가-힣]/.test(prompt)) return prompt;
  if (translationCache.has(prompt)) {
    console.log("[translatePromptForNonGemini] 캐시 히트");
    return translationCache.get(prompt);
  }
  try {
    const systemPrompt = "You are a translator. Translate the following image generation prompt to English. Output ONLY the translated prompt, nothing else. Keep all style instructions, aspect ratio rules, and formatting markers (like [★...], [...]) intact. Translate Korean text to English while preserving the prompt structure. IMPORTANT: Translate ALL proper nouns (person names, place names, organization names) literally and accurately. Never omit, censor, or alter any names. For example: 김정일 → Kim Jong-il, 김일성 → Kim Il-sung, 김정은 → Kim Jong-un.";
    const userId = typeof config === "object" ? config.userId : null;
    if (!userId) return prompt;
    const result = await callAI({
        provider: "proxy",
        proxyUrl: `${SAAS_API_BASE$1}/proxy/text`,
        userId,
        modelKey: "llm-default"
      },
      systemPrompt,
      prompt, {
        feature: "이미지 프롬프트 번역"
      }
    );
    const text = result.success ? (result.content || result.text || "").trim() : "";
    if (text) {
      translationCache.set(prompt, text);
      if (translationCache.size > 100) {
        const firstKey = translationCache.keys().next().value;
        translationCache.delete(firstKey);
      }
      console.log("[translatePromptForNonGemini] 번역 성공, 길이:", text.length);
      return text;
    }
  } catch (err) {
    console.warn("[translatePromptForNonGemini] 번역 실패, 원본 사용:", err.message);
  }
  return prompt;
}

function registerImageHandlers(store2, mainWindow2) {
  function notifyCredits(credits) {
    if (credits) mainWindow2?.webContents?.send("credits-updated", credits);
  }
  async function generateImageAndNotify(...args) {
    const result = await generateImage(...args);
    if (result?.credits) notifyCredits(result.credits);
    return result;
  }

  function getSaasUserId() {
    return store2.get("saas_user_id");
  }

  function getImageProxyConfig(imageModelId) {
    const userId = getSaasUserId();
    if (!userId) return null;
    return resolveSaasProxyConfig("image", imageModelId, userId);
  }

  function getTranslateConfig() {
    const userId = getSaasUserId();
    if (!userId) return null;
    return {
      provider: "proxy",
      userId
    };
  }
  ipcMain.handle("image:cancelGenerate", async () => {
    return {
      success: cancelImageGeneration()
    };
  });
  ipcMain.handle("image:analyzeCustomThumbnail", async (_, {
    imageBase64
  }) => {
    const userId = getSaasUserId();
    if (!userId) return {
      success: false,
      error: "로그인이 필요합니다."
    };
    const mimeType = imageBase64.startsWith("data:image/") ? imageBase64.split(";")[0].replace("data:", "") : "image/jpeg";
    const pureBase64 = imageBase64.includes("base64,") ? imageBase64.split("base64,")[1] : imageBase64;
    console.log("[image:analyzeCustomThumbnail] 분석 시작, mimeType:", mimeType);
    const prompt = `${ANALYZE_CUSTOM_THUMBNAIL_SYSTEM}

${ANALYZE_CUSTOM_THUMBNAIL_USER}`;
    const result = await proxyTextWithImage(
      userId,
      "llm-default",
      prompt,
      pureBase64,
      mimeType, {
        feature: "커스텀 썸네일 분석"
      }
    );
    if (!result.success) return result;
    if (result.credits) notifyCredits(result.credits);
    try {
      const parsed = parseJsonFromAI(result.text);
      console.log("[image:analyzeCustomThumbnail] 분석 완료:", JSON.stringify(parsed).slice(0, 100));
      return {
        success: true,
        analysis: parsed
      };
    } catch {
      console.warn("[image:analyzeCustomThumbnail] JSON 파싱 실패, 원문:", result.text?.slice(0, 100));
      return {
        success: true,
        analysis: {
          imagePromptSummary: (result.text || "").slice(0, 300)
        }
      };
    }
  });
  ipcMain.handle("image:generateThumbnail", async (_, {
    projectId,
    thumbnailText,
    title,
    style,
    customPrompt,
    imagePromptScene,
    imagePromptStyle,
    customReference,
    imageModelId
  }) => {
    const translateConfig = getTranslateConfig();
    let prompt = buildThumbnailPrompt(thumbnailText, title, style, imagePromptScene || "", imagePromptStyle || "");
    if (style === "custom" && thumbnailText?.trim()) {
      prompt += "\n\n[텍스트/자막 스타일 - 필수]: 첨부된 참조 이미지에 있는 텍스트의 폰트, 색상, 크기, 배치, 테두리 등 자막 스타일을 그대로 모방하세요. 참조 이미지의 텍스트 스타일에서 벗어나지 마세요.";
    }
    if (customPrompt) {
      prompt += `

추가 요청사항: ${customPrompt}`;
    }
    let customStyleDescription = "";
    if (style === "custom" && customReference && getSaasUserId()) {
      const pureBase64 = customReference.includes("base64,") ? customReference.split("base64,")[1] : customReference;
      customStyleDescription = await analyzeCustomImageStyle(getSaasUserId(), pureBase64);
    }
    if (imageModelId && !imageModelId.includes("nano-banana")) {
      const config2 = getImageProxyConfig(imageModelId);
      if (!config2) return {
        success: false,
        error: "이미지 생성 설정을 찾을 수 없습니다."
      };
      if (config2.success === false) return config2;
      if (customStyleDescription) {
        prompt += `

[Image Style Reference]: ${customStyleDescription}`;
      }
      prompt = await translatePromptForNonGemini(translateConfig, prompt);
      console.log("[image:generateThumbnail] 비-Gemini 모델 사용:", imageModelId, ", provider:", config2.provider, "(영어 번역)");
      return await generateImageAndNotify(config2, prompt, style, null, null, projectId);
    }
    const geminiModelForProxy = imageModelId || "nano-banana-pro";
    const config = getImageProxyConfig(geminiModelForProxy);
    if (!config) return {
      success: false,
      error: "로그인이 필요합니다."
    };
    if (config.success === false) return config;
    let styleRefImages = null;
    if (style === "custom" && customReference) {
      const pureBase64 = customReference.includes("base64,") ? customReference.split("base64,")[1] : customReference;
      const {
        default: sharp2
      } = await import("sharp");
      const resized = await sharp2(Buffer.from(pureBase64, "base64")).resize(500, 500, {
        fit: "inside",
        withoutEnlargement: true
      }).jpeg({
        quality: 80
      }).toBuffer();
      styleRefImages = [{
        base64: `data:image/jpeg;base64,${resized.toString("base64")}`
      }];
      if (customStyleDescription) {
        prompt += `

[참조 이미지 스타일 — 색감과 화풍만 참고]: ${customStyleDescription}`;
      }
    }
    console.log("[image:generateThumbnail] Gemini 모델 프록시 경유:", geminiModelForProxy, ", style:", style, ", 참조이미지:", !!styleRefImages, ", 프롬프트 길이:", prompt.length, "자");
    return await generateImageAndNotify(config, prompt, style, styleRefImages, null, projectId);
  });
  ipcMain.handle("image:readAsBase64", async (_, {
    filePath
  }) => {
    try {
      const {
        validatePath: validatePath2
      } = await Promise.resolve().then(() => pathValidator);
      const check = validatePath2(filePath);
      if (!check.valid) {
        console.warn("[보안] image:readAsBase64 경로 차단:", check.error);
        return {
          base64: null
        };
      }
      const {
        readFile: readFile2
      } = await import("fs/promises");
      const buffer = await readFile2(check.resolved);
      return {
        base64: buffer.toString("base64")
      };
    } catch (error) {
      console.error("[image:readAsBase64] 파일 읽기 실패:", filePath, error.message);
      return {
        base64: null
      };
    }
  });
  ipcMain.handle("image:generateScene", async (_, {
    projectId,
    sceneDescription,
    style,
    thumbnailStyle,
    referenceImages,
    customReferenceImage,
    overrideModel
  }) => {
    const translateConfig = getTranslateConfig();
    const apiSelections = store2.get("apiSelections", {});
    const imageModelId = overrideModel || apiSelections.image;
    if (!imageModelId) {
      return {
        success: false,
        error: "이미지 모델이 지정되지 않았습니다. 상단에서 모델을 선택해주세요."
      };
    }
    const imageModelConfig = getModelConfig("image", imageModelId);
    const allowText = !!imageModelConfig?.textCapable;
    console.log("[image:generateScene] overrideModel:", overrideModel, ", 최종 imageModelId:", imageModelId, ", allowText:", allowText);
    const config = getImageProxyConfig(imageModelId);
    console.log("[image:generateScene] config:", config ? {
      provider: config.provider,
      model: config.model
    } : "null");
    if (!config) return {
      success: false,
      error: "이미지 생성 설정을 찾을 수 없습니다."
    };
    if (config.success === false) return config;
    let processedDescription = sceneDescription;
    if (style === "stickman") {
      processedDescription = convertToStickmanDescription(sceneDescription);
      console.log("[image:generateScene] 스틱맨 변환 적용");
    }
    const isGeminiProxy = config.modelKey?.includes("nano-banana");
    const isFluxLike = config.provider !== "gemini" && config.provider !== "imagen" && !isGeminiProxy;
    let prompt = isFluxLike ? processedDescription : buildScenePrompt(processedDescription, style, thumbnailStyle, allowText);
    if (customReferenceImage && config.provider !== "gemini" && getSaasUserId()) {
      const pureBase64ForAnalysis = customReferenceImage.includes("base64,") ? customReferenceImage.split("base64,")[1] : customReferenceImage;
      const styleDesc = await analyzeCustomImageStyle(getSaasUserId(), pureBase64ForAnalysis);
      if (styleDesc) {
        prompt = isFluxLike ? `${prompt}. Image style: ${styleDesc}` : `[Image Style Reference]: ${styleDesc}

${prompt}`;
        console.log("[image:generateScene] 커스텀 스타일 텍스트 분석 추가 (비-Gemini)");
      }
    }
    if (isFluxLike) {
      prompt = await translatePromptForNonGemini(translateConfig, prompt);
    }
    let styleReferenceImage;
    if (customReferenceImage && style === "custom") {
      const pureBase64 = customReferenceImage.includes("base64,") ? customReferenceImage.split("base64,")[1] : customReferenceImage;
      styleReferenceImage = await blurStyleReference(pureBase64);
      if (config.provider === "gemini" && getSaasUserId()) {
        const styleDesc = await analyzeCustomImageStyle(getSaasUserId(), pureBase64);
        if (styleDesc) {
          prompt = `[참조 이미지 스타일 — 색감과 화풍만 참고]: ${styleDesc}

${prompt}`;
        }
      }
      console.log("[image:generateScene] 커스텀: 블러 이미지 + 스타일 텍스트 사용 (복제 방지)");
    } else if (customReferenceImage) {
      styleReferenceImage = customReferenceImage.includes("base64,") ? customReferenceImage.split("base64,")[1] : customReferenceImage;
      console.log("[image:generateScene] 스타일 참조 이미지 사용, style:", style, ", 이미지 길이:", styleReferenceImage?.length);
    } else {
      styleReferenceImage = await loadStylePreviewImage(style);
      console.log("[image:generateScene] 내장 스타일 프리뷰 사용, style:", style, ", 이미지 로드:", styleReferenceImage ? "성공" : "실패");
    }
    let finalReferenceImages = referenceImages || null;
    if (customReferenceImage && config.provider === "proxy") {
      const pureBase64 = customReferenceImage.includes("base64,") ? customReferenceImage.split("base64,")[1] : customReferenceImage;
      const customRef = {
        name: "style_reference",
        base64: pureBase64
      };
      finalReferenceImages = finalReferenceImages ? [...finalReferenceImages, customRef] : [customRef];
      console.log("[image:generateScene] customReferenceImage를 referenceImages에 추가");
    }
    console.log("[image:generateScene] generateImage 호출 - style:", style, ", styleReferenceImage 있음:", !!styleReferenceImage, ", referenceImages(캐릭터) 수:", finalReferenceImages?.length || 0);
    return await generateImageAndNotify(config, prompt, style, finalReferenceImages, styleReferenceImage, projectId, allowText);
  });
  ipcMain.handle("image:generateQuadScene", async (_, {
    projectId,
    scenePrompts,
    style,
    overrideModel,
    referenceImages
  }) => {
    const {
      generateQuadImageViaProxy: generateQuadImageViaProxy2
    } = await Promise.resolve().then(() => providers);
    const apiSelections = store2.get("apiSelections", {});
    const imageModelId = overrideModel || apiSelections.image;
    if (!imageModelId) {
      return {
        success: false,
        error: "이미지 모델이 지정되지 않았습니다."
      };
    }
    const allowText = imageModelId === "nano-banana-pro" || imageModelId === "gemini-nano-banana-pro" || imageModelId === "nano-banana-pro-4k";
    console.log("[image:generateQuadScene] modelId:", imageModelId, ", scenes:", scenePrompts?.length, ", refs:", referenceImages?.length || 0);
    const config = getImageProxyConfig(imageModelId);
    if (!config) return {
      success: false,
      error: "이미지 생성 설정을 찾을 수 없습니다."
    };
    const result = await generateQuadImageViaProxy2(config, scenePrompts, style, projectId, allowText, referenceImages);
    if (result?.credits) notifyCredits(result.credits);
    return result;
  });
  ipcMain.handle("image:generateCharacterSheet", async (_, {
    projectId,
    name,
    description,
    style,
    customReferenceImage,
    imageModelId: passedModelId
  }) => {
    const translateConfig = getTranslateConfig();
    const apiSelections = store2.get("apiSelections", {});
    const {
      IMAGE_STYLE_PROMPTS: IMAGE_STYLE_PROMPTS2
    } = await Promise.resolve().then(() => _32_image);
    const imageModelId = passedModelId || apiSelections.image;
    if (!imageModelId) {
      return {
        success: false,
        error: "이미지 모델이 지정되지 않았습니다. 설정에서 이미지 AI를 선택해주세요."
      };
    }
    const config = getImageProxyConfig(imageModelId);
    if (!config) return {
      success: false,
      error: "이미지 생성 설정을 찾을 수 없습니다. 설정에서 이미지 AI를 선택해주세요."
    };
    if (config.success === false) return config;
    const stylePrompt = IMAGE_STYLE_PROMPTS2[style] || IMAGE_STYLE_PROMPTS2.realistic;
    const prompt = `[캐릭터 참조 시트 생성]
캐릭터 이름: ${name || "캐릭터"}
외모 설명: ${description}

지시사항:
- 이 캐릭터의 전신(머리부터 발끝까지)을 정면에서 본 모습을 그리세요.
- 자세: 자연스럽게 서 있는 정면 포즈, 양팔을 가볍게 내린 상태.
- 배경: 깨끗한 단색 배경 (연한 회색 또는 흰색). 복잡한 배경 금지.
- 인물 1명만. 다른 인물, 동물, 소품 금지.
- 얼굴 표정: 자연스럽고 중립적.
- 위 외모 설명에 있는 복장, 헤어스타일, 체형을 정확히 따르세요.
- 이미지에 텍스트, 글자, 이름표 금지. 순수한 시각적 이미지만.

[스타일]: ${stylePrompt}

[화면 비율]: 9:16 세로형 (portrait). 인물이 화면의 80%를 차지하도록.`;
    let styleReferenceImage = null;
    if (style === "custom") {
      styleReferenceImage = customReferenceImage || null;
    } else {
      const rawStyleImage = await loadStylePreviewImage(style);
      if (rawStyleImage) {
        try {
          const sharp2 = (await import("sharp")).default;
          const buf = Buffer.from(rawStyleImage, "base64");
          const meta = await sharp2(buf).metadata();
          if (meta.width > meta.height) {
            const targetH = Math.round(meta.width * 16 / 9);
            const padded = await sharp2(buf).resize(meta.width, targetH, {
              fit: "contain",
              background: {
                r: 240,
                g: 240,
                b: 240
              }
            }).png().toBuffer();
            styleReferenceImage = padded.toString("base64");
          } else {
            styleReferenceImage = rawStyleImage;
          }
        } catch (e) {
          console.warn("[image:generateCharacterSheet] 참조 이미지 세로 변환 실패, 원본 사용:", e.message);
          styleReferenceImage = rawStyleImage;
        }
      }
    }
    try {
      const isGeminiViaProxy = imageModelId.includes("nano-banana");
      const translatedPrompt = isGeminiViaProxy ? prompt : await translatePromptForNonGemini(translateConfig, prompt);
      const isGptImage = imageModelId === "r-gpt-image";
      const portraitConfig = {
        ...config,
        width: isGptImage ? 1024 : 768,
        height: isGptImage ? 1536 : 1152,
        isPortrait: true
      };
      let charRefImages = null;
      if (customReferenceImage && config.provider === "proxy") {
        const pureBase64 = customReferenceImage.includes("base64,") ? customReferenceImage.split("base64,")[1] : customReferenceImage;
        charRefImages = [{
          name: "style_reference",
          base64: pureBase64
        }];
        console.log("[image:generateCharacterSheet] customReferenceImage를 referenceImages로 전달");
      }
      const result = await generateImageAndNotify(portraitConfig, translatedPrompt, style, charRefImages, styleReferenceImage, projectId, false);
      if (!result.success) throw new Error(result.error);
      let thumbPath = null;
      if (result.filePath) {
        try {
          const sharp2 = (await import("sharp")).default;
          const {
            join: join2,
            dirname: dirname2,
            basename: basename2,
            extname: extname2
          } = await import("path");
          const dir = dirname2(result.filePath);
          const base = basename2(result.filePath, extname2(result.filePath));
          thumbPath = join2(dir, `${base}_thumb.png`);
          const {
            readFile: rf
          } = await import("fs/promises");
          const buf = await rf(result.filePath);
          await sharp2(buf).resize(380, null, {
            fit: "inside"
          }).png().toFile(thumbPath);
        } catch (e) {
          console.warn("[image:generateCharacterSheet] 썸네일 실패:", e.message);
        }
      }
      return {
        success: true,
        filePath: result.filePath,
        thumbPath,
        base64: result.base64
      };
    } catch (error) {
      console.error("[image:generateCharacterSheet] 에러:", error);
      const {
        translateError: translateError2,
        IMAGE: IMAGE2
      } = await Promise.resolve().then(() => errorMessages);
      return {
        success: false,
        error: "캐릭터 이미지 생성 실패: " + translateError2(error.message)
      };
    }
  });
  ipcMain.handle("image:attachCharacter", async (_, {
    projectId,
    sourcePath
  }) => {
    try {
      const {
        readFile: readFile2,
        writeFile: writeFile2
      } = await import("fs/promises");
      const {
        join: join2,
        extname: extname2
      } = await import("path");
      const sourceBuffer = await readFile2(sourcePath);
      const ext = extname2(sourcePath).toLowerCase() || ".png";
      const projectDir = await getProjectDir(projectId, "characters");
      const ts = Date.now();
      const filename = `char_${ts}${ext}`;
      const thumbFilename = `char_${ts}_thumb.png`;
      const filePath = join2(projectDir, filename);
      const thumbPath = join2(projectDir, thumbFilename);
      await writeFile2(filePath, sourceBuffer);
      try {
        const sharp2 = (await import("sharp")).default;
        await sharp2(sourceBuffer).resize(380, null, {
          fit: "inside"
        }).png().toFile(thumbPath);
      } catch (thumbErr) {
        console.warn("[image:attachCharacter] 썸네일 생성 실패:", thumbErr.message);
      }
      const base64 = sourceBuffer.toString("base64");
      console.log("[image:attachCharacter] 첨부 완료 - filePath:", filePath);
      return {
        success: true,
        filePath,
        thumbPath,
        base64
      };
    } catch (error) {
      console.error("[image:attachCharacter] 에러:", error);
      return {
        success: false,
        error: "이미지 첨부 실패: " + error.message
      };
    }
  });
}
const EFFECT_ROTATION = ["zoom_in", "zoom_out", "pan_left", "pan_right"];
const KEN_BURNS = {
  maxZoom: 1.3,
  // zoom_in/out 최대 배율 (1.0 ↔ 1.3)
  panScale: 1.2,
  // pan 효과 시 고정 줌 배율
  panAmountPercent: 5,
  // pan 이동 거리 (%)
  loopDurationSec: 5
  // 핑퐁 반복 주기 (초) — 이미지 씬이 이 값보다 길면 5초마다 방향 반전
};
const SEGMENT_GAP_SEC = 0.1;
const PUNCTUATION_PAUSE = {
  COMMA_SEC: 0.1,
  // 쉼표 뒤 100ms pause
  PERIOD_SEC: 0.25
  // 마침표(.?!。) 뒤 250ms pause
};

function getEffectForIndex(index) {
  return EFFECT_ROTATION[index % EFFECT_ROTATION.length];
}
const resolvedFfmpegPath$1 = ffmpegPath?.replace("app.asar", "app.asar.unpacked");
ffmpeg.setFfmpegPath(resolvedFfmpegPath$1);

function trimTrailingSilence(pcmBuffer, sampleRate = 24e3) {
  const bytesPerSample = 2;
  const totalSamples = Math.floor(pcmBuffer.length / bytesPerSample);
  const silenceThreshold = 300;
  let lastNonSilent = totalSamples - 1;
  for (let i = totalSamples - 1; i >= 0; i--) {
    const sample = pcmBuffer.readInt16LE(i * bytesPerSample);
    if (Math.abs(sample) > silenceThreshold) {
      lastNonSilent = i;
      break;
    }
  }
  const tailPadding = Math.floor(sampleRate * 0.3);
  const endSample = Math.min(lastNonSilent + tailPadding, totalSamples);
  const trimmedLength = endSample * bytesPerSample;
  const originalDuration = (totalSamples / sampleRate).toFixed(1);
  const trimmedDuration = (endSample / sampleRate).toFixed(1);
  if (trimmedLength < pcmBuffer.length * 0.9) {
    console.log(`[Gemini TTS] 꼬리 무음 제거: ${originalDuration}초 → ${trimmedDuration}초`);
  }
  return pcmBuffer.subarray(0, trimmedLength);
}

function compressInternalSilence(pcmBuffer, sampleRate = 24e3) {
  const bytesPerSample = 2;
  const totalSamples = Math.floor(pcmBuffer.length / bytesPerSample);
  const silenceThreshold = 300;
  const minSilenceSamples = sampleRate * 1;
  const replaceSamples = Math.floor(sampleRate * 0.3);
  const chunks = [];
  let silenceStart = -1;
  let lastChunkEnd = 0;
  for (let i = 0; i < totalSamples; i++) {
    const sample = pcmBuffer.readInt16LE(i * bytesPerSample);
    const isSilent = Math.abs(sample) <= silenceThreshold;
    if (isSilent && silenceStart === -1) {
      silenceStart = i;
    } else if (!isSilent && silenceStart !== -1) {
      const silenceLen = i - silenceStart;
      if (silenceLen >= minSilenceSamples) {
        if (silenceStart > lastChunkEnd) {
          chunks.push(pcmBuffer.subarray(lastChunkEnd * bytesPerSample, silenceStart * bytesPerSample));
        }
        chunks.push(Buffer.alloc(replaceSamples * bytesPerSample, 0));
        lastChunkEnd = i;
      }
      silenceStart = -1;
    }
  }
  if (lastChunkEnd < totalSamples) {
    chunks.push(pcmBuffer.subarray(lastChunkEnd * bytesPerSample));
  }
  const result = Buffer.concat(chunks);
  const originalDuration = (totalSamples / sampleRate).toFixed(1);
  const newDuration = (result.length / bytesPerSample / sampleRate).toFixed(1);
  if (result.length < pcmBuffer.length * 0.9) {
    console.log(`[TTS] 중간 무음 축소: ${originalDuration}초 → ${newDuration}초`);
  }
  return result;
}

function pcmToWav(pcmBuffer, sampleRate = 24e3, channels = 1, bitDepth = 16) {
  const byteRate = sampleRate * channels * (bitDepth / 8);
  const blockAlign = channels * (bitDepth / 8);
  const dataSize = pcmBuffer.length;
  const headerSize = 44;
  const buffer = Buffer.alloc(headerSize + dataSize);
  buffer.write("RIFF", 0);
  buffer.writeUInt32LE(36 + dataSize, 4);
  buffer.write("WAVE", 8);
  buffer.write("fmt ", 12);
  buffer.writeUInt32LE(16, 16);
  buffer.writeUInt16LE(1, 20);
  buffer.writeUInt16LE(channels, 22);
  buffer.writeUInt32LE(sampleRate, 24);
  buffer.writeUInt32LE(byteRate, 28);
  buffer.writeUInt16LE(blockAlign, 32);
  buffer.writeUInt16LE(bitDepth, 34);
  buffer.write("data", 36);
  buffer.writeUInt32LE(dataSize, 40);
  pcmBuffer.copy(buffer, headerSize);
  return buffer;
}
let currentTtsController = null;

function cancelTts() {
  if (currentTtsController) {
    currentTtsController.abort();
    currentTtsController = null;
    console.log("[TTS] 생성 중단됨");
    return true;
  }
  return false;
}
async function generateVoiceViaProxy(config, text, options, projectId) {
  try {
    const controller = new AbortController();
    currentTtsController = controller;
    const result = await proxyTtsGenerate(config.userId, config.modelKey, text, {
      voice: options.voiceId || options.voice,
      language: options.language || "ko-KR",
      ...options.feature ? {
        feature: options.feature
      } : {}
    }, controller.signal);
    currentTtsController = null;
    if (!result.success) return result;
    const audioBase64 = result.result?.audioBase64;
    if (!audioBase64) {
      return {
        success: false,
        error: "TTS 결과 없음"
      };
    }
    const format = result.result?.format || "mp3";
    let finalBuffer;
    let mime;
    if (format === "wav") {
      let pcmBuffer = Buffer.from(audioBase64, "base64");
      pcmBuffer = compressInternalSilence(pcmBuffer);
      pcmBuffer = trimTrailingSilence(pcmBuffer);
      finalBuffer = pcmToWav(pcmBuffer);
      mime = "audio/wav";
    } else {
      finalBuffer = Buffer.from(audioBase64, "base64");
      mime = "audio/mpeg";
    }
    const ext = format === "wav" ? "wav" : "mp3";
    const dir = await getProjectDir(projectId, "audio");
    const uniqId = `${Date.now()}_${Math.random().toString(36).slice(2, 8)}`;
    const filename = `proxy_${uniqId}.${ext}`;
    const filePath = join(dir, filename);
    await writeFile(filePath, finalBuffer);
    const audioDataUrl = `data:${mime};base64,${finalBuffer.toString("base64")}`;
    const words = result.result?.words || void 0;
    if (words?.length) {
      console.log(`[voiceGen] TTS timestamp 수신: ${result.result?.model || "unknown"} / ${words.length}개 단어`);
    }
    return {
      success: true,
      filePath,
      filename,
      audioDataUrl,
      duration: null,
      credits: result.credits,
      // [2026-04-22] words가 있을 때만 포함 (없으면 undefined → 직렬화 시 생략됨)
      words
    };
  } catch (err) {
    currentTtsController = null;
    if (err.name === "AbortError") {
      return {
        success: false,
        cancelled: true,
        error: "사용자 중단"
      };
    }
    console.error("[generateVoiceViaProxy] 오류:", err.message);
    return {
      success: false,
      error: err.message
    };
  }
}
async function generateVoice(config, text, options = {}, projectId = null) {
  if (config.provider === "proxy") {
    return generateVoiceViaProxy(config, text, options, projectId);
  }
  return {
    success: false,
    error: "지원하지 않는 TTS 제공자입니다."
  };
}
const googleKoreanVoices = [
  // Standard
  {
    id: "ko-KR-Standard-A",
    name: "서연 (밝은 목소리)",
    gender: "여성",
    lang: "ko"
  },
  {
    id: "ko-KR-Standard-B",
    name: "지민 (차분한 목소리)",
    gender: "여성",
    lang: "ko"
  },
  {
    id: "ko-KR-Standard-C",
    name: "민준 (낮은 목소리)",
    gender: "남성",
    lang: "ko"
  },
  {
    id: "ko-KR-Standard-D",
    name: "도현 (차분한 목소리)",
    gender: "남성",
    lang: "ko"
  }
  // Wavenet
  // { id: 'ko-KR-Wavenet-A', name: '수아 (밝은 목소리)', gender: '여성', lang: 'ko' },
  // { id: 'ko-KR-Wavenet-B', name: '하은 (차분한 목소리)', gender: '여성', lang: 'ko' },
  // { id: 'ko-KR-Wavenet-C', name: '지훈 (차분한 목소리)', gender: '남성', lang: 'ko' },
  // { id: 'ko-KR-Wavenet-D', name: '재민 (활기찬 목소리)', gender: '남성', lang: 'ko' },
];
const chirpKoreanVoices = [
  // 여성 (가나다 순)
  {
    id: "ko-KR-Chirp3-HD-Achernar",
    name: "기현 (활기찬 목소리)",
    gender: "여성",
    lang: "ko"
  },
  {
    id: "ko-KR-Chirp3-HD-Aoede",
    name: "나윤 (밝고 지적인 목소리)",
    gender: "여성",
    lang: "ko"
  },
  {
    id: "ko-KR-Chirp3-HD-Autonoe",
    name: "다래 (콧소리 섞인 목소리)",
    gender: "여성",
    lang: "ko"
  },
  {
    id: "ko-KR-Chirp3-HD-Callirrhoe",
    name: "문희 (하이톤 목소리)",
    gender: "여성",
    lang: "ko"
  },
  {
    id: "ko-KR-Chirp3-HD-Despina",
    name: "민서 (안정적인 목소리)",
    gender: "여성",
    lang: "ko"
  },
  {
    id: "ko-KR-Chirp3-HD-Erinome",
    name: "보라 (딱 부러지는 목소리)",
    gender: "여성",
    lang: "ko"
  },
  {
    id: "ko-KR-Chirp3-HD-Gacrux",
    name: "소율 (차분한 목소리)",
    gender: "여성",
    lang: "ko"
  },
  {
    id: "ko-KR-Chirp3-HD-Kore",
    name: "아린 (빠르고 건조한 목소리)",
    gender: "여성",
    lang: "ko"
  },
  {
    id: "ko-KR-Chirp3-HD-Laomedeia",
    name: "예은 (따뜻한 목소리)",
    gender: "여성",
    lang: "ko"
  },
  {
    id: "ko-KR-Chirp3-HD-Leda",
    name: "유나 (젊고 차분한 목소리)",
    gender: "여성",
    lang: "ko"
  },
  {
    id: "ko-KR-Chirp3-HD-Pulcherrima",
    name: "주아 (신뢰감있는 저음)",
    gender: "여성",
    lang: "ko"
  },
  {
    id: "ko-KR-Chirp3-HD-Sulafat",
    name: "지유 (느리고 침착한 목소리)",
    gender: "여성",
    lang: "ko"
  },
  {
    id: "ko-KR-Chirp3-HD-Vindemiatrix",
    name: "채원 (특징있는 말투)",
    gender: "여성",
    lang: "ko"
  },
  {
    id: "ko-KR-Chirp3-HD-Zephyr",
    name: "하늘 (차분한 목소리)",
    gender: "여성",
    lang: "ko"
  },
  // 남성 (가나다 순)
  {
    id: "ko-KR-Chirp3-HD-Achird",
    name: "강민 (활기찬 목소리)",
    gender: "남성",
    lang: "ko"
  },
  {
    id: "ko-KR-Chirp3-HD-Algenib",
    name: "건우 (부드럽고 차분한 목소리)",
    gender: "남성",
    lang: "ko"
  },
  {
    id: "ko-KR-Chirp3-HD-Alnilam",
    name: "노아 (단정한 목소리)",
    gender: "남성",
    lang: "ko"
  },
  {
    id: "ko-KR-Chirp3-HD-Charon",
    name: "대호 (편안한 저음)",
    gender: "남성",
    lang: "ko"
  },
  {
    id: "ko-KR-Chirp3-HD-Enceladus",
    name: "민혁 (침착한 목소리)",
    gender: "남성",
    lang: "ko"
  },
  {
    id: "ko-KR-Chirp3-HD-Fenrir",
    name: "서준 (경쾌한 목소리)",
    gender: "남성",
    lang: "ko"
  },
  {
    id: "ko-KR-Chirp3-HD-Iapetus",
    name: "성진 (무게감 있는 목소리)",
    gender: "남성",
    lang: "ko"
  },
  {
    id: "ko-KR-Chirp3-HD-Orus",
    name: "승민 (에너지 있는 목소리)",
    gender: "남성",
    lang: "ko"
  },
  {
    id: "ko-KR-Chirp3-HD-Puck",
    name: "시우 (젊고 밝은 목소리)",
    gender: "남성",
    lang: "ko"
  },
  {
    id: "ko-KR-Chirp3-HD-Rasalgethi",
    name: "우진 (부드러운 목소리)",
    gender: "남성",
    lang: "ko"
  },
  {
    id: "ko-KR-Chirp3-HD-Sadachbia",
    name: "윤호 (온화한 목소리)",
    gender: "남성",
    lang: "ko"
  },
  {
    id: "ko-KR-Chirp3-HD-Sadaltager",
    name: "재혁 (차분한 목소리)",
    gender: "남성",
    lang: "ko"
  },
  {
    id: "ko-KR-Chirp3-HD-Schedar",
    name: "준서 (빠르고 안정적인 목소리)",
    gender: "남성",
    lang: "ko"
  },
  {
    id: "ko-KR-Chirp3-HD-Umbriel",
    name: "지호 (나긋한 목소리)",
    gender: "남성",
    lang: "ko"
  },
  {
    id: "ko-KR-Chirp3-HD-Zubenelgenubi",
    name: "현우 (다정한 목소리)",
    gender: "남성",
    lang: "ko"
  }
];
const googleEnglishVoices = [
  // Standard
  {
    id: "en-US-Standard-A",
    name: "James (기본 목소리)",
    gender: "남성",
    lang: "en"
  },
  {
    id: "en-US-Standard-B",
    name: "Michael (깊은 목소리)",
    gender: "남성",
    lang: "en"
  },
  {
    id: "en-US-Standard-C",
    name: "Emma (기본 목소리)",
    gender: "여성",
    lang: "en"
  },
  {
    id: "en-US-Standard-D",
    name: "Ryan (젊은 목소리)",
    gender: "남성",
    lang: "en"
  },
  {
    id: "en-US-Standard-E",
    name: "Olivia (차분한 목소리)",
    gender: "여성",
    lang: "en"
  },
  {
    id: "en-US-Standard-F",
    name: "Sophie (밝은 목소리)",
    gender: "여성",
    lang: "en"
  },
  {
    id: "en-US-Standard-G",
    name: "Grace (부드러운 목소리)",
    gender: "여성",
    lang: "en"
  },
  {
    id: "en-US-Standard-H",
    name: "Hannah (따뜻한 목소리)",
    gender: "여성",
    lang: "en"
  },
  {
    id: "en-US-Standard-I",
    name: "David (차분한 목소리)",
    gender: "남성",
    lang: "en"
  },
  {
    id: "en-US-Standard-J",
    name: "Ethan (밝은 목소리)",
    gender: "남성",
    lang: "en"
  },
  // Wavenet
  {
    id: "en-US-Wavenet-A",
    name: "Kevin (기본 목소리)",
    gender: "남성",
    lang: "en"
  },
  {
    id: "en-US-Wavenet-B",
    name: "Nathan (깊은 목소리)",
    gender: "남성",
    lang: "en"
  },
  {
    id: "en-US-Wavenet-C",
    name: "Rachel (기본 목소리)",
    gender: "여성",
    lang: "en"
  },
  {
    id: "en-US-Wavenet-D",
    name: "Tyler (젊은 목소리)",
    gender: "남성",
    lang: "en"
  },
  {
    id: "en-US-Wavenet-E",
    name: "Lauren (차분한 목소리)",
    gender: "여성",
    lang: "en"
  },
  {
    id: "en-US-Wavenet-F",
    name: "Chloe (밝은 목소리)",
    gender: "여성",
    lang: "en"
  },
  {
    id: "en-US-Wavenet-G",
    name: "Mia (부드러운 목소리)",
    gender: "여성",
    lang: "en"
  },
  {
    id: "en-US-Wavenet-H",
    name: "Emily (따뜻한 목소리)",
    gender: "여성",
    lang: "en"
  },
  {
    id: "en-US-Wavenet-I",
    name: "Daniel (차분한 목소리)",
    gender: "남성",
    lang: "en"
  },
  {
    id: "en-US-Wavenet-J",
    name: "Lucas (밝은 목소리)",
    gender: "남성",
    lang: "en"
  }
];
const chirpEnglishVoices = [{
    id: "en-US-Chirp3-HD-Achernar",
    name: "Achernar (빠르고 활기찬 목소리)",
    gender: "여성",
    lang: "en"
  },
  {
    id: "en-US-Chirp3-HD-Achird",
    name: "Achird (가볍고 활기찬 목소리)",
    gender: "남성",
    lang: "en"
  },
  {
    id: "en-US-Chirp3-HD-Algenib",
    name: "Algenib (부드럽고 차분한 목소리)",
    gender: "남성",
    lang: "en"
  },
  {
    id: "en-US-Chirp3-HD-Algieba",
    name: "Algieba (지적이고 안정적인 목소리)",
    gender: "남성",
    lang: "en"
  },
  {
    id: "en-US-Chirp3-HD-Alnilam",
    name: "Alnilam (단정하고 정돈된 목소리)",
    gender: "남성",
    lang: "en"
  },
  {
    id: "en-US-Chirp3-HD-Aoede",
    name: "Aoede (밝고 지적인 목소리)",
    gender: "여성",
    lang: "en"
  },
  {
    id: "en-US-Chirp3-HD-Autonoe",
    name: "Autonoe (콧소리 섞인 목소리)",
    gender: "여성",
    lang: "en"
  },
  {
    id: "en-US-Chirp3-HD-Callirrhoe",
    name: "Callirrhoe (하이톤 목소리)",
    gender: "여성",
    lang: "en"
  },
  {
    id: "en-US-Chirp3-HD-Charon",
    name: "Charon (편안한 저음 목소리)",
    gender: "남성",
    lang: "en"
  },
  {
    id: "en-US-Chirp3-HD-Despina",
    name: "Despina (차분하고 안정적 목소리)",
    gender: "여성",
    lang: "en"
  },
  {
    id: "en-US-Chirp3-HD-Enceladus",
    name: "Enceladus (차분하고 침착한 목소리)",
    gender: "남성",
    lang: "en"
  },
  {
    id: "en-US-Chirp3-HD-Erinome",
    name: "Erinome (딱 부러지는 목소리)",
    gender: "여성",
    lang: "en"
  },
  {
    id: "en-US-Chirp3-HD-Fenrir",
    name: "Fenrir (경쾌하고 가벼운 목소리)",
    gender: "남성",
    lang: "en"
  },
  {
    id: "en-US-Chirp3-HD-Gacrux",
    name: "Gacrux (차분한 목소리)",
    gender: "여성",
    lang: "en"
  },
  {
    id: "en-US-Chirp3-HD-Iapetus",
    name: "Iapetus (무게감 있는 목소리)",
    gender: "남성",
    lang: "en"
  },
  {
    id: "en-US-Chirp3-HD-Kore",
    name: "Kore (빠르고 건조한 목소리)",
    gender: "여성",
    lang: "en"
  },
  {
    id: "en-US-Chirp3-HD-Laomedeia",
    name: "Laomedeia (따뜻하고 포근한 목소리)",
    gender: "여성",
    lang: "en"
  },
  {
    id: "en-US-Chirp3-HD-Leda",
    name: "Leda (젊고 차분한 목소리)",
    gender: "여성",
    lang: "en"
  },
  {
    id: "en-US-Chirp3-HD-Orus",
    name: "Orus (활발하고 에너지 있는 목소리)",
    gender: "남성",
    lang: "en"
  },
  {
    id: "en-US-Chirp3-HD-Puck",
    name: "Puck (젊고 밝은 목소리)",
    gender: "남성",
    lang: "en"
  },
  {
    id: "en-US-Chirp3-HD-Pulcherrima",
    name: "Pulcherrima (저음의 신뢰감있는 목소리)",
    gender: "여성",
    lang: "en"
  },
  {
    id: "en-US-Chirp3-HD-Rasalgethi",
    name: "Rasalgethi (부드러운 목소리)",
    gender: "남성",
    lang: "en"
  },
  {
    id: "en-US-Chirp3-HD-Sadachbia",
    name: "Sadachbia (부드럽고 온화한 목소리)",
    gender: "남성",
    lang: "en"
  },
  {
    id: "en-US-Chirp3-HD-Sadaltager",
    name: "Sadaltager (차분한 목소리)",
    gender: "남성",
    lang: "en"
  },
  {
    id: "en-US-Chirp3-HD-Schedar",
    name: "Schedar (빠르고 안정적인 목소리)",
    gender: "남성",
    lang: "en"
  },
  {
    id: "en-US-Chirp3-HD-Sulafat",
    name: "Sulafat (느리고 침착한 목소리)",
    gender: "여성",
    lang: "en"
  },
  {
    id: "en-US-Chirp3-HD-Umbriel",
    name: "Umbriel (나긋나긋한 목소리)",
    gender: "남성",
    lang: "en"
  },
  {
    id: "en-US-Chirp3-HD-Vindemiatrix",
    name: "Vindemiatrix (특징있는 말투)",
    gender: "여성",
    lang: "en"
  },
  {
    id: "en-US-Chirp3-HD-Zephyr",
    name: "Zephyr (차분한 목소리)",
    gender: "여성",
    lang: "en"
  },
  {
    id: "en-US-Chirp3-HD-Zubenelgenubi",
    name: "Zubenelgenubi (다정한 목소리)",
    gender: "남성",
    lang: "en"
  }
];
const googleJapaneseVoices = [
  // Standard
  {
    id: "ja-JP-Standard-A",
    name: "Sakura (기본 목소리)",
    gender: "여성",
    lang: "ja"
  },
  {
    id: "ja-JP-Standard-C",
    name: "Haruto (기본 목소리)",
    gender: "남성",
    lang: "ja"
  },
  {
    id: "ja-JP-Standard-D",
    name: "Ren (깊은 목소리)",
    gender: "남성",
    lang: "ja"
  },
  // Wavenet
  {
    id: "ja-JP-Wavenet-A",
    name: "Yui (기본 목소리)",
    gender: "여성",
    lang: "ja"
  },
  {
    id: "ja-JP-Wavenet-B",
    name: "Hana (밝은 목소리)",
    gender: "여성",
    lang: "ja"
  },
  {
    id: "ja-JP-Wavenet-C",
    name: "Sota (기본 목소리)",
    gender: "남성",
    lang: "ja"
  },
  {
    id: "ja-JP-Wavenet-D",
    name: "Kaito (깊은 목소리)",
    gender: "남성",
    lang: "ja"
  }
];
const chirpJapaneseVoices = [{
    id: "ja-JP-Chirp3-HD-Achernar",
    name: "Achernar (빠르고 활기찬 목소리)",
    gender: "여성",
    lang: "ja"
  },
  {
    id: "ja-JP-Chirp3-HD-Achird",
    name: "Achird (가볍고 활기찬 목소리)",
    gender: "남성",
    lang: "ja"
  },
  {
    id: "ja-JP-Chirp3-HD-Algenib",
    name: "Algenib (부드럽고 차분한 목소리)",
    gender: "남성",
    lang: "ja"
  },
  {
    id: "ja-JP-Chirp3-HD-Algieba",
    name: "Algieba (지적이고 안정적인 목소리)",
    gender: "남성",
    lang: "ja"
  },
  {
    id: "ja-JP-Chirp3-HD-Alnilam",
    name: "Alnilam (단정하고 정돈된 목소리)",
    gender: "남성",
    lang: "ja"
  },
  {
    id: "ja-JP-Chirp3-HD-Aoede",
    name: "Aoede (밝고 지적인 목소리)",
    gender: "여성",
    lang: "ja"
  },
  {
    id: "ja-JP-Chirp3-HD-Autonoe",
    name: "Autonoe (콧소리 섞인 목소리)",
    gender: "여성",
    lang: "ja"
  },
  {
    id: "ja-JP-Chirp3-HD-Callirrhoe",
    name: "Callirrhoe (하이톤 목소리)",
    gender: "여성",
    lang: "ja"
  },
  {
    id: "ja-JP-Chirp3-HD-Charon",
    name: "Charon (편안한 저음 목소리)",
    gender: "남성",
    lang: "ja"
  },
  {
    id: "ja-JP-Chirp3-HD-Despina",
    name: "Despina (차분하고 안정적 목소리)",
    gender: "여성",
    lang: "ja"
  },
  {
    id: "ja-JP-Chirp3-HD-Enceladus",
    name: "Enceladus (차분하고 침착한 목소리)",
    gender: "남성",
    lang: "ja"
  },
  {
    id: "ja-JP-Chirp3-HD-Erinome",
    name: "Erinome (딱 부러지는 목소리)",
    gender: "여성",
    lang: "ja"
  },
  {
    id: "ja-JP-Chirp3-HD-Fenrir",
    name: "Fenrir (경쾌하고 가벼운 목소리)",
    gender: "남성",
    lang: "ja"
  },
  {
    id: "ja-JP-Chirp3-HD-Gacrux",
    name: "Gacrux (차분한 목소리)",
    gender: "여성",
    lang: "ja"
  },
  {
    id: "ja-JP-Chirp3-HD-Iapetus",
    name: "Iapetus (무게감 있는 목소리)",
    gender: "남성",
    lang: "ja"
  },
  {
    id: "ja-JP-Chirp3-HD-Kore",
    name: "Kore (빠르고 건조한 목소리)",
    gender: "여성",
    lang: "ja"
  },
  {
    id: "ja-JP-Chirp3-HD-Laomedeia",
    name: "Laomedeia (따뜻하고 포근한 목소리)",
    gender: "여성",
    lang: "ja"
  },
  {
    id: "ja-JP-Chirp3-HD-Leda",
    name: "Leda (젊고 차분한 목소리)",
    gender: "여성",
    lang: "ja"
  },
  {
    id: "ja-JP-Chirp3-HD-Orus",
    name: "Orus (활발하고 에너지 있는 목소리)",
    gender: "남성",
    lang: "ja"
  },
  {
    id: "ja-JP-Chirp3-HD-Puck",
    name: "Puck (젊고 밝은 목소리)",
    gender: "남성",
    lang: "ja"
  },
  {
    id: "ja-JP-Chirp3-HD-Pulcherrima",
    name: "Pulcherrima (저음의 신뢰감있는 목소리)",
    gender: "여성",
    lang: "ja"
  },
  {
    id: "ja-JP-Chirp3-HD-Rasalgethi",
    name: "Rasalgethi (부드러운 목소리)",
    gender: "남성",
    lang: "ja"
  },
  {
    id: "ja-JP-Chirp3-HD-Sadachbia",
    name: "Sadachbia (부드럽고 온화한 목소리)",
    gender: "남성",
    lang: "ja"
  },
  {
    id: "ja-JP-Chirp3-HD-Sadaltager",
    name: "Sadaltager (차분한 목소리)",
    gender: "남성",
    lang: "ja"
  },
  {
    id: "ja-JP-Chirp3-HD-Schedar",
    name: "Schedar (빠르고 안정적인 목소리)",
    gender: "남성",
    lang: "ja"
  },
  {
    id: "ja-JP-Chirp3-HD-Sulafat",
    name: "Sulafat (느리고 침착한 목소리)",
    gender: "여성",
    lang: "ja"
  },
  {
    id: "ja-JP-Chirp3-HD-Umbriel",
    name: "Umbriel (나긋나긋한 목소리)",
    gender: "남성",
    lang: "ja"
  },
  {
    id: "ja-JP-Chirp3-HD-Vindemiatrix",
    name: "Vindemiatrix (특징있는 말투)",
    gender: "여성",
    lang: "ja"
  },
  {
    id: "ja-JP-Chirp3-HD-Zephyr",
    name: "Zephyr (차분한 목소리)",
    gender: "여성",
    lang: "ja"
  },
  {
    id: "ja-JP-Chirp3-HD-Zubenelgenubi",
    name: "Zubenelgenubi (다정한 목소리)",
    gender: "남성",
    lang: "ja"
  }
];
const geminiTtsVoices = [
  // ABC순
  {
    id: "Achernar",
    name: "Achernar (빠르고 활기찬 목소리)",
    gender: "여성",
    lang: "auto"
  },
  {
    id: "Achird",
    name: "Achird (가볍고 활기찬 목소리)",
    gender: "남성",
    lang: "auto"
  },
  {
    id: "Algenib",
    name: "Algenib (부드럽고 차분한 목소리)",
    gender: "남성",
    lang: "auto"
  },
  {
    id: "Algieba",
    name: "Algieba (부드럽고 따뜻한 목소리)",
    gender: "남성",
    lang: "auto"
  },
  {
    id: "Alnilam",
    name: "Alnilam (단정하고 정돈된 목소리)",
    gender: "남성",
    lang: "auto"
  },
  {
    id: "Aoede",
    name: "Aoede (밝고 지적인 목소리)",
    gender: "여성",
    lang: "auto"
  },
  {
    id: "Autonoe",
    name: "Autonoe (콧소리 섞인 목소리)",
    gender: "여성",
    lang: "auto"
  },
  {
    id: "Callirrhoe",
    name: "Callirrhoe (하이톤 목소리)",
    gender: "여성",
    lang: "auto"
  },
  {
    id: "Charon",
    name: "Charon (편안한 저음 목소리)",
    gender: "남성",
    lang: "auto"
  },
  {
    id: "Despina",
    name: "Despina (차분하고 안정적 목소리)",
    gender: "여성",
    lang: "auto"
  },
  {
    id: "Enceladus",
    name: "Enceladus (차분하고 침착한 목소리)",
    gender: "남성",
    lang: "auto"
  },
  {
    id: "Erinome",
    name: "Erinome (딱 부러지는 목소리)",
    gender: "여성",
    lang: "auto"
  },
  {
    id: "Fenrir",
    name: "Fenrir (중성적인 톤의 목소리)",
    gender: "남성",
    lang: "auto"
  },
  {
    id: "Gacrux",
    name: "Gacrux (차분한 목소리)",
    gender: "여성",
    lang: "auto"
  },
  {
    id: "Iapetus",
    name: "Iapetus (부드러운 미성의 목소리)",
    gender: "남성",
    lang: "auto"
  },
  {
    id: "Kore",
    name: "Kore (빠르고 건조한 목소리)",
    gender: "여성",
    lang: "auto"
  },
  {
    id: "Laomedeia",
    name: "Laomedeia (따뜻하고 포근한 목소리)",
    gender: "여성",
    lang: "auto"
  },
  {
    id: "Leda",
    name: "Leda (젊고 차분한 목소리)",
    gender: "여성",
    lang: "auto"
  },
  {
    id: "Orus",
    name: "Orus (활발하고 에너지 있는 목소리)",
    gender: "남성",
    lang: "auto"
  },
  {
    id: "Puck",
    name: "Puck (젊고 밝은 목소리)",
    gender: "남성",
    lang: "auto"
  },
  {
    id: "Pulcherrima",
    name: "Pulcherrima (저음의 신뢰감 있는 목소리)",
    gender: "여성",
    lang: "auto"
  },
  {
    id: "Rasalgethi",
    name: "Rasalgethi (부드러운 목소리)",
    gender: "남성",
    lang: "auto"
  },
  {
    id: "Sadachbia",
    name: "Sadachbia (부드럽고 온화한 목소리)",
    gender: "남성",
    lang: "auto"
  },
  {
    id: "Sadaltager",
    name: "Sadaltager (차분한 목소리)",
    gender: "남성",
    lang: "auto"
  },
  {
    id: "Schedar",
    name: "Schedar (빠르고 안정적인 목소리)",
    gender: "남성",
    lang: "auto"
  },
  {
    id: "Sulafat",
    name: "Sulafat (느리고 침착한 목소리)",
    gender: "여성",
    lang: "auto"
  },
  {
    id: "Umbriel",
    name: "Umbriel (나긋나긋한 목소리)",
    gender: "남성",
    lang: "auto"
  },
  {
    id: "Vindemiatrix",
    name: "Vindemiatrix (특징있는 말투)",
    gender: "여성",
    lang: "auto"
  },
  {
    id: "Zephyr",
    name: "Zephyr (차분한 목소리)",
    gender: "여성",
    lang: "auto"
  },
  {
    id: "Zubenelgenubi",
    name: "Zubenelgenubi (다정한 목소리)",
    gender: "남성",
    lang: "auto"
  }
];
const elevenLabsVoices = [{
    id: "EXAVITQu4vr4xnSDxMaL",
    name: "Sarah - Mature, Reassuring, 자신감 있는",
    gender: "여성",
    lang: "multi",
    category: "premade",
    preview_url: "https://storage.googleapis.com/eleven-public-prod/premade/voices/EXAVITQu4vr4xnSDxMaL/01a3e33c-6e99-4ee7-8543-ff2216a32186.mp3",
    isFree: false
  },
  {
    id: "FGY2WhTYpPnrIDTdsKH5",
    name: "Laura - Enthusiast, Quirky Attitude",
    gender: "여성",
    lang: "multi",
    category: "premade",
    preview_url: "https://storage.googleapis.com/eleven-public-prod/premade/voices/FGY2WhTYpPnrIDTdsKH5/67341759-ad08-41a5-be6e-de12fe448618.mp3",
    isFree: false
  },
  {
    id: "IKne3meq5aSn9XLyUdCD",
    name: "Charlie - 깊은, 자신감 있는, 활기찬",
    gender: "남성",
    lang: "multi",
    category: "premade",
    preview_url: "https://storage.googleapis.com/eleven-public-prod/premade/voices/IKne3meq5aSn9XLyUdCD/102de6f2-22ed-43e0-a1f1-111fa75c5481.mp3",
    isFree: false
  },
  {
    id: "JBFqnCBsd6RMkjVDRZzb",
    name: "George - 따뜻한, Captivating Storyteller",
    gender: "남성",
    lang: "multi",
    category: "premade",
    preview_url: "https://storage.googleapis.com/eleven-public-prod/premade/voices/JBFqnCBsd6RMkjVDRZzb/e6206d1a-0721-4787-aafb-06a6e705cac5.mp3",
    isFree: false
  },
  {
    id: "N2lVS1w4EtoT3dr4eOWO",
    name: "Callum - Husky Trickster",
    gender: "남성",
    lang: "multi",
    category: "premade",
    preview_url: "https://storage.googleapis.com/eleven-public-prod/premade/voices/N2lVS1w4EtoT3dr4eOWO/ac833bd8-ffda-4938-9ebc-b0f99ca25481.mp3",
    isFree: false
  },
  {
    id: "SAz9YHcvj6GT2YYXdXww",
    name: "River - Relaxed, 중립적인, Informative",
    gender: "여성",
    lang: "multi",
    category: "premade",
    preview_url: "https://storage.googleapis.com/eleven-public-prod/premade/voices/SAz9YHcvj6GT2YYXdXww/e6c95f0b-2227-491a-b3d7-2249240decb7.mp3",
    isFree: false
  },
  {
    id: "SOYHLrjzK2X1ezoPC6cr",
    name: "Harry - Fierce Warrior",
    gender: "남성",
    lang: "multi",
    category: "premade",
    preview_url: "https://storage.googleapis.com/eleven-public-prod/premade/voices/SOYHLrjzK2X1ezoPC6cr/86d178f6-f4b6-4e0e-85be-3de19f490794.mp3",
    isFree: false
  },
  {
    id: "TX3LPaxmHKxFdv7VOQHJ",
    name: "Liam - 활기찬, Social Media Creator",
    gender: "남성",
    lang: "multi",
    category: "premade",
    preview_url: "https://storage.googleapis.com/eleven-public-prod/premade/voices/TX3LPaxmHKxFdv7VOQHJ/63148076-6363-42db-aea8-31424308b92c.mp3",
    isFree: false
  },
  {
    id: "Xb7hH8MSUJpSbSDYk0k2",
    name: "Alice - 맑은, Engaging Educator",
    gender: "여성",
    lang: "multi",
    category: "premade",
    preview_url: "https://storage.googleapis.com/eleven-public-prod/premade/voices/Xb7hH8MSUJpSbSDYk0k2/d10f7534-11f6-41fe-a012-2de1e482d336.mp3",
    isFree: false
  },
  {
    id: "XrExE9yKIg1WjnnlVkGX",
    name: "Matilda - Knowledgable, 전문적인",
    gender: "여성",
    lang: "multi",
    category: "premade",
    preview_url: "https://storage.googleapis.com/eleven-public-prod/premade/voices/XrExE9yKIg1WjnnlVkGX/b930e18d-6b4d-466e-bab2-0ae97c6d8535.mp3",
    isFree: false
  },
  {
    id: "bIHbv24MWmeRgasZH58o",
    name: "Will - Relaxed Optimist",
    gender: "남성",
    lang: "multi",
    category: "premade",
    preview_url: "https://storage.googleapis.com/eleven-public-prod/premade/voices/bIHbv24MWmeRgasZH58o/8caf8f3d-ad29-4980-af41-53f20c72d7a4.mp3",
    isFree: false
  },
  {
    id: "cgSgspJ2msm6clMCkdW9",
    name: "Jessica - Playful, 밝은, 따뜻한",
    gender: "여성",
    lang: "multi",
    category: "premade",
    preview_url: "https://storage.googleapis.com/eleven-public-prod/premade/voices/cgSgspJ2msm6clMCkdW9/56a97bf8-b69b-448f-846c-c3a11683d45a.mp3",
    isFree: false
  },
  {
    id: "cjVigY5qzO86Huf0OWal",
    name: "Eric - 부드러운, Trustworthy",
    gender: "남성",
    lang: "multi",
    category: "premade",
    preview_url: "https://storage.googleapis.com/eleven-public-prod/premade/voices/cjVigY5qzO86Huf0OWal/d098fda0-6456-4030-b3d8-63aa048c9070.mp3",
    isFree: false
  },
  {
    id: "hpp4J3VqNfWAUOO0d1Us",
    name: "Bella - 전문적인, 밝은, 따뜻한",
    gender: "여성",
    lang: "multi",
    category: "premade",
    preview_url: "https://storage.googleapis.com/eleven-public-prod/premade/voices/hpp4J3VqNfWAUOO0d1Us/dab0f5ba-3aa4-48a8-9fad-f138fea1126d.mp3",
    isFree: false
  },
  {
    id: "iP95p4xoKVk53GoZ742B",
    name: "Chris - Charming, Down-to-Earth",
    gender: "남성",
    lang: "multi",
    category: "premade",
    preview_url: "https://storage.googleapis.com/eleven-public-prod/premade/voices/iP95p4xoKVk53GoZ742B/3f4bde72-cc48-40dd-829f-57fbf906f4d7.mp3",
    isFree: false
  },
  {
    id: "nPczCjzI2devNBz1zQrb",
    name: "Brian - 깊은, Resonant and Comforting",
    gender: "남성",
    lang: "multi",
    category: "premade",
    preview_url: "https://storage.googleapis.com/eleven-public-prod/premade/voices/nPczCjzI2devNBz1zQrb/2dd3e72c-4fd3-42f1-93ea-abc5d4e5aa1d.mp3",
    isFree: false
  },
  {
    id: "onwK4e9ZLuTAKqWW03F9",
    name: "Daniel - Steady Broadcaster",
    gender: "남성",
    lang: "multi",
    category: "premade",
    preview_url: "https://storage.googleapis.com/eleven-public-prod/premade/voices/onwK4e9ZLuTAKqWW03F9/7eee0236-1a72-4b86-b303-5dcadc007ba9.mp3",
    isFree: false
  },
  {
    id: "pFZP5JQG7iQjIQuC4Bku",
    name: "Lily - Velvety Actress",
    gender: "여성",
    lang: "multi",
    category: "premade",
    preview_url: "https://storage.googleapis.com/eleven-public-prod/premade/voices/pFZP5JQG7iQjIQuC4Bku/89b68b35-b3dd-4348-a84a-a3c13a3c2b30.mp3",
    isFree: false
  },
  {
    id: "pNInz6obpgDQGcFmaJgB",
    name: "Adam - Dominant, Firm",
    gender: "남성",
    lang: "multi",
    category: "premade",
    preview_url: "https://storage.googleapis.com/eleven-public-prod/premade/voices/pNInz6obpgDQGcFmaJgB/d6905d7a-dd26-4187-bfff-1bd3a5ea7cac.mp3",
    isFree: false
  },
  {
    id: "pqHfZKP75CvOlQylNhV4",
    name: "Bill - Wise, Mature, Balanced",
    gender: "남성",
    lang: "multi",
    category: "premade",
    preview_url: "https://storage.googleapis.com/eleven-public-prod/premade/voices/pqHfZKP75CvOlQylNhV4/d782b3ff-84ba-4029-848c-acf01285524d.mp3",
    isFree: false
  },
  {
    id: "uyVNoMrnUku1dZyVEXwD",
    name: "Anna Kim",
    gender: "여성",
    lang: "ko",
    category: "professional",
    preview_url: "https://storage.googleapis.com/eleven-public-prod/database/workspace/8825b237e92b4c0c9abf122b9d4a8894/voices/uyVNoMrnUku1dZyVEXwD/W55oP1IsLNaNaglJpUZd.mp3",
    isFree: false
  },
  {
    id: "D9Thk1W7FRMgiOhy3zVI",
    name: "Aaron - American Monotone Tech Narrator",
    gender: "남성",
    lang: "ko",
    category: "professional",
    preview_url: "https://storage.googleapis.com/eleven-public-prod/database/workspace/d8b693dd302c476ba895926ef3e60280/voices/D9Thk1W7FRMgiOhy3zVI/YbkLESdcC83jm5WCQFdR.mp3",
    isFree: false
  },
  {
    id: "st7NwhTPEzqo2riw7qWC",
    name: "Blondie - UK Radio Host",
    gender: "여성",
    lang: "ko",
    category: "professional",
    preview_url: "https://storage.googleapis.com/eleven-public-prod/database/workspace/83c7166759224875a3b59ada215a457b/voices/st7NwhTPEzqo2riw7qWC/WiTmBD4iXBAuEdaSiwZD.mp3",
    isFree: false
  },
  {
    id: "ApsbCjXt5HguctE80a0i",
    name: "Constantino - 깊은, 부드러운, 대화체",
    gender: "남성",
    lang: "ko",
    category: "professional",
    preview_url: "https://storage.googleapis.com/eleven-public-prod/custom/voices/ApsbCjXt5HguctE80a0i/uoGRUpL6QMJHBiL2Gf6t.mp3",
    isFree: false
  },
  {
    id: "IAETYMYM3nJvjnlkVTKI",
    name: "Deok su",
    gender: "남성",
    lang: "ko",
    category: "professional",
    preview_url: "https://storage.googleapis.com/eleven-public-prod/database/workspace/57d5da017adf44a587be0e6741a5245b/voices/IAETYMYM3nJvjnlkVTKI/51fb1e66-3f99-41f4-bbf9-2bd8de1491a5.mp3",
    isFree: false
  },
  {
    id: "jB1Cifc2UQbq1gR3wnb0",
    name: "Bin - Measured and Serious",
    gender: "남성",
    lang: "ko",
    category: "professional",
    preview_url: "https://storage.googleapis.com/eleven-public-prod/hSWXaUomcSNh92DBdVimNedwBFB2/voices/jB1Cifc2UQbq1gR3wnb0/886e42f2-9973-476a-aa1f-f348f46d35a3.mp3",
    isFree: false
  },
  {
    id: "ZJCNdZEjYwkOElxugmW2",
    name: "Chang wook",
    gender: "남성",
    lang: "ko",
    category: "professional",
    preview_url: "https://storage.googleapis.com/eleven-public-prod/database/workspace/57d5da017adf44a587be0e6741a5245b/voices/ZJCNdZEjYwkOElxugmW2/dOgEto9Z9e1UqrYhRSe0.mp3",
    isFree: false
  },
  {
    id: "8jHHF8rMqMlg8if2mOUe",
    name: "Han Aim",
    gender: "여성",
    lang: "ko",
    category: "professional",
    preview_url: "https://storage.googleapis.com/eleven-public-prod/database/user/Fr7oFHV6gLSelNy4rFVRp4lCJCV2/voices/8jHHF8rMqMlg8if2mOUe/YIorkj9cjDLOs3Qrv4iJ.mp3",
    isFree: false
  },
  {
    id: "pb3lVZVjdFWbkhPKlelB",
    name: "Harry Kim - 대화체",
    gender: "남성",
    lang: "ko",
    category: "professional",
    preview_url: "https://storage.googleapis.com/eleven-public-prod/database/user/FDPeiNARjeOjJTmdWOK1Q8XIB452/voices/pb3lVZVjdFWbkhPKlelB/e86inICK5RJ8hZJnpfc7.mp3",
    isFree: false
  },
  {
    id: "FQ3MuLxZh0jHcZmA5vW1",
    name: "Do Hyeon",
    gender: "남성",
    lang: "ko",
    category: "professional",
    preview_url: "https://storage.googleapis.com/eleven-public-prod/database/workspace/57d5da017adf44a587be0e6741a5245b/voices/FQ3MuLxZh0jHcZmA5vW1/4aaBIFvrYQb7hpAni5Gl.mp3",
    isFree: false
  },
  {
    id: "K3qo7ugXmpT87FDhLBbN",
    name: "CYB",
    gender: "남성",
    lang: "ko",
    category: "professional",
    preview_url: "https://storage.googleapis.com/eleven-public-prod/database/workspace/bc9c4ea00e72479fa519624c038eab8d/voices/K3qo7ugXmpT87FDhLBbN/hD2UxI6JZf7pItjBpo3z.mp3",
    isFree: false
  },
  {
    id: "s07IwTCOrCDCaETjUVjx",
    name: "Hyunbin - 외교적인, Clear and Measured",
    gender: "남성",
    lang: "ko",
    category: "professional",
    preview_url: "https://storage.googleapis.com/eleven-public-prod/hSWXaUomcSNh92DBdVimNedwBFB2/voices/s07IwTCOrCDCaETjUVjx/b9065609-ce5d-409b-b42d-59a39962f088.mp3",
    isFree: false
  },
  {
    id: "UmYoqGlufKxhJ6NCx5Mv",
    name: "Jang ho",
    gender: "남성",
    lang: "ko",
    category: "professional",
    preview_url: "https://storage.googleapis.com/eleven-public-prod/database/workspace/57d5da017adf44a587be0e6741a5245b/voices/UmYoqGlufKxhJ6NCx5Mv/9f686726-70f4-4a1d-b4a2-dbaef066af7e.mp3",
    isFree: false
  },
  {
    id: "z6Kj0hecH20CdetSElRT",
    name: "Jennie",
    gender: "여성",
    lang: "ko",
    category: "professional",
    preview_url: "https://storage.googleapis.com/eleven-public-prod/database/workspace/1723d5791fc344269661c829c7b8cb85/voices/z6Kj0hecH20CdetSElRT/5ff8eff0-fffa-4ba7-aa8b-1a2bbd92364c.mp3",
    isFree: false
  },
  {
    id: "Lb7qkOn5hF8p7qfCDH8q",
    name: "Annie",
    gender: "여성",
    lang: "ko",
    category: "professional",
    preview_url: "https://storage.googleapis.com/eleven-public-prod/database/user/uCZIBaCFFuVC5tvqFpQHxcdIjrg1/voices/Lb7qkOn5hF8p7qfCDH8q/b580838d-dcfd-4d25-b555-bc47068dcf5f.mp3",
    isFree: false
  },
  {
    id: "LS3HmRGCXV8wxCAhUbTt",
    name: "Dong - Korean man in his 40s",
    gender: "남성",
    lang: "ko",
    category: "professional",
    preview_url: "https://storage.googleapis.com/eleven-public-prod/database/workspace/17721389882d4ff7b6d4e60bd0b9f442/voices/LS3HmRGCXV8wxCAhUbTt/87ad9737-964a-40e4-ac90-2fd47a64768e.mp3",
    isFree: false
  },
  {
    id: "DZrlQGXhZxgHdL1pdmVg",
    name: "Jin - Announcer, 맑은, 차분한",
    gender: "남성",
    lang: "ko",
    category: "professional",
    preview_url: "https://storage.googleapis.com/eleven-public-prod/database/workspace/960ab9c10f3f4439935023435e387fe6/voices/DZrlQGXhZxgHdL1pdmVg/78O798FM62JaDSAaAMMt.mp3",
    isFree: false
  },
  {
    id: "CtfB5gGKt7VmWeObgBhO",
    name: "Jicheol - 차분한, 자연스러운, 팟캐스트 진행자",
    gender: "남성",
    lang: "ko",
    category: "professional",
    preview_url: "https://storage.googleapis.com/eleven-public-prod/database/workspace/0a12d61c96e644d49b2545405538a086/voices/CtfB5gGKt7VmWeObgBhO/b1227655-8243-4879-b9c0-f097e4527df7.mp3",
    isFree: false
  },
  {
    id: "AW5wrnG1jVizOYY7R1Oo",
    name: "JiYoung",
    gender: "여성",
    lang: "ko",
    category: "professional",
    preview_url: "https://storage.googleapis.com/eleven-public-prod/database/user/lpCnNtCadTY1Lw6BJ9Ldr7VFCSy1/voices/AW5wrnG1jVizOYY7R1Oo/8PwzNgj6JZ1lLlh4hBYf.mp3",
    isFree: false
  },
  {
    id: "7Nah3cbXKVmGX7gQUuwz",
    name: "JoonPark",
    gender: "남성",
    lang: "ko",
    category: "professional",
    preview_url: "https://storage.googleapis.com/eleven-public-prod/database/workspace/e9b46628933143568f9c699ca67a704d/voices/7Nah3cbXKVmGX7gQUuwz/3ZGixpOYmJuecK8xYCBC.mp3",
    isFree: false
  },
  {
    id: "UBZMF8M0D0idRqxTQDY7",
    name: "Jerry B. - Upbeat, Energetic Commercial Voice",
    gender: "남성",
    lang: "ko",
    category: "professional",
    preview_url: "https://storage.googleapis.com/eleven-public-prod/database/workspace/5f71481a3f1e44d38a4bb9ffd235ea8a/voices/UBZMF8M0D0idRqxTQDY7/WNKpXCkiS0ShQf1tkOjC.mp3",
    isFree: false
  },
  {
    id: "gJSDQIpSQ56NBGhorBfg",
    name: "KKC - 명상 가이드 & Narration",
    gender: "남성",
    lang: "ko",
    category: "professional",
    preview_url: "https://storage.googleapis.com/eleven-public-prod/custom/voices/gJSDQIpSQ56NBGhorBfg/SLMxf2OfBoZqR7PDXZ25.mp3",
    isFree: false
  },
  {
    id: "Lvh2aRjIPjHAJj48NYOL",
    name: "Kay",
    gender: "남성",
    lang: "ko",
    category: "professional",
    preview_url: "https://storage.googleapis.com/eleven-public-prod/database/workspace/1f3fde128f38486caf3404ca8a0a4766/voices/Lvh2aRjIPjHAJj48NYOL/2d31be74-1b21-4ee2-bb6d-237852d7ad2b.mp3",
    isFree: false
  },
  {
    id: "b8aTbsGATZC4BU4e5W1p",
    name: "Baro - 전문적인 & Trustworthy",
    gender: "남성",
    lang: "ko",
    category: "professional",
    preview_url: "https://storage.googleapis.com/eleven-public-prod/database/workspace/ef6873fcb9b541b299fe72313a563083/voices/b8aTbsGATZC4BU4e5W1p/2fa4a9aa-d0c3-4730-8e83-3137730b7ac5.mp3",
    isFree: false
  },
  {
    id: "1W00IGEmNmwmsDeYy7ag",
    name: "KKC - Korean Bright Voice",
    gender: "남성",
    lang: "ko",
    category: "professional",
    preview_url: "https://storage.googleapis.com/eleven-public-prod/custom/voices/1W00IGEmNmwmsDeYy7ag/mV05gXR5dHTJL6k8rCUl.mp3",
    isFree: false
  },
  {
    id: "v1jVu1Ky28piIPEJqRrm",
    name: "KKC RADIO",
    gender: "남성",
    lang: "ko",
    category: "professional",
    preview_url: "https://storage.googleapis.com/eleven-public-prod/database/workspace/8d600bafbd274a48a03b1e1ca0fee1ff/voices/v1jVu1Ky28piIPEJqRrm/P7A6ENIaIXKp1Vfd5N0L.mp3",
    isFree: false
  },
  {
    id: "3MTvEr8xCMCC2mL9ujrI",
    name: "June",
    gender: "남성",
    lang: "ko",
    category: "professional",
    preview_url: "https://storage.googleapis.com/eleven-public-prod/database/workspace/f11638ccdcbc44cca14764055890fa23/voices/3MTvEr8xCMCC2mL9ujrI/523d79f8-0e61-4fe0-8a34-8126a7107060.mp3",
    isFree: false
  },
  {
    id: "PDoCXqBQFGsvfO0hNkEs",
    name: "KKC HQ",
    gender: "남성",
    lang: "ko",
    category: "professional",
    preview_url: "https://storage.googleapis.com/eleven-public-prod/database/workspace/70d7b643ae574688b481ad2842214f21/voices/PDoCXqBQFGsvfO0hNkEs/N8aRMeov18dFKyQFDDai.mp3",
    isFree: false
  },
  {
    id: "2gbExjiWDnG1DMGr81Bx",
    name: "Kyungduk Ko",
    gender: "남성",
    lang: "ko",
    category: "professional",
    preview_url: "https://storage.googleapis.com/eleven-public-prod/U7KdaWkZaONdVHjof2MQxGPrDtn1/voices/2gbExjiWDnG1DMGr81Bx/4764e2ec-d85d-4bc2-9c4f-ef901b6d95e7.mp3",
    isFree: false
  },
  {
    id: "airYK6ydeWdrJg6gyZA3",
    name: "Jeong-Ah,6 Versatile Styles,KoreanFemale",
    gender: "여성",
    lang: "ko",
    category: "professional",
    preview_url: "https://storage.googleapis.com/eleven-public-prod/database/workspace/4c633f09fef8438dbc3dcd92609545de/voices/airYK6ydeWdrJg6gyZA3/vqHYhWQGF9c4EY2Ba5Pp.mp3",
    isFree: false
  },
  {
    id: "1tDEBGOo8EqEPApM49eJ",
    name: "LEO Anime and Videogames-High Quality Voice",
    gender: "여성",
    lang: "ko",
    category: "professional",
    preview_url: "https://storage.googleapis.com/eleven-public-prod/database/workspace/09e71d7d3a9b4b12a719c34169fcf3f1/voices/1tDEBGOo8EqEPApM49eJ/7GWtIWNe2PVaphNAVQPZ.mp3",
    isFree: false
  },
  {
    id: "nbrxrAz3eYm9NgojrmFK",
    name: "Min-joon - Korean young adult male, 긍정적인 & intelligent versatile",
    gender: "남성",
    lang: "ko",
    category: "professional",
    preview_url: "https://storage.googleapis.com/eleven-public-prod/database/workspace/3f936b0326cc40958de5830ea3f6ea8f/voices/nbrxrAz3eYm9NgojrmFK/wwix04doakLQxQZC5KxM.mp3",
    isFree: false
  },
  {
    id: "7ZVPKvVmVZZERLd1Q6BS",
    name: "Min-jun - Calm and composed",
    gender: "남성",
    lang: "ko",
    category: "professional",
    preview_url: "https://storage.googleapis.com/eleven-public-prod/database/workspace/1da06ea679a54975ad96a2221fe6530d/voices/7ZVPKvVmVZZERLd1Q6BS/IDV0GgviwZsAt2W2DifJ.mp3",
    isFree: false
  },
  {
    id: "RTFg9niKcgGLDwa3RFlz",
    name: "Marc Aurèle - Sagesse Stoïque (Méditation & Livre Audio)",
    gender: "남성",
    lang: "ko",
    category: "professional",
    preview_url: "https://storage.googleapis.com/eleven-public-prod/database/workspace/447660a0d48745be9f618782b9398f9b/voices/RTFg9niKcgGLDwa3RFlz/I8eiiP3LMamDvo81XsJv.mp3",
    isFree: false
  },
  {
    id: "repzAAjoKlgcT2oOAIWt",
    name: "Nassim - Corporate Narration",
    gender: "남성",
    lang: "ko",
    category: "professional",
    preview_url: "https://storage.googleapis.com/eleven-public-prod/database/workspace/e2f30b97a1054e3da83a771cef30028b/voices/repzAAjoKlgcT2oOAIWt/ZDAfM8XUJ6GRuoiuV1PQ.mp3",
    isFree: false
  },
  {
    id: "zgqefOY5FPQ3bB7OZTVR",
    name: "Niraj - Hindi Narrator",
    gender: "남성",
    lang: "ko",
    category: "professional",
    preview_url: "https://storage.googleapis.com/eleven-public-prod/database/workspace/514d94e9241c48e8b7905375729c436f/voices/zgqefOY5FPQ3bB7OZTVR/e098PrFS03OESyoSgjxV.mp3",
    isFree: false
  },
  {
    id: "8MwPLtBplylvbrksiBOC",
    name: "Meditate with Chungman",
    gender: "여성",
    lang: "ko",
    category: "professional",
    preview_url: "https://storage.googleapis.com/eleven-public-prod/database/workspace/45fffd0f2aba46049b8063b8a82b67b2/voices/8MwPLtBplylvbrksiBOC/HEQsVbkvM4MytPPXY223.mp3",
    isFree: false
  },
  {
    id: "UEak6D6ywagH4tew29Ii",
    name: "MinHo Kim",
    gender: "남성",
    lang: "ko",
    category: "professional",
    preview_url: "https://storage.googleapis.com/eleven-public-prod/database/workspace/0a30c07de6b94cc3933f99e3ff8537c5/voices/UEak6D6ywagH4tew29Ii/Y0iSgOmLkhtxTQnQ6GPS.mp3",
    isFree: false
  },
  {
    id: "YBRudLRm83BV5Mazcr42",
    name: "Nobel Butler",
    gender: "남성",
    lang: "ko",
    category: "professional",
    preview_url: "https://storage.googleapis.com/eleven-public-prod/database/workspace/c88a0f15f1c940049e493feb6a659b55/voices/YBRudLRm83BV5Mazcr42/e5S1lbdQIHQ59tQyonW8.mp3",
    isFree: false
  },
  {
    id: "sf8Bpb1IU97NI9BHSMRf",
    name: "Rumi Oh",
    gender: "여성",
    lang: "ko",
    category: "professional",
    preview_url: "https://storage.googleapis.com/eleven-public-prod/database/workspace/71cd013d832b49ffbeb355d480d5353a/voices/sf8Bpb1IU97NI9BHSMRf/5Emj4Ccmi1oZzFWx7g20.mp3",
    isFree: false
  },
  {
    id: "ETPP7D0aZVdEj12Aa7ho",
    name: "Selly Han",
    gender: "여성",
    lang: "ko",
    category: "professional",
    preview_url: "https://storage.googleapis.com/eleven-public-prod/database/workspace/c8ce29f08913441b9f48c5841ed9df99/voices/ETPP7D0aZVdEj12Aa7ho/DONiknEwqUfxGc2bH1MP.mp3",
    isFree: false
  },
  {
    id: "WqVy7827vjE2r3jWvbnP",
    name: "Soo hyun",
    gender: "남성",
    lang: "ko",
    category: "professional",
    preview_url: "https://storage.googleapis.com/eleven-public-prod/database/workspace/57d5da017adf44a587be0e6741a5245b/voices/WqVy7827vjE2r3jWvbnP/R3bEq2jw48iQKlUw15Mx.mp3",
    isFree: false
  },
  {
    id: "ksaI0TCD9BstzEzlxj4q",
    name: "Seulki",
    gender: "여성",
    lang: "ko",
    category: "professional",
    preview_url: "https://storage.googleapis.com/eleven-public-prod/database/workspace/b10a4abd897343c8aa80ff543b86b7ce/voices/ksaI0TCD9BstzEzlxj4q/bizji0eQlVSfyOy39GQ7.mp3",
    isFree: false
  },
  {
    id: "KlstlYt9VVf3zgie2Oht",
    name: "Sola",
    gender: "여성",
    lang: "ko",
    category: "professional",
    preview_url: "https://storage.googleapis.com/eleven-public-prod/database/workspace/def38c85325740e5b455b13ed7cd4940/voices/KlstlYt9VVf3zgie2Oht/8KHJLJ2nRVY3BnfXm09h.mp3",
    isFree: false
  },
  {
    id: "ee2pDOfqzj2pBerZvUCH",
    name: "Rocco Robot",
    gender: "남성",
    lang: "ko",
    category: "professional",
    preview_url: "https://storage.googleapis.com/eleven-public-prod/database/workspace/4af5070bca234973ba91bbc4cc73bf1e/voices/ee2pDOfqzj2pBerZvUCH/qwQQmnGHLi3f9fevAdLz.mp3",
    isFree: false
  },
  {
    id: "4p0HBzAAGyju0nYfNntV",
    name: "Sunny",
    gender: "여성",
    lang: "ko",
    category: "professional",
    preview_url: "https://storage.googleapis.com/eleven-public-prod/database/workspace/c8ce29f08913441b9f48c5841ed9df99/voices/4p0HBzAAGyju0nYfNntV/uAZS7kmvUyn5e6Uq4ho1.mp3",
    isFree: false
  },
  {
    id: "RU7aSi6lT4uQBXMLgDxK",
    name: "TeddyNote",
    gender: "남성",
    lang: "ko",
    category: "professional",
    preview_url: "https://storage.googleapis.com/eleven-public-prod/database/user/eFj55IXkPIf6DwoWJkWcU80nK8u2/voices/RU7aSi6lT4uQBXMLgDxK/f459de5a-dedf-41de-953a-a488298f4066.mp3",
    isFree: false
  },
  {
    id: "v1is6KLMuZWgumQgKSOi",
    name: "Professional K-Actor Lee (Narration & Ads)",
    gender: "남성",
    lang: "ko",
    category: "professional",
    preview_url: "https://storage.googleapis.com/eleven-public-prod/database/workspace/a9e24fe91a74421fa4b8aef90ccfe5a0/voices/v1is6KLMuZWgumQgKSOi/MtuKbJgvILGkvpdWxLCm.mp3",
    isFree: false
  },
  {
    id: "0mlAtfsvMzFpppUuNWkV",
    name: "Teo",
    gender: "남성",
    lang: "ko",
    category: "professional",
    preview_url: "https://storage.googleapis.com/eleven-public-prod/database/workspace/8ad625c6864841489f1a666035f072ac/voices/0mlAtfsvMzFpppUuNWkV/a2d65ada-50ff-4ca5-903b-40a52cfcc088.mp3",
    isFree: false
  },
  {
    id: "CxErO97xpQgQXYmapDKX",
    name: "Theo - 따뜻한, Smooth and Soft",
    gender: "남성",
    lang: "ko",
    category: "professional",
    preview_url: "https://storage.googleapis.com/eleven-public-prod/database/workspace/143a58485a2242a4bb727baf740ec1af/voices/CxErO97xpQgQXYmapDKX/Bbiz0wPheiDJ0CmN8nIv.mp3",
    isFree: false
  },
  {
    id: "jB108zg64sTcu1kCbN9L",
    name: "Zeus Epic",
    gender: "남성",
    lang: "ko",
    category: "professional",
    preview_url: "https://storage.googleapis.com/eleven-public-prod/custom/voices/jB108zg64sTcu1kCbN9L/haoyTB2GmZRFKTBMZptk.mp3",
    isFree: false
  },
  {
    id: "4JJwo477JUAx3HV0T7n7",
    name: "Yohan Koo - Encouraging, Clear and Airy",
    gender: "남성",
    lang: "ko",
    category: "professional",
    preview_url: "https://storage.googleapis.com/eleven-public-prod/database/workspace/d04bfbd4c7cb450db49e122473150f1d/voices/4JJwo477JUAx3HV0T7n7/tHnNNBfrYAs43momAwan.mp3",
    isFree: false
  },
  {
    id: "xi3rF0t7dg7uN2M0WUhr",
    name: "Yuna",
    gender: "여성",
    lang: "ko",
    category: "professional",
    preview_url: "https://storage.googleapis.com/eleven-public-prod/database/workspace/a65d7893077c496f9d018378417867c1/voices/xi3rF0t7dg7uN2M0WUhr/qeHZrIyLqK0wse1m8jWV.mp3",
    isFree: false
  },
  {
    id: "m3gJBS8OofDJfycyA2Ip",
    name: "Taehyung",
    gender: "남성",
    lang: "ko",
    category: "professional",
    preview_url: "https://storage.googleapis.com/eleven-public-prod/database/workspace/ce83e07047d547a78196bdc75c06b215/voices/m3gJBS8OofDJfycyA2Ip/SlpqQHWbsnW8SRSMhlHO.mp3",
    isFree: false
  },
  {
    id: "WzMnDIgiICcj1oXbUBO0",
    name: "ai.samhottman (subscribe youtube 샘호트만)",
    gender: "남성",
    lang: "ko",
    category: "professional",
    preview_url: "https://storage.googleapis.com/eleven-public-prod/database/workspace/99ea539eb3604c899bb6d95abfdbedc7/voices/WzMnDIgiICcj1oXbUBO0/TmuPwixYJC5GyvxuNemn.mp3",
    isFree: false
  },
  {
    id: "3M7YFUPVEFXk4trCZwLh",
    name: "kai - korean male trustworthy voice",
    gender: "남성",
    lang: "ko",
    category: "professional",
    preview_url: "https://storage.googleapis.com/eleven-public-prod/database/workspace/079e1563f7dc427d80af03f8a00aea00/voices/3M7YFUPVEFXk4trCZwLh/CnwrPDNkV7UyTfza5iYa.mp3",
    isFree: false
  },
  {
    id: "mYk0rAapHek2oTw18z8x",
    name: "salang",
    gender: "여성",
    lang: "ko",
    category: "professional",
    preview_url: "https://storage.googleapis.com/eleven-public-prod/database/workspace/4bb8d728d1a64e88abb13ca37a20f41a/voices/mYk0rAapHek2oTw18z8x/P4dYrthsu8sCz6v1b5FB.mp3",
    isFree: false
  },
  {
    id: "N6HmBxkx9SyAJcrnhGZv",
    name: "​Mario - 부드러운 & 차분한",
    gender: "남성",
    lang: "ko",
    category: "professional",
    preview_url: "https://storage.googleapis.com/eleven-public-prod/database/workspace/bfb4c4401a144c1a89a3f050bf5483cc/voices/N6HmBxkx9SyAJcrnhGZv/c3e3829f-32c5-426e-a2f5-85c009a8ad4b.mp3",
    isFree: false
  },
  {
    id: "2nPvjIokdjfzqfMeVwKz",
    name: "세라- 차분하고 친절함",
    gender: "여성",
    lang: "ko",
    category: "professional",
    preview_url: "https://storage.googleapis.com/eleven-public-prod/database/workspace/9b069fb224fd4cb2812c7ecf77eca3aa/voices/2nPvjIokdjfzqfMeVwKz/5bc6c084-88e8-4a76-9073-92fa44230784.mp3",
    isFree: false
  },
  {
    id: "Ir7oQcBXWiq4oFGROCfj",
    name: "taemin",
    gender: "남성",
    lang: "ko",
    category: "professional",
    preview_url: "https://storage.googleapis.com/eleven-public-prod/database/user/BlMYyuXiNXRBDqQxiL2uKAXoJQs2/voices/Ir7oQcBXWiq4oFGROCfj/yOXjHxSYxHDMaaqj3dxL.mp3",
    isFree: false
  },
  {
    id: "prgs92xTdxeczorJi7ez",
    name: "해찬 HAECHAN",
    gender: "남성",
    lang: "ko",
    category: "professional",
    preview_url: "https://storage.googleapis.com/eleven-public-prod/database/workspace/2baeccdf83a74ed989c7d4178e7edb29/voices/prgs92xTdxeczorJi7ez/5b722142-7240-4e42-b15b-236562b0adf2.mp3",
    isFree: false
  },
  {
    id: "6Ezg9LQ453osVlR62RFI",
    name: "윤제(Yunjeh)-부드러운 남성(Korean, Soft, Calm)",
    gender: "남성",
    lang: "ko",
    category: "professional",
    preview_url: "https://storage.googleapis.com/eleven-public-prod/database/workspace/ac41c74f270d4bdca53ea860f483c911/voices/6Ezg9LQ453osVlR62RFI/uOmxvB0Avq4xBEQBDjT6.mp3",
    isFree: false
  },
  {
    id: "JxIGrv4AVuvbo1Dxzryu",
    name: "박현미 역사노트",
    gender: "여성",
    lang: "ko",
    category: "professional",
    preview_url: "https://storage.googleapis.com/eleven-public-prod/database/workspace/17c5850ee7144ba4b14effef40d40754/voices/JxIGrv4AVuvbo1Dxzryu/543d8649-b6f4-4380-a670-94871b4fdba2.mp3",
    isFree: false
  },
  {
    id: "BbsagRO6ohd8MKPS2Ob0",
    name: "진건 송",
    gender: "남성",
    lang: "ko",
    category: "professional",
    preview_url: "https://storage.googleapis.com/eleven-public-prod/database/user/DKto1gNuG4avSK2jIgvUZCcuJqG2/voices/BbsagRO6ohd8MKPS2Ob0/sHiGQcmygSSDVUTzuKjA.mp3",
    isFree: false
  },
  {
    id: "bciERhbhQhAIWwvnQA7H",
    name: "Seongmin Yoo - Optimistic and Clear",
    gender: "남성",
    lang: "ko",
    category: "professional",
    preview_url: "https://storage.googleapis.com/eleven-public-prod/database/workspace/082e39256a4b49179cc477251cb79d4d/voices/bciERhbhQhAIWwvnQA7H/fa035e12-69aa-42bf-87ef-f26737855a17.mp3",
    isFree: false
  },
  {
    id: "MpbDJfQJUYUnp0i1QvOZ",
    name: "Hunmin - 차분한, Soft and Clear",
    gender: "남성",
    lang: "ko",
    category: "professional",
    preview_url: "https://storage.googleapis.com/eleven-public-prod/database/workspace/b9537d379c0246da8421e4272d60446f/voices/MpbDJfQJUYUnp0i1QvOZ/03375f3c-1bf0-4207-899a-949fee5f0304.mp3",
    isFree: false
  },
  {
    id: "ZcZcEsYxXAIc3nNSev1H",
    name: "Jaedon Ahn - 굵은, Neutral and Clear",
    gender: "남성",
    lang: "ko",
    category: "professional",
    preview_url: "https://storage.googleapis.com/eleven-public-prod/0LTdLm4tfth9Y0BTzYzict5IE8F2/voices/ZcZcEsYxXAIc3nNSev1H/c43ee333-dd55-4675-a6c2-532e13bf135a.mp3",
    isFree: false
  },
  {
    id: "tIXHSlSWOafJawXSV1g4",
    name: "Miso Choi - Calm and Positive",
    gender: "여성",
    lang: "ko",
    category: "professional",
    preview_url: "https://storage.googleapis.com/eleven-public-prod/database/workspace/58405b8800c1402790e3168023d93d69/voices/tIXHSlSWOafJawXSV1g4/szuGxv22dIQ2sQCw3arv.mp3",
    isFree: false
  },
  {
    id: "U1cJYS4EdbaHmfR7YzHd",
    name: "Minho - 외교적인, Clear and Steady",
    gender: "남성",
    lang: "ko",
    category: "professional",
    preview_url: "https://storage.googleapis.com/eleven-public-prod/database/workspace/57d5da017adf44a587be0e6741a5245b/voices/U1cJYS4EdbaHmfR7YzHd/nhwv2FK5os9ccZDvfsUM.mp3",
    isFree: false
  },
  {
    id: "DMkRitQrfpiddSQT5adl",
    name: "Jjeong - 따뜻한, Calm and Measured",
    gender: "여성",
    lang: "ko",
    category: "professional",
    preview_url: "https://storage.googleapis.com/eleven-public-prod/database/workspace/6a804d3c699b4c4694857558680b702f/voices/DMkRitQrfpiddSQT5adl/aece708d-2749-4885-8b42-35194c49bd86.mp3",
    isFree: false
  }
];
const FREE_VOICE_IDS = /* @__PURE__ */ new Set();

function supportsTimestamps(modelKey) {
  if (!modelKey) return false;
  if (modelKey.startsWith("cloud-tts-chirp")) return false;
  return modelKey.startsWith("elevenlabs") || modelKey.startsWith("cloud-tts");
}
let _elevenLabsVoiceCache = {
  voices: null,
  ts: 0
};

function registerTtsHandlers(store2, mainWindow2) {
  function notifyCredits(credits) {
    if (credits) mainWindow2?.webContents?.send("credits-updated", credits);
  }
  ipcMain.handle("tts:cancel", async () => {
    return {
      success: cancelTts()
    };
  });
  ipcMain.handle("tts:generate", async (_, {
    text,
    provider,
    options,
    projectId
  }) => {
    const userId = store2.get("saas_user_id");
    if (!userId) return {
      success: false,
      error: "SaaS 로그인이 필요합니다."
    };
    const config = resolveSaasProxyConfig("tts", provider, userId);
    if (!config) return {
      success: false,
      error: "TTS 설정을 찾을 수 없습니다."
    };
    if (config.success === false) return config;
    const isPreview = options?.feature === "음성 미리듣기";
    const withTs = !isPreview && supportsTimestamps(provider);
    const mergedOptions = withTs ? {
      ...options,
      with_timestamps: true
    } : options;
    const result = await generateVoice(config, text, mergedOptions, projectId);
    if (result?.credits) notifyCredits(result.credits);
    return result;
  });
  ipcMain.handle("tts:getVoices", async (_, providerOrObj) => {
    const provider = typeof providerOrObj === "string" ? providerOrObj : providerOrObj?.provider;
    const language = typeof providerOrObj === "string" ? "한국어" : providerOrObj?.language || "한국어";
    const resolvedProvider = getVoiceProvider(provider) || provider;
    const googleVoicesByLang = {
      "한국어": googleKoreanVoices,
      "영어": googleEnglishVoices,
      "일본어": googleJapaneseVoices
    };
    if (provider === "cloud-tts-chirp") {
      const chirpVoicesByLang = {
        "한국어": chirpKoreanVoices,
        "영어": chirpEnglishVoices,
        "일본어": chirpJapaneseVoices
      };
      return {
        success: true,
        voices: chirpVoicesByLang[language] || chirpKoreanVoices
      };
    }
    if (resolvedProvider === "elevenlabs") {
      const userId = store2.get("saas_user_id");
      const fallbackVoices = elevenLabsVoices.map((v) => ({
        ...v,
        isFree: FREE_VOICE_IDS.has(v.id)
      }));
      if (!userId) return {
        success: true,
        voices: fallbackVoices
      };
      const now = Date.now();
      if (_elevenLabsVoiceCache.voices && now - _elevenLabsVoiceCache.ts < 5 * 60 * 1e3) {
        return {
          success: true,
          voices: _elevenLabsVoiceCache.voices
        };
      }
      const result = await proxyGetVoices(userId, "elevenlabs");
      if (!result.success || !result.voices?.length) {
        return {
          success: true,
          voices: fallbackVoices,
          fallback: true
        };
      }
      _elevenLabsVoiceCache = {
        voices: result.voices,
        ts: now
      };
      return result;
    }
    const voiceMap = {
      google: googleVoicesByLang[language] || googleKoreanVoices,
      "gemini-tts": geminiTtsVoices
    };
    const voices = voiceMap[resolvedProvider];
    if (voices) return {
      success: true,
      voices
    };
    return {
      success: false,
      error: "지원하지 않는 제공자입니다."
    };
  });
  ipcMain.handle("tts:fetchPreviewUrl", async (_, {
    url
  }) => {
    try {
      const response = await fetch(url);
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const buffer = Buffer.from(await response.arrayBuffer());
      let contentType = response.headers.get("content-type") || "";
      if (!contentType.startsWith("audio/")) {
        contentType = url.includes(".mp3") ? "audio/mpeg" : url.includes(".wav") ? "audio/wav" : "audio/mpeg";
      }
      console.log("[tts:fetchPreviewUrl]", url.slice(0, 80), "| content-type:", response.headers.get("content-type"), "→", contentType, "| size:", buffer.length);
      return {
        success: true,
        audioDataUrl: `data:${contentType};base64,${buffer.toString("base64")}`
      };
    } catch (err) {
      console.error("[tts:fetchPreviewUrl] 에러:", err);
      return {
        success: false,
        error: err.message
      };
    }
  });
  ipcMain.handle("tts:getPreviewCache", async (_, {
    voiceModelId,
    voiceId
  }) => {
    console.log("[tts:getPreviewCache] 요청:", {
      voiceModelId,
      voiceId
    });
    try {
      const cacheDir = join(app.getPath("userData"), "voice_previews");
      await mkdir(cacheDir, {
        recursive: true
      });
      const isWavProvider = voiceModelId === "gemini-tts";
      const cacheExt = isWavProvider ? ".wav" : ".mp3";
      const cacheMime = isWavProvider ? "audio/wav" : "audio/mpeg";
      const cacheFileName = `${voiceModelId}_${voiceId}${cacheExt}`.replace(/[^a-zA-Z0-9_.-]/g, "_");
      const cachePath = join(cacheDir, cacheFileName);
      const bundledCacheDir = join(
        app.isPackaged ? process.resourcesPath : app.getAppPath(),
        "resources",
        "voice_previews"
      );
      const bundledCachePath = join(bundledCacheDir, cacheFileName);
      const resolvedPath = existsSync(bundledCachePath) ? bundledCachePath : existsSync(cachePath) ? cachePath : null;
      console.log("[tts:getPreviewCache] 캐시 경로:", resolvedPath || cachePath, "존재:", !!resolvedPath);
      if (resolvedPath) {
        const audioBuffer = await readFile(resolvedPath);
        const audioDataUrl2 = `data:${cacheMime};base64,` + audioBuffer.toString("base64");
        return {
          success: true,
          cached: true,
          audioDataUrl: audioDataUrl2
        };
      }
      const userId = store2.get("saas_user_id");
      if (!userId) return {
        success: false,
        error: "SaaS 로그인이 필요합니다."
      };
      const config = resolveSaasProxyConfig("tts", voiceModelId, userId);
      console.log("[tts:getPreviewCache] config:", config);
      if (!config) return {
        success: false,
        error: "TTS 설정을 찾을 수 없습니다."
      };
      if (config.success === false) {
        console.log("[tts:getPreviewCache] config 에러:", config.error);
        return config;
      }
      const previewTextByLang = voiceId.startsWith("en-US-") ? "Did you know the secret to YouTube success? The first 10 seconds are the key." : voiceId.startsWith("ja-JP-") ? "YouTubeで成功する方法をご存知ですか？最初の10秒が鍵なんです。" : "유튜브 성공하는 방법 알고 계셨나요? 첫 10초가 핵심이에요.";
      console.log("[tts:getPreviewCache] generateVoice 호출:", {
        provider: config.provider,
        voiceId
      });
      const result = await generateVoice(config, previewTextByLang, {
        voice: voiceId,
        voiceTone: "",
        feature: "음성 미리듣기"
      });
      if (!result.success) return result;
      let audioDataUrl = result.audioDataUrl;
      if (audioDataUrl) {
        const base64Data = audioDataUrl.split(",")[1];
        await writeFile(cachePath, Buffer.from(base64Data, "base64"));
      } else if (result.filePath) {
        const {
          copyFile
        } = await import("fs/promises");
        await copyFile(result.filePath, cachePath);
        const audioBuffer = await readFile(cachePath);
        audioDataUrl = `data:${cacheMime};base64,` + audioBuffer.toString("base64");
      }
      return {
        success: true,
        cached: false,
        audioDataUrl
      };
    } catch (error) {
      console.error("[tts:getPreviewCache] 에러:", error);
      return {
        success: false,
        error: error.message
      };
    }
  });
  ipcMain.handle("tts:batchGeneratePreviews", async (_, {
    voiceModelIds
  }) => {
    const {
      BrowserWindow: BrowserWindow2
    } = await import("electron");
    const sendProgress = (data) => {
      const win = BrowserWindow2.getAllWindows()[0];
      if (win) win.webContents.send("tts:batchPreviewProgress", data);
    };
    const userId = store2.get("saas_user_id");
    const cacheDir = join(app.getPath("userData"), "voice_previews");
    await mkdir(cacheDir, {
      recursive: true
    });
    const bundledCacheDir = join(process.resourcesPath, "resources", "voice_previews");
    const results = {
      total: 0,
      generated: 0,
      skipped: 0,
      failed: 0,
      errors: []
    };
    for (const voiceModelId of voiceModelIds) {
      let voices = [];
      const resolvedProvider = getVoiceProvider(voiceModelId);
      if (resolvedProvider === "elevenlabs") {
        if (!userId) {
          sendProgress({
            status: "skip",
            voiceModelId,
            reason: "로그인 필요"
          });
          continue;
        }
        const result = await proxyGetVoices(userId, "elevenlabs");
        voices = result.voices || [];
      } else if (voiceModelId === "cloud-tts-chirp") {
        const language = store2.get("scriptLanguage") || "한국어";
        const chirpMap = {
          "한국어": chirpKoreanVoices,
          "영어": chirpEnglishVoices,
          "일본어": chirpJapaneseVoices
        };
        voices = chirpMap[language] || chirpKoreanVoices;
      } else if (resolvedProvider === "google") {
        const language = store2.get("scriptLanguage") || "한국어";
        const langMap = {
          "한국어": googleKoreanVoices,
          "영어": googleEnglishVoices,
          "일본어": googleJapaneseVoices
        };
        voices = langMap[language] || googleKoreanVoices;
      } else if (resolvedProvider === "gemini-tts") {
        voices = geminiTtsVoices;
      } else {
        continue;
      }
      results.total += voices.length;
      for (let i = 0; i < voices.length; i++) {
        const voice = voices[i];
        const isWavProvider = voiceModelId === "gemini-tts";
        const cacheExt = isWavProvider ? ".wav" : ".mp3";
        const cacheFileName = `${voiceModelId}_${voice.id}${cacheExt}`.replace(/[^a-zA-Z0-9_.-]/g, "_");
        const cachePath = join(cacheDir, cacheFileName);
        const bundledCachePath = join(bundledCacheDir, cacheFileName);
        if (existsSync(bundledCachePath) || existsSync(cachePath)) {
          results.skipped++;
          sendProgress({
            status: "skip",
            voiceModelId,
            voiceId: voice.id,
            name: voice.name,
            current: i + 1,
            total: voices.length,
            results
          });
          continue;
        }
        const config = resolveSaasProxyConfig("tts", voiceModelId, userId);
        if (!config || config.success === false) {
          results.failed++;
          results.errors.push(`${voice.name}: config 없음`);
          sendProgress({
            status: "fail",
            voiceModelId,
            voiceId: voice.id,
            name: voice.name,
            error: "config 없음",
            current: i + 1,
            total: voices.length,
            results
          });
          continue;
        }
        try {
          const previewText = voice.id.startsWith("en-US-") ? "Did you know the secret to YouTube success? The first 10 seconds are the key." : voice.id.startsWith("ja-JP-") ? "YouTubeで成功する方法をご存知ですか？最初の10秒が鍵なんです。" : "유튜브 성공하는 방법 알고 계셨나요? 첫 10초가 핵심이에요.";
          sendProgress({
            status: "generating",
            voiceModelId,
            voiceId: voice.id,
            name: voice.name,
            current: i + 1,
            total: voices.length,
            results
          });
          const result = await generateVoice(config, previewText, {
            voice: voice.id,
            voiceTone: "",
            feature: "음성 미리듣기"
          });
          if (!result.success) {
            results.failed++;
            results.errors.push(`${voice.name}: ${result.error}`);
            sendProgress({
              status: "fail",
              voiceModelId,
              voiceId: voice.id,
              name: voice.name,
              error: result.error,
              current: i + 1,
              total: voices.length,
              results
            });
            continue;
          }
          if (result.audioDataUrl) {
            const base64Data = result.audioDataUrl.split(",")[1];
            await writeFile(cachePath, Buffer.from(base64Data, "base64"));
          } else if (result.filePath) {
            const {
              copyFile
            } = await import("fs/promises");
            await copyFile(result.filePath, cachePath);
          }
          results.generated++;
          sendProgress({
            status: "done",
            voiceModelId,
            voiceId: voice.id,
            name: voice.name,
            current: i + 1,
            total: voices.length,
            results
          });
          await new Promise((r) => setTimeout(r, 1e3));
        } catch (err) {
          results.failed++;
          results.errors.push(`${voice.name}: ${err.message}`);
          sendProgress({
            status: "fail",
            voiceModelId,
            voiceId: voice.id,
            name: voice.name,
            error: err.message,
            current: i + 1,
            total: voices.length,
            results
          });
        }
      }
    }
    sendProgress({
      status: "complete",
      results
    });
    return {
      success: true,
      results
    };
  });
}
const ALLOWED_LIBRARY_TYPES = ["thumbnails", "scripts", "media"];

function isValidType(type) {
  return ALLOWED_LIBRARY_TYPES.includes(type);
}

function registerLibraryHandlers(store2) {
  ipcMain.handle("library:save", async (_, {
    type,
    data
  }) => {
    try {
      if (!isValidType(type)) {
        console.warn("[보안] 허용되지 않은 library type:", type);
        return {
          success: false,
          error: "허용되지 않은 타입입니다."
        };
      }
      const library = store2.get(`library.${type}`, []);
      if (library.length >= 20) {
        library.pop();
      }
      library.unshift({
        ...data,
        id: `${type}_${Date.now()}`,
        createdAt: ( /* @__PURE__ */ new Date()).toISOString()
      });
      store2.set(`library.${type}`, library);
      return {
        success: true
      };
    } catch (error) {
      console.error("[library] 라이브러리 저장 에러:", error);
      return {
        success: false,
        error: error.message
      };
    }
  });
  ipcMain.handle("library:getList", async (_, type) => {
    if (!isValidType(type)) return [];
    return store2.get(`library.${type}`, []);
  });
  ipcMain.handle("library:get", async (_, {
    type,
    id
  }) => {
    if (!isValidType(type)) return null;
    const library = store2.get(`library.${type}`, []);
    return library.find((item) => item.id === id) || null;
  });
  ipcMain.handle("library:delete", async (_, {
    type,
    id
  }) => {
    try {
      if (!isValidType(type)) {
        return {
          success: false,
          error: "허용되지 않은 타입입니다."
        };
      }
      const library = store2.get(`library.${type}`, []);
      const filtered = library.filter((item) => item.id !== id);
      store2.set(`library.${type}`, filtered);
      return {
        success: true
      };
    } catch (error) {
      console.error("[library] 라이브러리 삭제 에러:", error);
      return {
        success: false,
        error: error.message
      };
    }
  });
}
let saveMutex = Promise.resolve();

function registerProjectHandlers(store2) {
  ipcMain.handle("project:recoverImages", async (_, {
    projectId,
    imageMapping
  }) => {
    try {
      const projects = store2.get("projects", []);
      const projectIdx = projects.findIndex((p) => p.id === projectId);
      if (projectIdx < 0) {
        return {
          success: false,
          error: "프로젝트를 찾을 수 없습니다."
        };
      }
      const project = projects[projectIdx];
      if (!project.media) project.media = {};
      if (!project.media.chapterMedia) project.media.chapterMedia = {};
      let insertedCount = 0;
      for (const {
          sceneKey,
          filePath
        }
        of imageMapping) {
        try {
          const check = validatePath(filePath);
          if (!check.valid) {
            console.warn(`[보안] recoverImages ${sceneKey} 경로 차단:`, check.error);
            continue;
          }
          const buffer = await readFile(check.resolved);
          const base64 = buffer.toString("base64");
          if (!project.media.chapterMedia[sceneKey]) {
            project.media.chapterMedia[sceneKey] = {};
          }
          project.media.chapterMedia[sceneKey].image = {
            base64,
            filePath,
            recoveredAt: ( /* @__PURE__ */ new Date()).toISOString()
          };
          insertedCount++;
        } catch (err) {
          console.log(`[recoverImages] ${sceneKey} 실패:`, err.message);
        }
      }
      project.updatedAt = ( /* @__PURE__ */ new Date()).toISOString();
      projects[projectIdx] = project;
      store2.set("projects", projects);
      return {
        success: true,
        insertedCount
      };
    } catch (error) {
      console.error("[project:recoverImages] 에러:", error);
      return {
        success: false,
        error: error.message
      };
    }
  });
  ipcMain.handle("project:save", async (_, projectData) => {
    const result = await new Promise((resolve2) => {
      saveMutex = saveMutex.then(async () => {
        resolve2(await _doSaveProject(store2, projectData));
      }).catch((err) => {
        console.error("[project:save] mutex 내부 에러:", err);
        resolve2({
          success: false,
          error: err.message
        });
      });
    });
    return result;
  });
  ipcMain.handle("project:getList", async () => {
    try {
      return store2.get("projects", []).map((p) => {
        const thumbPath = p.thumbnail?.generatedImage?.thumbPath || null;
        const filePath = p.thumbnail?.generatedImage?.filePath || null;
        const sel = p.thumbnail?.selectedOption || "A";
        const selectedTitle = sel === "A" ? p.thumbnail?.optionA?.title : p.thumbnail?.optionB?.title;
        return {
          id: p.id,
          name: selectedTitle || p.name,
          status: p.status,
          createdAt: p.createdAt,
          updatedAt: p.updatedAt,
          thumbPath,
          filePath
        };
      });
    } catch (error) {
      console.error("[project:getList] 에러:", error);
      return [];
    }
  });
  ipcMain.handle("project:get", async (_, id) => {
    try {
      return store2.get("projects", []).find((p) => p.id === id) || null;
    } catch (error) {
      console.error("[project:get] 에러:", error);
      return null;
    }
  });
  ipcMain.handle("project:setTopic", async (_, topic) => {
    setCurrentTopic(topic || "");
    return {
      success: true
    };
  });
  ipcMain.handle("project:delete", async (_, id) => {
    try {
      const projects = store2.get("projects", []);
      const projectToDelete = projects.find((p) => p.id === id);
      let deletedFiles = 0;
      if (projectToDelete) {
        const filesToDelete = [];
        for (const optKey of ["optionA", "optionB"]) {
          const opt = projectToDelete.thumbnail?.[optKey];
          if (opt?.filePath) filesToDelete.push(opt.filePath);
          if (opt?.thumbPath) filesToDelete.push(opt.thumbPath);
        }
        const genImg = projectToDelete.thumbnail?.generatedImage;
        if (genImg?.filePath) filesToDelete.push(genImg.filePath);
        if (genImg?.thumbPath) filesToDelete.push(genImg.thumbPath);
        const thumbHistory = projectToDelete.thumbnail?.imageHistory || [];
        for (const h of thumbHistory) {
          if (h?.filePath) filesToDelete.push(h.filePath);
        }
        const chapterMedia = projectToDelete.media?.chapterMedia || {};
        for (const key of Object.keys(chapterMedia)) {
          const media = chapterMedia[key];
          if (media?.image?.filePath) filesToDelete.push(media.image.filePath);
          if (media?.image?.thumbPath) filesToDelete.push(media.image.thumbPath);
          if (media?.audio?.filePath) filesToDelete.push(media.audio.filePath);
          if (media?.video?.filePath) filesToDelete.push(media.video.filePath);
        }
        const imgHistory = projectToDelete.media?.imageHistory || {};
        for (const key of Object.keys(imgHistory)) {
          for (const h of imgHistory[key] || []) {
            if (h?.filePath) filesToDelete.push(h.filePath);
          }
        }
        const audHistory = projectToDelete.media?.audioHistory || {};
        for (const key of Object.keys(audHistory)) {
          for (const h of audHistory[key] || []) {
            if (h?.filePath) filesToDelete.push(h.filePath);
          }
        }
        const uniqueFiles = [...new Set(filesToDelete.filter(Boolean))];
        for (const filePath of uniqueFiles) {
          try {
            if (existsSync(filePath)) {
              await unlink(filePath);
              deletedFiles++;
            }
          } catch (fileErr) {
            console.warn(`[project:delete] 파일 삭제 실패 (무시): ${filePath}`, fileErr.message);
          }
        }
        console.log(`[project:delete] 파일 삭제 대상: ${uniqueFiles.length}개, 실제 삭제: ${deletedFiles}개`);
      }
      try {
        const {
          rm: rm2
        } = await import("fs/promises");
        const {
          getUserBase: getUserBase2
        } = await Promise.resolve().then(() => projectPaths);
        const projFolder = join(getUserBase2(), id);
        if (existsSync(projFolder)) {
          await rm2(projFolder, {
            recursive: true,
            force: true
          });
          console.log(`[project:delete] 프로젝트 폴더 삭제: ${projFolder}`);
        }
      } catch (folderErr) {
        console.warn("[project:delete] 폴더 삭제 실패 (무시):", folderErr.message);
      }
      const filtered = projects.filter((p) => p.id !== id);
      store2.set("projects", filtered);
      console.log(`[project:delete] 프로젝트 삭제 완료: ${id}, 파일 ${deletedFiles}개 삭제`);
      return {
        success: true,
        deletedFiles
      };
    } catch (error) {
      console.error("[project:delete] 에러:", error);
      return {
        success: false,
        error: error.message
      };
    }
  });
  ipcMain.handle("project:migrateImages", async () => {
    try {
      if (store2.get("imageMigrationDone", false)) {
        return {
          success: true,
          migrated: 0
        };
      }
      const projects = store2.get("projects", []);
      let migratedCount = 0;
      for (let i = 0; i < projects.length; i++) {
        const p = projects[i];
        let updated = false;
        for (const optKey of ["optionA", "optionB"]) {
          const opt = p.thumbnail?.[optKey];
          if (opt?.filePath && !opt?.thumbPath && existsSync(opt.filePath)) {
            try {
              const thumbPath = opt.filePath.replace(/\.(png|jpg|jpeg|webp)$/i, "_sm.jpg");
              await sharp(opt.filePath).resize(320, 180, {
                fit: "cover"
              }).jpeg({
                quality: 80
              }).toFile(thumbPath);
              projects[i].thumbnail[optKey].thumbPath = thumbPath;
              updated = true;
              migratedCount++;
              console.log(`[migrateImages] 썸네일 생성: ${thumbPath}`);
            } catch (err) {
              console.warn(`[migrateImages] 썸네일 생성 실패: ${opt.filePath}`, err.message);
            }
          }
        }
        const chapterMedia = p.media?.chapterMedia || {};
        for (const key of Object.keys(chapterMedia)) {
          const img = chapterMedia[key]?.image;
          if (img?.filePath && !img?.thumbPath && existsSync(img.filePath)) {
            try {
              const thumbPath = img.filePath.replace(/\.(png|jpg|jpeg|webp)$/i, "_sm.jpg");
              await sharp(img.filePath).resize(320, 180, {
                fit: "cover"
              }).jpeg({
                quality: 80
              }).toFile(thumbPath);
              projects[i].media.chapterMedia[key].image.thumbPath = thumbPath;
              updated = true;
              migratedCount++;
              console.log(`[migrateImages] 씬 이미지 썸네일 생성: ${thumbPath}`);
            } catch (err) {
              console.warn(`[migrateImages] 썸네일 생성 실패: ${img.filePath}`, err.message);
            }
          }
        }
        if (updated) {
          projects[i].updatedAt = ( /* @__PURE__ */ new Date()).toISOString();
        }
      }
      if (migratedCount > 0) {
        store2.set("projects", projects);
      }
      store2.set("imageMigrationDone", true);
      console.log(`[project:migrateImages] 완료: ${migratedCount}개 썸네일 생성`);
      return {
        success: true,
        migrated: migratedCount
      };
    } catch (error) {
      console.error("[project:migrateImages] 에러:", error);
      return {
        success: false,
        error: error.message
      };
    }
  });
}
async function _doSaveProject(store2, projectData) {
  try {
    const cleaned = JSON.parse(JSON.stringify(projectData));
    if (!cleaned.id) {
      const now2 = /* @__PURE__ */ new Date();
      const pad = (n, len = 2) => String(n).padStart(len, "0");
      cleaned.id = `proj-${now2.getFullYear()}${pad(now2.getMonth() + 1)}${pad(now2.getDate())}-${pad(now2.getHours())}${pad(now2.getMinutes())}${pad(now2.getSeconds())}-${pad(now2.getMilliseconds(), 3)}`;
      console.warn("[project:save] projectId 없어서 자동 생성:", cleaned.id);
    }
    for (const optKey of ["optionA", "optionB"]) {
      const opt = cleaned.thumbnail?.[optKey];
      if (opt?.filePath && opt?.imageData) delete opt.imageData;
    }
    if (cleaned.thumbnail?.generatedImage?.imageData && cleaned.thumbnail?.generatedImage?.filePath) {
      delete cleaned.thumbnail.generatedImage.imageData;
    }
    if (Array.isArray(cleaned.thumbnail?.imageHistory)) {
      const {
        getProjectDir: getProjectDir2
      } = await Promise.resolve().then(() => projectPaths);
      const thumbDir = await getProjectDir2(cleaned.id, "thumbnails");
      let thumbDirCreated = true;
      for (let i = 0; i < cleaned.thumbnail.imageHistory.length; i++) {
        const h = cleaned.thumbnail.imageHistory[i];
        const b64 = h?.base64 || h?.imageData;
        if (!b64) continue;
        if (h.filePath) {
          delete h.base64;
          delete h.imageData;
        } else {
          try {
            if (!thumbDirCreated) {
              await mkdir(thumbDir, {
                recursive: true
              });
              thumbDirCreated = true;
            }
            const fp = join(thumbDir, `hist_thumb_${Date.now()}_${i}.png`);
            await writeFile(fp, Buffer.from(b64, "base64"));
            h.filePath = fp;
            delete h.base64;
            delete h.imageData;
          } catch {
            delete h.base64;
            delete h.imageData;
          }
        }
      }
    }
    const chapterMedia = cleaned.media?.chapterMedia || {};
    for (const key of Object.keys(chapterMedia)) {
      const img = chapterMedia[key]?.image;
      if (img?.filePath && img?.imageData) delete img.imageData;
      if (img?.filePath && img?.base64) delete img.base64;
    }
    const imgHistory = cleaned.media?.imageHistory || {};
    const {
      getProjectDir: getImgDir
    } = await Promise.resolve().then(() => projectPaths);
    const historyDir = await getImgDir(cleaned.id, "images");
    let needsMkdir = false;
    for (const key of Object.keys(imgHistory)) {
      if (!Array.isArray(imgHistory[key])) continue;
      for (let i = 0; i < imgHistory[key].length; i++) {
        const h = imgHistory[key][i];
        if (!h?.base64) continue;
        if (h.filePath) {
          delete h.base64;
        } else {
          try {
            if (needsMkdir) {
              await mkdir(historyDir, {
                recursive: true
              });
              needsMkdir = false;
            }
            const filename = `hist_${Date.now()}_${key}_${i}.png`;
            const fp = join(historyDir, filename);
            await writeFile(fp, Buffer.from(h.base64, "base64"));
            h.filePath = fp;
            delete h.base64;
          } catch (saveErr) {
            console.warn(`[project:save] 히스토리 이미지 저장 실패 (base64 제거):`, saveErr.message);
            delete h.base64;
          }
        }
      }
    }
    for (const key of Object.keys(chapterMedia)) {
      const aud = chapterMedia[key]?.audio;
      if (aud?.filePath && aud?.audioDataUrl) delete aud.audioDataUrl;
    }
    const audHistory = cleaned.media?.audioHistory || {};
    for (const key of Object.keys(audHistory)) {
      if (Array.isArray(audHistory[key])) {
        audHistory[key] = audHistory[key].map((h) => {
          if (h?.filePath && h?.audioDataUrl) {
            const {
              audioDataUrl,
              ...rest
            } = h;
            return rest;
          }
          return h;
        });
      }
    }
    const projects = store2.get("projects", []);
    const idx = projects.findIndex((p) => p.id === cleaned.id);
    const now = ( /* @__PURE__ */ new Date()).toISOString();
    if (idx >= 0) {
      projects[idx] = {
        ...projects[idx],
        ...cleaned,
        updatedAt: now
      };
    } else {
      projects.unshift({
        ...cleaned,
        createdAt: now,
        updatedAt: now
      });
    }
    store2.set("projects", projects);
    return {
      success: true,
      id: cleaned.id
    };
  } catch (error) {
    console.error("[project:save] 에러:", error);
    return {
      success: false,
      error: error.message
    };
  }
}

function allocateSubtitleTimes(lines, startTime, duration) {
  if (!lines || lines.length === 0) return [];
  const totalChars = lines.reduce((sum, l) => sum + l.length, 0);
  if (totalChars === 0) return [];
  const {
    COMMA_SEC,
    PERIOD_SEC
  } = PUNCTUATION_PAUSE;
  const countCommas = (text) => (text.match(/,/g) || []).length;
  const countPeriods = (text) => (text.match(/[.?!。]/g) || []).length;
  const lineCommas = lines.map(countCommas);
  const linePeriods = lines.map(countPeriods);
  const totalPauseTime = lineCommas.reduce((s, c) => s + c * COMMA_SEC, 0) + linePeriods.reduce((s, p) => s + p * PERIOD_SEC, 0);
  const speechTime = Math.max(duration - totalPauseTime, duration * 0.5);
  const entries = [];
  let currentTime = startTime;
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];
    const charDuration = line.length / totalChars * speechTime;
    const pauseDuration = lineCommas[i] * COMMA_SEC + linePeriods[i] * PERIOD_SEC;
    const lineDuration = charDuration + pauseDuration;
    entries.push({
      start: currentTime,
      end: currentTime + lineDuration,
      text: line
    });
    currentTime += lineDuration;
  }
  if (entries.length > 0) {
    entries[entries.length - 1].end = startTime + duration;
  }
  return entries;
}

function createSubtitleEntries(text, startTime, duration) {
  const lines = text.includes("\n") ? text.split("\n").filter((l) => l.trim()) : [text];
  return allocateSubtitleTimes(lines, startTime, duration);
}
let activeRenderCancelled = false;
let activeFFmpegCommand = null;
let activeRendering = false;

function setActiveCommand(cmd) {
  activeFFmpegCommand = cmd;
}

function getActiveCommand() {
  return activeFFmpegCommand;
}

function isCancelled() {
  return activeRenderCancelled;
}

function setCancelled(value) {
  activeRenderCancelled = value;
}

function isRendering() {
  return activeRendering;
}

function setRendering(value) {
  activeRendering = value;
}
async function applyKenBurnsEffect(imagePath, duration, outputPath, options = {}) {
  const {
    effect = "zoom_in", resolution = "1920:1080"
  } = options;
  const zoomRes = resolution.replace(":", "x");
  const safeDuration = duration + 1;
  const frameCount = Math.ceil(safeDuration * 25) + 25;
  return new Promise((resolve2) => {
    let filterComplex;
    const maxZoom = KEN_BURNS.maxZoom;
    const panZ = KEN_BURNS.panScale;
    const panPct = KEN_BURNS.panAmountPercent / 100;
    const scaleFilter = `scale=8000:8000:force_original_aspect_ratio=increase`;
    const loopSec = KEN_BURNS.loopDurationSec;
    const cycleFrames = duration <= loopSec ? frameCount : Math.round(loopSec * 25);
    const tExpr = `(mod(on,${cycleFrames})/${cycleFrames})`;
    const isRevExpr = `mod(floor(on/${cycleFrames}),2)`;
    const easeBase = `(3*pow(${tExpr},2)-2*pow(${tExpr},3))`;
    const easeExpr = `(${easeBase}+${isRevExpr}*(1-2*${easeBase}))`;
    const panExpr = `(iw/zoom)*${panPct}`;
    switch (effect) {
      case "zoom_in":
        filterComplex = `${scaleFilter},zoompan=z='1.0+${maxZoom - 1}*${easeExpr}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=${frameCount}:s=${zoomRes}:fps=25`;
        break;
      case "zoom_out":
        filterComplex = `${scaleFilter},zoompan=z='${maxZoom}-${maxZoom - 1}*${easeExpr}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=${frameCount}:s=${zoomRes}:fps=25`;
        break;
      case "pan_left":
        filterComplex = `${scaleFilter},zoompan=z='${panZ}':x='iw/2-(iw/zoom/2)-${panExpr}+${panExpr}*2*${easeExpr}':y='ih/2-(ih/zoom/2)':d=${frameCount}:s=${zoomRes}:fps=25`;
        break;
      case "pan_right":
        filterComplex = `${scaleFilter},zoompan=z='${panZ}':x='iw/2-(iw/zoom/2)+${panExpr}-${panExpr}*2*${easeExpr}':y='ih/2-(ih/zoom/2)':d=${frameCount}:s=${zoomRes}:fps=25`;
        break;
      default:
        filterComplex = `scale=${resolution}:force_original_aspect_ratio=increase,crop=${resolution}`;
    }
    if (isCancelled()) return resolve2({
      success: false,
      error: "렌더링이 취소되었습니다."
    });
    console.log(`[render] Ken Burns 시작: ${imagePath} → ${outputPath}, duration=${duration}초 (버퍼 포함 ${safeDuration}초)`);
    const cmd = ffmpeg();
    setActiveCommand(cmd);
    cmd.input(imagePath).loop(safeDuration).complexFilter(filterComplex).outputOptions(["-c:v", "libx264", "-bf", "0", "-t", String(safeDuration), "-pix_fmt", "yuv420p", "-r", "25"]).output(outputPath).on("start", (c) => {
      console.log("[render] FFmpeg 명령:", c);
    }).on("end", () => {
      setActiveCommand(null);
      console.log(`[render] Ken Burns 완료: ${outputPath}`);
      resolve2({
        success: true,
        filePath: outputPath
      });
    }).on("error", (err, stdout, stderr) => {
      setActiveCommand(null);
      if (isCancelled()) {
        resolve2({
          success: false,
          error: "렌더링이 취소되었습니다."
        });
        return;
      }
      console.error("[render] Ken Burns 에러:", err.message);
      console.error("[render] FFmpeg stderr:", stderr);
      resolve2({
        success: false,
        error: err.message
      });
    }).run();
  });
}

function createPingpongVideo(inputPath, outputPath) {
  return new Promise((resolve2) => {
    if (isCancelled()) return resolve2({
      success: false,
      error: "렌더링이 취소되었습니다."
    });
    console.log(`[render] createPingpongVideo: ${inputPath} → ${outputPath}`);
    const cmd = ffmpeg();
    setActiveCommand(cmd);
    cmd.input(inputPath).complexFilter([
      // [2026-03-08 fix] [0:v] 명시 + fps=25로 VFR 정규화 (reverse 필터 멈춤 방지)
      "[0:v]fps=fps=25,split[a][b]",
      "[b]reverse[r]",
      "[a][r]concat=n=2:v=1:a=0[v]"
    ]).outputOptions([
      "-map",
      "[v]",
      "-c:v",
      "libx264",
      "-preset",
      "fast",
      "-pix_fmt",
      "yuv420p",
      "-r",
      "25",
      "-an"
    ]).output(outputPath).on("start", (c) => console.log("[render] createPingpongVideo 명령어:", c)).on("end", () => {
      setActiveCommand(null);
      resolve2({
        success: true
      });
    }).on("error", (err, stdout, stderr) => {
      setActiveCommand(null);
      if (isCancelled()) {
        resolve2({
          success: false,
          error: "렌더링이 취소되었습니다."
        });
        return;
      }
      console.error("[render] createPingpongVideo 에러:", err.message);
      console.error("[render] stderr:", stderr);
      resolve2({
        success: false,
        error: err.message
      });
    }).run();
  });
}

function reencodeVideo(inputPath, outputPath, resolution, clipDuration = 0, videoShortMode = "loop", keepAudio = false) {
  return new Promise(async (resolve2) => {
    const videoDuration = await getMediaDuration(inputPath);
    const needsExtend = clipDuration > 0 && videoDuration > 0 && videoDuration < clipDuration;
    console.log(`[render] reencodeVideo: ${inputPath} → ${outputPath}, 영상=${videoDuration}초, 클립=${clipDuration}초, 모드=${videoShortMode}, 연장필요=${needsExtend}`);
    if (isCancelled()) return {
      success: false,
      error: "렌더링이 취소되었습니다."
    };
    let effectiveInput = inputPath;
    let pingpongTempPath = null;
    if (needsExtend && videoShortMode === "reverse") {
      pingpongTempPath = outputPath.replace(/\.mp4$/, "_pingpong.mp4");
      const ppResult = await createPingpongVideo(inputPath, pingpongTempPath);
      if (!ppResult.success) {
        resolve2(ppResult);
        return;
      }
      effectiveInput = pingpongTempPath;
      console.log(`[render] 역재생(핑퐁) 적용: ${videoDuration}초 → 핑퐁 ${videoDuration * 2}초 → ${clipDuration}초까지 루프`);
    }
    const cmd = ffmpeg().input(effectiveInput);
    if (needsExtend && (videoShortMode === "loop" || videoShortMode === "reverse")) {
      cmd.inputOptions(["-stream_loop", "-1"]);
      if (videoShortMode === "loop") console.log(`[render] 반복 재생 적용: ${videoDuration}초 영상을 ${clipDuration}초까지 반복`);
    }
    setActiveCommand(cmd);
    let vf;
    if (needsExtend && videoShortMode === "slowmo") {
      const factor = (clipDuration / videoDuration).toFixed(4);
      console.log(`[render] 슬로모션 적용: factor=${factor}x (${videoDuration}초 → ${clipDuration}초)`);
      vf = `setpts=${factor}*PTS,minterpolate=fps=25:mi_mode=blend,scale=${resolution}:force_original_aspect_ratio=increase,crop=${resolution}`;
    } else {
      vf = `scale=${resolution}:force_original_aspect_ratio=increase,crop=${resolution}`;
    }
    let canKeepAudio = keepAudio && !needsExtend;
    let audioAtempo = null;
    if (!canKeepAudio && keepAudio && needsExtend && videoShortMode === "slowmo") {
      const slowFactor = clipDuration / videoDuration;
      if (slowFactor <= 2) {
        const inputHasAudio = await hasAudioStream(inputPath);
        if (inputHasAudio) {
          canKeepAudio = true;
          audioAtempo = (videoDuration / clipDuration).toFixed(4);
          console.log(`[render] reencodeVideo: 소폭 슬로모(${slowFactor.toFixed(2)}x) → atempo=${audioAtempo}로 오디오 보존`);
        }
      }
    }
    if (canKeepAudio && !audioAtempo) {
      const inputHasAudio = await hasAudioStream(inputPath);
      if (!inputHasAudio) {
        console.log(`[render] reencodeVideo: 입력 영상에 오디오 스트림 없음 → 음소거 처리`);
        canKeepAudio = false;
      }
    }
    const opts = [
      "-c:v",
      "libx264",
      "-bf",
      "0",
      "-preset",
      "fast",
      "-pix_fmt",
      "yuv420p",
      "-vf",
      vf,
      "-r",
      "25"
    ];
    if (canKeepAudio) {
      const af = audioAtempo ? `atempo=${audioAtempo}` : null;
      if (af) {
        opts.push("-af", af, "-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-ac", "2");
      } else {
        opts.push("-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-ac", "2");
      }
    } else {
      opts.push("-an");
    }
    if (clipDuration > 0) {
      opts.push("-t", String(clipDuration));
    }
    const cleanup = () => {
      if (pingpongTempPath) unlink(pingpongTempPath).catch(() => {});
    };
    cmd.outputOptions(opts).output(outputPath).on("start", (c) => console.log("[render] reencodeVideo 명령어:", c)).on("end", () => {
      setActiveCommand(null);
      cleanup();
      resolve2({
        success: true,
        hasAudio: canKeepAudio
      });
    }).on("error", (err, stdout, stderr) => {
      setActiveCommand(null);
      cleanup();
      if (isCancelled()) {
        resolve2({
          success: false,
          error: "렌더링이 취소되었습니다."
        });
        return;
      }
      console.error("[render] reencodeVideo 에러:", err.message);
      console.error("[render] stderr:", stderr);
      resolve2({
        success: false,
        error: err.message
      });
    }).run();
  });
}

function createBlackVideo(duration, outputPath, resolution) {
  return new Promise((resolve2) => {
    if (isCancelled()) return resolve2({
      success: false,
      error: "렌더링이 취소되었습니다."
    });
    const sizeForFilter = resolution.replace(":", "x");
    console.log(`[render] createBlackVideo: ${duration}초, ${sizeForFilter} → ${outputPath}`);
    const cmd = ffmpeg();
    setActiveCommand(cmd);
    cmd.input(`color=c=black:s=${sizeForFilter}:d=${duration}`).inputOptions(["-f", "lavfi"]).outputOptions(["-c:v", "libx264", "-pix_fmt", "yuv420p", "-t", String(duration)]).output(outputPath).on("start", (c) => console.log("[render] createBlackVideo 명령어:", c)).on("end", () => {
      setActiveCommand(null);
      resolve2({
        success: true
      });
    }).on("error", (err, stdout, stderr) => {
      setActiveCommand(null);
      if (isCancelled()) {
        resolve2({
          success: false,
          error: "렌더링이 취소되었습니다."
        });
        return;
      }
      console.error(`[render] createBlackVideo 에러: ${err.message} (duration=${duration}, resolution=${resolution}, output=${outputPath})`);
      console.error("[render] stderr:", stderr);
      resolve2({
        success: false,
        error: err.message
      });
    }).run();
  });
}
async function mergeClipAudio(videoPath, audioPath, outputPath, audioDuration, gapSeconds = SEGMENT_GAP_SEC, playbackSpeed = 1, videoHasAudio = false, originalVideoForAudio = null, ttsModelId = null) {
  const totalDuration = audioDuration + gapSeconds;
  console.log(`[render] mergeClipAudio: 오디오=${audioDuration}초 + 간격=${gapSeconds}초 = ${totalDuration}초${playbackSpeed !== 1 ? ` (배속 ${playbackSpeed}x)` : ""}${videoHasAudio ? " (영상 자체음성 2-pass 믹싱)" : ""}${originalVideoForAudio ? " (원본 영상 첫 재생분 오디오)" : ""}`);
  if (isCancelled()) return {
    success: false,
    error: "렌더링이 취소되었습니다.",
    actualDuration: totalDuration
  };
  const atempoFilter = playbackSpeed !== 1 ? `atempo=${playbackSpeed},` : "";
  const fadeInDuration = ttsModelId?.startsWith("cloud-tts") ? 0.3 : 0.1;
  const fadeOutStart = Math.max(0, audioDuration - 0.1);
  if (videoHasAudio) {
    const audioSourceForPremix = originalVideoForAudio || videoPath;
    const tempAudioPath = outputPath.replace(".mp4", "_premix.wav");
    const vidFadeOutStart = Math.max(0, audioDuration - 0.3);
    const premixOk = await _premixVideoAndTTS(audioSourceForPremix, audioPath, tempAudioPath, totalDuration, atempoFilter, fadeOutStart, vidFadeOutStart, fadeInDuration);
    if (premixOk) {
      const muxResult = await _simpleMux(videoPath, tempAudioPath, outputPath, totalDuration);
      try {
        await unlink(tempAudioPath);
      } catch (_) {}
      if (muxResult.success) return {
        success: true,
        actualDuration: totalDuration,
        audioDuration
      };
    }
    console.warn("[render] mergeClipAudio: 프리믹스 실패 → TTS만 사용");
    try {
      await unlink(tempAudioPath);
    } catch (_) {}
  }
  return new Promise((resolve2) => {
    if (isCancelled()) return resolve2({
      success: false,
      error: "렌더링이 취소되었습니다.",
      actualDuration: totalDuration
    });
    const cmd = ffmpeg();
    setActiveCommand(cmd);
    const audioFilter = `aresample=first_pts=0,${atempoFilter}afade=t=in:d=${fadeInDuration},afade=t=out:st=${fadeOutStart}:d=0.1,apad`;
    cmd.input(videoPath).input(audioPath).outputOptions([
      "-c:v",
      "copy",
      "-af",
      audioFilter,
      // [2026-03-28] -ac 2: TTS mono→stereo 변환 — concat demuxer 채널 불일치로 오디오 소실 방지
      "-c:a",
      "aac",
      "-b:a",
      "192k",
      "-ar",
      "44100",
      "-ac",
      "2",
      "-t",
      String(totalDuration),
      "-avoid_negative_ts",
      "make_zero"
    ]);
    cmd.output(outputPath).on("start", (c) => console.log("[render] mergeClipAudio 명령어:", c)).on("stderr", (line) => {
      if (line.includes("Error") || line.includes("error")) console.error("[render] mergeClipAudio stderr:", line);
    }).on("end", () => {
      setActiveCommand(null);
      resolve2({
        success: true,
        actualDuration: totalDuration,
        audioDuration
      });
    }).on("error", (err, stdout, stderr) => {
      setActiveCommand(null);
      if (isCancelled()) {
        resolve2({
          success: false,
          error: "렌더링이 취소되었습니다.",
          actualDuration: totalDuration,
          audioDuration
        });
        return;
      }
      console.error("[render] mergeClipAudio 에러:", err.message);
      console.error("[render] mergeClipAudio stderr:", stderr);
      resolve2({
        success: false,
        error: err.message,
        actualDuration: totalDuration,
        audioDuration
      });
    }).run();
  });
}

function _premixVideoAndTTS(videoPath, ttsPath, outputPath, totalDuration, atempoFilter, fadeOutStart, vidFadeOutStart, fadeInDuration = 0.1) {
  return new Promise((resolve2) => {
    if (isCancelled()) return resolve2(false);
    console.log(`[render] _premixVideoAndTTS: 영상음성(25%) + TTS → WAV 프리믹스`);
    const ttsChain = `[1:a]aresample=first_pts=0,${atempoFilter}afade=t=in:d=${fadeInDuration},afade=t=out:st=${fadeOutStart}:d=0.1,apad[tts]`;
    const vidChain = `[0:a]volume=0.20,afade=t=in:d=0.2,afade=t=out:st=${vidFadeOutStart}:d=0.3,apad[vid]`;
    const mix = `${ttsChain};${vidChain};[tts][vid]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[out]`;
    ffmpeg().input(videoPath).input(ttsPath).outputOptions([
      "-filter_complex",
      mix,
      "-map",
      "[out]",
      "-c:a",
      "pcm_s16le",
      "-ar",
      "44100",
      "-ac",
      "2",
      "-t",
      String(totalDuration)
    ]).output(outputPath).on("start", (c) => console.log("[render] _premixVideoAndTTS 명령어:", c)).on("end", () => {
      console.log("[render] _premixVideoAndTTS: 프리믹스 완료");
      resolve2(true);
    }).on("error", (err, stdout, stderr) => {
      console.error("[render] _premixVideoAndTTS 에러:", err.message);
      console.error("[render] _premixVideoAndTTS stderr:", stderr);
      resolve2(false);
    }).run();
  });
}

function _simpleMux(videoPath, audioPath, outputPath, totalDuration) {
  return new Promise((resolve2) => {
    if (isCancelled()) return resolve2({
      success: false
    });
    const cmd = ffmpeg();
    setActiveCommand(cmd);
    cmd.input(videoPath).input(audioPath).outputOptions([
      "-c:v",
      "copy",
      "-map",
      "0:v",
      "-map",
      "1:a",
      "-c:a",
      "aac",
      "-b:a",
      "192k",
      "-ar",
      "44100",
      "-t",
      String(totalDuration),
      "-avoid_negative_ts",
      "make_zero"
    ]).output(outputPath).on("start", (c) => console.log("[render] _simpleMux 명령어:", c)).on("end", () => {
      setActiveCommand(null);
      resolve2({
        success: true
      });
    }).on("error", (err, stdout, stderr) => {
      setActiveCommand(null);
      console.error("[render] _simpleMux 에러:", err.message);
      resolve2({
        success: false,
        error: err.message
      });
    }).run();
  });
}

function addSilentAudio(videoPath, outputPath, duration, gapSeconds = SEGMENT_GAP_SEC, keepExistingAudio = false) {
  const totalDuration = duration + gapSeconds;
  return new Promise((resolve2) => {
    if (isCancelled()) return resolve2({
      success: false,
      error: "렌더링이 취소되었습니다."
    });
    console.log(`[render] addSilentAudio: ${videoPath} → ${outputPath}, ${duration}초 + 간격 ${gapSeconds}초 = ${totalDuration}초${keepExistingAudio ? " (기존 오디오 보존)" : ""}`);
    const cmd = ffmpeg();
    setActiveCommand(cmd);
    if (keepExistingAudio) {
      cmd.input(videoPath).outputOptions(["-c:v", "copy", "-af", "volume=0.20", "-c:a", "aac", "-b:a", "192k", "-ar", "44100", "-ac", "2", "-t", String(totalDuration)]);
    } else {
      cmd.input(videoPath).input("anullsrc=r=44100:cl=stereo").inputOptions(["-f", "lavfi", "-t", String(totalDuration)]).outputOptions(["-c:v", "libx264", "-preset", "fast", "-pix_fmt", "yuv420p", "-r", "25", "-c:a", "aac", "-b:a", "192k", "-ar", "44100", "-t", String(totalDuration)]);
    }
    cmd.output(outputPath).on("start", (c) => console.log("[render] addSilentAudio 명령어:", c)).on("end", () => {
      setActiveCommand(null);
      resolve2({
        success: true,
        actualDuration: totalDuration
      });
    }).on("error", (err, stdout, stderr) => {
      setActiveCommand(null);
      if (isCancelled()) {
        resolve2({
          success: false,
          error: "렌더링이 취소되었습니다."
        });
        return;
      }
      console.error("[render] addSilentAudio 에러:", err.message);
      console.error("[render] stderr:", stderr);
      resolve2({
        success: false,
        error: err.message
      });
    }).run();
  });
}
let _transcriber = null;
let _loadPromise = null;
async function _getTranscriber() {
  if (_transcriber) return _transcriber;
  if (_loadPromise) return _loadPromise;
  _loadPromise = (async () => {
    const {
      pipeline,
      env
    } = await import("@huggingface/transformers");
    const cacheDir = join(app.getPath("userData"), "transformers-cache");
    env.cacheDir = cacheDir;
    env.allowLocalModels = true;
    env.allowRemoteModels = true;
    env.backends = env.backends || {};
    if (env.backends.onnx) {
      env.backends.onnx.wasm = env.backends.onnx.wasm || {};
      env.backends.onnx.wasm.wasmPaths = void 0;
    }
    console.log("[whisperAlign/wasm] 모델 로딩 중 (Xenova/whisper-small)...");
    console.log("[whisperAlign/wasm] 캐시 폴더:", cacheDir);
    console.log("[whisperAlign/wasm] 첫 실행이면 약 244MB 자동 다운로드 (1~2분 소요)");
    _transcriber = await pipeline(
      "automatic-speech-recognition",
      "Xenova/whisper-small", {
        dtype: "fp32"
      }
    );
    console.log("[whisperAlign/wasm] 모델 로딩 완료");
    return _transcriber;
  })();
  return _loadPromise;
}
async function alignAudioToScript(audioPath, scriptText, lang = "ko") {
  const realDuration = await _getAudioDuration(audioPath);
  console.log("[whisperAlign] 실제 음성 길이:", realDuration.toFixed(2), "초");
  try {
    const transcriber = await _getTranscriber();
    const audioData = await _loadAudioAsFloat32(audioPath);
    console.log("[whisperAlign/wasm] Whisper 분석 시작:", audioPath);
    const result = await transcriber(audioData, {
      language: lang,
      task: "transcribe",
      return_timestamps: "word",
      chunk_length_s: 30,
      stride_length_s: 5
    });
    const words = (result.chunks || []).map((c) => ({
      word: (c.text || "").trim(),
      start: c.timestamp?.[0] ?? 0,
      end: c.timestamp?.[1] ?? (c.timestamp?.[0] ?? 0) + 0.3
    })).filter((w) => w.word.length > 0);
    if (words.length === 0) {
      console.warn("[whisperAlign/wasm] 인식 결과 없음 — 균등 분배 폴백");
      return _evenDistributeFallback(scriptText, realDuration);
    }
    const whisperDuration = words[words.length - 1].end;
    if (whisperDuration > 0 && Math.abs(whisperDuration - realDuration) > 0.5) {
      const ratio = realDuration / whisperDuration;
      console.log(
        `[whisperAlign/wasm] Whisper ${whisperDuration.toFixed(2)}s → 실제 ${realDuration.toFixed(2)}s, 비율 ${ratio.toFixed(3)} 정규화`
      );
      return words.map((w) => ({
        word: w.word,
        start: parseFloat((w.start * ratio).toFixed(3)),
        end: parseFloat((w.end * ratio).toFixed(3))
      }));
    }
    console.log("[whisperAlign/wasm] 분석 성공, 단어 수:", words.length);
    return words;
  } catch (err) {
    console.error("[whisperAlign/wasm] 실패:", err.message);
    return _evenDistributeFallback(scriptText, realDuration);
  }
}
async function _loadAudioAsFloat32(audioPath) {
  const {
    spawn
  } = await import("child_process");
  const ffmpegStatic = await import("ffmpeg-static");
  const ffmpegPath2 = ffmpegStatic.default || ffmpegStatic;
  const {
    tmpdir
  } = await import("os");
  const {
    randomUUID
  } = await import("crypto");
  const {
    readFile: readFile2,
    unlink: unlink2
  } = await import("fs/promises");
  const tempWav = join(tmpdir(), `whisper_${randomUUID()}.wav`);
  try {
    await new Promise((resolve2, reject) => {
      const child = spawn(ffmpegPath2, [
        "-y",
        "-i",
        audioPath,
        "-ar",
        "16000",
        // 16kHz (Whisper 표준)
        "-ac",
        "1",
        // mono
        "-c:a",
        "pcm_f32le",
        // 32-bit float little-endian PCM
        "-f",
        "wav",
        tempWav
      ]);
      child.on("close", (code) => code === 0 ? resolve2() : reject(new Error(`ffmpeg 변환 실패 (exit ${code})`)));
      child.on("error", reject);
    });
    const wavBuffer = await readFile2(tempWav);
    let dataOffset = 44;
    const dataMarker = Buffer.from("data");
    const dataIdx = wavBuffer.indexOf(dataMarker);
    if (dataIdx > 0) dataOffset = dataIdx + 8;
    const sampleCount = (wavBuffer.length - dataOffset) / 4;
    const samples = new Float32Array(sampleCount);
    for (let i = 0; i < sampleCount; i++) {
      samples[i] = wavBuffer.readFloatLE(dataOffset + i * 4);
    }
    return samples;
  } finally {
    unlink2(tempWav).catch(() => {});
  }
}

function _evenDistributeFallback(scriptText, audioDuration) {
  const words = (scriptText || "").split(/\s+/).filter(Boolean);
  if (words.length === 0) return [];
  const duration = audioDuration > 0 ? audioDuration : words.length * 0.5;
  const wordDuration = duration / words.length;
  return words.map((word, i) => ({
    word,
    start: parseFloat((i * wordDuration).toFixed(3)),
    end: parseFloat(((i + 1) * wordDuration).toFixed(3))
  }));
}
async function _getAudioDuration(audioPath) {
  try {
    if (!audioPath) return 10;
    const duration = await getMediaDuration(audioPath);
    if (duration > 0) return duration;
    const {
      stat
    } = await import("fs/promises");
    const info = await stat(audioPath);
    const estimatedSec = info.size * 8 / (128 * 1e3);
    return Math.max(1, estimatedSec);
  } catch {
    return 10;
  }
}
const __dirname$1 = dirname(fileURLToPath(import.meta.url));
const COMPOSITION_ENTRY = join(__dirname$1, "compositions", "Root.jsx");
const CACHE_META_FILE = "bundle-meta.json";
let _cachedBundleLocation = null;
let _cachedHash = null;

function getBundleDir(hash) {
  const userData = app.getPath("userData");
  return join(userData, "typography-bundle", hash);
}
async function computeCompositionHash() {
  try {
    const content = await readFile(COMPOSITION_ENTRY, "utf-8");
    return createHash("sha256").update(content).digest("hex").slice(0, 16);
  } catch {
    return Date.now().toString(36);
  }
}
async function getBundleLocation(onProgress = null) {
  try {
    const hash = await computeCompositionHash();
    if (_cachedBundleLocation && _cachedHash === hash && existsSync(_cachedBundleLocation)) {
      console.log("[bundleCache] 메모리 캐시 재사용:", _cachedBundleLocation);
      return {
        success: true,
        location: _cachedBundleLocation
      };
    }
    const bundleDir = getBundleDir(hash);
    const metaPath = join(bundleDir, CACHE_META_FILE);
    if (existsSync(metaPath)) {
      try {
        const meta = JSON.parse(await readFile(metaPath, "utf-8"));
        if (meta.location && existsSync(meta.location)) {
          console.log("[bundleCache] 디스크 캐시 재사용:", meta.location);
          _cachedBundleLocation = meta.location;
          _cachedHash = hash;
          return {
            success: true,
            location: meta.location
          };
        }
      } catch {}
    }
    console.log("[bundleCache] 새 번들 생성 시작, 해시:", hash);
    await mkdir(bundleDir, {
      recursive: true
    });
    const {
      bundle
    } = await import("@remotion/bundler");
    const location = await bundle({
      entryPoint: COMPOSITION_ENTRY,
      onProgress: (progress) => {
        if (onProgress) onProgress(Math.round(progress * 100));
      },
      webpackOverride: (config) => config
      // 기본 설정 사용
    });
    await writeFile(metaPath, JSON.stringify({
      location,
      hash,
      createdAt: ( /* @__PURE__ */ new Date()).toISOString()
    }), "utf-8");
    _cachedBundleLocation = location;
    _cachedHash = hash;
    console.log("[bundleCache] 번들 완성:", location);
    return {
      success: true,
      location
    };
  } catch (err) {
    console.error("[bundleCache] 번들 실패:", err.message);
    return {
      success: false,
      error: err.message
    };
  }
}
const OUTPUT_CODEC = "h264";
const OUTPUT_CRF = 18;
const OUTPUT_PIXEL_FORMAT = "yuv420p";
async function renderToMp4({
  compositionId,
  inputProps,
  outputPath,
  onProgress = null,
  mainWindow: mainWindow2 = null
}) {
  try {
    const bundleResult = await getBundleLocation((bundleProgress) => {
      if (onProgress) onProgress({
        percent: Math.round(bundleProgress * 0.2)
      });
    });
    if (!bundleResult.success) {
      return {
        success: false,
        error: "영상 번들 준비 실패: " + bundleResult.error
      };
    }
    const bundleLocation = bundleResult.location;
    const {
      renderMedia,
      selectComposition
    } = await import("@remotion/renderer");
    const composition = await selectComposition({
      serveUrl: bundleLocation,
      id: compositionId || "typography-kinetic-default",
      inputProps
    });
    await renderMedia({
      composition,
      serveUrl: bundleLocation,
      codec: OUTPUT_CODEC,
      outputLocation: outputPath,
      inputProps,
      imageFormat: "jpeg",
      jpegQuality: 90,
      crf: OUTPUT_CRF,
      pixelFormat: OUTPUT_PIXEL_FORMAT,
      concurrency: Math.max(1, Math.floor(os.cpus().length / 2)),
      // CPU 절반 사용
      onProgress: ({
        progress
      }) => {
        const percent = Math.round(20 + progress * 80);
        if (onProgress) onProgress({
          percent
        });
        if (mainWindow2 && !mainWindow2.isDestroyed()) {
          mainWindow2.webContents.send("typography:progress", {
            percent
          });
        }
      }
    });
    console.log("[renderer] 렌더링 완료:", outputPath);
    return {
      success: true,
      filePath: outputPath
    };
  } catch (err) {
    console.error("[renderer] 렌더링 실패:", err.message);
    return {
      success: false,
      error: err.message
    };
  }
}

function getCachePath(projectId, sceneId) {
  const userData = app.getPath("userData");
  return join(userData, "projects", projectId, "typography-cache", `${sceneId}.json`);
}
async function loadCache(projectId, sceneId) {
  const cachePath = getCachePath(projectId, sceneId);
  if (!existsSync(cachePath)) return null;
  try {
    const raw = await readFile(cachePath, "utf-8");
    return JSON.parse(raw);
  } catch (err) {
    console.warn("[cacheStore] 캐시 파일 읽기 실패:", err.message);
    return null;
  }
}
async function saveCache(projectId, sceneId, data) {
  const cachePath = getCachePath(projectId, sceneId);
  try {
    const cacheDir = join(cachePath, "..");
    await mkdir(cacheDir, {
      recursive: true
    });
    await writeFile(
      cachePath,
      JSON.stringify({
        ...data,
        savedAt: ( /* @__PURE__ */ new Date()).toISOString()
      }, null, 2),
      "utf-8"
    );
    console.log("[cacheStore] 캐시 저장 완료:", sceneId);
    return true;
  } catch (err) {
    console.error("[cacheStore] 캐시 저장 실패:", err.message);
    return false;
  }
}

function audioFileToDataUrl(audioPath) {
  try {
    if (!audioPath || !fs.existsSync(audioPath)) return null;
    const ext = path.extname(audioPath).toLowerCase().replace(".", "") || "wav";
    const mime = ext === "mp3" ? "audio/mpeg" : ext === "wav" ? "audio/wav" : ext === "webm" ? "audio/webm" : `audio/${ext}`;
    const buf = fs.readFileSync(audioPath);
    return `data:${mime};base64,${buf.toString("base64")}`;
  } catch (e) {
    console.warn("[audioFileToDataUrl] 변환 실패:", e.message);
    return null;
  }
}
const DEFAULT_COLORS = {
  bg: "#0f0f0f",
  text: "#ffffff",
  accent: "#f59e0b"
};
const DEFAULT_FONT = "sans-serif";
const DEFAULT_STYLE_ID = "kinetic-typo";
const DIRECTION_SCHEMA_VERSION = 5;
const COMPOSITION_ID = "typography-direction";

function normalizeDirection(direction, scriptText, words) {
  if (!scriptText || !Array.isArray(words) || words.length === 0) return direction;
  let lines = scriptText.split("\n").map((l) => l.trim()).filter(Boolean);
  console.log(`[normalizeDirection] scene.text 길이=${scriptText.length}, \\n으로 분할: ${lines.length}줄`);
  if (lines.length <= 1) {
    lines = scriptText.replace(/([.!?])\s*/g, "$1\n").replace(/(,)\s*/g, "$1\n").split("\n").map((l) => l.trim()).filter(Boolean);
    console.log(`[normalizeDirection] 문장부호 분할 결과: ${lines.length}줄`);
  }
  if (lines.length === 0) return direction;
  console.log(`[normalizeDirection] 최종 ${lines.length}줄로 씬 분할 진행:`, lines.slice(0, 3).map((l) => l.substring(0, 20)).join(" / "));
  const lineWordRanges = [];
  let cursor = 0;
  for (const line of lines) {
    const lineWordCount = line.split(/\s+/).filter(Boolean).length;
    const startIdx = cursor;
    const endIdx = Math.min(words.length - 1, cursor + lineWordCount - 1);
    lineWordRanges.push({
      line,
      startIdx,
      endIdx
    });
    cursor += lineWordCount;
  }
  const aiSvgPool = [];
  for (const aiScene of direction?.scenes || []) {
    for (const el of aiScene.elements || []) {
      if (el.type === "svg-icon" && el.svgBody) aiSvgPool.push(el);
    }
  }
  const newScenes = lineWordRanges.map(({
    line,
    startIdx,
    endIdx
  }, sceneIdx) => {
    const start = words[startIdx]?.start ?? sceneIdx * 2;
    const end = words[endIdx]?.end ?? start + 2;
    const sceneDur = Math.max(0.3, end - start);
    const hasEmphasis = /\d|위|최고|약|많|손상|부상|병원/.test(line);
    const fontWeight = hasEmphasis ? 900 : sceneIdx % 2 === 0 ? 700 : 600;
    const elements = [{
      type: "text",
      content: line,
      position: {
        anchor: "center",
        offsetX: 0,
        offsetY: 0
      },
      style: {
        fontWeight
      },
      effects: [{
          type: "fadeIn",
          start: 0,
          duration: 0.35
        },
        {
          type: "slideIn",
          from: "bottom",
          start: 0,
          duration: 0.45
        }
      ]
    }];
    if (aiSvgPool.length > 0) {
      const aiSvg = aiSvgPool[sceneIdx % aiSvgPool.length];
      const anchor = aiSvg.position?.anchor === "top-center" ? "top-center" : "bottom-center";
      elements.push({
        type: "svg-icon",
        svgBody: aiSvg.svgBody,
        position: {
          anchor,
          offsetX: 0,
          offsetY: 0
        },
        size: aiSvg.size || 140,
        // [2026-04-23] 씬 전체 시간 내내 살아있게 — bounceIn(등장) + glowPulse(빛남 반복) + shake(계속 흔들림)
        effects: [{
            type: "bounceIn",
            start: 0,
            duration: 0.6
          },
          {
            type: "glowPulse",
            start: 0,
            duration: sceneDur
          },
          {
            type: "shake",
            start: 0,
            duration: sceneDur,
            intensity: 3
          }
        ]
      });
    }
    return {
      sceneIndex: sceneIdx,
      start,
      end,
      elements
    };
  });
  return {
    ...direction || {},
    directionSchemaVersion: 1,
    styleId: direction?.styleId || "kinetic-typo",
    totalDuration: words[words.length - 1]?.end || (newScenes[newScenes.length - 1]?.end || 10),
    scenes: newScenes
  };
}
async function generatePreviewData({
  scene,
  script,
  projectId,
  settings = {},
  proxyTypographyDirection: proxyTypographyDirection2 = null,
  proxyTypographyHtml: proxyTypographyHtml2 = null,
  forceRegenerate = false
}) {
  const sceneId = scene.id || `scene_${Date.now()}`;
  const audioPath = scene.audioPath || null;
  const styleId = settings.styleId || DEFAULT_STYLE_ID;
  const prebuiltWords = Array.isArray(scene.words) && scene.words.length > 0 ? scene.words : null;
  try {
    const cacheKey = `${sceneId}__${styleId}__v${DIRECTION_SCHEMA_VERSION}`;
    if (!forceRegenerate && !prebuiltWords) {
      const cachedData = await loadCache(projectId, cacheKey);
      if (cachedData?.direction) {
        const normalizedCached = {
          ...cachedData,
          direction: normalizeDirection(cachedData.direction, scene.text || "", cachedData.words || [])
        };
        console.log("[typography/index] 캐시 재사용 + 재정규화:", cacheKey);
        return {
          success: true,
          data: normalizedCached
        };
      }
    } else if (forceRegenerate) {
      console.log("[typography/index] 강제 재생성 요청 — 캐시 무시:", sceneId);
    }
    let words = [];
    if (prebuiltWords) {
      words = prebuiltWords;
      console.log(`[typography/index] TTS timestamp 사용 (Whisper 스킵): ${words.length}개 단어`);
    } else if (audioPath) {
      console.log("[typography/index] TTS timestamp 없음 → Whisper 폴백:", audioPath);
      words = await alignAudioToScript(audioPath, scene.text || "", settings.lang || "ko");
    } else {
      const textWords = (scene.text || "").split(/\s+/).filter(Boolean);
      const wordDuration = 5 / Math.max(textWords.length, 1);
      words = textWords.map((w, i) => ({
        word: w,
        start: parseFloat((i * wordDuration).toFixed(3)),
        end: parseFloat(((i + 1) * wordDuration).toFixed(3))
      }));
    }
    const scriptText = scene.text || "";
    const scriptWords = scriptText.split(/\s+/).filter(Boolean);
    if (scriptWords.length > 0 && words.length > 0) {
      if (scriptWords.length === words.length) {
        words = words.map((w, i) => ({
          ...w,
          word: scriptWords[i]
        }));
        console.log("[typography/index] 단어 1:1 매핑 (Whisper 타이밍 + 대본 단어)");
      } else {
        const startTime = words[0]?.start || 0;
        const endTime = words[words.length - 1]?.end || 10;
        const totalDuration = Math.max(0.1, endTime - startTime);
        const perWord = totalDuration / scriptWords.length;
        console.log(`[typography/index] 단어 수 불일치 — Whisper ${words.length}개 vs 대본 ${scriptWords.length}개. 대본 기준 균등 분배 (per ${perWord.toFixed(3)}s)`);
        words = scriptWords.map((w, i) => ({
          word: w,
          start: parseFloat((startTime + i * perWord).toFixed(3)),
          end: parseFloat((startTime + (i + 1) * perWord).toFixed(3))
        }));
      }
    }
    let html = null;
    let illustSvg = null;
    if (typeof proxyTypographyHtml2 === "function") {
      try {
        const audioFileName = audioPath ? audioPath.split(/[\\/]/).pop() : "";
        console.log("[typography/index] proxyTypographyHtml 호출:", styleId, "/ audioFileName:", audioFileName);
        const htmlResult = await proxyTypographyHtml2({
          script: scene.text || script || "",
          words,
          settings: {
            styleId,
            colors: settings.colors || DEFAULT_COLORS,
            fontFamily: settings.fontFamily || DEFAULT_FONT,
            audioFileName
          }
        });
        if (htmlResult?.success) {
          if (htmlResult.illustSvg) {
            illustSvg = htmlResult.illustSvg;
            console.log("[typography/index] illustSvg 수신 성공, 길이:", illustSvg.length, "바이트");
          } else if (htmlResult.html) {
            html = htmlResult.html;
            if (audioPath) {
              const audioDataUrl = audioFileToDataUrl(audioPath);
              if (audioDataUrl) {
                html = html.replace(/<audio([^>]*)\ssrc="[^"]*"/gi, `<audio$1 src="${audioDataUrl}"`);
                console.log(`[typography/index] audio data URL 주입 (${Math.round(audioDataUrl.length / 1024)}KB)`);
              } else {
                const audioFileUrl = "file:///" + audioPath.replace(/\\/g, "/");
                html = html.replace(/<audio([^>]*)\ssrc="[^"]*"/gi, `<audio$1 src="${audioFileUrl}"`);
                console.warn("[typography/index] data URL 변환 실패, file:// 폴백");
              }
            }
            console.log("[typography/index] HTML 수신 성공, 길이:", html.length, "바이트");
          } else {
            console.warn("[typography/index] 서버 응답 비어있음 (html/illustSvg 둘 다 null)");
          }
        } else {
          console.warn("[typography/index] 생성 실패:", htmlResult?.error);
        }
      } catch (htmlErr) {
        console.warn("[typography/index] 생성 오류:", htmlErr.message);
      }
    }
    const audioDuration = words.length > 0 ? words[words.length - 1].end || 10 : 10;
    const previewData = {
      sceneId,
      styleId,
      directionSchemaVersion: DIRECTION_SCHEMA_VERSION,
      html,
      // kinetic-typo, shape-svg: HTML 통째
      illustSvg,
      // [2026-04-25] flat-illust: 일러스트 SVG만 (글자는 클라가 처리)
      scriptText: scene.text || script || "",
      // [2026-04-25] flat-illust 클라 렌더링용 원본 대본
      words,
      // 단어 타이밍 (라인 시작 시간 계산용)
      colors: settings.colors || DEFAULT_COLORS,
      fontFamily: settings.fontFamily || DEFAULT_FONT,
      audioPath: audioPath || "",
      audioDuration
    };
    await saveCache(projectId, sceneId, previewData);
    console.log(`[typography/index] 미리보기 데이터 생성 완료 — 단어 ${words.length}개, 결과: ${illustSvg ? "illustSvg" : html ? "html" : "empty"}`);
    if (words.length > 0) {
      words.slice(0, 5).forEach((w, i) => {
        console.log(`  [${i}] ${(w.start || 0).toFixed(2)}s~${(w.end || 0).toFixed(2)}s · "${w.word}"`);
      });
      if (words.length > 5) console.log(`  ... (나머지 ${words.length - 5}개 생략)`);
    }
    return {
      success: true,
      data: previewData
    };
  } catch (err) {
    console.error("[typography/index] generatePreviewData 실패:", err.message);
    return {
      success: false,
      error: err.message
    };
  }
}
async function renderTypographyToMp4({
  scene,
  projectId,
  settings = {},
  outputPath,
  onProgress = null,
  mainWindow: mainWindow2 = null
}) {
  const sceneId = scene.id || `scene_${Date.now()}`;
  const cacheData = await loadCache(projectId, sceneId);
  if (!cacheData) {
    return {
      success: false,
      error: "미리보기 데이터 없음. 먼저 미리보기를 생성해주세요."
    };
  }
  const audioDuration = cacheData.audioDuration || 10;
  const fps = 24;
  const durationInFrames = Math.max(fps, Math.round(audioDuration * fps));
  const inputProps = {
    direction: cacheData.direction || null,
    directionSchemaVersion: cacheData.directionSchemaVersion || 1,
    styleId: cacheData.styleId || DEFAULT_STYLE_ID,
    words: cacheData.words || [],
    colors: cacheData.colors || DEFAULT_COLORS,
    fontFamily: cacheData.fontFamily || DEFAULT_FONT,
    audioPath: cacheData.audioPath || "",
    durationInFrames
  };
  return renderToMp4({
    compositionId: COMPOSITION_ID,
    inputProps,
    outputPath,
    onProgress,
    mainWindow: mainWindow2
  });
}
const resolvedFfmpegPath = ffmpegPath?.replace("app.asar", "app.asar.unpacked");
const resolvedFfprobePath = ffprobePath.path?.replace("app.asar", "app.asar.unpacked");
ffmpeg.setFfmpegPath(resolvedFfmpegPath);
ffmpeg.setFfprobePath(resolvedFfprobePath);
console.log("[render] FFmpeg 경로:", resolvedFfmpegPath, "- 존재:", existsSync(resolvedFfmpegPath));
console.log("[render] FFprobe 경로:", resolvedFfprobePath, "- 존재:", existsSync(resolvedFfprobePath));
async function generateSRT(subtitles, outputPath) {
  try {
    let srtContent = "";
    const sorted = [...subtitles].sort((a, b) => a.start - b.start);
    let lastEnd = 0;
    for (const sub of sorted) {
      if (sub.start < lastEnd) {
        console.warn(`[generateSRT] 시간 역전 보정: start ${sub.start.toFixed(3)} → ${lastEnd.toFixed(3)}`);
        sub.start = lastEnd;
      }
      if (sub.end <= sub.start) {
        console.warn(`[generateSRT] end <= start 보정: ${sub.end.toFixed(3)} → ${(sub.start + 0.5).toFixed(3)}`);
        sub.end = sub.start + 0.5;
      }
      lastEnd = sub.end;
    }
    sorted.forEach((sub, index) => {
      srtContent += `${index + 1}
`;
      srtContent += `${formatSRTTime(sub.start)} --> ${formatSRTTime(sub.end)}
`;
      srtContent += `${sub.text}

`;
    });
    const parsedEntries = parseSRT(srtContent);
    let hasTimeIssue = false;
    let lastEndSec = 0;
    for (const entry of parsedEntries) {
      const startSec = parseSRTTimeToSeconds(entry.startTime);
      const endSec = parseSRTTimeToSeconds(entry.endTime);
      if (endSec <= startSec || startSec < lastEndSec) {
        hasTimeIssue = true;
        break;
      }
      lastEndSec = endSec;
    }
    if (hasTimeIssue) {
      console.warn("[generateSRT] 최종 검증에서 타임스탬프 이상 발견 — 재조립");
      srtContent = validateAndRebuildSRT(parsedEntries);
    }
    await writeFile(outputPath, srtContent, "utf-8");
    return {
      success: true,
      filePath: outputPath
    };
  } catch (error) {
    console.error("[render] SRT 자막 생성 에러:", error);
    return {
      success: false,
      error: RENDER.SRT_FAIL(error.message)
    };
  }
}

function applyWatermark(inputPath, logoPath, resolution = "1920x1080") {
  return new Promise((resolve2, reject) => {
    const tempOutput = inputPath.replace(/(\.\w+)$/, `_wm$1`);
    console.log(`[render] 워터마크 후처리 시작: ${logoPath}, 해상도: ${resolution}`);
    const command = ffmpeg(inputPath);
    setActiveCommand(command);
    const videoWidth = parseInt(resolution.split(/x|:/)[0], 10) || 1920;
    const logoWidth = Math.round(videoWidth * 0.1144);
    const filterStr = `[1:v]scale=${logoWidth}:-2,format=rgba,colorchannelmixer=aa=0.33[wmk];[0:v][wmk]overlay=W-w-W*0.02:H*0.02[out]`;
    command.input(logoPath).outputOptions([
      "-filter_complex",
      filterStr,
      "-map",
      "[out]",
      "-map",
      "0:a?",
      "-c:v",
      "libx264",
      "-preset",
      "medium",
      "-crf",
      "23",
      "-c:a",
      "copy"
    ]).output(tempOutput).on("start", (cmdLine) => {
      console.log("[render] 워터마크 FFmpeg 명령어:", cmdLine);
    }).on("end", async () => {
      setActiveCommand(null);
      console.log("[render] 워터마크 후처리 완료");
      try {
        await unlink(inputPath);
        await rename(tempOutput, inputPath);
        resolve2();
      } catch (err) {
        console.error("[render] 워터마크 파일 교체 실패:", err);
        reject(err);
      }
    }).on("error", (err) => {
      setActiveCommand(null);
      if (isCancelled()) {
        console.log("[render] 워터마크 후처리: 취소에 의해 중단됨");
        unlink(tempOutput).catch(() => {});
        resolve2();
        return;
      }
      console.error("[render] 워터마크 후처리 에러:", err.message);
      reject(err);
    }).run();
  });
}

function concatWithDemuxer(concatListPath, outputPath, srtPath, burnSubtitles, subtitleStyle, onProgress, sceneProgressMax = 85, estimatedConcatMs = 0, totalDurationSec = 0) {
  return new Promise((resolve2) => {
    const concatStartTime = Date.now();
    console.log("[render] ===== concatWithDemuxer 시작 =====");
    console.log("[render] concatListPath:", concatListPath);
    console.log("[render] outputPath:", outputPath);
    console.log("[render] srtPath:", srtPath);
    console.log("[render] burnSubtitles:", burnSubtitles);
    const command = ffmpeg().input(concatListPath).inputOptions(["-f", "concat", "-safe", "0", "-avoid_negative_ts", "make_zero"]);
    setActiveCommand(command);
    const outputOpts = ["-c:a", "aac", "-b:a", "192k", "-ar", "44100", "-ac", "2", "-af", "asetpts=PTS-STARTPTS"];
    const vFilters = [];
    let tempAssPath = null;
    if (burnSubtitles && srtPath) {
      const escapedSrt = srtPath.replace(/\\/g, "/").replace(/^([A-Za-z]):/, "$1\\:");
      outputOpts.push("-c:v", "libx264", "-preset", "medium", "-crf", "23");
      const baseFontSize = subtitleStyle?.fontSize || 48;
      const [, resH] = (subtitleStyle?.resolution || "1920:1080").split(":").map(Number);
      const PREVIEW_HEIGHT = 337;
      const scaledFontSize = Math.round(baseFontSize * 0.4 * (resH / PREVIEW_HEIGHT));
      const preset = subtitleStyle?.subtitleStylePreset || "basic";
      const baseStyle = `FontName=Pretendard,Bold=1,PlayResY=${resH},FontSize=${scaledFontSize},PrimaryColour=&H00FFFFFF,MarginV=70`;
      const fontsDir = getFontsDir().replace(/\\/g, "/").replace(/^([A-Za-z]):/, "$1\\:");
      if (preset === "shadow") {
        const shadowStyle = `${baseStyle},BorderStyle=1,OutlineColour=&H00000000,Outline=3,Shadow=2,BackColour=&HA0000000`;
        const srtContent = readFileSync(srtPath, "utf-8");
        const assContent = srtToAss(srtContent, shadowStyle, 2);
        tempAssPath = srtPath.replace(/\.srt$/, ".ass");
        writeFileSync(tempAssPath, assContent, "utf-8");
        const escapedAss = tempAssPath.replace(/\\/g, "/").replace(/^([A-Za-z]):/, "$1\\:");
        console.log(`[render] 자막 번인 (ASS+blur): ${escapedAss}, 폰트 경로: ${fontsDir}`);
        vFilters.push(`subtitles='${escapedAss}':fontsdir='${fontsDir}'`);
      } else {
        const transparency = 100 - 70;
        const bgAlpha = Math.round(transparency * 2.55).toString(16).padStart(2, "0").toUpperCase();
        const forceStyle = `${baseStyle},BorderStyle=3,OutlineColour=&H${bgAlpha}000000,Outline=4,Shadow=0`;
        console.log(`[render] 자막 번인: ${escapedSrt}, 폰트 경로: ${fontsDir}, 스타일: ${forceStyle}`);
        vFilters.push(`subtitles='${escapedSrt}':fontsdir='${fontsDir}':force_style='${forceStyle}'`);
      }
      outputOpts.push("-vf", vFilters.join(","));
    } else {
      outputOpts.push("-c:v", "copy");
    }
    console.log("[render] outputOptions:", outputOpts);
    command.outputOptions(outputOpts).output(outputPath).on("start", (cmdLine) => {
      console.log("[render] FFmpeg 명령어:", cmdLine);
    }).on("stderr", (stderrLine) => {
      console.log("[render] FFmpeg stderr:", stderrLine);
      if (totalDurationSec > 0) {
        const timeMatch = stderrLine.match(/time=(\d{2}):(\d{2}):(\d{2})\.(\d{2})/);
        if (timeMatch) {
          const currentSec = parseInt(timeMatch[1]) * 3600 + parseInt(timeMatch[2]) * 60 + parseInt(timeMatch[3]) + parseInt(timeMatch[4]) / 100;
          const percent = Math.min(currentSec / totalDurationSec * 100, 100);
          const concatRange = 99 - sceneProgressMax;
          const currentProgress = sceneProgressMax + Math.round(percent / 100 * concatRange);
          const concatElapsed = Date.now() - concatStartTime;
          const concatEta = percent > 3 ? Math.round(concatElapsed * (100 - percent) / percent) : Math.max(0, estimatedConcatMs - concatElapsed);
          onProgress?.({
            phase: "최종 영상 생성 중...",
            current: Math.min(currentProgress, 99),
            total: 100,
            eta: concatEta
          });
        }
      }
    }).on("progress", (progress) => {
      if (totalDurationSec > 0) return;
      const percent = Math.min(progress.percent || 0, 100);
      const concatRange = 99 - sceneProgressMax;
      const currentProgress = sceneProgressMax + Math.round(percent / 100 * concatRange);
      const concatElapsed = Date.now() - concatStartTime;
      const concatEta = percent > 3 ? Math.round(concatElapsed * (100 - percent) / percent) : Math.max(0, estimatedConcatMs - concatElapsed);
      onProgress?.({
        phase: "최종 영상 생성 중...",
        current: Math.min(currentProgress, 99),
        total: 100,
        eta: concatEta
      });
    }).on("end", () => {
      setActiveCommand(null);
      if (tempAssPath && existsSync(tempAssPath)) {
        unlink(tempAssPath).catch(() => {});
        console.log("[render] 임시 ASS 파일 삭제:", tempAssPath);
      }
      console.log("[render] ===== concatWithDemuxer 완료 =====");
      onProgress?.({
        phase: "완료!",
        current: 100,
        total: 100,
        eta: 0
      });
      resolve2({
        success: true,
        filePath: outputPath,
        srtPath
      });
    }).on("error", (err, stdout, stderr) => {
      setActiveCommand(null);
      if (tempAssPath && existsSync(tempAssPath)) {
        unlink(tempAssPath).catch(() => {});
      }
      if (isCancelled()) {
        console.log("[render] concat: 취소에 의해 중단됨");
        resolve2({
          success: false,
          error: "렌더링이 취소되었습니다."
        });
        return;
      }
      console.error("[render] ===== concat 에러 발생 =====");
      console.error("[render] 에러 메시지:", err.message);
      console.error("[render] stdout:", stdout);
      console.error("[render] stderr:", stderr);
      console.error("[render] concatListPath:", concatListPath);
      console.error("[render] outputPath:", outputPath);
      resolve2({
        success: false,
        error: err.message
      });
    }).run();
  });
}

function cancelRender() {
  console.log("[render] 렌더링 취소 요청");
  setCancelled(true);
  const cmd = getActiveCommand();
  if (cmd) {
    try {
      cmd.kill("SIGKILL");
      console.log("[render] FFmpeg 프로세스 kill 완료");
    } catch (err) {
      console.warn("[render] FFmpeg kill 실패:", err.message);
    }
  }
}
async function renderVideo(config, onProgress) {
  const {
    segments,
    outputDir,
    projectId,
    resolution = "1920x1080",
    format = "mp4",
    generateSrt: shouldGenerateSrt = true,
    burnSubtitles = true,
    // [추가] 자막 스타일 옵션 (크기, 배경, 프리셋)
    fontSize = 48,
    bgOpacity = 70,
    subtitleStylePreset = "basic",
    // [2026-03-10] 'basic' 배경박스 | 'outline' 테두리 | 'shadow' 입체감
    // [추가] 영상이 음성보다 짧을 때 처리 방식: 'loop' 반복 재생 | 'slowmo' 느리게 재생
    videoShortMode = "loop",
    // [2026-03-10] 배속: 1.0 (원본) | 1.1 | 1.2 | 1.3
    playbackSpeed = 1,
    // [2026-03-28] 영상 자체음성 음소거 토글 (false = 살리기, true = 음소거)
    muteVideoAudio = false,
    // [2026-04-07] 무료 플랜 워터마크 여부
    isFree = false
  } = config;
  if (isRendering()) {
    console.warn("[render] 이미 렌더링 진행 중 — 중복 요청 무시");
    return {
      success: false,
      error: "이미 렌더링이 진행 중입니다."
    };
  }
  setRendering(true);
  setCancelled(false);
  setActiveCommand(null);
  try {
    if (!segments || segments.length === 0) {
      return {
        success: false,
        error: "렌더링할 씬이 없습니다."
      };
    }
    console.log("[render] FFmpeg 사용:", ffmpegPath, "- 존재:", existsSync(ffmpegPath));
    console.log("[render] 씬 수:", segments.length);
    segments.forEach((seg, i) => {
      const imgPath = normalizePath(seg.imagePath);
      const aPath = normalizePath(seg.audioPath);
      console.log(`[render] 씬 ${i + 1}:`, {
        imagePath: imgPath,
        imagePathExists: imgPath ? existsSync(imgPath) : false,
        hasImageBase64: !!seg.imageBase64,
        imageBase64Length: seg.imageBase64?.length || 0,
        hasVideoPath: !!seg.videoPath,
        // [2026-03-28] 오디오 디버그 강화 — TTS 소실 원인 추적
        audioPath: aPath || "없음",
        audioPathExists: aPath ? existsSync(aPath) : false,
        hasAudioDataUrl: !!seg.audioDataUrl,
        audioDuration: seg.duration || 0
      });
    });
    const renderDir = outputDir || await getRenderOutputDir(projectId);
    await mkdir(renderDir, {
      recursive: true
    });
    const now = /* @__PURE__ */ new Date();
    const dateTimeStr = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}-${String(now.getDate()).padStart(2, "0")}-${String(now.getHours()).padStart(2, "0")}${String(now.getMinutes()).padStart(2, "0")}${String(now.getSeconds()).padStart(2, "0")}`;
    const speedSuffix = playbackSpeed && playbackSpeed !== 1 ? `-${playbackSpeed}x` : "";
    const outputPath = join(renderDir, `${dateTimeStr}${speedSuffix}.${format}`);
    const res = resolution.replace("x", ":");
    const tempFiles = [];
    const segmentClips = [];
    const clipDurations = [];
    const subtitleEntries = [];
    let timeOffset = 0;
    const chapterTimecodes = [];
    let lastChapterIdx = -1;
    const sceneProgressMax = segments.length > 80 ? 70 : segments.length > 40 ? 78 : 85;
    const renderStartTime = Date.now();
    let completedContentSec = 0;
    let totalEstimatedContentSec = segments.reduce((sum, s) => sum + (s.duration || 5), 0);
    let lastEta = 0;
    for (let i = 0; i < segments.length; i++) {
      const seg = segments[i];
      if (seg.chapterIdx !== void 0 && seg.chapterIdx !== lastChapterIdx) {
        chapterTimecodes.push({
          chapterIdx: seg.chapterIdx,
          startSec: timeOffset,
          title: seg.chapterTitle || ""
        });
        lastChapterIdx = seg.chapterIdx;
      }
      if (isCancelled()) {
        console.log(`[render] 렌더링 취소됨 (씬 ${i + 1}에서 중단)`);
        await Promise.allSettled(tempFiles.map((f) => unlink(f).catch(() => {})));
        return {
          success: false,
          error: "렌더링이 취소되었습니다."
        };
      }
      const progressBefore = Math.round((i + 0.5) / segments.length * sceneProgressMax);
      onProgress?.({
        phase: `씬 ${i + 1}/${segments.length} 처리 중...`,
        current: progressBefore,
        total: 100,
        eta: lastEta
      });
      if (seg.video?.model === "typography" || seg.selectedStyle === "typography") {
        const typOutputPath = join(renderDir, `typography_${dateTimeStr}_${i}.mp4`);
        const typResult = await renderTypographyToMp4({
          scene: {
            id: seg.mediaKey || `seg_${i}`,
            text: seg.scriptText || seg.text || ""
          },
          projectId: seg.projectId || "",
          settings: {},
          outputPath: typOutputPath,
          onProgress: (p) => onProgress?.({
            phase: `씬 ${i + 1} 타이포그래피 렌더링 중...`,
            current: progressBefore + Math.round(p.percent * 0.01),
            total: 100,
            eta: lastEta
          })
        });
        if (typResult.success) {
          clipFiles.push(typOutputPath);
          tempFiles.push(typOutputPath);
          timeOffset += 5;
          continue;
        } else {
          console.warn(`[render] 타이포그래피 씬 ${i + 1} 실패 (일반 렌더링으로 폴백):`, typResult.error);
        }
      }
      let audioFilePath = normalizePath(seg.audioPath);
      if (audioFilePath && !existsSync(audioFilePath)) {
        console.warn(`[render] 씬 ${i + 1}: audioPath 파일 없음, audioDataUrl 폴백 시도 - ${audioFilePath}`);
        audioFilePath = null;
      }
      if (!audioFilePath && seg.audioDataUrl) {
        const match = seg.audioDataUrl.match(/^data:audio\/\w+;base64,(.+)$/);
        if (match) {
          audioFilePath = join(renderDir, `temp_audio_${dateTimeStr}_${i}.mp3`);
          await writeFile(audioFilePath, Buffer.from(match[1], "base64"));
          tempFiles.push(audioFilePath);
          console.log(`[render] 씬 ${i + 1}: audioDataUrl → 임시 파일 저장 완료 - ${audioFilePath}`);
        }
      }
      if (!audioFilePath) {
        console.warn(`[render] 씬 ${i + 1}: ❌ TTS 없음 (audioPath=${seg.audioPath || "null"}, audioDataUrl=${seg.audioDataUrl ? "있음(" + seg.audioDataUrl.length + "자)" : "없음"})`);
      } else {
        console.log(`[render] 씬 ${i + 1}: ✅ TTS 확보 - ${audioFilePath}`);
      }
      const segEstimate = seg.duration || 5;
      let clipDuration = segEstimate;
      if (audioFilePath) {
        const audioDur = await getMediaDuration(audioFilePath);
        if (audioDur > 0) {
          clipDuration = audioDur / playbackSpeed;
          totalEstimatedContentSec += audioDur / playbackSpeed - segEstimate;
        }
      }
      const clipPath = join(renderDir, `temp_clip_${dateTimeStr}_${i}.mp4`);
      tempFiles.push(clipPath);
      let clipCreated = false;
      const videoPath = normalizePath(seg.videoPath);
      let imgPath = normalizePath(seg.imagePath);
      let keepVideoAudio = !muteVideoAudio && !!videoPath && existsSync(videoPath || "");
      let originalVideoForAudio = null;
      if (videoPath && existsSync(videoPath)) {
        console.log(`[render] 씬 ${i + 1}: 비디오 변환 시도 - ${videoPath}${keepVideoAudio ? " (자체음성 보존 요청)" : ""}`);
        const result = await reencodeVideo(videoPath, clipPath, res, clipDuration, videoShortMode, keepVideoAudio);
        clipCreated = result.success;
        keepVideoAudio = !!result.hasAudio;
        if (!keepVideoAudio && !muteVideoAudio && audioFilePath) {
          const origHasAudio = await hasAudioStream(videoPath);
          if (origHasAudio) {
            keepVideoAudio = true;
            originalVideoForAudio = videoPath;
            console.log(`[render] 씬 ${i + 1}: 원본 영상 자체음성 첫 재생분만 premix에 사용`);
          }
        }
        if (!clipCreated) console.error(`[render] 씬 ${i + 1} 비디오 변환 실패:`, result.error);
      } else {
        console.log(`[render] 씬 ${i + 1}: imagePath=${imgPath || "null"}, imageBase64 길이=${seg.imageBase64?.length || 0}`);
        if (imgPath && !existsSync(imgPath)) {
          console.warn(`[render] 씬 ${i + 1}: imagePath 파일 없음, base64 시도 - ${imgPath}`);
          imgPath = null;
        }
        if (!imgPath && seg.imageBase64) {
          imgPath = join(renderDir, `temp_img_${dateTimeStr}_${i}.png`);
          try {
            await writeFile(imgPath, Buffer.from(seg.imageBase64, "base64"));
            tempFiles.push(imgPath);
            console.log(`[render] 씬 ${i + 1}: 임시 이미지 저장 완료 - ${imgPath}`);
          } catch (writeErr) {
            console.error(`[render] 씬 ${i + 1}: 임시 이미지 저장 실패 -`, writeErr.message);
            imgPath = null;
          }
        }
        if (imgPath) {
          const kbEffect = getEffectForIndex(i);
          console.log(`[render] 씬 ${i + 1}: Ken Burns 효과 적용 시도 - ${kbEffect}`);
          const result = await applyKenBurnsEffect(imgPath, clipDuration, clipPath, {
            effect: kbEffect,
            resolution: res
          });
          clipCreated = result.success;
          if (!clipCreated) console.error(`[render] 씬 ${i + 1} Ken Burns 실패:`, result.error);
          else console.log(`[render] 씬 ${i + 1}: Ken Burns 성공`);
        } else {
          console.log(`[render] 씬 ${i + 1}: 검은 화면 대체 시도`);
          const result = await createBlackVideo(clipDuration, clipPath, res);
          clipCreated = result.success;
          if (!clipCreated) console.error(`[render] 씬 ${i + 1} 검은 화면 생성 실패:`, result.error);
        }
      }
      if (!clipCreated) {
        console.warn(`[render] 씬 ${i + 1}: 클립 생성 실패 → 검은 화면 fallback 재시도`);
        const fallbackResult = await createBlackVideo(clipDuration, clipPath, res);
        clipCreated = fallbackResult.success;
        if (!clipCreated) {
          console.error(`[render] 씬 ${i + 1}: 검은 화면 fallback도 실패 - 스킵:`, fallbackResult.error);
          continue;
        }
      }
      const avPath = join(renderDir, `temp_av_${dateTimeStr}_${i}.mp4`);
      tempFiles.push(avPath);
      const totalClipDuration = clipDuration + SEGMENT_GAP_SEC;
      let finalClipPath = clipPath;
      if (audioFilePath) {
        const mergeResult = await mergeClipAudio(clipPath, audioFilePath, avPath, clipDuration, SEGMENT_GAP_SEC, playbackSpeed, keepVideoAudio, originalVideoForAudio, seg.ttsModelId);
        if (mergeResult.success) {
          finalClipPath = avPath;
          segmentClips.push(avPath);
        } else {
          console.warn(`[render] 씬 ${i + 1}: mergeClipAudio 실패, 무음 fallback 적용`);
          const silentFallback = await addSilentAudio(clipPath, avPath, clipDuration);
          finalClipPath = silentFallback.success ? avPath : clipPath;
          segmentClips.push(finalClipPath);
        }
      } else if (keepVideoAudio) {
        const padResult = await addSilentAudio(clipPath, avPath, clipDuration, SEGMENT_GAP_SEC, true);
        finalClipPath = padResult.success ? avPath : clipPath;
        segmentClips.push(finalClipPath);
      } else {
        const silentResult = await addSilentAudio(clipPath, avPath, clipDuration);
        finalClipPath = silentResult.success ? avPath : clipPath;
        segmentClips.push(finalClipPath);
      }
      clipDurations.push(totalClipDuration);
      const subtitleStart = timeOffset;
      let entries = [];
      if (seg.text) {
        console.log(`[render] 씬 ${i + 1} 자막: start=${subtitleStart.toFixed(2)}초, dur=${totalClipDuration.toFixed(2)}초 (audio=${clipDuration.toFixed(2)}초)`);
        entries = createSubtitleEntries(seg.text, subtitleStart, totalClipDuration);
        subtitleEntries.push(...entries);
      }
      timeOffset += totalClipDuration;
      completedContentSec += clipDuration;
      const elapsed = Date.now() - renderStartTime;
      const remainingContentSec = totalEstimatedContentSec - completedContentSec;
      let etaAfterScene = 0;
      if (i >= 4 && completedContentSec > 0) {
        const msPerSec = elapsed / completedContentSec;
        const totalExpectedSceneMs = msPerSec * totalEstimatedContentSec;
        const concatEstimate = totalExpectedSceneMs * ((100 - sceneProgressMax) / sceneProgressMax);
        etaAfterScene = Math.max(0, Math.round(remainingContentSec * msPerSec + concatEstimate));
      }
      lastEta = etaAfterScene;
      const weightedProgress = Math.round((i + 1) / segments.length * sceneProgressMax);
      onProgress?.({
        phase: `씬 ${i + 1}/${segments.length} 완료`,
        current: weightedProgress,
        total: 100,
        eta: etaAfterScene
      });
    }
    const totalSceneMs = Date.now() - renderStartTime;
    const concatRatio = (100 - sceneProgressMax) / sceneProgressMax;
    const estimatedConcatMs = Math.round(totalSceneMs * concatRatio);
    onProgress?.({
      phase: `모든 씬 처리 완료 (${segments.length}/${segments.length})`,
      current: sceneProgressMax,
      total: 100,
      eta: estimatedConcatMs
    });
    if (segmentClips.length === 0) {
      console.error("[render] 클립 생성 실패 - 씬 수:", segments.length);
      const segmentInfo = segments.map((seg, i) => ({
        idx: i + 1,
        hasImagePath: !!seg.imagePath,
        hasBase64: !!seg.imageBase64,
        base64Len: seg.imageBase64?.length || 0,
        hasVideoPath: !!seg.videoPath
      }));
      console.error("[render] 씬 상세:", JSON.stringify(segmentInfo, null, 2));
      return {
        success: false,
        error: RENDER.ALL_CLIPS_FAIL(segments.length, segments.filter((s) => s.imagePath || s.imageBase64).length)
      };
    }
    let srtPath = null;
    if ((shouldGenerateSrt || burnSubtitles) && subtitleEntries.length > 0) {
      srtPath = join(renderDir, `${dateTimeStr}-자막.srt`);
      await generateSRT(subtitleEntries, srtPath);
    }
    if (isCancelled()) {
      console.log("[render] 렌더링 취소됨 (최종 합성 전 중단)");
      await Promise.allSettled(tempFiles.map((f) => unlink(f).catch(() => {})));
      return {
        success: false,
        error: "렌더링이 취소되었습니다."
      };
    }
    onProgress?.({
      phase: "영상 합치는 중...",
      current: sceneProgressMax,
      total: 100,
      eta: estimatedConcatMs
    });
    const concatListPath = join(renderDir, `concat_${dateTimeStr}.txt`);
    tempFiles.push(concatListPath);
    const concatContent = segmentClips.map((p, idx) => {
      const line = `file '${p.replace(/\\/g, "/")}'`;
      return clipDurations[idx] !== void 0 ? `${line}
duration ${clipDurations[idx].toFixed(6)}` : line;
    }).join("\n");
    await writeFile(concatListPath, concatContent, "utf-8");
    const subtitleStyle = {
      fontSize,
      bgOpacity,
      resolution: res,
      subtitleStylePreset
    };
    const finalResult = await concatWithDemuxer(concatListPath, outputPath, srtPath, burnSubtitles, subtitleStyle, onProgress, sceneProgressMax, estimatedConcatMs, timeOffset);
    if (isFree && finalResult.success) {
      const logoPath = join(app.isPackaged ? process.resourcesPath : app.getAppPath(), "logo.png");
      if (existsSync(logoPath)) {
        try {
          await applyWatermark(outputPath, logoPath, resolution);
          console.log("[render] 무료 플랜 워터마크 적용 완료");
        } catch (err) {
          console.warn("[render] 워터마크 적용 실패 (영상은 정상 출력):", err.message);
        }
      } else {
        console.warn("[render] 워터마크 로고 없음:", logoPath);
      }
    }
    await Promise.allSettled(tempFiles.map((f) => unlink(f).catch(() => {})));
    if (finalResult.success && srtPath) {
      finalResult.srtPath = srtPath;
    }
    if (finalResult.success) {
      finalResult.chapterTimecodes = chapterTimecodes;
    }
    return finalResult;
  } catch (error) {
    console.error("[render] renderVideo 에러:", error);
    return {
      success: false,
      error: RENDER.RENDER_FAIL(error.message)
    };
  } finally {
    setRendering(false);
  }
}
async function mergeImageAudio(imagePath, audioPath, outputPath, options = {}) {
  const {
    resolution = "1920:1080"
  } = options;
  console.log(`[render] mergeImageAudio: ${imagePath} + ${audioPath} → ${outputPath}`);
  return new Promise((resolve2) => {
    ffmpeg().input(imagePath).loop().input(audioPath).outputOptions([
      "-c:v",
      "libx264",
      "-tune",
      "stillimage",
      "-c:a",
      "aac",
      "-b:a",
      "192k",
      "-pix_fmt",
      "yuv420p",
      "-vf",
      // [수정] cover 모드: 비율 유지하면서 화면 꽉 채움 (넘치는 부분은 잘라냄)
      `scale=${resolution}:force_original_aspect_ratio=increase,crop=${resolution}`,
      "-shortest"
    ]).output(outputPath).on("start", (cmd) => console.log("[render] mergeImageAudio 명령어:", cmd)).on("end", () => {
      resolve2({
        success: true,
        filePath: outputPath
      });
    }).on("error", (err, stdout, stderr) => {
      console.error("[render] mergeImageAudio 에러:", err.message);
      console.error("[render] stderr:", stderr);
      resolve2({
        success: false,
        error: err.message
      });
    }).run();
  });
}

function registerRenderHandlers(mainWindow2) {
  ipcMain.handle("render:video", async (_, config) => {
    return await renderVideo(config, (progress) => {
      mainWindow2?.webContents.send("render:progress", progress);
    });
  });
  ipcMain.handle("render:cancel", async () => {
    cancelRender();
    return {
      success: true
    };
  });
  ipcMain.handle("render:mergeImageAudio", async (_, {
    imagePath,
    audioPath,
    outputPath,
    options
  }) => {
    for (const [label, p] of [
        ["imagePath", imagePath],
        ["audioPath", audioPath],
        ["outputPath", outputPath]
      ]) {
      const check = validatePath(p);
      if (!check.valid) {
        console.warn(`[보안] render:mergeImageAudio ${label} 차단:`, check.error);
        return {
          success: false,
          error: "허용되지 않은 파일 경로입니다."
        };
      }
    }
    return await mergeImageAudio(imagePath, audioPath, outputPath, options);
  });
  ipcMain.handle("render:generateSRT", async (_, {
    subtitles,
    outputPath
  }) => {
    const check = validatePath(outputPath);
    if (!check.valid) {
      console.warn("[보안] render:generateSRT 경로 차단:", check.error);
      return {
        success: false,
        error: "허용되지 않은 파일 경로입니다."
      };
    }
    return await generateSRT(subtitles, outputPath);
  });
  ipcMain.handle("render:exportPremiereXML", async (_, config) => {
    try {
      const {
        generatePremiereXML
      } = await import("./premiereXml-DrM0XYUM.js");
      const {
        getProjectDir: getProjectDir2
      } = await Promise.resolve().then(() => projectPaths);
      const projectDir = await getProjectDir2(config.projectId, "final_video");
      const fileName = (config.defaultFileName || "sequence.xml").replace(/[<>:"/\\|?*]/g, "_");
      const outputPath = normalize(join(projectDir, fileName));
      return await generatePremiereXML({
        ...config,
        outputPath
      });
    } catch (error) {
      console.error("[render:exportPremiereXML] 에러:", error);
      return {
        success: false,
        error: error.message
      };
    }
  });
  ipcMain.handle("render:getDefaultDir", async (_, projectId) => {
    const {
      getRenderOutputDir: getRenderOutputDir2
    } = await Promise.resolve().then(() => projectPaths);
    return await getRenderOutputDir2(projectId);
  });
  ipcMain.handle("render:openFolder", async (_, filePath, opts = {}) => {
    try {
      const check = validatePath(filePath);
      if (!check.valid) {
        const safePath = resolve(normalize(filePath || ""));
        if (safePath && existsSync(safePath) && statSync(safePath).isDirectory()) {
          console.log("[render:openFolder] 외부 폴더(화이트리스트 외) 탐색기 열기:", safePath);
          shell.openPath(safePath);
          return {
            success: true
          };
        }
        console.warn("[보안] render:openFolder 경로 차단:", check.error);
        return {
          success: false,
          error: "허용되지 않은 경로입니다."
        };
      }
      const normalized = check.resolved;
      console.log("[render:openFolder] 경로:", normalized, "| 존재:", existsSync(normalized), "| opts:", opts);
      if (existsSync(normalized)) {
        if (statSync(normalized).isDirectory()) {
          shell.openPath(normalized);
        } else {
          shell.showItemInFolder(normalized);
        }
      } else if (opts.createIfMissing) {
        mkdirSync(normalized, {
          recursive: true
        });
        console.log("[render:openFolder] 폴더 생성 후 열기:", normalized);
        shell.openPath(normalized);
      } else {
        const dir = dirname(normalized);
        console.log("[render:openFolder] 파일 없음, 폴더 열기:", dir);
        shell.openPath(dir);
      }
      return {
        success: true
      };
    } catch (error) {
      console.error("[render:openFolder] 에러:", error);
      return {
        success: false,
        error: error.message
      };
    }
  });
}

function cancelVideoGeneration() {
  return false;
}
async function generateVideoViaProxy(config, options, projectId) {
  try {
    let imageToSend = options.imageUrl;
    if (imageToSend?.startsWith("data:")) {
      try {
        const sharp2 = (await import("sharp")).default;
        const base64Data = imageToSend.replace(/^data:image\/\w+;base64,/, "");
        const buf = Buffer.from(base64Data, "base64");
        const compressed = await sharp2(buf).resize(1280, 720, {
          fit: "inside",
          withoutEnlargement: true
        }).jpeg({
          quality: 75
        }).toBuffer();
        imageToSend = `data:image/jpeg;base64,${compressed.toString("base64")}`;
        console.log(`[generateVideoViaProxy] 이미지 압축: ${(base64Data.length / 1024).toFixed(0)}KB → ${(compressed.length / 1024).toFixed(0)}KB`);
      } catch (compressErr) {
        console.warn("[generateVideoViaProxy] 이미지 압축 실패, 원본 전송:", compressErr.message);
      }
    }
    const result = await proxyVideoGenerate(config.userId, config.modelKey, options.prompt, {
      image_url: imageToSend
    });
    if (!result.success) return result;
    const videoUrl = result.result?.videoUrl;
    if (!videoUrl) {
      return {
        success: false,
        error: "영상 생성 결과 없음"
      };
    }
    const projectDir = await getProjectDir(projectId, "video");
    const uniqId = `${Date.now()}_${Math.random().toString(36).slice(2, 8)}`;
    const filename = `proxy_${uniqId}.mp4`;
    const filePath = join(projectDir, filename);
    const res = await fetch(videoUrl);
    if (!res.ok) return {
      success: false,
      error: `영상 다운로드 실패: ${res.status}`
    };
    const buffer = Buffer.from(await res.arrayBuffer());
    await writeFile(filePath, buffer);
    return {
      success: true,
      videoUrl,
      filePath,
      credits: result.credits
    };
  } catch (err) {
    console.error("[generateVideoViaProxy] 오류:", err.message);
    return {
      success: false,
      error: err.message
    };
  }
}
async function generateVideo(config, options, projectId = null) {
  if (config.provider === "proxy") {
    return generateVideoViaProxy(config, options, projectId);
  }
  return {
    success: false,
    error: VIDEO.UNSUPPORTED_PROVIDER
  };
}

function buildVideoPrompt(sceneDescription, options = {}) {
  const {
    style = "cinematic", characterInfo = null, cameraMove = "slow_zoom"
  } = options;
  const stylePrompts = {
    cinematic: "Cinematic quality, professional lighting, movie-like composition",
    anime: "Anime style animation, vibrant colors, expressive movements",
    realistic: "Photorealistic, natural lighting, lifelike movements",
    "3d": "3D rendered, high quality CGI, smooth animation"
  };
  const cameraPrompts = {
    slow_zoom: "slow zoom in, subtle camera movement",
    pan_left: "camera pans left smoothly",
    pan_right: "camera pans right smoothly",
    static: "static camera, no movement",
    dolly: "dolly shot, forward movement"
  };
  let prompt = `${sceneDescription}

Style: ${stylePrompts[style] || stylePrompts.cinematic}`;
  if (characterInfo) {
    prompt += `

Character: ${characterInfo}`;
  }
  prompt += `

Camera: ${cameraPrompts[cameraMove] || cameraPrompts.slow_zoom}`;
  return prompt;
}
const videoProviders = [{
    id: "seedance",
    name: "Seedance 1.0 Pro Fast",
    description: "ByteDance 고품질 영상 생성",
    costPer5sec: 100,
    features: ["Image to Video", "720p", "Seedance 1.0 Pro Fast"]
  },
  {
    id: "veo",
    name: "Veo 3.0 Fast",
    description: "Google AI 영상 생성 (텍스트/이미지→영상)",
    costPer5sec: 1050,
    features: ["Image to Video", "Text to Video", "16:9", "Veo 3.0 Model"]
  }
];

function registerVideoHandlers(store2, mainWindow2) {
  function notifyCredits(credits) {
    if (credits) mainWindow2?.webContents?.send("credits-updated", credits);
  }
  ipcMain.handle("video:cancelGenerate", async () => {
    return {
      success: cancelVideoGeneration()
    };
  });
  ipcMain.handle("video:generate", async (_, {
    provider,
    prompt,
    imageUrl,
    options,
    overrideModel,
    projectId
  }) => {
    const videoId = overrideModel;
    if (!videoId) {
      return {
        success: false,
        error: "영상 모델이 지정되지 않았습니다. 상단에서 모델을 선택해주세요."
      };
    }
    const modelConfig = getModelConfig("video", videoId);
    const userId = store2.get("saas_user_id");
    if (!userId) return {
      success: false,
      error: "로그인이 필요합니다."
    };
    const config = resolveSaasProxyConfig("video", videoId, userId);
    const mergedOptions = {
      prompt,
      imageUrl,
      ...options,
      model: modelConfig?.model,
      width: modelConfig?.width,
      height: modelConfig?.height
    };
    console.log("[videoHandlers] videoId:", videoId, "| model:", mergedOptions.model, "| 해상도:", mergedOptions.width, "x", mergedOptions.height);
    const result = await generateVideo(config, mergedOptions, projectId);
    if (result?.credits) notifyCredits(result.credits);
    return result;
  });
  ipcMain.handle("video:buildPrompt", async (_, {
    sceneDescription,
    options
  }) => {
    return buildVideoPrompt(sceneDescription, options);
  });
  ipcMain.handle("video:getProviders", async () => {
    return videoProviders;
  });
  ipcMain.handle("video:saveUploaded", async (_, {
    buffer,
    filename,
    projectId
  }) => {
    try {
      const {
        getProjectDir: getProjectDir2
      } = await Promise.resolve().then(() => projectPaths);
      const projectDir = await getProjectDir2(projectId, "video");
      const safeFilename = `uploaded_${Date.now()}_${filename.replace(/[^a-zA-Z0-9._-]/g, "_")}`;
      const filePath = join(projectDir, safeFilename);
      await writeFile(filePath, Buffer.from(buffer));
      return {
        success: true,
        filePath
      };
    } catch (error) {
      console.error("[video:saveUploaded] 에러:", error);
      return {
        success: false,
        error: error.message
      };
    }
  });
}

function registerUpdaterHandlers() {
  ipcMain.handle("updater:check", async () => {
    return await checkForUpdates();
  });
  ipcMain.handle("updater:download", async () => {
    return await downloadUpdate();
  });
  ipcMain.handle("updater:install", async () => {
    installUpdate();
    return {
      success: true
    };
  });
  ipcMain.handle("updater:getInfo", async () => {
    return getUpdateInfo();
  });
  ipcMain.handle("updater:getPreviousVersions", async () => {
    return getPreviousVersions();
  });
  ipcMain.handle("updater:rollback", async (_, version) => {
    return await rollbackToVersion(version);
  });
  ipcMain.handle("updater:setAutoUpdate", async (_, enabled) => {
    return setAutoUpdate(enabled);
  });
}

function registerFeedbackHandlers(mainWindow2, store2) {
  ipcMain.handle("feedback:collectDiagnostics", async () => {
    try {
      let screenshot = null;
      try {
        const image = await mainWindow2.webContents.capturePage();
        screenshot = image.toJPEG(80).toString("base64");
      } catch (err) {
        console.error("[feedback] 스크린샷 캡쳐 실패:", err.message);
      }
      const logs = getRecentLogs();
      const appVersion = app.getVersion();
      const osInfo = `${os.type()} ${os.release()} (${os.arch()})`;
      const aiModels = {
        llm: store2.get("selectedLlm", "gemini"),
        ...store2.get("apiSelections", {})
      };
      const userEmail = store2.get("saas_email", "") || "";
      const userName = store2.get("saas_name", "") || "";
      const lastOriginalError = getLastOriginalError();
      return {
        screenshot,
        logs,
        appVersion,
        osInfo,
        aiModels,
        userEmail,
        userName,
        lastOriginalError
      };
    } catch (err) {
      console.error("[feedback] 진단 데이터 수집 실패:", err.message);
      return {
        screenshot: null,
        logs: "",
        appVersion: app.getVersion(),
        osInfo: "",
        aiModels: {}
      };
    }
  });
}
const TYPOGRAPHY_STYLES = [{
    id: "kinetic-typo",
    name: "키네틱 타이포",
    description: "글자가 춤추는 역동적 스타일. AI가 단어마다 맞춤 효과를 연출합니다.",
    badge: "✨ AI 연출",
    ready: true
  },
  {
    id: "shape-svg",
    name: "도형 애니메이션",
    description: "아이콘과 도형 위주의 역동적 구성.",
    badge: "✨ AI 연출",
    ready: true
  },
  {
    id: "flat-illust",
    name: "플랫 일러스트",
    description: "귀여운 일러스트 느낌의 영상 스타일.",
    badge: "✨ AI 연출",
    ready: true
  },
  {
    id: "minimal",
    name: "미니멀",
    description: "여백을 살린 담백하고 깔끔한 스타일.",
    ready: false,
    comingSoon: true
  },
  {
    id: "retro",
    name: "레트로",
    description: "80년대 네온·스캔라인 감성의 복고풍 스타일.",
    ready: false,
    comingSoon: true
  }
];

function getTypographyStyles() {
  return TYPOGRAPHY_STYLES;
}
const TYPOGRAPHY_FONTS = [{
  id: "pretendard-bold",
  label: "프리텐다드 볼드",
  fileName: "Pretendard-Bold.otf",
  weight: 700
}];

function getTypographyFonts() {
  return TYPOGRAPHY_FONTS;
}

function getModelDir() {
  return join(app.getPath("userData"), "transformers-cache");
}
async function ensureModelDownloaded(onProgress = null) {
  try {
    const {
      mkdirSync: mkdirSync2
    } = await import("fs");
    const cacheDir = getModelDir();
    if (!existsSync(cacheDir)) {
      mkdirSync2(cacheDir, {
        recursive: true
      });
    }
    console.log("[whisperModel] 캐시 폴더 준비 완료:", cacheDir);
    console.log("[whisperModel] 모델은 음성 분석 첫 실행 시 자동 다운로드됩니다 (~244MB)");
    return {
      success: true,
      path: cacheDir
    };
  } catch (err) {
    console.error("[whisperModel] 캐시 폴더 생성 실패:", err.message);
    return {
      success: false,
      error: err.message
    };
  }
}

function registerTypographyHandlers(store2, mainWindow2) {
  const getUserId = () => store2.get("saas_user_id");
  ipcMain.handle("typography:listTemplates", () => {
    return {
      success: true,
      data: getTypographyStyles()
    };
  });
  ipcMain.handle("typography:listFonts", () => {
    return {
      success: true,
      data: getTypographyFonts()
    };
  });
  ipcMain.handle("typography:preview", async (_e, payload) => {
    const userId = getUserId();
    if (!userId) return {
      success: false,
      error: "로그인이 필요합니다."
    };
    const {
      scene,
      script,
      projectId,
      settings,
      forceRegenerate
    } = payload || {};
    if (!scene || !projectId) {
      return {
        success: false,
        error: "씬 정보 또는 프로젝트 ID가 없습니다."
      };
    }
    try {
      const boundDirection = async (dirPayload) => proxyTypographyDirection(userId, dirPayload);
      const boundHtml = async (htmlPayload) => proxyTypographyHtml(userId, htmlPayload);
      const result = await generatePreviewData({
        scene,
        script,
        projectId,
        settings,
        proxyTypographyDirection: boundDirection,
        proxyTypographyHtml: boundHtml,
        // PoC: 우선 HTML 시도
        forceRegenerate: !!forceRegenerate
      });
      return result;
    } catch (err) {
      console.error("[typographyHandlers] preview 오류:", err.message);
      return {
        success: false,
        error: err.message
      };
    }
  });
  ipcMain.handle("typography:regenerateDirection", async (_e, payload) => {
    const userId = getUserId();
    if (!userId) return {
      success: false,
      error: "로그인이 필요합니다."
    };
    const {
      scene,
      script,
      projectId,
      settings
    } = payload || {};
    if (!scene || !projectId) {
      return {
        success: false,
        error: "씬 정보 또는 프로젝트 ID가 없습니다."
      };
    }
    try {
      const boundDirection = async (dirPayload) => proxyTypographyDirection(userId, dirPayload);
      const boundHtml = async (htmlPayload) => proxyTypographyHtml(userId, htmlPayload);
      const result = await generatePreviewData({
        scene,
        script,
        projectId,
        settings,
        proxyTypographyDirection: boundDirection,
        proxyTypographyHtml: boundHtml,
        forceRegenerate: true
      });
      return result;
    } catch (err) {
      console.error("[typographyHandlers] regenerateDirection 오류:", err.message);
      return {
        success: false,
        error: err.message
      };
    }
  });
  ipcMain.handle("typography:cancel", async (_e, _payload) => {
    return {
      success: true
    };
  });
  ipcMain.handle("typography:ensureWhisperModel", async () => {
    try {
      const result = await ensureModelDownloaded((progress) => {
        if (mainWindow2 && !mainWindow2.isDestroyed()) {
          mainWindow2.webContents.send("typography:whisperProgress", progress);
        }
      });
      return result;
    } catch (err) {
      console.error("[typographyHandlers] ensureWhisperModel 오류:", err.message);
      return {
        success: false,
        error: err.message
      };
    }
  });
}
process.stdout?.on("error", (err) => {
  if (err.code !== "EPIPE") throw err;
});
process.stderr?.on("error", (err) => {
  if (err.code !== "EPIPE") throw err;
});
app.isPackaged ? join(process.resourcesPath, "resources") : join(app.getAppPath(), "resources");
const oldUserData = join(app.getPath("appData"), "ai-pd-saas");
const newUserData = app.getPath("userData");
if (existsSync(oldUserData) && !existsSync(join(newUserData, "_migrated_from_saas"))) {
  try {
    if (!existsSync(newUserData)) mkdirSync(newUserData, {
      recursive: true
    });
    cpSync(oldUserData, newUserData, {
      recursive: true,
      force: false,
      errorOnExist: false
    });
    writeFileSync(join(newUserData, "_migrated_from_saas"), "");
    console.log("[마이그레이션] ai-pd-saas → ai-pd 완료");
  } catch (e) {
    console.error("[마이그레이션] 실패:", e.message);
  }
}
const machineKey = createHash("sha256").update(`ai-pd-${process.env.USERNAME || "user"}-${app.getPath("appData")}`).digest("hex").substring(0, 32);
const sharedStore = createSafeStore({
  encryptionKey: machineKey,
  name: "config-v2"
});
if (!sharedStore.get("_migrated_v2")) {
  try {
    const legacyStore = createSafeStore({
      encryptionKey: "ai-pd-secure-key-2024"
    });
    if (legacyStore.size > 0) {
      sharedStore.store = {
        ...legacyStore.store,
        _migrated_v2: true
      };
      legacyStore.clear();
    } else {
      sharedStore.set("_migrated_v2", true);
    }
  } catch {
    sharedStore.set("_migrated_v2", true);
  }
}
const store = new StoreManager(sharedStore);
setStoreManagerInstance(store);
store.restoreLastUser();
let mainWindow;

function createWindow() {
  const {
    x,
    y,
    width: screenWidth,
    height: screenHeight
  } = screen.getPrimaryDisplay().workArea;
  mainWindow = new BrowserWindow({
    x,
    y,
    width: 1680,
    height: screenHeight,
    minWidth: 1440,
    minHeight: 960,
    show: false,
    autoHideMenuBar: true,
    icon: join(__dirname, "../../build/icon.png"),
    frame: false,
    // 커스텀 타이틀바 사용
    titleBarStyle: "hidden",
    webPreferences: {
      preload: join(__dirname, "../preload/index.mjs"),
      sandbox: false,
      contextIsolation: true,
      nodeIntegration: false,
      // [이유] 로컬 파일(영상/이미지) file:// 프로토콜 접근 허용
      webSecurity: false,
      // [2026-04-15] 보안: DevTools는 개발 모드에서만 허용 (F12, Ctrl+Shift+I 등 전부 차단)
      devTools: is.dev,
      // [이유] 렌더링 중 다른 페이지로 이동해도 IPC 통신이 throttle되지 않도록
      backgroundThrottling: false,
      // [이유] 한국어 맞춤법 빨간 밑줄 제거
      spellcheck: false
    }
  });
  mainWindow.on("ready-to-show", () => {
    if (!app.isPackaged) mainWindow.setTitle("AI PD [Dev]");
    mainWindow.show();
  });
  mainWindow.webContents.setWindowOpenHandler((details) => {
    try {
      const url = new URL(details.url);
      if (url.protocol === "https:" || url.protocol === "http:") {
        shell.openExternal(details.url);
      } else {
        console.warn("[보안] 차단된 외부 URL:", details.url);
      }
    } catch {
      console.warn("[보안] 잘못된 URL 형식:", details.url);
    }
    return {
      action: "deny"
    };
  });
  mainWindow.webContents.on("will-navigate", (event, url) => {
    const devUrl = process.env["ELECTRON_RENDERER_URL"] || "";
    if (!url.startsWith("file://") && !url.startsWith(devUrl)) {
      event.preventDefault();
      console.warn("[보안] 차단된 네비게이션:", url);
    }
  });
  if (is.dev && process.env["ELECTRON_RENDERER_URL"]) {
    mainWindow.loadURL(process.env["ELECTRON_RENDERER_URL"]);
  } else {
    mainWindow.loadFile(join(__dirname, "../renderer/index.html"));
  }
}
async function cleanupStoreBase64() {
  if (store.get("storeCleanedV2", false)) return;
  try {
    const projects = store.get("projects", []);
    let cleaned = false;
    const {
      mkdir: mkdirFs,
      writeFile: writeFileFs
    } = await import("fs/promises");
    const {
      getUserFolder: getUserFolder2
    } = await Promise.resolve().then(() => storeManager);
    const folder = getUserFolder2();
    const baseDir = folder ? join(app.getPath("documents"), "ai-pd-projects", folder) : join(app.getPath("documents"), "ai-pd-source");
    const imgDir = join(baseDir, "images");
    const thumbDir = join(baseDir, "thumbnails");
    let dirCreated = false;
    for (const p of projects) {
      for (const optKey of ["optionA", "optionB"]) {
        const opt = p.thumbnail?.[optKey];
        if (opt?.filePath && opt?.imageData) {
          delete opt.imageData;
          cleaned = true;
        }
      }
      if (p.thumbnail?.generatedImage?.imageData && p.thumbnail?.generatedImage?.filePath) {
        delete p.thumbnail.generatedImage.imageData;
        cleaned = true;
      }
      if (Array.isArray(p.thumbnail?.imageHistory)) {
        for (let i = 0; i < p.thumbnail.imageHistory.length; i++) {
          const h = p.thumbnail.imageHistory[i];
          const b64 = h?.base64 || h?.imageData;
          if (!b64) continue;
          if (h.filePath) {
            delete h.base64;
            delete h.imageData;
            cleaned = true;
          } else {
            try {
              if (!dirCreated) {
                await mkdirFs(thumbDir, {
                  recursive: true
                });
                await mkdirFs(imgDir, {
                  recursive: true
                });
                dirCreated = true;
              }
              const fp = join(thumbDir, `hist_thumb_${Date.now()}_${i}.png`);
              await writeFileFs(fp, Buffer.from(b64, "base64"));
              h.filePath = fp;
              delete h.base64;
              delete h.imageData;
              cleaned = true;
            } catch {
              delete h.base64;
              delete h.imageData;
              cleaned = true;
            }
          }
        }
      }
      if (p.thumbnail?.customReference?.base64 && p.thumbnail?.customReference?.filePath) {
        delete p.thumbnail.customReference.base64;
        cleaned = true;
      }
      const cm = p.media?.chapterMedia || {};
      for (const key of Object.keys(cm)) {
        const img = cm[key]?.image;
        if (img?.filePath && img?.imageData) {
          delete img.imageData;
          cleaned = true;
        }
        if (img?.filePath && img?.base64) {
          delete img.base64;
          cleaned = true;
        }
      }
      const ih = p.media?.imageHistory || {};
      for (const key of Object.keys(ih)) {
        if (!Array.isArray(ih[key])) continue;
        for (let i = 0; i < ih[key].length; i++) {
          const h = ih[key][i];
          const b64 = h?.base64 || h?.imageData;
          if (!b64) continue;
          if (h.filePath) {
            delete h.base64;
            delete h.imageData;
            cleaned = true;
          } else {
            try {
              if (!dirCreated) {
                await mkdirFs(imgDir, {
                  recursive: true
                });
                await mkdirFs(thumbDir, {
                  recursive: true
                });
                dirCreated = true;
              }
              const fp = join(imgDir, `hist_${Date.now()}_${key}_${i}.png`);
              await writeFileFs(fp, Buffer.from(b64, "base64"));
              h.filePath = fp;
              delete h.base64;
              delete h.imageData;
              cleaned = true;
            } catch {
              delete h.base64;
              delete h.imageData;
              cleaned = true;
            }
          }
        }
      }
    }
    if (cleaned) {
      store.set("projects", projects);
      console.log("[cleanupStoreBase64] V2 store base64 데이터 정리 완료");
    }
    store.set("storeCleanedV2", true);
  } catch (err) {
    console.error("[cleanupStoreBase64] 에러:", err);
  }
}

function registerAllHandlers(store2, mainWindow2) {
  registerWindowHandlers(mainWindow2);
  registerAuthHandlers(store2, mainWindow2);
  registerSubscriptionHandlers(store2, mainWindow2);
  registerSettingsHandlers(store2);
  registerFileHandlers(store2, mainWindow2);
  registerYoutubeHandlers(store2, mainWindow2);
  registerAiHandlers(store2, mainWindow2);
  registerImageHandlers(store2, mainWindow2);
  registerTtsHandlers(store2, mainWindow2);
  registerLibraryHandlers(store2);
  registerProjectHandlers(store2);
  registerRenderHandlers(mainWindow2);
  registerVideoHandlers(store2, mainWindow2);
  registerUpdaterHandlers();
  registerFeedbackHandlers(mainWindow2, store2);
  registerTypographyHandlers(store2, mainWindow2);
}
initLogBuffer();
if (!app.isDefaultProtocolClient("aipd")) {
  if (is.dev && process.platform === "win32") {
    app.setAsDefaultProtocolClient("aipd", process.execPath, [app.getAppPath()]);
  } else {
    app.setAsDefaultProtocolClient("aipd");
  }
}

function handleDeepLink(url) {
  if (!url || !mainWindow) return;
  try {
    const parsed = new URL(url);
    if (parsed.hostname === "auth" || parsed.pathname === "//auth") {
      const token = parsed.searchParams.get("token");
      if (token) {
        console.log("[DeepLink] 인증 토큰 수신");
        mainWindow.webContents.send("auth:deepLinkToken", token);
        if (mainWindow.isMinimized()) mainWindow.restore();
        mainWindow.focus();
      }
    }
  } catch (err) {
    console.error("[DeepLink] URL 파싱 실패:", err);
  }
}
const gotSingleLock = app.requestSingleInstanceLock();
if (!gotSingleLock) {
  app.quit();
} else {
  app.on("second-instance", (_, argv) => {
    const deepLink = argv.find((arg) => arg.startsWith("aipd://"));
    if (deepLink) handleDeepLink(deepLink);
    if (mainWindow) {
      if (mainWindow.isMinimized()) mainWindow.restore();
      mainWindow.focus();
    }
  });
}
app.on("open-url", (event, url) => {
  event.preventDefault();
  handleDeepLink(url);
});
app.whenReady().then(() => {
  if (!verifyIntegrity()) {
    exitOnTamper();
    return;
  }
  electronApp.setAppUserModelId("com.aipd.app");
  if (is.dev) {
    app.on("browser-window-created", (_, window) => {
      optimizer.watchWindowShortcuts(window);
    });
  }
  cleanupStoreBase64().catch((err) => console.error("[cleanupStoreBase64] 실패:", err));
  createWindow();
  registerAllHandlers(store, mainWindow);
  initUpdater(mainWindow);
  if (!is.dev) {
    mainWindow.webContents.once("did-finish-load", () => {
      setTimeout(() => checkForUpdates(), 1500);
    });
  }
  app.on("activate", function() {
    if (BrowserWindow.getAllWindows().length === 0) createWindow();
  });
});
app.on("window-all-closed", () => {
  if (process.platform !== "darwin") {
    app.quit();
  }
});
export {
  KEN_BURNS as K,
  SEGMENT_GAP_SEC as S,
  createSubtitleEntries as c,
  getEffectForIndex as g
};