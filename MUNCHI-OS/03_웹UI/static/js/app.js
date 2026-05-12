// MUNCHI-OS UI v4

const EXAMPLES = {
  역사: {
    topic: "이순신의 한산도대첩",
    direction: "긴장감 넘치는 구어체, 반전 포함, 역사 고증 철저히"
  },
  건강: {
    topic: "공복에 커피 마시면 생기는 일",
    direction: "충격 폭로형, 야 너 직접 호칭, 해결책 한 줄로"
  },
  동기부여: {
    topic: "매일 30분 걷기 30일 후 변화",
    direction: "1인칭 체험 고백, 설레는 변화 공유, 감탄 필수"
  },
  custom: {
    topic: "사라진 말레이시아 항공 MH370의 진실",
    direction: "음산한 톤, 새로운 단서 중심, 열린 결말"
  },
};

const PROMPT_LOCKED = {
  system: "반드시 순수 JSON만 출력하세요.",
  user: {
    역사: "반드시 아래 JSON 형식만 출력:",
    건강: "반드시 아래 JSON 형식만 출력:",
    동기부여: "반드시 아래 JSON 형식만 출력:",
    custom: "반드시 아래 JSON 형식만 출력:",
  }
};

// ── 라이선스 오버레이 ────────────────────────────────────────────
function initLicense() {
  const overlay = document.getElementById('license-overlay');
  if (!overlay) return;

  const status = overlay.dataset.status;
  // ok / trial은 오버레이 숨김
  if (status === 'ok' || status === 'trial') {
    overlay.style.display = 'none';
  }
  // expired / blocked / error는 표시 유지 (HTML에서 이미 표시됨)
}

function copyHwidOverlay() {
  const el = document.getElementById('hwid-overlay-value');
  if (!el) return;
  navigator.clipboard.writeText(el.textContent.trim())
    .then(() => showToast('📋 코드가 복사됐습니다'));
}

// ── 페이지 네비게이션 ────────────────────────────────────────────
document.querySelectorAll('.nav-item').forEach(btn => {
  btn.addEventListener('click', () => {
    const page = btn.dataset.page;
    document.querySelectorAll('.nav-item').forEach(b => b.classList.remove('active'));
    document.querySelectorAll('.page').forEach(p => p.classList.remove('active'));
    btn.classList.add('active');
    document.getElementById(`page-${page}`).classList.add('active');
    closeSidebar();
    if (page === 'dashboard') loadStatus();
    if (page === 'history') renderHistory();
    if (page === 'prompts') loadPrompts();
    if (page === 'settings') loadSettings();
  });
});

// ── 모바일 사이드바 ──────────────────────────────────────────────
const overlay = document.createElement('div');
overlay.className = 'overlay';
overlay.onclick = closeSidebar;
document.body.appendChild(overlay);

const hamburger = document.createElement('button');
hamburger.className = 'hamburger';
hamburger.textContent = '☰';
hamburger.onclick = toggleSidebar;
document.body.appendChild(hamburger);

function toggleSidebar() {
  document.querySelector('.sidebar').classList.toggle('open');
  overlay.classList.toggle('show');
}

function closeSidebar() {
  document.querySelector('.sidebar').classList.remove('open');
  overlay.classList.remove('show');
}

// ── 채널 탭 ─────────────────────────────────────────────────────
let currentChannel = '역사';
document.querySelectorAll('.ch-tab').forEach(btn => {
  btn.addEventListener('click', () => {
    document.querySelectorAll('.ch-tab').forEach(b => b.classList.remove('active'));
    btn.classList.add('active');
    currentChannel = btn.dataset.type;
    const ex = EXAMPLES[currentChannel] || EXAMPLES['역사'];
    document.getElementById('input-topic').placeholder = `예: ${ex.topic}`;
    document.getElementById('input-direction').placeholder = `예: ${ex.direction}`;
  });
});

// ── 성별 버튼 ────────────────────────────────────────────────────
document.querySelectorAll('.gender-btn').forEach(btn => {
  btn.addEventListener('click', () => {
    document.querySelectorAll('.gender-btn').forEach(b => b.classList.remove('active'));
    btn.classList.add('active');
  });
});

// ── 상태 로드 ────────────────────────────────────────────────────
let cachedRecent = [];

