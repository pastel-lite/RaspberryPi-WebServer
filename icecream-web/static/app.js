'use strict';
const $ = id => document.getElementById(id);
const state = { user: null, overview: null, accountMode: 'login', data: null, filter: 'all', formLoaded: false, lost: false, busy: false, detailId: null, detailMode: null, detail: null, detailLoading: false, detailVersion: 0 };
const clock = value => value ? new Date(value * 1000).toLocaleTimeString('ko-KR', {hour: '2-digit', minute: '2-digit', hour12: false}) : '—';
const fullDate = value => new Date(value * 1000).toLocaleDateString('ko-KR', {month: 'long', day: 'numeric', weekday: 'long'});
const title = event => event.kind === 'door' ? '문 열림 경고' : '온도 이상 경고';
const el = (tag, className, text) => { const element = document.createElement(tag); if (className) element.className = className; if (text !== undefined) element.textContent = text; return element; };
const minutes = seconds => seconds < 60 ? `${Math.max(0, Math.floor(seconds))}초` : `${Math.floor(seconds / 60)}분`;
let toastTimer;
function toast(message) { $('toast').textContent = message; $('toast').hidden = false; clearTimeout(toastTimer); toastTimer = setTimeout(() => $('toast').hidden = true, 3500); }

async function request(path = '/api/status', body) {
  const response = await fetch(path, {method: body ? 'POST' : 'GET', headers: body ? {'Content-Type': 'application/json'} : {}, body: body ? JSON.stringify(body) : undefined, signal: AbortSignal.timeout(7000)});
  const data = await response.json();
  if (!response.ok) { const error = new Error(data.error || '요청을 처리하지 못했어요'); error.status = response.status; throw error; }
  return data;
}
async function refresh() {
  if (state.busy || !state.user || !state.overview?.device) return;
  state.busy = true;
  try {
    state.data = await request(); state.lost = false;
    $('server-error').hidden = true; render();
  } catch (error) {
    if (error.status === 401) { state.user=null; state.overview=null; state.data=null; state.formLoaded=false; setAccountMode('login'); showAccount(); $('account-error').textContent='로그인 시간이 만료됐어요. 다시 로그인해주세요.'; return; }
    state.lost = true; $('server-error').hidden = false;
    if (state.data) render();
    else { $('door-state').textContent = '서버 연결을 확인해주세요'; $('connection').textContent = '연결 끊김'; $('connection').className = 'connection offline'; }
  } finally { state.busy = false; }
}
async function change(path, body, message) {
  if (state.busy) return;
  state.busy = true;
  try {
    state.data = await request(path, body); state.lost = false;
    $('server-error').hidden = true; render(); if (message) toast(message);
  } catch (error) { toast(error.message || '연결을 확인해주세요'); }
  finally { state.busy = false; }
}

function route() {
  const hash = location.hash.slice(1);
  const selection = /^select-(home|history|settings)$/.exec(hash);
  let selected = selection ? 'select' : (['dashboard', 'home', 'history', 'settings'].includes(hash) ? hash : 'dashboard');
  if (!state.overview?.device && ['home', 'history', 'settings'].includes(selected)) { selected = 'select'; location.hash = `select-${hash}`; }
  if (selected === 'select') renderDeviceSelection(selection?.[1] || 'home');
  if (selected === 'settings' && state.user && state.overview?.device) updatePushUI();
  for (const page of document.querySelectorAll('.page')) page.hidden = page.id !== selected;
  const active = selection ? selection[1] : selected;
  for (const link of document.querySelectorAll('[data-nav]')) {
    if (link.dataset.nav === active) link.setAttribute('aria-current', 'page'); else link.removeAttribute('aria-current');
  }
  const titles = {dashboard:'매장 전체', select:'냉동고 선택', home:'냉동고 현황', history:'지난 기록', settings:'냉동고 설정'};
  document.title = `${titles[selected]} · 아이스크림을 지켜라!`;
  document.querySelector('.desktop-heading').textContent = titles[selected];
  document.querySelector('.account-menu').open = false;
  window.scrollTo(0, 0);
}

