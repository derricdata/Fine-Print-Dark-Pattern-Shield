const scanBtn = document.getElementById('scanBtn');
const languageSelect = document.getElementById('languageSelect');
const apiUrlInput = document.getElementById('apiUrlInput');
const statusBox = document.getElementById('statusBox');
const precheckAlert = document.getElementById('precheckAlert');
const resultsContainer = document.getElementById('resultsContainer');

// Restore saved API URL and language preference
chrome.storage?.local.get(['apiBaseUrl', 'preferredLanguage'], (stored) => {
  if (stored.apiBaseUrl) apiUrlInput.value = stored.apiBaseUrl;
  if (stored.preferredLanguage) languageSelect.value = stored.preferredLanguage;
});

apiUrlInput.addEventListener('change', () => {
  chrome.storage?.local.set({ apiBaseUrl: apiUrlInput.value.trim() });
});

languageSelect.addEventListener('change', () => {
  chrome.storage?.local.set({ preferredLanguage: languageSelect.value });
});

function setStatus(type, message) {
  statusBox.className = 'status-box';
  if (type === 'clear') {
    statusBox.classList.add('hidden');
    statusBox.textContent = '';
    return;
  }
  statusBox.classList.add(type === 'loading' ? 'status-loading' : 'status-error');
  statusBox.textContent = message;
}

function escapeHtml(str) {
  return String(str ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

/**
 * Executed inside the active browser tab to extract visible DOM text
 * and any pre-checked checkboxes or radio buttons (common dark patterns).
 */
function extractPageSignals() {
  const rawText = document.body?.innerText || '';
  const visibleText = rawText
    .replace(/[ \t]{2,}/g, ' ')
    .replace(/\n{3,}/g, '\n\n')
    .trim();

  const prechecked = [];
  const inputs = document.querySelectorAll('input[type="checkbox"]:checked, input[type="radio"]:checked');
  inputs.forEach((input) => {
    let labelText = '';
    if (input.id) {
      const explicitLabel = document.querySelector(`label[for="${CSS.escape(input.id)}"]`);
      if (explicitLabel) labelText = explicitLabel.innerText.trim();
    }
    if (!labelText) {
      const parentLabel = input.closest('label');
      if (parentLabel) labelText = parentLabel.innerText.trim();
    }
    if (!labelText) {
      labelText = input.getAttribute('aria-label') || input.name || input.value || 'Pre-selected option';
    }
    const clean = labelText.replace(/\s+/g, ' ').trim();
    if (clean) prechecked.push(`[${input.type}] ${clean}`);
  });

  return {
    title: document.title || location.hostname,
    url: location.href,
    text: visibleText.slice(0, 50000),
    prechecked_items: Array.from(new Set(prechecked)).slice(0, 30),
  };
}

function renderClauses(containerId, items, emptyText) {
  const el = document.getElementById(containerId);
  if (!items || items.length === 0) {
    el.innerHTML = `<p class="empty-note">${escapeHtml(emptyText)}</p>`;
    return;
  }
  el.innerHTML = items
    .map(
      (item) => `
      <div class="clause-item">
        <div class="clause-title">${escapeHtml(item.clause)}</div>
        <div class="clause-impact">${escapeHtml(item.impact)}</div>
      </div>`
    )
    .join('');
}

function renderResults(data, precheckedItems) {
  resultsContainer.classList.remove('hidden');

  if (precheckedItems && precheckedItems.length > 0) {
    precheckAlert.classList.remove('hidden');
    precheckAlert.innerHTML = `<strong>⚠️ ${precheckedItems.length} pre-checked input(s) detected:</strong> ${escapeHtml(precheckedItems.slice(0, 3).join(' | '))}`;
  } else {
    precheckAlert.classList.add('hidden');
  }

  const levelClass = (data.risk_level || 'AMBER').toLowerCase();
  const summaryCard = document.getElementById('summaryCard');
  summaryCard.className = `summary-card ${levelClass}`;

  const badge = document.getElementById('riskBadge');
  badge.className = `risk-badge ${levelClass}`;
  badge.textContent = `${data.risk_level} RISK`;

  document.getElementById('riskScore').textContent = `${data.risk_score} / 100`;
  document.getElementById('headline').textContent = data.headline;

  renderClauses('hiddenCosts', data.hidden_costs, 'No hidden costs found.');
  renderClauses('renewalTraps', data.exit_and_renewal_traps, 'No exit or renewal traps found.');
  renderClauses('privacyFlags', data.privacy_or_rights_red_flags, 'No privacy or rights red flags found.');

  const qList = document.getElementById('questionsList');
  qList.innerHTML = (data.questions_to_ask || []).map((q) => `<li>${escapeHtml(q)}</li>`).join('');
}

scanBtn.addEventListener('click', async () => {
  scanBtn.disabled = true;
  resultsContainer.classList.add('hidden');
  precheckAlert.classList.add('hidden');
  setStatus('loading', 'Extracting page text & pre-checked options...');

  try {
    const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
    if (!tab || !tab.id) {
      throw new Error('No active browser tab found.');
    }

    const [{ result: pageSignals }] = await chrome.scripting.executeScript({
      target: { tabId: tab.id },
      func: extractPageSignals,
    });

    if (!pageSignals || !pageSignals.text || pageSignals.text.length < 20) {
      throw new Error('Could not extract enough readable text from this page.');
    }

    const baseUrl = (apiUrlInput.value || 'http://127.0.0.1:8000').replace(/\/+$/, '');
    const language = languageSelect.value || 'English';

    setStatus('loading', `Auditing "${pageSignals.title}" in ${language}...`);

    const response = await fetch(`${baseUrl}/api/v1/audit/text`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        text: pageSignals.text,
        language,
        source_type: 'webpage',
        source_label: pageSignals.url.slice(0, 255),
        prechecked_items: pageSignals.prechecked_items,
      }),
    });

    const data = await response.json();
    if (!response.ok) {
      throw new Error(data.detail || `Backend error (${response.status})`);
    }

    setStatus('clear', '');
    renderResults(data, pageSignals.prechecked_items);
  } catch (err) {
    setStatus('error', err.message || 'Failed to audit page.');
  } finally {
    scanBtn.disabled = false;
  }
});