async function loadStatus() {
  try {
    const res = await fetch('/api/status');
    const data = await res.json();

    renderApiCard('claude', data.credits?.claude);
    renderApiCard('gemini', data.credits?.gemini);
    renderApiCard('elevenlabs', data.credits?.elevenlabs);

    const badge = document.getElementById('status-badge');
    const text = document.getElementById('status-text');
    if (data.running) {
      badge.className = 'status-badge running';
      badge.textContent = '실행 중';
      text.textContent = '파이프라인 실행 중...';
    } else {
      badge.className = 'status-badge idle';
      badge.textContent = '대기';
      text.textContent = '현재 실행 중인 작업 없음';
    }

    // Tunnel URL 카드 업데이트
    const tunnelCard = document.getElementById('tunnel-url-display');
    const tunnelWrap = document.getElementById('tunnel-card');
    if (tunnelCard && tunnelWrap) {
      if (data.tunnel_url) {
        tunnelCard.textContent = data.tunnel_url;
        tunnelWrap.style.display = 'block';
      } else {
        tunnelWrap.style.display = 'none';
      }
    }

    cachedRecent = data.recent || [];
    if (document.getElementById('page-history').classList.contains('active')) {
      renderHistory();
    }
  } catch (e) {
    console.error('상태 로드 실패:', e);
  }
}

function renderApiCard(key, info) {
  const badge = document.getElementById(`badge-${key}`);
  const desc = document.getElementById(`desc-${key}`);
  if (!badge || !info) return;

  if (info.status === 'connected') {
    badge.className = 'api-badge ok';
    badge.textContent = '연결됨';
    desc.textContent = info.label || '정상 연결';
    if (key === 'elevenlabs' && info.percent !== undefined) {
      const wrap = document.getElementById('el-bar-wrap');
      const bar = document.getElementById('el-bar');
      if (wrap && bar) {
        wrap.style.display = 'block';
        bar.style.width = `${info.percent}%`;
      }
    }
  } else {
    badge.className = 'api-badge err';
    badge.textContent = '오류';
    desc.textContent = info.label || '연결 실패';
  }
}

function copyTunnelUrl() {
  const el = document.getElementById('tunnel-url-display');
  if (!el) return;
  navigator.clipboard.writeText(el.textContent.trim())
    .then(() => showToast('📋 URL이 복사됐습니다'));
}

// ── 최근 작업 ────────────────────────────────────────────────────
function renderHistory() {
  const list = document.getElementById('history-list');
  if (!cachedRecent.length) {
    list.innerHTML = '<div class="empty-msg">작업 내역이 없습니다</div>';
    return;
  }
  list.innerHTML = cachedRecent.map(item => {
    const date = formatDate(item.generated_at);
    const progressTxt = item.complete ? '' :
      `이미지 ${item.images}/7 · TTS ${item.tts}/7 · 영상 ${item.videos}/7`;
    return `
      <div class="history-item">
        <div class="history-main">
          <div class="history-title">${item.title || '(제목없음)'}</div>
          <div class="history-meta">${item.topic_type} · ${date}</div>
          ${progressTxt ? `<div class="history-progress">⏳ ${progressTxt}</div>` : ''}
        </div>
        <span class="${item.complete ? 'badge-complete' : 'badge-incomplete'}">
          ${item.complete ? '✅ 완성' : '⏳ 미완성'}
        </span>
        <div class="history-actions">
          ${item.complete
            ? `<button class="btn-sm green" onclick="downloadVideo('${item.folder}')">⬇️ 다운로드</button>
               <button class="btn-sm blue"  onclick="openFolder('${item.folder}')">📂 폴더</button>`
            : `<button class="btn-sm primary" onclick="resumeTask('${item.folder}')">▶️ 이어서</button>`
          }
        </div>
      </div>`;
  }).join('');
}

function formatDate(iso) {
  if (!iso) return '';
  try {
    const d = new Date(iso);
    return `${d.getMonth()+1}/${d.getDate()} ${d.getHours()}:${String(d.getMinutes()).padStart(2,'0')}`;
  } catch {
    return '';
  }
}

async function downloadVideo(folder) {
  window.location.href = `/api/download/${folder}`;
}
async function openFolder(folder) {
  await fetch(`/api/open_folder/${folder}`);
  showToast('📂 폴더를 열었습니다');
}