function renderDeviceSelection(target) {
  const list = $('device-selection'); list.replaceChildren();
  const device = state.overview?.device;
  const action = {home:'현황 보기', history:'기록 보기', settings:'설정 열기'}[target];
  $('select-description').textContent = {home:'현재 상태를 확인할 냉동고를 선택해주세요.', history:'지난 기록을 확인할 냉동고를 선택해주세요.', settings:'설정을 변경할 냉동고를 선택해주세요.'}[target];
  if (!device) {
    const empty = el('div', 'selection-empty');
    empty.append(el('h2', '', '등록된 냉동고가 없어요'), el('p', '', '매장에서 냉동고를 등록하면 이곳에서 선택할 수 있어요.'));
    const link = el('a', 'selection-add', '매장으로 이동'); link.href = '#dashboard'; empty.append(link); list.append(empty); return;
  }
  const store = state.overview.stores.find(item => item.id === device.store_id);
  const link = el('a', 'selection-card'); link.href = `#${target}`;
  const body = el('span', 'selection-copy'); body.append(el('span', 'selection-store', store?.name || '매장'), el('strong', '', device.name), el('span', 'selection-action', action));
  link.append(body); list.append(link);
}

function render() {
  const data = state.data, live = data.mode === 'live', online = data.online && !state.lost;
  const outside = data.temperature !== null && (data.temperature < data.settings.min_temp || data.temperature >= data.settings.max_temp);
  $('today').textContent = fullDate(data.now);
  $('home-title').textContent = data.settings.name;
  $('history-device-label').textContent = data.settings.name;
  $('settings-device-label').textContent = data.settings.name;
  $('connection').textContent = online ? (live ? '수신 중' : '예시 연결됨') : '연결 확인 필요';
  $('connection').className = `connection${online ? '' : ' offline'}`;
  $('temperature').textContent = data.temperature === null ? '—' : data.temperature.toFixed(1).replace('-', '−');
  $('temperature-caption').textContent = online && !data.error ? '현재 온도' : '마지막 측정 온도';
  const tempStatus = $('temperature-status');
  if (!online || data.temperature === null) { tempStatus.textContent = '연결 확인 필요'; tempStatus.className = 'status-badge status-unknown'; }
  else if (data.error) { tempStatus.textContent = '측정 대기'; tempStatus.className = 'status-badge status-unknown'; }
  else if (outside) { tempStatus.textContent = '온도 범위 이탈'; tempStatus.className = 'status-badge status-warning'; }
  else { tempStatus.textContent = '온도 정상'; tempStatus.className = 'status-badge'; }
  $('door-state').textContent = state.lost || data.door === null ? '확인 불가' : data.door === 'open' ? '문 열림' : '문 닫힘';
  $('normal-range').textContent = `${data.settings.min_temp}°C 이상 ~ ${data.settings.max_temp}°C 미만`.replaceAll('-', '−');
  $('received').textContent = data.received_at ? `마지막 수신 ${clock(data.received_at)}` : '측정 기록 없음';
  $('hero-description').textContent = !online ? (data.received_at ? '표시된 값은 마지막으로 수신된 기록이에요.' : '측정 기록이 없어요. 센서 연결을 확인해주세요.') : data.error ? '새 측정을 기다리고 있어요. 표시된 온도는 마지막 측정값이에요.' : '온도와 문 상태를 확인하세요.';
  $('demo-banner').hidden = live; $('demo-tools').hidden = live;
  for (const button of document.querySelectorAll('[data-scenario]')) { const selected = button.dataset.scenario === data.scenario; button.classList.toggle('selected', selected); button.setAttribute('aria-pressed', String(selected)); }
  for (const button of document.querySelectorAll('[data-mode]')) button.setAttribute('aria-pressed', String(button.dataset.mode === data.mode));
  renderAlerts(data, online);
  const todayEvents = data.events.filter(event => event.alerted >= data.now - 86400);
  const active = data.events.filter(event => !event.resolved);
  $('daily-summary').textContent = todayEvents.length ? `경고 ${todayEvents.length}건${active.length ? ` · ${active.length}건 확인 필요` : ' · 모두 정상 복귀'}` : '기록된 경고가 없어요.';
  $('event-count').textContent = todayEvents.length;
  $('active-count').textContent = active.length;
  $('recent-event').replaceChildren();
  if (data.events.length) $('recent-event').append(eventButton(data.events[0]));
  else $('recent-event').append(el('p', 'empty-recent', '경고가 생기면 이곳에 기록돼요.'));
  renderHistory(data);
  drawChart(data);
  if (state.detailId !== null && state.detailMode !== data.mode) $('detail-dialog').close();
  if (!state.formLoaded) loadForm(data.settings);
}

