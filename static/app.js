/* RenovateWise interactive dashboard: Python handles all budget calculations. */
const $ = (id) => document.getElementById(id);
const money = (value) => new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR', maximumFractionDigits: 0 }).format(value);
const shortMoney = (value) => value >= 100000 ? '₹' + (value / 100000).toFixed(value % 100000 ? 1 : 0) + 'L' : value >= 1000 ? '₹' + Math.round(value / 1000) + 'k' : money(value);
let config = { categories: [] };
let currentPlan = null;
let currentHistory = [];
let toastTimer;
let authRole = 'user';
let registering = false;
let activeUser = null;

async function api(url, options = {}) {
  const response = await fetch(url, { headers: { 'Content-Type': 'application/json' }, ...options });
  const data = await response.json();
  if (!response.ok) throw Object.assign(new Error(data.error || 'Something went wrong.'), { status: response.status, data });
  return data;
}
function showToast(message) {
  const toast = $('toast'); toast.textContent = message; toast.classList.add('show');
  clearTimeout(toastTimer); toastTimer = setTimeout(() => toast.classList.remove('show'), 2600);
}
function renderPicker() {
  $('categoryPicker').innerHTML = config.categories.map(item =>
    '<div class="category-option" style="--cat-color:' + item.color + '">' +
      '<label class="category-choice" for="category-' + item.key + '"><input class="category-check" id="category-' + item.key + '" type="checkbox" value="' + item.key + '">' +
      '<span class="category-checkmark"></span><span class="category-symbol">' + item.icon + '</span>' +
      '<span class="category-copy"><strong>' + item.name + '</strong><small>~ ' + money(item.rate) + ' / sq.ft. · sample</small></span></label>' +
      '<span class="priority-wrap"><span>Priority</span><select class="priority-select" aria-label="' + item.name + ' priority">' +
      [1,2,3,4,5].map(n => '<option value="' + n + '" ' + (n === 3 ? 'selected' : '') + '>' + n + '</option>').join('') +
      '</select></span></div>'
  ).join('');
  $('categoryPicker').addEventListener('change', updateSelectedCount);
  updateSelectedCount();
}
function updateSelectedCount() {
  const count = document.querySelectorAll('.category-check:checked').length;
  $('selectedCount').textContent = count + ' selected';
}
function selectedInput() {
  const chosen = [...document.querySelectorAll('.category-check:checked')];
  const priorities = {};
  chosen.forEach(check => { priorities[check.value] = Number(check.closest('.category-option').querySelector('.priority-select').value); });
  return { categories: chosen.map(item => item.value), priorities };
}
async function submitPlan(fromSample = false) {
  const chosen = selectedInput();
  if (!chosen.categories.length) { $('formError').textContent = 'Select at least one renovation area to build your plan.'; return; }
  $('formError').textContent = '';
  const button = $('generateButton'); button.disabled = true; button.classList.add('working');
  try {
    const data = await api('/api/plans', { method: 'POST', body: JSON.stringify({
      name: $('projectName').value.trim() || 'My renovation plan', houseType: $('houseType').value,
      area: Number($('area').value), budget: Number($('budget').value), categories: chosen.categories, priorities: chosen.priorities,
    }) });
    currentPlan = data.plan; currentHistory = data.history || [];
    $('activePlanArea').classList.add('hidden'); $('showActiveArea').setAttribute('aria-expanded', 'false');
    renderPlan();
    $('planSection').classList.remove('hidden'); $('planSection').scrollIntoView({ behavior: 'smooth', block: 'start' });
    await refreshPlanCount(); showToast(fromSample ? 'Sample project loaded. Your plan is ready.' : 'Your renovation plan is ready.');
  } catch (error) { $('formError').textContent = error.message; }
  finally { button.disabled = false; button.classList.remove('working'); }
}
function renderPlan() {
  if (!currentPlan) return;
  const plan = currentPlan;
  const allocated = plan.categories.reduce((sum, item) => sum + item.allocated, 0);
  $('planTitle').textContent = plan.name;
  $('planMeta').textContent = plan.houseType + ' · ' + plan.area.toLocaleString('en-IN') + ' sq.ft. · ' + plan.categories.length + ' renovation areas';
  $('totalBudget').textContent = money(plan.budget); $('plannedAmount').textContent = money(allocated);
  $('remainingAmount').textContent = money(plan.remaining); $('plannedPercent').textContent = Math.round(allocated / plan.budget * 100) + '%';
  $('planBudgetInput').value = plan.budget;
  $('addAreaBudget').textContent = money(plan.budget);
  $('donutTotal').textContent = shortMoney(allocated);
  $('chartFootText').textContent = plan.categories.length + ' selected areas · full budget rebalanced by priority';
  let cursor = 0;
  const angles = plan.categories.map(item => {
    const span = allocated ? item.allocated / allocated * 360 : 0;
    const part = item.color + ' ' + cursor + 'deg ' + (cursor + span) + 'deg'; cursor += span; return part;
  });
  $('donutChart').style.background = 'conic-gradient(' + (angles.join(', ') || '#e8e7e1 0deg 360deg') + ')';
  $('chartLegend').innerHTML = plan.categories.map(item =>
    '<div class="legend-row"><span class="legend-swatch" style="--cat-color:' + item.color + '"></span><span class="legend-name">' + escapeHtml(item.name) + '</span><strong>' +
    (allocated ? Math.round(item.allocated / allocated * 100) : 0) + '%</strong></div>'
  ).join('');
  $('allocationList').innerHTML = plan.categories.map(item => {
    const share = plan.budget ? Math.round(item.allocated / plan.budget * 100) : 0;
    const suggestions = item.suggestedItems || [];
    const moreCount = Math.max(0, suggestions.length - 8);
    return '<article class="allocation-row" style="--cat-color:' + item.color + '">' +
      '<div class="area-name"><span class="area-icon">' + item.icon + '</span><span><strong>' + escapeHtml(item.name) + '</strong><small>Est. ' + money(item.lowEstimate) + ' – ' + money(item.highEstimate) + '</small></span></div>' +
      '<div class="priority-score" aria-label="Priority ' + item.priority + ' out of 5"><span>' + item.priority + '</span><div>' +
      [1,2,3,4,5].map(n => '<i class="' + (n <= 6 - item.priority ? 'filled' : '') + '"></i>').join('') + '</div></div>' +
      '<div class="allocation-amount"><strong>' + money(item.allocated) + '</strong><div class="allocation-progress"><span style="width:' + share + '%"></span></div></div>' +
      '<div class="recommendation"><span class="recommendation-tag ' + item.recommendation.toLowerCase() + '">' + item.recommendation + '</span></div>' +
      '<div class="recommendation-note">' + item.recommendationNote + '</div>' +
      '<div class="suggestion-box"><div class="suggestion-heading"><span><strong>Budget-fit item ideas</strong><small>' + suggestions.length + ' relevant options · indicative Indian market ranges</small></span><span class="suggestion-tier">' + escapeHtml(suggestions[0] ? suggestions[0].scope : item.recommendation) + ' scope</span></div><ul class="suggestion-list collapsed">' +
      suggestions.map((suggestion, index) => '<li class="suggestion-item' + (index >= 8 ? ' extra-suggestion' : '') + '"><span class="suggestion-icon" aria-hidden="true">' + escapeHtml(suggestion.icon || '•') + '</span><span class="suggestion-copy"><strong>' + escapeHtml(suggestion.name) + '</strong><small>' + escapeHtml(suggestion.description) + '</small></span><span class="suggestion-meta"><b>' + money(suggestion.priceLow) + '–' + money(suggestion.priceHigh) + '</b><small>' + escapeHtml(suggestion.priority) + '</small></span></li>').join('') +
      '</ul>' + (moreCount ? '<button class="suggestion-more" type="button" aria-expanded="false">Show ' + moreCount + ' more <span>⌄</span></button>' : '') +
      '<p class="suggestion-disclaimer">Individual item estimates are options, not a combined quote. Compare local material and labour quotes before purchase.</p></div></article>';
  }).join('');
  $('adjustCategory').innerHTML = plan.categories.map(item => '<option value="' + escapeHtml(item.key) + '">' + escapeHtml(item.name) + '</option>').join('');
  syncAdjustmentAmount(); renderHistory();
}
async function addAreaToPlan(event) {
  event.preventDefault();
  if (!currentPlan) return;
  const button = $('addActiveArea'); const errorHost = $('addAreaError');
  errorHost.textContent = ''; button.disabled = true;
  try {
    const data = await api('/api/plans/' + currentPlan.id + '/areas', { method: 'POST', body: JSON.stringify({
      name: $('activeAreaName').value.trim(), amount: Number($('activeAreaAmount').value), priority: Number($('activeAreaPriority').value),
    }) });
    currentPlan = data.plan; currentHistory = data.history || []; renderPlan();
    $('activeAreaForm').reset(); $('activeAreaAmount').value = 25000;
    showToast(data.message || 'Area added to your plan.');
  } catch (error) { errorHost.textContent = error.message; }
  finally { button.disabled = false; }
}
function syncAdjustmentAmount() {
  if (!currentPlan) return;
  const item = currentPlan.categories.find(row => row.key === $('adjustCategory').value) || currentPlan.categories[0];
  if (item) $('adjustAmount').value = item.allocated;
}
async function applyAdjustment() {
  if (!currentPlan) return;
  $('adjustError').textContent = ''; const button = $('applyAdjustment'); button.disabled = true;
  try {
    const data = await api('/api/plans/' + currentPlan.id + '/allocation', { method: 'POST', body: JSON.stringify({ category: $('adjustCategory').value, amount: Number($('adjustAmount').value) }) });
    currentPlan = data.plan; currentHistory = data.history || []; renderPlan(); showToast(data.message || 'Your changes have been budget-validated.');
  } catch (error) { $('adjustError').textContent = error.message; }
  finally { button.disabled = false; }
}
async function applyBudgetChange(event) {
  event.preventDefault();
  if (!currentPlan) return;
  const button = $('applyBudgetButton'); const error = $('budgetError');
  error.textContent = ''; button.disabled = true;
  try {
    const data = await api('/api/plans/' + currentPlan.id + '/budget', {
      method: 'POST', body: JSON.stringify({ budget: Number($('planBudgetInput').value) }),
    });
    currentPlan = data.plan; currentHistory = data.history || []; renderPlan();
    showToast(data.message || 'Budget and suggestions recalculated.');
  } catch (requestError) { error.textContent = requestError.message; }
  finally { button.disabled = false; }
}
function renderHistory() {
  const log = $('changeLog');
  if (!currentHistory.length) {
    log.innerHTML = '<div class="change-log-empty"><span>↔</span><p><strong>Your changes will appear here.</strong><br>Try raising an area to see the budget reallocation in action.</p></div>'; return;
  }
  log.innerHTML = '<div class="change-log-title">RECENT REALLOCATIONS</div>' + currentHistory.slice(0, 5).map(item =>
    '<div class="change-row"><span class="change-mark">↗</span><span><strong>' + escapeHtml(item.categoryName) + '</strong><small>' +
    new Date(item.createdAt).toLocaleString('en-IN', { dateStyle: 'medium', timeStyle: 'short' }) + '</small></span><span class="change-amount">' +
    money(item.previousAmount) + ' <b>→</b> ' + money(item.finalAmount) + '</span></div>'
  ).join('');
}
async function refreshPlanCount() {
  try { const plans = await api('/api/plans'); $('planCount').textContent = plans.length; }
  catch { $('planCount').textContent = '–'; }
}
async function showSavedPlans() {
  const host = $('savedList'); host.innerHTML = '<div class="loading-row">Loading plans…</div>';
  try {
    const plans = await api('/api/plans'); $('planCount').textContent = plans.length;
    if (!plans.length) {
      host.innerHTML = '<div class="empty-state"><div class="empty-illustration">⌂</div><h2>Your next plan starts here.</h2><p>Create a budget plan and it will be saved on this device automatically.</p><button class="primary-button" data-action="create">Build a plan <span>→</span></button></div>';
      host.querySelector('[data-action="create"]').addEventListener('click', () => navigate('planner')); return;
    }
    host.innerHTML = plans.map(plan =>
      '<button class="saved-plan" data-plan-id="' + plan.id + '"><span class="saved-plan-icon">⌂</span><span class="saved-plan-copy"><strong>' + escapeHtml(plan.name) + '</strong><small>' +
      plan.houseType + ' · ' + plan.area.toLocaleString('en-IN') + ' sq.ft. · ' + plan.categories.length + ' areas</small></span><span class="saved-plan-budget"><small>TOTAL BUDGET</small><strong>' + money(plan.budget) +
      '</strong></span><span class="saved-plan-arrow">→</span></button>'
    ).join('');
    host.querySelectorAll('[data-plan-id]').forEach(button => button.addEventListener('click', () => loadPlan(Number(button.dataset.planId))));
  } catch (error) { host.innerHTML = '<div class="empty-state"><h2>Saved plans could not load.</h2><p>' + error.message + '</p></div>'; }
}
async function loadPlan(id) {
  try {
    const data = await api('/api/plans/' + id); currentPlan = data.plan; currentHistory = data.history || [];
    renderPlan(); navigate('planner'); $('planSection').classList.remove('hidden'); $('planSection').scrollIntoView({ behavior: 'smooth', block: 'start' });
  } catch (error) { showToast(error.message); }
}
function navigate(section) {
  document.querySelectorAll('.nav-link').forEach(link => link.classList.toggle('active', link.dataset.section === section));
  $('plannerSection').classList.toggle('hidden', section !== 'planner');
  $('savedSection').classList.toggle('hidden', section !== 'saved'); $('howSection').classList.toggle('hidden', section !== 'how');
  $('crumbTitle').textContent = section === 'planner' ? 'Budget planner' : section === 'saved' ? 'Saved plans' : 'How it works';
  $('sidebar').classList.remove('mobile-open'); if (section === 'saved') showSavedPlans();
  window.scrollTo({ top: 0, behavior: 'smooth' });
}
function useExample() {
  $('projectName').value = '2BHK · 1000 sq.ft. sample'; $('houseType').value = '2BHK'; $('area').value = 1000; $('budget').value = 500000;
  const choices = { kitchen: 5, living: 4, bedroom: 4, lighting: 3, painting: 2, electrical: 2 };
  document.querySelectorAll('.category-option').forEach(card => {
    const check = card.querySelector('.category-check'); check.checked = Object.hasOwn(choices, check.value);
    if (check.checked) card.querySelector('.priority-select').value = choices[check.value];
  });
  updateSelectedCount(); submitPlan(true);
}
function copySummary() {
  if (!currentPlan) return;
  const summary = [
    'RenovateWise · ' + currentPlan.name,
    currentPlan.houseType + ' · ' + currentPlan.area.toLocaleString('en-IN') + ' sq.ft. · Total budget ' + money(currentPlan.budget),
    ...currentPlan.categories.map(item => item.name + ': ' + money(item.allocated) + ' allocation · priority ' + item.priority + '/5 · ' + item.recommendation),
    'Planned: ' + money(currentPlan.categories.reduce((sum, item) => sum + item.allocated, 0)) + ' · Unallocated reserve: ' + money(currentPlan.remaining),
    'Planning estimates use illustrative sample rates; confirm actual costs with contractors.',
  ].join('\n');
  navigator.clipboard.writeText(summary).then(() => showToast('Budget summary copied.')).catch(() => showToast('Clipboard access is unavailable in this browser.'));
}
function bindEvents() {
  $('planForm').addEventListener('submit', event => { event.preventDefault(); submitPlan(); });
  $('sampleButton').addEventListener('click', useExample); $('applyAdjustment').addEventListener('click', applyAdjustment);
  $('budgetForm').addEventListener('submit', applyBudgetChange);
  $('allocationList').addEventListener('click', event => {
    const button = event.target.closest('.suggestion-more');
    if (!button) return;
    const list = button.previousElementSibling;
    const expanded = button.getAttribute('aria-expanded') === 'true';
    list.classList.toggle('collapsed', expanded);
    button.setAttribute('aria-expanded', String(!expanded));
    button.innerHTML = expanded ? 'Show more <span>⌄</span>' : 'Show less <span>⌃</span>';
  });
  $('adjustCategory').addEventListener('change', syncAdjustmentAmount); $('copyPlanButton').addEventListener('click', copySummary);
  $('newPlanButton').addEventListener('click', () => { $('planSection').classList.add('hidden'); currentPlan = null; $('activePlanArea').classList.add('hidden'); $('showActiveArea').setAttribute('aria-expanded', 'false'); $('planForm').scrollIntoView({ behavior: 'smooth', block: 'start' }); });
  $('backToTop').addEventListener('click', () => $('planForm').scrollIntoView({ behavior: 'smooth', block: 'start' }));
  $('startPlanLink').addEventListener('click', () => $('planForm').scrollIntoView({ behavior: 'smooth', block: 'start' }));
  $('savedNewPlan').addEventListener('click', () => navigate('planner')); $('helpButton').addEventListener('click', () => navigate('how'));
  $('menuToggle').addEventListener('click', () => $('sidebar').classList.toggle('mobile-open'));
  $('showActiveArea').addEventListener('click', () => {
    const panel = $('activePlanArea');
    const isOpening = panel.classList.contains('hidden');
    panel.classList.toggle('hidden', !isOpening);
    $('showActiveArea').setAttribute('aria-expanded', String(isOpening));
    if (isOpening) panel.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
  });
  $('activeAreaForm').addEventListener('submit', addAreaToPlan);
  document.querySelectorAll('.nav-link').forEach(link => link.addEventListener('click', () => navigate(link.dataset.section)));
}
async function init() {
  bindEvents();
  bindAuth();
  try { config = await api('/api/config'); renderPicker(); const session = await api('/api/me'); if (session.user) enterWorkspace(session.user); }
  catch (error) { $('categoryPicker').innerHTML = '<div class="form-error">' + error.message + ' Start the local Python server, then refresh this page.</div>'; }
}
function authMode() {
  $('authTitle').textContent = registering ? 'Create your account' : 'Sign in to your account';
  $('authSubtitle').textContent = registering ? 'Create an account to save and manage your renovation plans.' : 'Sign in to continue to your renovation workspace.';
  $('authSubmit').innerHTML = (registering ? 'Create account' : 'Sign in') + ' <span>→</span>';
  $('authNameWrap').classList.toggle('hidden', !registering);
  $('authPassword').autocomplete = registering ? 'new-password' : 'current-password';
}
function bindAuth() {
  authMode();
  $('accountButton').addEventListener('click', () => {
    const open = $('accountDropdown').classList.toggle('hidden') === false;
    $('accountButton').setAttribute('aria-expanded', String(open));
  });
  $('signOutButton').addEventListener('click', signOut);
  document.addEventListener('click', event => {
    if (!$('accountMenuWrap').contains(event.target)) {
      $('accountDropdown').classList.add('hidden'); $('accountButton').setAttribute('aria-expanded', 'false');
    }
  });
  document.querySelectorAll('[data-open-auth]').forEach(button => button.addEventListener('click', () => {
    authRole = 'user'; registering = false; authMode();
    $('landingScreen').classList.add('hidden'); $('authScreen').classList.remove('hidden'); window.scrollTo({top:0,behavior:'smooth'});
    history.replaceState(null, '', location.pathname);
  }));
  $('backToLanding').addEventListener('click', () => { $('authScreen').classList.add('hidden'); $('landingScreen').classList.remove('hidden'); history.replaceState(null, '', location.pathname); window.scrollTo({top:0,behavior:'smooth'}); });
  $('authToggle').addEventListener('click', () => { registering = !registering; authMode(); });
  $('authForm').addEventListener('submit', async event => {
    event.preventDefault(); $('authError').textContent = '';
    const path = registering ? '/api/register' : '/api/login';
    const payload = { email: $('authEmail').value, password: $('authPassword').value, role: authRole, name: $('authName').value };
    try { const result = await api(path, { method: 'POST', body: JSON.stringify(payload) }); enterWorkspace(result.user); }
    catch (error) { $('authError').textContent = error.message; }
  });
  $('adminSignOut').addEventListener('click', signOut);
}
async function enterWorkspace(user) {
  activeUser = user; $('authScreen').classList.add('hidden'); $('landingScreen').classList.add('hidden');
  history.replaceState(null, '', location.pathname);
  if (user.role === 'admin') {
    $('app-shell')?.classList.add('hidden'); $('adminScreen').classList.remove('hidden'); $('adminWelcome').textContent = user.name;
    try { const data = await api('/api/admin/overview'); $('adminUserCount').textContent = data.users.length; $('adminPlanCount').textContent = data.planCount;
      $('adminUsers').innerHTML = '<div class="admin-row admin-row-head"><span>NAME</span><span>EMAIL</span><span>ROLE</span></div>' + data.users.map(item => '<div class="admin-row"><strong>' + escapeHtml(item.name) + '</strong><span>' + escapeHtml(item.email || '—') + '</span><span class="role-badge">' + escapeHtml(item.role) + '</span></div>').join('');
    } catch (error) { $('adminUsers').textContent = error.message; }
  } else {
    $('adminScreen').classList.add('hidden'); document.querySelector('.app-shell').classList.remove('hidden');
    document.querySelector('.profile strong').textContent = user.name; document.querySelector('.profile small').textContent = user.email;
    document.querySelector('.profile .avatar').textContent = user.name.split(/\s+/).map(part => part[0]).join('').slice(0,2).toUpperCase();
    $('accountMenuEmail').textContent = user.email;
    await refreshPlanCount();
  }
}
function escapeHtml(text) { return String(text).replace(/[&<>"']/g, ch => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[ch])); }
async function signOut() {
  try { await fetch('/api/logout', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' }); } catch {}
  activeUser = null; $('accountDropdown').classList.add('hidden'); $('accountButton').setAttribute('aria-expanded', 'false');
  document.querySelector('.app-shell')?.classList.add('hidden'); $('adminScreen').classList.add('hidden'); $('authScreen').classList.add('hidden');
  $('landingScreen').classList.remove('hidden'); window.scrollTo({ top: 0, behavior: 'smooth' });
  history.replaceState(null, '', location.pathname);
}
init();