async function resumeTask(folder) {
  if (!confirm('이 작업을 이어서 진행할까요?')) return;
  document.querySelectorAll('.nav-item').forEach(b => b.classList.remove('active'));
  document.querySelectorAll('.page').forEach(p => p.classList.remove('active'));
  document.querySelector('[data-page="dashboard"]').classList.add('active');
  document.getElementById('page-dashboard').classList.add('active');
  showProgressCard();
  resetProgress();
  document.getElementById('btn-run').disabled = true;
  showStopBtn(true);
  const res = await fetch('/api/resume', {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json'
    },
    body: JSON.stringify({
      folder
    })
  });
  const data = await res.json();
  if (!data.ok) {
    showToast(`❌ ${data.error}`);
    resetRunBtn();
    return;
  }
  startSSE();
}

// ── 파이프라인 실행 ──────────────────────────────────────────────
let evtSrc = null;

async function startRun() {
  const topic = document.getElementById('input-topic').value.trim();
  if (!topic) {
    showToast('❌ 주제를 입력해주세요');
    return;
  }

  const topicType = document.querySelector('.ch-tab.active')?.dataset.type || '역사';
  const direction = document.getElementById('input-direction').value.trim();
  const narratorGender = document.querySelector('.gender-btn.active')?.dataset.gender || '남';

  document.getElementById('btn-run').disabled = true;
  document.getElementById('btn-run').textContent = '🍌 생성 중...';
  showStopBtn(true);
  showProgressCard();
  resetProgress();

  const res = await fetch('/api/run', {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json'
    },
    body: JSON.stringify({
      topic_type: topicType,
      topic,
      direction,
      narrator_gender: narratorGender
    })
  });
  const data = await res.json();
  if (!data.ok) {
    showToast(`❌ ${data.error}`);
    resetRunBtn();
    return;
  }
  startSSE();
}

async function stopRun() {
  if (!confirm('생성을 중단할까요?\n(이어서 실행은 작업 관리에서 가능합니다)')) return;
  try {
    await fetch('/api/stop', {
      method: 'POST'
    });
    showToast('⛔ 중단 요청됨...');
  } catch (e) {
    showToast('❌ 중단 요청 실패');
  }
}

function startSSE() {
  if (evtSrc) evtSrc.close();
  evtSrc = new EventSource('/api/stream');
  evtSrc.onmessage = e => {
    const msg = JSON.parse(e.data);
    if (msg.type === 'ping') return;
    updateProgressFromLog(msg.message, msg.type);
    if (msg.type === 'done') {
      setAllStepsDone();
      showToast('🎉 영상 완성!');
      resetRunBtn();
      loadStatus();
      evtSrc.close();
    }
    if (msg.type === 'error') {
      const isStop = msg.message.includes('중단');
      setProgressError(msg.message, isStop);
      showToast(isStop ? '⛔ 중단됐습니다' : `❌ ${msg.message}`);
      resetRunBtn();
      evtSrc.close();
    }
  };
  evtSrc.onerror = () => {
    resetRunBtn();
    evtSrc.close();
  };
}

function resetRunBtn() {
  const btn = document.getElementById('btn-run');
  btn.disabled = false;
  btn.textContent = '🍌 생성 시작';
  showStopBtn(false);
}

function showStopBtn(show) {
  const btn = document.getElementById('btn-stop');
  if (btn) btn.style.display = show ? 'block' : 'none';
}

// ── 진행 상황 UI ─────────────────────────────────────────────────
const STEP_KEYWORDS = [{
    step: 1,
    keywords: ['STEP 1', '스크립팅', '대본 생성', '검증 중']
  },
  {
    step: 2,
    keywords: ['STEP 2', '이미지 생성', '🎨', '씬 1/', '씬 2/', '씬 3/']
  },
  {
    step: 3,
    keywords: ['STEP 3', 'TTS 생성', '🎙']
  },
  {
    step: 4,
    keywords: ['STEP 4', '영상 생성', '🎬', '켄번스']
  },
  {
    step: 5,
    keywords: ['어셈블', 'concat', 'BGM', '배속', '완성']
  },
];

let currentStep = 0;

function showProgressCard() {
  const card = document.getElementById('progress-card');
  card.style.display = 'block';
  card.scrollIntoView({
    behavior: 'smooth'
  });
}

function resetProgress() {
  currentStep = 0;
  for (let i = 1; i <= 5; i++) setStepState(i, 'idle');
  setProgressError('', false);
  setProgressPercent(0);
}