function renderAlerts(data, online) {
  $('alerts').replaceChildren();
  if (!online) {
    const banner = el('div', 'alert-banner connection-alert');
    const copy = el('div'); copy.append(el('h3', '', '새로운 측정값이 없어요'), el('p', '', data.received_at ? `${clock(data.received_at)} 이후 수신을 확인해주세요.` : '센서를 연결하면 온도가 표시돼요.'));
    banner.append(copy); $('alerts').append(banner);
  }
  for (const event of data.events.filter(event => !event.resolved)) {
    const banner = el('div', 'alert-banner');
    const copy = el('div');
    copy.append(el('h3', '', title(event)), el('p', '', `${clock(event.started)}부터 ${minutes(data.now - event.started)} 경과${event.acknowledged ? ' · 확인한 경고' : ''}`));
    const button = el('button', '', event.acknowledged ? '확인됨' : '확인');
    button.disabled = Boolean(event.acknowledged);
    button.addEventListener('click', () => change('/api/ack', {id: event.id}, '확인했어요. 정상 복귀는 별도로 기록해요.'));
    banner.append(copy, button); $('alerts').append(banner);
  }
}

function eventButton(event) {
  const button = el('button', 'event-preview');
  button.type = 'button';
  const copy = el('span', 'event-copy');
  copy.append(el('strong', '', title(event)), el('p', '', event.resolved ? `${clock(event.resolved)} ${event.kind === 'door' ? '문 닫힘' : '정상 온도 복귀'}` : '아직 정상 복귀 전이에요'));
  button.append(el('time', 'event-time', clock(event.started)), copy, el('span', `event-status${event.resolved ? '' : ' active'}`, event.resolved ? '복귀' : event.acknowledged ? '확인됨' : '진행 중'), el('span', 'event-chevron', '›'));
  button.addEventListener('click', () => openEvent(event));
  return button;
}
function renderHistory(data) {
  const list = $('event-list'); list.replaceChildren();
  const events = data.events.filter(event => state.filter === 'all' || event.kind === state.filter);
  if (!events.length) {
    const empty = el('div', 'empty-state');
    empty.append(el('h3', '', '아직 기록된 경고가 없어요'), el('p', '', '경고가 발생하면 시각과 처리 상태를 남겨요.'));
    list.append(empty); return;
  }
  for (const event of events) list.append(eventButton(event));
}
function openEvent(event) {
  state.detailVersion++;
  state.detailId = event.id;
  state.detailMode = state.data.mode;
  state.detail = null;
  state.detailLoading = false;
  $('dialog-title').textContent = title(event);
  $('dialog-body').replaceChildren(el('p', 'detail-loading', '사건 전후 온도 기록을 불러오고 있어요.'));
  if (!$('detail-dialog').open) $('detail-dialog').showModal();
  loadEventDetail();
}

async function loadEventDetail() {
  if (state.detailId === null || state.detailLoading || !$('detail-dialog').open) return;
  const id = state.detailId, version = state.detailVersion, mode = state.detailMode;
  state.detailLoading = true;
  try {
    const detail = await request(`/api/events/${id}`);
    if (version !== state.detailVersion || id !== state.detailId || mode !== state.data.mode || !$('detail-dialog').open) return;
    state.detail = detail;
    renderEventDetail(detail);
  } catch (error) {
    if (version !== state.detailVersion || !$('detail-dialog').open) return;
    if (!state.detail) {
      const message = el('p', 'dialog-note', error.message || '온도 기록을 불러오지 못했어요.');
      const retry = el('button', 'quiet-button', '다시 불러오기'); retry.onclick = loadEventDetail;
      $('dialog-body').replaceChildren(message, retry);
    }
  } finally { if (version === state.detailVersion) state.detailLoading = false; }
}