function setStepState(n, state) {
  const el = document.getElementById(`step-${n}`);
  if (!el) return;
  el.className = `progress-step ${state}`;
  const st = el.querySelector('.step-status');
  if (st) st.textContent =
    state === 'active' ? '진행 중' :
    state === 'done' ? '완료' :
    state === 'error' ? '오류' : '대기';
}

function setProgressPercent(pct) {
  const bar = document.getElementById('progress-bar-fill');
  const text = document.getElementById('progress-pct-text');
  if (bar) bar.style.width = `${pct}%`;
  if (text) text.textContent = `${pct}%`;
}

function setProgressError(msg, isStop) {
  const el = document.getElementById('progress-error');
  if (!el) return;
  if (msg) {
    el.style.display = 'block';
    el.textContent = msg;
    el.className = isStop ? 'progress-error-box stop' : 'progress-error-box error';
  } else {
    el.style.display = 'none';
    el.textContent = '';
  }
}

function setAllStepsDone() {
  for (let i = 1; i <= 5; i++) setStepState(i, 'done');
  setProgressPercent(100);
}

function updateProgressFromLog(msg, type) {
  if (!msg || type === 'error') return;
  for (const {
      step,
      keywords
    }
    of STEP_KEYWORDS) {
    if (keywords.some(k => msg.includes(k))) {
      if (step > currentStep) {
        if (currentStep > 0) setStepState(currentStep, 'done');
        currentStep = step;
        setStepState(step, 'active');
        setProgressPercent(Math.round((step - 1) / 5 * 100));
      }
      break;
    }
  }
  if (currentStep === 2) {
    const m = msg.match(/씬\s*(\d+)\/7/);
    if (m) setProgressPercent(20 + Math.round(parseInt(m[1]) / 7 * 20));
  }
  if (currentStep === 3) {
    const m = msg.match(/씬\s*(\d+)\/7/);
    if (m) setProgressPercent(40 + Math.round(parseInt(m[1]) / 7 * 20));
  }
  if (currentStep === 4) {
    const m = msg.match(/씬\s*(\d+)\/7/);
    if (m) setProgressPercent(60 + Math.round(parseInt(m[1]) / 7 * 25));
  }
}

// ── 프롬프트 편집 ────────────────────────────────────────────────
let promptsData = {};
let currentPtTab = '역사';

document.querySelectorAll('.ptab').forEach(tab => {
  tab.addEventListener('click', () => {
    document.querySelectorAll('.ptab').forEach(t => t.classList.remove('active'));
    tab.classList.add('active');
    currentPtTab = tab.dataset.pt;
    renderPromptTab();
  });
});

async function loadPrompts() {
  try {
    const res = await fetch('/api/prompts');
    promptsData = await res.json();
    renderPromptTab();
  } catch (e) {
    showToast('❌ 프롬프트 로드 실패');
  }
}

function renderPromptTab() {
  const sys = promptsData.system?.[currentPtTab] || '';
  const usr = promptsData.user?.[currentPtTab] || '';
  renderPromptWithHighlight('pt-system-display', sys, PROMPT_LOCKED.system);
  const userLocked = PROMPT_LOCKED.user[currentPtTab] || "반드시 아래 JSON 형식만 출력:";
  renderPromptWithHighlight('pt-user-display', usr, userLocked);
  document.getElementById('pt-system').value = sys;
  document.getElementById('pt-user').value = usr;
}

function renderPromptWithHighlight(displayId, text, lockedKeyword) {
  const el = document.getElementById(displayId);
  if (!el) return;
  const idx = text.indexOf(lockedKeyword);
  if (idx === -1) {
    el.innerHTML = `<span class="prompt-black">${escHtml(text)}</span>`;
    return;
  }
  el.innerHTML =
    `<span class="prompt-black">${escHtml(text.substring(0, idx))}</span>` +
    `<span class="prompt-red">${escHtml(text.substring(idx))}</span>`;
}

function escHtml(str) {
  return str.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
}

function toggleEdit(section) {
  const display = document.getElementById(`pt-${section}-display`);
  const editor = document.getElementById(`pt-${section}-wrap`);
  if (!display || !editor) return;
  const isEditing = editor.style.display !== 'none';
  if (isEditing) {
    renderPromptTab();
    editor.style.display = 'none';
    display.style.display = 'block';
  } else {
    display.style.display = 'none';
    editor.style.display = 'block';
    document.getElementById(`pt-${section}`).focus();
  }
}