function renderEventDetail(detail) {
  const event = detail.event, body = $('dialog-body');
  const wasFocused = document.activeElement?.id === 'detail-ack';
  body.replaceChildren();
  const status = event.resolved ? (event.kind === 'door' ? '문 닫힘' : '정상 온도 복귀') : event.acknowledged ? '확인됨 · 아직 복귀 전' : '진행 중';
  const topline = el('div', 'detail-topline');
  topline.append(el('p', 'detail-status', fullDate(event.started)), el('span', `event-status${event.resolved ? '' : ' active'}`, status));
  body.append(topline);
  const summary = el('div', 'detail-summary');
  const duration = detail.summary.duration;
  const durationText = duration >= 3600 ? `${Math.floor(duration / 3600)}시간 ${Math.floor(duration % 3600 / 60)}분` : minutes(duration);
  for (const [label, value] of [['이상 지속', durationText], ['구간 최저', detail.summary.minimum === null ? '—' : `${detail.summary.minimum.toFixed(1)}°C`], ['구간 최고', detail.summary.maximum === null ? '—' : `${detail.summary.maximum.toFixed(1)}°C`]]) {
    const column = el('div'); column.append(el('span', '', label), el('strong', '', value)); summary.append(column);
  }
  body.append(summary);
  const graphTitle = el('div', 'graph-heading detail-graph-title');
  graphTitle.append(el('h3', '', '사건 전후 온도'), el('span', '', detail.mode === 'live' ? '온도 기록' : '예시 기록'));
  const chart = el('div', 'chart detail-chart'); chart.id = 'detail-chart';
  const key = el('div', 'graph-key');
  for (const [cls, text] of [['line-key', '온도'], ['door-key', '이상 지속 구간'], ['range-key', '정상 범위']]) {
    const item = el('span'); item.append(el('i', cls), document.createTextNode(text)); key.append(item);
  }
  body.append(graphTitle, chart, key);
  const rangeTime = value => new Date(value * 1000).toLocaleString('ko-KR', {month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit', hour12: false});
  const graphNote = el('p', 'detail-window', `${rangeTime(detail.window.start)} ~ ${rangeTime(detail.window.end)}`);
  body.append(graphNote);
  if (detail.gaps.length) body.append(el('p', 'detail-gap-note', '회색 구간은 측정이 끊긴 시간이에요. 빠진 값은 추정해서 채우지 않았어요.'));
  if (!detail.historical_settings) body.append(el('p', 'detail-window', '당시 온도 설정이 없는 이전 기록이라 정상 범위는 현재 설정으로 표시해요.'));
  body.append(el('h3', 'timeline-heading', '사건 경과'));
  const timeline = el('ol', 'timeline');
  for (const [at, text] of [[event.started, event.kind === 'door' ? '문 열림 시작' : '온도 범위 이탈'], [event.alerted, '경고 발생'], [event.acknowledged, '점주 확인'], [event.resolved, event.kind === 'door' ? '문 닫힘' : '정상 온도 복귀']]) {
    const row = el('li');
    const time = el('time', '', at ? new Date(at * 1000).toLocaleTimeString('ko-KR', {hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false}) : '—');
    if (at) time.dateTime = new Date(at * 1000).toISOString();
    row.append(time, el('span', '', at ? text : `${text} 전`)); timeline.append(row);
  }
  body.append(timeline);
  if (event.kind === 'door') body.append(el('p', 'dialog-note', '문이 닫힌 것과 정상 온도로 돌아온 것은 다를 수 있어요. 온도 기록을 함께 확인해주세요.'));
  if (detail.mode === 'demo') body.append(el('p', 'dialog-note', '화면 확인을 위한 예시 기록입니다.'));
  if (!event.acknowledged && !event.resolved) {
    const button = el('button', 'primary-button', '경고 확인'); button.id = 'detail-ack'; button.style.marginTop = '20px';
    button.onclick = async () => { await change('/api/ack', {id: event.id}, '경고를 확인했어요'); await loadEventDetail(); };
    body.append(button);
    if (wasFocused) button.focus({preventScroll: true});
  }
  drawChart({...detail, now: detail.window.end}, chart);
}

function drawChart(data, target = $('chart')) {
  const points = data.history;
  if (!points.some(point => point.temperature !== null)) {
    const empty = el('div', 'chart-empty', data.event ? '이 시간대에 저장된 온도 기록이 없어요.' : '측정값이 들어오면 온도 그래프가 그려져요.'); target.replaceChildren(empty); return;
  }
  const width = Math.max(240, target.clientWidth || 640), height = 200, left = 40, right = 10, top = 12, bottom = 33;
  const earliest = points.length ? Math.min(...points.map(point => point.at)) : data.now;
  const defaultFrom = Math.max(data.now - 1800, Math.min(earliest, data.now - 60));
  const from = data.window?.start ?? defaultFrom, until = Math.max(from + 1, data.window?.end ?? data.now);
  const numbers = points.filter(p => p.temperature !== null).map(p => p.temperature);
  const low = Math.floor(Math.min(data.settings.min_temp - 1, ...numbers) / 5) * 5;
  const high = Math.ceil(Math.max(data.settings.max_temp + 1, ...numbers) / 5) * 5;
  const x = at => left + (at - from) / (until - from) * (width - left - right);
  const y = temp => top + (high - temp) / (high - low) * (height - top - bottom);
  const baseline = height - bottom;
  let markup = `<svg viewBox="0 0 ${width} ${height}" role="img" aria-label="${data.event ? '사건 전후' : '최근 30분'} 온도 변화. 세로축 ${low}도에서 ${high}도"><rect x="${left}" y="${y(data.settings.max_temp)}" width="${width - left - right}" height="${y(data.settings.min_temp) - y(data.settings.max_temp)}" fill="#e9f0ed"/>`;
  if (data.event) {
    const start = Math.max(left, x(data.event.started)), end = Math.min(width-right, x(data.event.resolved || data.now));
    markup += `<rect x="${start}" y="${top}" width="${Math.max(0,end-start)}" height="${baseline-top}" fill="#f3dfbe" opacity=".7"/>`;
  }
  for (const gap of data.gaps || []) {
    const start = Math.max(left, x(gap.start)), end = Math.min(width-right, x(gap.end));
    markup += `<rect x="${start}" y="${top}" width="${Math.max(0,end-start)}" height="${baseline-top}" fill="#cdd4dd" opacity=".55"/>`;
  }
  for (let i = 0; i < points.length; i++) {
    if (!data.event && points[i].door === 'open') {
      const start = Math.max(left, x(points[i].at));
      const end = Math.min(width - right, x(points[i + 1]?.at || until));
      markup += `<rect x="${start}" y="${top}" width="${Math.max(0, end - start)}" height="${baseline - top}" fill="#f3dfbe" opacity=".7"/>`;
    }
  }
  for (let i = 0; i <= 3; i++) {
    const value = low + (high - low) * i / 3, line = y(value);
    markup += `<path d="M${left} ${line}H${width - right}" stroke="#ccd8d8" stroke-dasharray="3 5"/><text x="${left - 9}" y="${line + 4}" text-anchor="end" fill="#667b85" font-size="14">${Math.round(value)}°</text>`;
  }
  let path = '', previous = null;
  for (const point of points) {
    if (point.temperature === null) { previous = null; continue; }
    const connected = previous && (point.segment !== undefined ? previous.segment === point.segment : point.at - previous.at < 40);
    path += `${connected ? 'L' : 'M'}${x(point.at).toFixed(2)} ${y(point.temperature).toFixed(2)} `;
    previous = point;
  }
  markup += `<path d="${path}" fill="none" stroke="#344a89" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/>`;
  const latest = points[points.length - 1];
  if (latest?.temperature !== null && latest) markup += `<circle cx="${x(latest.at)}" cy="${y(latest.temperature)}" r="4" fill="#344a89" stroke="#fff" stroke-width="2"/>`;
  for (const fraction of [0, 1/3, 2/3, 1]) {
    const at = from + (until-from)*fraction;
    const label = until-from <= 180 ? new Date(at * 1000).toLocaleTimeString('ko-KR', {minute: '2-digit', second: '2-digit'}) : clock(at);
    markup += `<text x="${x(at)}" y="${height - 8}" text-anchor="${fraction === 1 ? 'end' : fraction === 0 ? 'start' : 'middle'}" fill="#667b85" font-size="14">${label}</text>`;
  }
  target.innerHTML = `${markup}</svg>`;
}

function loadForm(settings) {
  for (const [key, value] of Object.entries(settings)) {
    const input = $('settings-form').elements.namedItem(key); if (input) input.value = value;
  }
  $('min-range').value = settings.min_temp; $('max-range').value = settings.max_temp;
  state.formLoaded = true;
}
for (const side of ['min', 'max']) {
  $(`${side}-range`).addEventListener('input', event => {
    const other = Number($(`${side === 'min' ? 'max' : 'min'}-temp`).value);
    let value = Number(event.target.value);
    value = side === 'min' ? Math.min(value, other - .5) : Math.max(value, other + .5);
    event.target.value = value; $(`${side}-temp`).value = value;
  });
  $(`${side}-temp`).addEventListener('input', event => $(`${side}-range`).value = event.target.value);
}
$('settings-form').addEventListener('submit', async event => {
  event.preventDefault(); if (state.busy) { $('form-message').textContent = '측정값을 확인 중이에요. 잠시 후 다시 저장해주세요.'; return; }
  const form = new FormData(event.target);
  const data = Object.fromEntries(form.entries());
  $('range-error').textContent = ''; $('min-temp').removeAttribute('aria-invalid');
  if (Number(data.min_temp) >= Number(data.max_temp)) { $('range-error').textContent = '최저 온도는 최고 온도보다 낮아야 해요.'; $('min-temp').setAttribute('aria-invalid', 'true'); $('min-temp').focus(); return; }
  state.busy = true;
  const submit = event.target.querySelector('[type=submit]'); submit.disabled = true;
  try {
    state.data = await request('/api/settings', data); state.lost = false;
    $('form-message').textContent = '저장했어요. 새로고침해도 유지돼요.';
    state.formLoaded = false; if (state.overview?.device) state.overview.device.name = state.data.settings.name; renderStores(); render(); toast('설정을 저장했어요');
  } catch (error) { $('form-message').textContent = error.message; }
  finally { state.busy = false; submit.disabled = false; }
});
for (const button of document.querySelectorAll('[data-mode]')) button.onclick = () => {
  if (state.data?.mode === button.dataset.mode) return;
  change('/api/mode', {mode: button.dataset.mode}, button.dataset.mode === 'live' ? '실제 센서 연결을 확인합니다' : '예시 데이터를 표시합니다');
};
for (const button of document.querySelectorAll('[data-scenario]')) button.onclick = () => { if (state.busy) { toast('측정값을 확인 중이에요. 잠시 후 다시 시도해주세요.'); return; } change('/api/scenario', {scenario: button.dataset.scenario}); };
for (const button of document.querySelectorAll('[data-filter]')) button.onclick = () => {
  state.filter = button.dataset.filter;
  for (const other of document.querySelectorAll('[data-filter]')) other.setAttribute('aria-pressed', String(other === button));
  if (state.data) renderHistory(state.data);
};
$('dialog-close').onclick = () => $('detail-dialog').close();
$('detail-dialog').addEventListener('close', () => { state.detailId = null; state.detail = null; state.detailLoading = false; state.detailVersion++; });
$('detail-dialog').addEventListener('click', event => {
  if (event.target !== $('detail-dialog')) return;
  const rect = $('detail-dialog').getBoundingClientRect();
  if (event.clientX < rect.left || event.clientX > rect.right || event.clientY < rect.top || event.clientY > rect.bottom) $('detail-dialog').close();
});
$('retry').onclick = refresh;
window.addEventListener('hashchange', route);
window.addEventListener('resize', () => { if (state.data) drawChart(state.data); if (state.detail && $('detail-chart')) drawChart(state.detail, $('detail-chart')); });
document.addEventListener('visibilitychange', () => { if (!document.hidden) refresh(); });
start();
setInterval(() => { if (!document.hidden) refresh(); }, 3000);
setInterval(() => { if (!document.hidden && !state.busy) loadEventDetail(); }, 5000);

function showAccount() { $('application').hidden = true; $('account-screen').hidden = false; }
function showApp() { $('account-screen').hidden = true; $('application').hidden = false; }
function setAccountMode(mode) {
  state.accountMode = mode; const signup = mode === 'signup';
  $('account-title').textContent = signup ? '회원가입' : '로그인';
  $('account-description').textContent = signup ? '계정을 만들고 매장을 등록해보세요.' : '계정에 로그인하고 매장 현황을 확인하세요.';
  $('account-submit').textContent = signup ? '계정 만들기' : '로그인';
  $('account-switch-label').textContent = signup ? '이미 계정이 있나요?' : '아직 계정이 없나요?';
  $('account-switch').textContent = signup ? '로그인' : '회원가입';
  $('account-password').autocomplete = signup ? 'new-password' : 'current-password';
  $('account-error').textContent = ''; $('username-error').textContent = ''; $('password-error').textContent = '';
}
$('account-switch').onclick = () => setAccountMode(state.accountMode === 'login' ? 'signup' : 'login');
$('account-form').onsubmit = async e => {
  e.preventDefault(); const f=e.currentTarget, u=f.elements.namedItem('username'), p=f.elements.namedItem('password');
  $('username-error').textContent = ''; $('password-error').textContent = ''; $('account-error').textContent = '';
  if (!/^[a-zA-Z0-9_.-]{3,32}$/.test(u.value.trim())) { $('username-error').textContent='영문·숫자와 . _ - 로 3~32자를 입력해주세요.'; u.focus(); return; }
  if (p.value.length < 8 || p.value.length > 128) { $('password-error').textContent='비밀번호는 8~128자로 입력해주세요.'; p.focus(); return; }
  const button=$('account-submit'); button.disabled=true;
  try { await request('/api/'+state.accountMode, {username:u.value, password:p.value}); p.value=''; location.hash='dashboard'; await start(); }
  catch(err) { $('account-error').textContent=err.message; }
  finally {button.disabled=false;}
};
$('logout').onclick = async () => { try { await request('/api/logout', {}); state.user=null; state.overview=null; state.data=null; state.formLoaded=false; setAccountMode('login'); showAccount(); } catch(err) { toast(err.message); } };
async function start() {
  try { const session=await request('/api/session'); state.user=session.user; if (!state.user) { showAccount(); return; }
    state.overview=await request('/api/overview'); $('account-name').textContent=state.user.username; $('account-avatar').textContent=state.user.username.slice(0,1).toUpperCase(); $('account-menu-name').textContent=state.user.username; showApp(); renderStores(); route(); refresh();
  } catch(err) { showAccount(); $('account-error').textContent='서버에 연결할 수 없어요. 다시 시도해주세요.'; }
}
function renderStores() {
  const list=$('store-list'); list.replaceChildren(); const data=state.overview;
  if (!data.stores.length) { const empty=el('div','empty-state store-empty'); empty.append(el('h2','','아직 등록된 매장이 없어요'),el('p','','매장을 추가하고 냉동고를 등록해보세요.')); list.append(empty); return; }
  for (const store of data.stores) {
    const card=el('article','store-card'); const head=el('div','store-card-head'); const titleBox=el('div'); titleBox.append(el('p','date-label','매장'),el('h2','',store.name)); head.append(titleBox); const manage=el('button','store-manage','관리'); manage.type='button'; manage.setAttribute('aria-label', `${store.name} 관리`); manage.onclick=()=>openStoreManage(store); head.append(manage); card.append(head);
    if (data.device?.store_id===store.id) { const link=el('a','device-link'); link.href='#home'; const text=el('div'); text.append(el('strong','',data.device.name),el('p','','냉동고 현황 보기')); link.append(text,el('span','','›')); card.append(link); }
    else { const msg=el('p','store-hint','등록된 냉동고가 없어요.'); card.append(msg);
      if (data.device_available) { const b=el('button','secondary-button','냉동고 등록'); b.type='button'; b.onclick=()=>openDevice(store.id); card.append(b); }
    } list.append(card);
  }
  if (!data.device_available && !data.device) list.append(el('p','store-hint','이 장비는 다른 계정에 등록되어 있어요.'));
}
function openDevice(id) { const select=$('device-store'); select.replaceChildren(); for (const store of state.overview.stores) { const o=el('option','',store.name); o.value=store.id; select.append(o); } select.value=String(id); $('device-form').hidden=false; $('device-name').focus(); }
$('show-store-form').onclick=()=>{ $('store-form').hidden=false; $('store-name').focus(); };
$('cancel-store').onclick=()=>{ $('store-form').hidden=true; };
$('cancel-device').onclick=()=>{ $('device-form').hidden=true; };
$('store-form').onsubmit=async e=>{ e.preventDefault(); const f=e.currentTarget, name=f.elements.name, error=f.querySelector('.field-error'); error.textContent=''; if (!name.value.trim()) { error.textContent='매장 이름을 입력해주세요.'; name.focus(); return; } const b=f.querySelector('[type=submit]'); b.disabled=true; try { state.overview=await request('/api/stores',{name:name.value}); f.reset(); f.hidden=true; renderStores(); toast('매장을 추가했어요'); } catch(err){ error.textContent=err.message; } finally{ b.disabled=false; } };
$('device-form').onsubmit=async e=>{ e.preventDefault(); const f=e.currentTarget, name=f.elements.name, error=$('device-error'), nameError=$('device-name-error'); error.textContent=''; nameError.textContent=''; name.removeAttribute('aria-invalid'); const code=f.elements.namedItem('pairing_code'); code.removeAttribute('aria-invalid'); if (!name.value.trim()) {nameError.textContent='냉동고 이름을 입력해주세요.'; name.setAttribute('aria-invalid', 'true'); name.focus(); return;} if (!code.value.trim()) {error.textContent='장비 등록 코드를 입력해주세요.'; code.setAttribute('aria-invalid', 'true'); code.focus(); return;} const b=f.querySelector('[type=submit]'); b.disabled=true; try { state.overview=await request('/api/device',{name:name.value,store_id:Number(f.elements.namedItem('store_id').value),pairing_code:f.elements.namedItem('pairing_code').value.trim()}); f.reset(); f.hidden=true; renderStores(); location.hash='home'; await refresh(); } catch(err){error.textContent=err.message;} finally{b.disabled=false;} };

document.addEventListener('click', event => { const menu = document.querySelector('.account-menu'); if (!menu.contains(event.target)) menu.open = false; });
document.addEventListener('keydown', event => { if (event.key === 'Escape') { const menu = document.querySelector('.account-menu'); if (menu.open) { menu.open = false; menu.querySelector('summary').focus(); } } });

let managingStore = null;
function openStoreManage(store) {
  managingStore=store; $('store-edit-name').value=store.name; $('store-dialog-error').textContent='';
  const owns=state.overview.device?.store_id===store.id, choices=state.overview.stores.filter(item=>item.id!==store.id);
  $('move-device-area').hidden=!(owns && choices.length); $('move-device-store').replaceChildren();
  for (const item of choices) { const option=el('option','',item.name); option.value=item.id; $('move-device-store').append(option); }
  $('delete-store').disabled=owns; $('delete-store').textContent=owns ? '냉동고가 등록된 매장은 삭제할 수 없어요' : '매장 삭제';
  $('store-dialog').showModal(); $('store-edit-name').focus();
}
$('store-dialog-close').onclick=()=>$('store-dialog').close();
$('store-edit-form').onsubmit=async e=>{ e.preventDefault(); const name=$('store-edit-name').value.trim(), error=$('store-dialog-error'); if(!name){error.textContent='매장 이름을 입력해주세요.'; $('store-edit-name').focus(); return;} try {state.overview=await request('/api/store/rename',{store_id:managingStore.id,name}); renderStores(); $('store-dialog').close(); toast('매장 이름을 변경했어요');} catch(err){error.textContent=err.message;} };
$('delete-store').onclick=async()=>{ if(!confirm('이 매장을 삭제할까요?')) return; try {state.overview=await request('/api/store/delete',{store_id:managingStore.id}); renderStores(); $('store-dialog').close(); toast('매장을 삭제했어요');} catch(err){$('store-dialog-error').textContent=err.message;} };
$('move-device').onclick=async()=>{ try {state.overview=await request('/api/device/move',{store_id:Number($('move-device-store').value)}); renderStores(); $('store-dialog').close(); toast('냉동고를 이동했어요');} catch(err){$('store-dialog-error').textContent=err.message;} };

let pushKey = null;
function decodePushKey(value) { const raw=atob((value+'='.repeat((4-value.length%4)%4)).replace(/-/g,'+').replace(/_/g,'/')); return Uint8Array.from(raw,c=>c.charCodeAt(0)); }
async function pushRegistration() { return navigator.serviceWorker.register('/sw.js'); }
async function updatePushUI() {
  const status=$('push-status'); for (const id of ['push-enable','push-test','push-disable']) $(id).hidden=true;
  if (!window.isSecureContext || !('serviceWorker' in navigator) || !('PushManager' in window)) { status.textContent='알림을 사용하려면 안드로이드 Chrome에서 안전한 HTTPS 주소로 접속해주세요.'; return; }
  try { const info=await request('/api/push/key'); if(!info.enabled){status.textContent='알림 서버 연결을 준비하고 있어요.'; return;} pushKey=info.public_key;
    const registration=await pushRegistration(), sub=await registration.pushManager.getSubscription();
    if(Notification.permission==='denied'){status.textContent='브라우저에서 알림이 차단되어 있어요. 사이트 권한에서 알림을 허용해주세요.'; return;}
    if(sub){status.textContent='이 기기의 브라우저 알림이 켜져 있어요. 시험 알림으로 수신을 확인하세요.'; $('push-test').hidden=false; $('push-disable').hidden=false;}
    else {status.textContent='이 기기에서는 아직 알림을 받지 않아요.'; $('push-enable').hidden=false;}
  } catch(err){status.textContent='알림 설정을 불러오지 못했어요. 다시 시도해주세요.';}
}
$('push-enable').onclick=async()=>{ try { const permission=await Notification.requestPermission(); if(permission!=='granted') throw new Error('알림 권한이 허용되지 않았어요.'); const reg=await pushRegistration(); const sub=await reg.pushManager.subscribe({userVisibleOnly:true,applicationServerKey:decodePushKey(pushKey)}); await request('/api/push/subscribe',{subscription:sub.toJSON()}); await updatePushUI(); toast('알림을 등록했어요. 시험 알림을 확인해주세요.'); } catch(err){$('push-status').textContent=err.message || '알림을 등록하지 못했어요.';} };
$('push-test').onclick=async()=>{try{const reg=await pushRegistration(),sub=await reg.pushManager.getSubscription(); if(!sub) throw new Error('알림을 먼저 켜주세요.'); await request('/api/push/test',{endpoint:sub.endpoint}); $('push-status').textContent='시험 알림 전송을 요청했어요. 잠시 후 휴대폰에서 수신 여부를 확인해주세요.';}catch(err){$('push-status').textContent=err.message;}};
$('push-disable').onclick=async()=>{try{const reg=await pushRegistration(),sub=await reg.pushManager.getSubscription(); if(sub){await request('/api/push/unsubscribe',{endpoint:sub.endpoint}); await sub.unsubscribe();} await updatePushUI(); toast('이 기기의 알림을 껐어요');}catch(err){$('push-status').textContent=err.message;}};