async function savePrompts() {
  if (!promptsData.system) promptsData.system = {};
  if (!promptsData.user) promptsData.user = {};
  promptsData.system[currentPtTab] = document.getElementById('pt-system').value;
  promptsData.user[currentPtTab] = document.getElementById('pt-user').value;

  const res = await fetch('/api/prompts', {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json'
    },
    body: JSON.stringify(promptsData)
  });
  const data = await res.json();
  if (data.ok) {
    showToast('✅ 프롬프트 저장 완료');
    ['system', 'user'].forEach(s => {
      const editor = document.getElementById(`pt-${s}-wrap`);
      const display = document.getElementById(`pt-${s}-display`);
      if (editor) editor.style.display = 'none';
      if (display) display.style.display = 'block';
    });
    renderPromptTab();
  } else {
    showToast(`❌ ${data.error}`);
  }
}

// ── 설정 ─────────────────────────────────────────────────────────
async function loadSettings() {
  const res = await fetch('/api/env');
  const data = await res.json();
  const has = data.has_key || {};
  showKeyStatus('anthropic', has['ANTHROPIC_API_KEY']);
  showKeyStatus('gemini', has['GEMINI_API_KEY']);
  showKeyStatus('elevenlabs', has['ELEVENLABS_API_KEY']);
  const env = data.masked || {};
  document.getElementById('v-역사-남').value = env['VOICE_역사_나레이터남'] || '';
  document.getElementById('v-역사-여').value = env['VOICE_역사_나레이터여'] || '';
  document.getElementById('v-건강-남').value = env['VOICE_건강_나레이터남'] || '';
  document.getElementById('v-건강-여').value = env['VOICE_건강_나레이터여'] || '';
  document.getElementById('v-동기부여-남').value = env['VOICE_동기부여_나레이터남'] || '';
  document.getElementById('v-동기부여-여').value = env['VOICE_동기부여_나레이터여'] || '';
  document.getElementById('v-custom-남').value = env['VOICE_custom_나레이터남'] || '';
  document.getElementById('v-custom-여').value = env['VOICE_custom_나레이터여'] || '';
}

function showKeyStatus(key, hasKey) {
  const el = document.getElementById(`kst-${key}`);
  if (!el) return;
  el.textContent = hasKey ? '✅ 등록됨' : '⚠️ 미입력';
  el.style.color = hasKey ? '#10B981' : '#F59E0B';
}

async function saveSettings() {
  const payload = {
    ANTHROPIC_API_KEY: document.getElementById('key-anthropic').value.trim(),
    GEMINI_API_KEY: document.getElementById('key-gemini').value.trim(),
    ELEVENLABS_API_KEY: document.getElementById('key-elevenlabs').value.trim(),
    'VOICE_역사_나레이터남': document.getElementById('v-역사-남').value.trim(),
    'VOICE_역사_나레이터여': document.getElementById('v-역사-여').value.trim(),
    'VOICE_건강_나레이터남': document.getElementById('v-건강-남').value.trim(),
    'VOICE_건강_나레이터여': document.getElementById('v-건강-여').value.trim(),
    'VOICE_동기부여_나레이터남': document.getElementById('v-동기부여-남').value.trim(),
    'VOICE_동기부여_나레이터여': document.getElementById('v-동기부여-여').value.trim(),
    'VOICE_custom_나레이터남': document.getElementById('v-custom-남').value.trim(),
    'VOICE_custom_나레이터여': document.getElementById('v-custom-여').value.trim(),
  };
  const res = await fetch('/api/env', {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json'
    },
    body: JSON.stringify(payload)
  });
  const data = await res.json();
  if (data.ok) {
    showToast('✅ 설정 저장 완료');
    loadSettings();
    loadStatus();
  } else {
    showToast('❌ 저장에 실패했습니다');
  }
}

// ── HWID 복사 (설정 탭) ──────────────────────────────────────────
function copyHwid() {
  const hwid = document.getElementById('hwid-display').textContent;
  navigator.clipboard.writeText(hwid).then(() => showToast('📋 인증 코드가 복사됐습니다'));
}

// ── 토스트 ───────────────────────────────────────────────────────
function showToast(msg) {
  const t = document.getElementById('toast');
  t.textContent = msg;
  t.classList.add('show');
  setTimeout(() => t.classList.remove('show'), 3000);
}

// ── 초기 로드 ────────────────────────────────────────────────────
initLicense();
loadStatus();
setInterval(loadStatus, 5000);