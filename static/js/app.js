/**
 * Main application controller for reclaim.: items directory, matches, verification modal,
 * notifications, audit trace, demo controls, and delegated UI events.
 */
(function initReclaimApp() {
  const api = window.ReclaimAPI;
  const ui = window.ReclaimUI;
  const a11y = window.ReclaimA11y;
  const desk = window.ReclaimDesk;

  function renderItemsGrid(itemsOverride = null) {
    const { allItems, currentItemFilter } = api.state;
    const source = itemsOverride || (currentItemFilter ? allItems.filter((i) => i.report_type === currentItemFilter) : allItems);
    const query = (document.getElementById('itemSearchInput')?.value || '').trim().toLowerCase();
    const filtered = query
      ? source.filter((i) =>
          (i.item_name || '').toLowerCase().includes(query) ||
          (i.public_summary || '').toLowerCase().includes(query) ||
          (i.location_zone || '').toLowerCase().includes(query) ||
          (i.brand || '').toLowerCase().includes(query) ||
          (i.category || '').toLowerCase().includes(query)
        )
      : source;

    const grid = document.getElementById('itemsGrid');
    if (!grid) return;

    if (!filtered.length) {
      grid.innerHTML = `
        <div class="col-span-full bg-[#141416] border border-[#27272A] rounded-lg p-10 text-center space-y-2">
          <p class="text-[14px] font-medium text-[#FAFAFA]">No matching items found</p>
          <p class="text-[13px] text-[#A1A1AA]">${query ? 'Try clearing your search query or switching filters.' : 'Submit a lost or found report to populate the directory.'}</p>
        </div>`;
      return;
    }

    grid.innerHTML = filtered.map((item) => {
      const isLost = item.report_type === 'LOST';
      const mediaHeader = item.image_b64
        ? `<div class="mb-3.5 rounded-md overflow-hidden border border-[#27272A] bg-[#09090B] h-36">
             <img src="${ui.escapeHtml(String(item.image_b64).startsWith('data:') ? item.image_b64 : `data:image/jpeg;base64,${item.image_b64}`)}" alt="${ui.escapeHtml(item.item_name)}" class="w-full h-full object-cover" />
           </div>`
        : '';
      return `
        <article class="bg-[#141416] border border-[#27272A] hover:border-[#3F3F46] rounded-lg p-4 sm:p-5 flex flex-col justify-between ui-transition">
          <div class="space-y-3">
            ${mediaHeader}
            <div class="flex items-start justify-between gap-2">
              <span class="inline-flex items-center gap-1.5 px-2 py-0.5 rounded border text-[11px] font-medium ${isLost ? 'border-amber-900/60 bg-amber-950/30 text-amber-300' : 'border-emerald-900/60 bg-emerald-950/30 text-emerald-300'}">
                <span class="w-1.5 h-1.5 rounded-full ${isLost ? 'bg-amber-400' : 'bg-emerald-400'}"></span>
                ${ui.escapeHtml(item.report_type)}
              </span>
              <span class="text-[11px] font-mono text-[#94949E] text-right">${ui.escapeHtml(item.location_zone)}</span>
            </div>
            <div class="flex items-start gap-3">
              ${item.image_b64 ? '' : ui.renderItemThumbnail(item, 'w-9 h-9 mt-0.5')}
              <div class="min-w-0 space-y-1.5">
                <h2 class="text-[14px] font-semibold text-[#FAFAFA] leading-snug break-words">${ui.escapeHtml(item.item_name)}</h2>
                <p class="text-[12px] text-[#A1A1AA] leading-relaxed break-words">${ui.escapeHtml(item.public_summary || item.distinguishing_marks)}</p>
              </div>
            </div>
          </div>
          <div class="mt-4 pt-3 border-t border-[#27272A] flex flex-wrap items-center justify-between gap-2 text-[11px] text-[#94949E]">
            <span>${ui.escapeHtml(item.category || 'General')} · ${ui.escapeHtml(item.primary_color || 'Unspecified')}</span>
            <button type="button" data-action="open-item" data-item-id="${ui.escapeHtml(item.id)}"
              class="text-[12px] font-medium text-[#FAFAFA] hover:underline focus-ring rounded px-1.5 py-0.5">
              Details · <span class="font-mono text-[#A1A1AA]">${ui.formatDate(item.reported_at)}</span>
            </button>
          </div>
        </article>`;
    }).join('');
  }

  function renderOverviewItems() {
    const container = document.getElementById('overviewItemsList');
    if (!container) return;
    const { allItems } = api.state;
    if (!allItems.length) {
      container.innerHTML = '<div class="p-6 text-center text-[13px] text-[#A1A1AA]">No open reports yet.</div>';
      return;
    }
    container.innerHTML = allItems.slice(0, 5).map((item) => {
      const isLost = item.report_type === 'LOST';
      return `
        <button type="button" data-action="open-item" data-item-id="${ui.escapeHtml(item.id)}"
          class="w-full text-left px-5 py-3.5 hover:bg-[#18181B]/60 ui-transition flex items-start justify-between gap-3 focus-ring">
          <span class="flex items-start gap-3 min-w-0">
            ${ui.renderItemThumbnail(item, 'w-10 h-10 mt-0.5')}
            <span class="min-w-0 space-y-0.5 block">
              <span class="flex items-center gap-2">
                <span class="w-1.5 h-1.5 rounded-full shrink-0 ${isLost ? 'bg-amber-400' : 'bg-emerald-400'}"></span>
                <span class="text-[13px] font-medium text-[#FAFAFA] leading-snug break-words">${ui.escapeHtml(item.item_name)}</span>
              </span>
              <span class="text-[12px] text-[#94949E] leading-snug block">${ui.escapeHtml(item.location_zone)} · ${ui.escapeHtml(item.category)}</span>
            </span>
          </span>
          <span class="text-[11px] font-mono text-[#A1A1AA] shrink-0 pt-0.5">${ui.escapeHtml(item.report_type)}</span>
        </button>`;
    }).join('');
  }

  async function loadItems(reportType = api.state.currentItemFilter) {
    const url = reportType ? `/api/items?report_type=${encodeURIComponent(reportType)}` : '/api/items';
    const items = await api.requestJson(url, {}, 'Failed to load directory items');
    if (!reportType) {
      api.state.allItems = items;
      ui.updateDashboardMetrics();
      renderOverviewItems();
    }
    if (reportType === api.state.currentItemFilter) {
      renderItemsGrid(items);
    }
  }

  function setItemFilter(type) {
    api.state.currentItemFilter = type;
    document.querySelectorAll('.filter-btn').forEach((btn) => {
      const active = btn.dataset.itemFilter === type;
      btn.classList.toggle('bg-[#FAFAFA]', active);
      btn.classList.toggle('text-[#09090B]', active);
      btn.classList.toggle('text-[#A1A1AA]', !active);
      btn.setAttribute('aria-pressed', String(active));
    });
    loadItems(type).catch((err) => ui.showBanner(err.message, 'error'));
  }

  function openItemModal(itemId) {
    const item = api.state.allItems.find((i) => i.id === itemId);
    if (!item) return;
    document.getElementById('itemModalTitle').textContent = item.item_name || 'Item Details';
    document.getElementById('itemModalSubtitle').textContent = `${item.report_type} · ${item.id.slice(0, 8)}`;

    const imgHtml = item.image_b64
      ? `<div class="rounded-md overflow-hidden border border-[#27272A] bg-[#09090B] max-h-56">
           <img src="data:image/jpeg;base64,${ui.escapeHtml(item.image_b64)}" alt="${ui.escapeHtml(item.item_name)}" class="w-full h-full object-contain" />
         </div>`
      : '';

    document.getElementById('itemModalBody').innerHTML = `
      ${imgHtml}
      <div class="grid grid-cols-2 gap-3 text-[12px]">
        <div class="p-3 rounded-md bg-[#09090B] border border-[#27272A]">
          <span class="text-[#94949E] block">Location Zone</span>
          <span class="text-[#FAFAFA] font-medium mt-0.5 block">${ui.escapeHtml(item.location_zone)}</span>
        </div>
        <div class="p-3 rounded-md bg-[#09090B] border border-[#27272A]">
          <span class="text-[#94949E] block">Category &amp; Brand</span>
          <span class="text-[#FAFAFA] font-medium mt-0.5 block">${ui.escapeHtml(item.category)} · ${ui.escapeHtml(item.brand || 'N/A')}</span>
        </div>
        <div class="p-3 rounded-md bg-[#09090B] border border-[#27272A]">
          <span class="text-[#94949E] block">Primary Color</span>
          <span class="text-[#FAFAFA] font-medium mt-0.5 block">${ui.escapeHtml(item.primary_color || 'N/A')}</span>
        </div>
        <div class="p-3 rounded-md bg-[#09090B] border border-[#27272A]">
          <span class="text-[#94949E] block">Reported</span>
          <span class="text-[#FAFAFA] font-medium mt-0.5 block">${ui.formatDate(item.reported_at)}</span>
        </div>
      </div>
      <div class="p-3.5 rounded-md bg-[#09090B] border border-[#27272A] space-y-1.5">
        <span class="text-[11px] uppercase tracking-wider text-[#94949E] block">Public Summary</span>
        <p class="text-[13px] text-[#FAFAFA] leading-relaxed">${ui.escapeHtml(item.public_summary || item.distinguishing_marks)}</p>
      </div>
      <p class="text-[11px] text-[#94949E]">Private verification facts and contact details are excluded from public listings.</p>
    `;
    a11y.openDialog('itemModal', closeItemModal, document.getElementById('itemModalCloseBtn'));
  }

  function closeItemModal() {
    a11y.closeDialog('itemModal');
  }

  function renderOverviewMatches() {
    const container = document.getElementById('overviewMatchesList');
    if (!container) return;
    const { allMatches } = api.state;
    if (!allMatches.length) {
      container.innerHTML = `
        <div class="p-8 text-center space-y-2">
          <p class="text-[13px] font-medium text-[#FAFAFA]">No active matches yet</p>
          <p class="text-[12px] text-[#A1A1AA]">New reports are automatically compared against existing open cases.</p>
        </div>`;
      return;
    }

    container.innerHTML = allMatches.slice(0, 4).map((m) => {
      const score = m.confidence_score || 0;
      const status = m.status || 'PENDING_VERIFICATION';
      const verified = status === 'VERIFIED';
      const recovered = status === 'RECOVERED';
      const rejected = status === 'REJECTED';
      const manualReview = status === 'MANUAL_REVIEW_REQUIRED';
      const badgeColor = (verified || recovered) ? 'text-emerald-400' : ((manualReview || rejected) ? 'text-red-400' : 'text-amber-400');
      const dotColor = (verified || recovered) ? 'bg-emerald-400' : ((manualReview || rejected) ? 'bg-red-400' : 'bg-amber-400');
      const statusText = recovered ? 'Recovered' : (verified ? 'Verified' : (manualReview ? 'Manual Review Required' : (rejected ? 'Rejected' : 'Pending Verification')));

      return `
        <div class="p-5 space-y-3.5 hover:bg-[#18181B]/30 ui-transition">
          <div class="flex flex-wrap items-center justify-between gap-2">
            <div class="flex items-center gap-2.5">
              <span class="px-2 py-0.5 rounded bg-[#09090B] border border-[#27272A] text-[11px] font-mono tabular-nums text-[#FAFAFA]">${score}% match</span>
              <span class="inline-flex items-center gap-1.5 text-[11px] font-medium ${badgeColor}">
                <span class="w-1.5 h-1.5 rounded-full ${dotColor}"></span>
                ${statusText}
              </span>
            </div>
            <span class="text-[11px] font-mono text-[#94949E]">#${ui.escapeHtml(m.id.slice(0, 8))}</span>
          </div>

          <div class="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <div class="p-3 rounded-md bg-[#09090B] border border-[#27272A] flex items-start gap-2.5">
              ${ui.renderItemThumbnail(m.lost_item, 'w-10 h-10 mt-0.5')}
              <div class="min-w-0 space-y-0.5">
                <span class="text-[10px] font-medium uppercase tracking-wider text-amber-400 block">Lost</span>
                <p class="text-[12px] font-medium text-[#FAFAFA] leading-snug break-words">${ui.escapeHtml(m.lost_item?.item_name || 'Lost Item')}</p>
                <p class="text-[11px] text-[#94949E]">${ui.escapeHtml(m.lost_item?.location_zone || '')}</p>
              </div>
            </div>
            <div class="p-3 rounded-md bg-[#09090B] border border-[#27272A] flex items-start gap-2.5">
              ${ui.renderItemThumbnail(m.found_item, 'w-10 h-10 mt-0.5')}
              <div class="min-w-0 space-y-0.5">
                <span class="text-[10px] font-medium uppercase tracking-wider text-emerald-400 block">Found</span>
                <p class="text-[12px] font-medium text-[#FAFAFA] leading-snug break-words">${ui.escapeHtml(m.found_item?.item_name || 'Found Item')}</p>
                <p class="text-[11px] text-[#94949E]">${ui.escapeHtml(m.found_item?.location_zone || '')}</p>
              </div>
            </div>
          </div>

          <div class="flex flex-col sm:flex-row sm:items-center justify-between gap-3 pt-1">
            <p class="text-[12px] text-[#A1A1AA] leading-relaxed break-words">${ui.escapeHtml(m.visual_match_notes || m.match_reasoning)}</p>
            ${(verified || recovered)
              ? '<button type="button" data-action="switch-view" data-view="matches" class="text-[12px] font-medium text-emerald-400 hover:underline shrink-0 self-start sm:self-center focus-ring rounded px-1">View status</button>'
              : ((manualReview || rejected)
                  ? `<span class="text-[12px] font-medium text-red-400 shrink-0 self-start sm:self-center">${rejected ? 'Closed' : 'Desk review required'}</span>`
                  : `<button type="button" data-action="open-verify" data-match-id="${ui.escapeHtml(m.id)}"
                       class="px-3.5 py-1.5 rounded-md bg-[#FAFAFA] hover:bg-[#E4E4E7] text-[#09090B] text-[12px] font-medium ui-transition shrink-0 self-start sm:self-center focus-ring">
                       Verify
                     </button>`)}
          </div>
        </div>`;
    }).join('');
  }

  function renderMatchesList() {
    const list = document.getElementById('matchesList');
    if (!list) return;
    const { allMatches, currentMatchFilter, verifiedReceipts } = api.state;
    const filtered = currentMatchFilter ? allMatches.filter((m) => m.status === currentMatchFilter) : allMatches;

    if (!filtered.length) {
      list.innerHTML = `
        <div class="bg-[#141416] border border-[#27272A] rounded-lg p-10 text-center space-y-2">
          <p class="text-[14px] font-medium text-[#FAFAFA]">No matches in this view</p>
          <p class="text-[13px] text-[#A1A1AA]">Submit a new lost or found report to trigger automated matching.</p>
        </div>`;
      return;
    }

    list.innerHTML = filtered.map((m) => {
      const score = m.confidence_score || 0;
      const status = m.status || 'PENDING_VERIFICATION';
      const verified = status === 'VERIFIED';
      const recovered = status === 'RECOVERED';
      const rejected = status === 'REJECTED';
      const manualReview = status === 'MANUAL_REVIEW_REQUIRED';
      const receipt = verifiedReceipts[m.id];

      const statusBadgeClass = (verified || recovered)
        ? 'border-emerald-900/60 bg-emerald-950/30 text-emerald-300'
        : ((manualReview || rejected)
            ? 'border-red-900/60 bg-red-950/30 text-red-300'
            : 'border-amber-900/60 bg-amber-950/30 text-amber-300');
      const statusDotClass = (verified || recovered) ? 'bg-emerald-400' : ((manualReview || rejected) ? 'bg-red-400' : 'bg-amber-400');
      const statusText = recovered
        ? 'Recovered'
        : (verified ? 'Ownership Verified' : (manualReview ? 'Manual Review Required' : (rejected ? 'Rejected' : 'Pending Verification')));

      return `
        <article class="bg-[#141416] border ${(verified || recovered) ? 'border-emerald-900/60' : 'border-[#27272A]'} rounded-lg p-5 sm:p-6 space-y-4">
          <div class="flex flex-wrap items-center justify-between gap-3">
            <div class="flex flex-wrap items-center gap-2.5">
              <span class="px-2.5 py-1 rounded bg-[#09090B] border border-[#27272A] text-[12px] font-mono font-medium tabular-nums text-[#FAFAFA]">
                ${score}% Confidence
              </span>
              <span class="inline-flex items-center gap-1.5 px-2.5 py-1 rounded border text-[11px] font-medium ${statusBadgeClass}">
                <span class="w-1.5 h-1.5 rounded-full ${statusDotClass}"></span>
                ${statusText}
              </span>
            </div>
            <span class="text-[11px] font-mono text-[#94949E]">Match #${ui.escapeHtml(m.id.slice(0, 8))}</span>
          </div>

          <div class="grid grid-cols-1 md:grid-cols-2 gap-3.5">
            ${ui.renderComparisonCard('Lost Report', 'text-amber-400', m.lost_item, 'Lost Item')}
            ${ui.renderComparisonCard('Found Report', 'text-emerald-400', m.found_item, 'Found Item')}
          </div>

          <div class="p-4 rounded-md bg-[#09090B] border border-[#27272A] space-y-3 text-[12px]">
            <p class="text-[11px] font-medium uppercase tracking-wider text-[#94949E]">Explainable Matching Evidence</p>
            <div class="grid grid-cols-1 sm:grid-cols-3 gap-3 pt-0.5">
              <div class="space-y-1">
                <span class="text-[#94949E] font-medium block">Visual &amp; Image Evidence</span>
                <p class="text-[#A1A1AA] leading-relaxed break-words">${ui.escapeHtml(m.visual_match_notes)}</p>
              </div>
              <div class="space-y-1">
                <span class="text-[#94949E] font-medium block">Description Compatibility</span>
                <p class="text-[#A1A1AA] leading-relaxed break-words">${ui.escapeHtml(m.match_reasoning)}</p>
              </div>
              <div class="space-y-1">
                <span class="text-[#94949E] font-medium block">Location &amp; Timestamp</span>
                <p class="text-[#A1A1AA] leading-relaxed break-words">${ui.escapeHtml(m.spatial_temporal_notes)}</p>
              </div>
            </div>
          </div>

          ${(receipt && verified) ? `
            <div class="p-4 rounded-md bg-[#09090B] border border-emerald-900/60 flex flex-col sm:flex-row sm:items-center justify-between gap-4">
              <div>
                <span class="text-[11px] font-medium uppercase tracking-wider text-emerald-400">Recovery Handoff PIN</span>
                <p class="text-[12px] text-[#A1A1AA] mt-0.5">${ui.escapeHtml(receipt.pickup_desk)}</p>
              </div>
              <div class="flex items-center gap-2.5">
                <span class="font-mono text-xl font-semibold tracking-widest text-[#FAFAFA] tabular-nums bg-[#141416] border border-[#27272A] px-3.5 py-1.5 rounded">${ui.escapeHtml(receipt.handoff_pin)}</span>
                <button type="button" data-action="copy-pin" data-pin="${ui.escapeHtml(receipt.handoff_pin)}"
                  class="px-2.5 py-1.5 rounded border border-[#27272A] bg-[#141416] text-[12px] text-[#A1A1AA] hover:text-[#FAFAFA] ui-transition focus-ring">
                  Copy
                </button>
              </div>
            </div>
          ` : ''}

          <div class="flex items-center justify-end pt-1">
            ${recovered
              ? '<span class="text-[12px] font-medium text-emerald-400">Handover completed · Item marked RECOVERED</span>'
              : (verified
                  ? '<span class="text-[12px] font-medium text-emerald-400">Verification complete · Present PIN at Security Desk</span>'
                  : (manualReview
                      ? '<span class="text-[12px] text-red-300">Insufficient private evidence — Security Desk review required</span>'
                      : (rejected
                          ? '<span class="text-[12px] text-[#94949E]">Claim closed</span>'
                          : `<button type="button" data-action="open-verify" data-match-id="${ui.escapeHtml(m.id)}"
                              class="px-4 py-2 rounded-md bg-[#FAFAFA] hover:bg-[#E4E4E7] text-[#09090B] text-[13px] font-medium ui-transition focus-ring">
                              Verify Ownership
                            </button>`)))}
          </div>
        </article>`;
    }).join('');
  }

  async function loadMatches() {
    api.state.allMatches = await api.requestJson('/api/matches', {}, 'Failed to load matches');
    ui.updateDashboardMetrics();
    renderOverviewMatches();
    renderMatchesList();
  }

  function setMatchFilter(status) {
    api.state.currentMatchFilter = status;
    document.querySelectorAll('.match-filter-btn').forEach((btn) => {
      const active = btn.dataset.matchFilter === status;
      btn.classList.toggle('bg-[#FAFAFA]', active);
      btn.classList.toggle('text-[#09090B]', active);
      btn.classList.toggle('text-[#A1A1AA]', !active);
      btn.setAttribute('aria-pressed', String(active));
    });
    renderMatchesList();
  }

  function renderOverviewActivity(logs) {
    const container = document.getElementById('overviewActivityList');
    if (!container) return;
    if (!logs || !logs.length) {
      container.innerHTML = '<div class="p-6 text-center text-[13px] text-[#A1A1AA]">No activity recorded yet.</div>';
      return;
    }
    container.innerHTML = logs.slice(-5).reverse().map((l) => `
      <div class="px-5 py-3 flex items-start justify-between gap-3">
        <div class="min-w-0 space-y-0.5">
          <p class="text-[12px] font-medium text-[#FAFAFA] break-words">${ui.escapeHtml(l.action)}</p>
          <p class="text-[11px] font-mono text-[#94949E]">${ui.escapeHtml(l.agent_name)} · Item #${ui.escapeHtml(String(l.item_id || '').slice(0, 8))}</p>
        </div>
        <div class="text-right shrink-0 space-y-0.5">
          <span class="text-[11px] font-mono text-[#A1A1AA] tabular-nums block">${l.latency_ms ?? 0} ms</span>
          <span class="text-[11px] text-[#94949E] block">${ui.formatDate(l.timestamp)}</span>
        </div>
      </div>
    `).join('');
  }

  async function loadAuditLogs() {
    try {
      const logs = await api.requestJson('/api/audit-logs', {}, 'Failed to load logs');
      renderOverviewActivity(logs);
      if (logs && logs.length) {
        ui.renderTrace(logs.slice(-12).reverse().map((l) => ({
          agent: l.agent_name,
          action: l.action,
          latency_ms: l.latency_ms,
          status: l.status || 'SUCCESS',
          detail: l.detail || `Item ${String(l.item_id || '').slice(0, 8)} · ${ui.formatDate(l.timestamp)}`,
        })));
      }
    } catch (_) {}
  }

  function toggleNotificationsPopover() {
    const pop = document.getElementById('notifPopover');
    const btn = document.getElementById('notifBtn');
    if (!pop) return;
    pop.classList.toggle('hidden');
    const expanded = !pop.classList.contains('hidden');
    if (btn) btn.setAttribute('aria-expanded', String(expanded));
    if (expanded) loadNotifications();
  }

  async function loadNotifications() {
    const tokens = api.getStoredClaimTokens();
    const badge = document.getElementById('notifBadge');
    const list = document.getElementById('notifList');
    if (!tokens.length) {
      if (badge) badge.classList.add('hidden');
      if (list) list.innerHTML = '<div class="p-4 text-[12px] text-[#A1A1AA]">Submit a report to receive scoped match and recovery updates.</div>';
      return;
    }
    try {
      const items = await api.requestJson('/api/notifications', { headers: { 'X-Claim-Tokens': tokens.join(',') } }, 'Notifications failed');
      const unread = items.filter((n) => !n.is_read).length;
      if (badge) {
        badge.textContent = String(unread);
        badge.classList.toggle('hidden', unread === 0);
      }
      if (list) {
        if (!items.length) {
          list.innerHTML = '<div class="p-4 text-[12px] text-[#A1A1AA]">No match or recovery notifications for your submitted reports yet.</div>';
          return;
        }
        list.innerHTML = items.map((n) => `
          <div class="p-3.5 ${n.is_read ? 'opacity-70' : 'bg-[#18181B]/40'} space-y-1.5">
            <div class="flex items-start justify-between gap-2">
              <p class="text-[12px] font-semibold text-[#FAFAFA]">${ui.escapeHtml(n.title)}</p>
              <span class="text-[10px] font-mono text-[#94949E] shrink-0">${ui.formatDate(n.created_at)}</span>
            </div>
            <p class="text-[12px] text-[#A1A1AA] leading-relaxed">${ui.escapeHtml(n.message)}</p>
            <div class="flex items-center justify-between pt-1">
              <button type="button" data-action="notif-view-matches" class="text-[11px] font-medium text-[#FAFAFA] hover:underline focus-ring rounded px-1">View match</button>
              ${n.is_read ? '' : `<button type="button" data-action="mark-notif-read" data-notif-id="${ui.escapeHtml(n.id)}" class="text-[11px] text-[#A1A1AA] hover:text-[#FAFAFA] focus-ring rounded px-1">Mark read</button>`}
            </div>
          </div>
        `).join('');
      }
    } catch (_) {}
  }

  async function markNotificationRead(notifId) {
    const tokens = api.getStoredClaimTokens();
    if (!tokens.length) return;
    try {
      await api.requestJson(`/api/notifications/${encodeURIComponent(notifId)}/read`, {
        method: 'POST',
        headers: { 'X-Claim-Tokens': tokens.join(',') },
      });
      await loadNotifications();
    } catch (_) {}
  }

  async function openVerifyModal(matchId) {
    api.state.activeMatchId = matchId;
    const body = document.getElementById('modalBody');
    a11y.openDialog('verifyModal', closeModal, document.getElementById('verifyModalCloseBtn'));

    const matchToken = api.getClaimTokenForMatch(matchId);
    if (!matchToken) {
      body.innerHTML = `
        <form id="claimTokenPromptForm" class="space-y-4">
          <p class="text-[12px] text-[#A1A1AA] leading-relaxed">
            Ownership verification requires the private claim token issued when the lost report was submitted.
          </p>
          <div>
            <label for="manualClaimToken" class="block text-[12px] font-medium text-[#FAFAFA] mb-1.5">Lost Report Claim Token</label>
            <input id="manualClaimToken" type="password" required placeholder="Paste your private claim token"
              class="w-full h-9 rounded-md border border-[#27272A] bg-[#09090B] px-3 text-[13px] font-mono text-[#FAFAFA] placeholder:text-[#94949E] focus:border-[#FAFAFA] focus:outline-none ui-transition" />
          </div>
          <div class="pt-1 flex items-center justify-end gap-2.5">
            <button type="button" data-action="close-verify" class="px-3.5 h-9 rounded-md border border-[#27272A] text-[13px] font-medium text-[#A1A1AA] hover:text-[#FAFAFA] focus-ring">Cancel</button>
            <button type="submit" class="px-4 h-9 rounded-md bg-[#FAFAFA] hover:bg-[#E4E4E7] text-[#09090B] text-[13px] font-medium focus-ring">Continue</button>
          </div>
        </form>`;
      a11y.focusDialogInitial(document.getElementById('manualClaimToken'));
      document.getElementById('claimTokenPromptForm').addEventListener('submit', (e) => {
        e.preventDefault();
        const entered = document.getElementById('manualClaimToken').value.trim();
        const matchObj = api.state.allMatches.find((m) => m.id === matchId);
        if (entered && matchObj?.lost_item_id) api.saveClaimToken(matchObj.lost_item_id, entered);
        openVerifyModal(matchId);
      });
      return;
    }

    body.innerHTML = '<p class="text-[13px] text-[#A1A1AA]">Generating private ownership challenge questions...</p>';
    a11y.announceStatus('Generating private ownership challenge questions.', 'polite');

    try {
      const data = await api.requestJson(
        `/api/matches/${encodeURIComponent(matchId)}/questions`,
        {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', 'X-Claim-Token': matchToken },
          body: JSON.stringify({}),
        },
        'Unable to load verification questions'
      );

      api.state.activeQuestions = data.questions || [];
      api.state.activeChallengeToken = data.challenge_token || null;
      body.innerHTML = `
        <form id="verifyForm" class="space-y-4">
          ${api.state.activeQuestions.map((q, i) => `
            <div>
              <label for="ans_${i}" class="block text-[12px] font-medium text-[#FAFAFA] mb-1.5">Question ${i + 1}: ${ui.escapeHtml(q)}</label>
              <input id="ans_${i}" type="text" required placeholder="Enter exact detail known to the owner"
                class="w-full h-9 rounded-md border border-[#27272A] bg-[#09090B] px-3 text-[13px] text-[#FAFAFA] placeholder:text-[#94949E] focus:border-[#FAFAFA] focus:outline-none ui-transition" />
            </div>
          `).join('')}
          <div class="pt-2 flex items-center justify-end gap-2.5">
            <button type="button" data-action="close-verify" class="px-3.5 h-9 rounded-md border border-[#27272A] text-[13px] font-medium text-[#A1A1AA] hover:text-[#FAFAFA] ui-transition focus-ring">Cancel</button>
            <button type="submit" class="px-4 h-9 rounded-md bg-[#FAFAFA] hover:bg-[#E4E4E7] text-[#09090B] text-[13px] font-medium ui-transition focus-ring">
              Verify &amp; Issue PIN
            </button>
          </div>
        </form>`;

      a11y.focusDialogInitial(document.getElementById('ans_0'));
      document.getElementById('verifyForm').addEventListener('submit', submitVerification);
    } catch (err) {
      a11y.announceStatus(err.message || 'Unable to load verification questions', 'assertive');
      body.innerHTML = `
        <div class="space-y-4">
          <div class="p-3.5 rounded-md bg-red-950/30 border border-red-900/60 text-red-200 text-[13px]">${ui.escapeHtml(err.message)}</div>
          <div class="flex justify-end">
            <button type="button" data-action="close-verify" class="px-3.5 h-9 rounded-md border border-[#27272A] text-[13px] font-medium text-[#FAFAFA] focus-ring">Close</button>
          </div>
        </div>`;
      a11y.focusDialogInitial();
    }
  }

  async function submitVerification(e) {
    e.preventDefault();
    const matchId = api.state.activeMatchId;
    const answers = api.state.activeQuestions.map((_, i) => document.getElementById(`ans_${i}`).value);
    const body = document.getElementById('modalBody');
    body.innerHTML = '<p class="text-[13px] text-[#A1A1AA]">Evaluating responses against protected item details...</p>';
    a11y.announceStatus('Evaluating verification responses.', 'polite');

    try {
      const matchToken = api.getClaimTokenForMatch(matchId);
      const headers = { 'Content-Type': 'application/json' };
      if (matchToken) headers['X-Claim-Token'] = matchToken;
      const res = await fetch(`/api/matches/${encodeURIComponent(matchId)}/verify`, {
        method: 'POST',
        headers,
        body: JSON.stringify({
          claimant_answers: answers,
          client_id: 'reclaim-web-user',
          challenge_token: api.state.activeChallengeToken,
        }),
      });
      const data = await api.parseJsonSafe(res);
      if (data.trace) ui.renderTrace(data.trace);

      if (!res.ok) {
        throw new Error(data.detail || 'Verification request failed');
      }

      if (data.verified && data.handoff) {
        api.state.verifiedReceipts[matchId] = data.handoff;
        a11y.announceStatus(`Ownership verified with score ${data.score} out of 100. Recovery PIN issued.`, 'polite');
        body.innerHTML = `
          <div class="space-y-4">
            <div class="flex items-center justify-between">
              <span class="inline-flex items-center gap-1.5 px-2.5 py-1 rounded border border-emerald-900/60 bg-emerald-950/30 text-emerald-300 text-[12px] font-medium">
                <span class="w-1.5 h-1.5 rounded-full bg-emerald-400"></span>
                Ownership Verified (${data.score}/100)
              </span>
              <span class="text-[11px] font-mono text-[#94949E]">Ready for Pickup</span>
            </div>
            <div class="p-5 rounded-md bg-[#09090B] border border-[#27272A] text-center space-y-2">
              <p class="text-[11px] uppercase tracking-wider text-[#94949E]">6-Digit Handoff PIN</p>
              <div class="flex items-center justify-center gap-3">
                <p class="font-mono text-3xl font-semibold tracking-[0.2em] text-[#FAFAFA] tabular-nums">${ui.escapeHtml(data.handoff.handoff_pin)}</p>
                <button type="button" data-action="copy-pin" data-pin="${ui.escapeHtml(data.handoff.handoff_pin)}"
                  class="px-2.5 py-1 rounded border border-[#27272A] bg-[#141416] text-[11px] text-[#A1A1AA] hover:text-[#FAFAFA] ui-transition focus-ring">
                  Copy
                </button>
              </div>
              <p class="text-[12px] text-[#A1A1AA] pt-1">${ui.escapeHtml(data.handoff.pickup_desk)}</p>
            </div>
            <p class="text-[12px] text-[#A1A1AA] leading-relaxed">${ui.escapeHtml(data.handoff.message || data.audit_reason)}</p>
            <div class="flex justify-end pt-1">
              <button type="button" data-action="complete-verify"
                class="px-4 h-9 rounded-md bg-[#FAFAFA] hover:bg-[#E4E4E7] text-[#09090B] text-[13px] font-medium ui-transition focus-ring">
                Done
              </button>
            </div>
          </div>`;
      } else {
        a11y.announceStatus(`Verification not confirmed (${data.score} out of 100).`, 'assertive');
        body.innerHTML = `
          <div class="space-y-4">
            <div class="p-4 rounded-md bg-amber-950/30 border border-amber-900/60 text-amber-200 space-y-1">
              <p class="text-[13px] font-semibold">Verification Not Confirmed (${data.score}/100)</p>
              <p class="text-[12px] text-amber-200/80 leading-relaxed">${ui.escapeHtml(data.audit_reason)}</p>
            </div>
            <div class="flex items-center justify-end gap-2.5">
              <button type="button" data-action="close-verify" class="px-3.5 h-9 rounded-md border border-[#27272A] text-[13px] font-medium text-[#A1A1AA] hover:text-[#FAFAFA] focus-ring">Close</button>
              <button type="button" data-action="open-verify" data-match-id="${ui.escapeHtml(matchId)}" class="px-4 h-9 rounded-md bg-[#FAFAFA] hover:bg-[#E4E4E7] text-[#09090B] text-[13px] font-medium focus-ring">Try Again</button>
            </div>
          </div>`;
      }
      a11y.focusDialogInitial();
    } catch (err) {
      a11y.announceStatus(err.message || 'Verification failed', 'assertive');
      body.innerHTML = `
        <div class="space-y-4">
          <div class="p-3.5 rounded-md bg-red-950/30 border border-red-900/60 text-red-200 text-[13px]">${ui.escapeHtml(err.message)}</div>
          <div class="flex justify-end">
            <button type="button" data-action="close-verify" class="px-3.5 h-9 rounded-md border border-[#27272A] text-[13px] font-medium text-[#FAFAFA] focus-ring">Close</button>
          </div>
        </div>`;
      a11y.focusDialogInitial();
    }
  }

  function closeModal() {
    a11y.closeDialog('verifyModal');
  }

  async function runLiveDemo() {
    const btn = document.getElementById('demoBtn');
    const txt = document.getElementById('demoBtnText');
    const statusEl = document.getElementById('statStatus');
    btn.disabled = true;
    txt.textContent = 'Running Pipeline...';
    statusEl.textContent = 'Executing';
    a11y.announceStatus('Running sample pipeline.', 'polite');

    try {
      const adminToken = (document.getElementById('adminTokenInput')?.value || '').trim();
      const headers = adminToken ? { 'X-Admin-Token': adminToken } : {};
      const data = await api.requestJson('/api/demo/run', { method: 'POST', headers }, 'Sample pipeline returned an error');
      if (data.claim_token && data.item?.id) api.saveClaimToken(data.item.id, data.claim_token);
      if (data.trace) ui.renderTrace(data.trace);
      statusEl.textContent = 'Completed';
      ui.showBanner('Sample pipeline completed.', 'success');
    } catch (err) {
      statusEl.textContent = 'Error';
      ui.showBanner(err.message || 'Unable to execute sample pipeline.', 'error');
    } finally {
      btn.disabled = false;
      txt.textContent = 'Run Sample Pipeline';
      await refreshAll();
    }
  }

  async function resetDemoData() {
    const btn = document.getElementById('resetBtn');
    btn.disabled = true;
    try {
      const adminToken = (document.getElementById('adminTokenInput')?.value || '').trim();
      const headers = adminToken ? { 'X-Admin-Token': adminToken } : {};
      await api.requestJson('/api/demo/reset', { method: 'POST', headers }, 'Failed to reset baseline data');
      Object.keys(api.state.verifiedReceipts).forEach((k) => delete api.state.verifiedReceipts[k]);
      document.getElementById('tracePanel').innerHTML = '<div class="p-5 text-[#94949E]">Baseline data restored.</div>';
      document.getElementById('statLatency').textContent = 'Idle';
      document.getElementById('statStatus').textContent = 'Ready';
      ui.showBanner('Baseline records restored.', 'neutral');
      await refreshAll();
    } catch (err) {
      ui.showBanner(err.message, 'error');
    } finally {
      btn.disabled = false;
    }
  }

  async function refreshAll() {
    const icon = document.getElementById('refreshIcon');
    if (icon) icon.classList.add('animate-spin');
    try {
      await Promise.all([loadItems(api.state.currentItemFilter), loadMatches(), loadAuditLogs(), loadNotifications()]);
      if (api.state.currentItemFilter) {
        await loadItems('');
      }
    } catch (err) {
      ui.showBanner(err.message || 'Failed to refresh data.', 'error');
    } finally {
      if (icon) icon.classList.remove('animate-spin');
    }
  }

  function setupReportSubmission() {
    document.getElementById('reportForm')?.addEventListener('submit', async (e) => {
      e.preventDefault();
      const btn = document.getElementById('submitBtn');
      const origHtml = btn.innerHTML;
      btn.disabled = true;
      btn.textContent = 'Submitting & Analyzing...';
      a11y.announceStatus('Submitting report and analyzing item details.', 'polite');

      try {
        const formData = new FormData(e.target);
        const rawReportedAt = formData.get('reported_at');
        if (rawReportedAt && typeof rawReportedAt === 'string' && rawReportedAt.trim()) {
          const parsedLocal = new Date(rawReportedAt);
          if (!Number.isNaN(parsedLocal.getTime())) {
            formData.set('reported_at', parsedLocal.toISOString());
          }
        }

        const data = await api.requestJson('/api/reports', { method: 'POST', body: formData }, 'Report submission failed');
        if (data.claim_token && data.item?.id) api.saveClaimToken(data.item.id, data.claim_token);
        if (data.trace) ui.renderTrace(data.trace);

        const item = data.item;
        const matchCount = Array.isArray(data.matches) ? data.matches.length : 0;
        const resultBody = document.getElementById('submissionResultBody');
        resultBody.innerHTML = `
          <div>
            <p class="text-[14px] font-semibold text-[#FAFAFA]">${ui.escapeHtml(item.item_name)}</p>
            <p class="text-[12px] text-[#A1A1AA] mt-1">${ui.escapeHtml(item.public_summary)}</p>
          </div>
          <div class="flex flex-wrap gap-2 text-[11px] font-mono text-[#A1A1AA]">
            <span class="px-2 py-0.5 rounded bg-[#09090B] border border-[#27272A]">${ui.escapeHtml(item.report_type)}</span>
            <span class="px-2 py-0.5 rounded bg-[#09090B] border border-[#27272A]">${ui.escapeHtml(item.category)}</span>
            <span class="px-2 py-0.5 rounded bg-[#09090B] border border-[#27272A]">${ui.escapeHtml(item.location_zone)}</span>
          </div>
          ${data.claim_token ? `
            <div class="p-3 rounded-md bg-[#09090B] border border-[#27272A] space-y-1.5">
              <div class="flex items-center justify-between gap-2">
                <span class="text-[11px] text-[#94949E]">Private Claim Token (save for verification)</span>
                <button type="button" data-action="copy-pin" data-pin="${ui.escapeHtml(data.claim_token)}" class="text-[11px] text-[#FAFAFA] hover:underline focus-ring rounded px-1">Copy</button>
              </div>
              <p class="font-mono text-[11px] text-[#FAFAFA] break-all">${ui.escapeHtml(data.claim_token)}</p>
            </div>
          ` : ''}
          <div class="pt-2 border-t border-[#27272A] flex items-center justify-between">
            <span class="text-[12px] text-[#A1A1AA]">${matchCount ? `${matchCount} potential match${matchCount > 1 ? 'es' : ''} found` : 'No immediate matches yet'}</span>
            ${matchCount ? '<button type="button" data-action="switch-view" data-view="matches" class="text-[12px] font-medium text-[#FAFAFA] hover:underline focus-ring rounded px-1">Review matches</button>' : ''}
          </div>
        `;
        document.getElementById('submissionResultCard')?.classList.remove('hidden');

        e.target.reset();
        ui.clearSelectedImage(false);
        ui.showBanner('Report recorded and scanned for matches.', 'success');
        await Promise.all([loadItems(''), loadMatches(), loadNotifications()]);
      } catch (err) {
        ui.showBanner(err.message || 'Unable to submit report.', 'error');
      } finally {
        btn.disabled = false;
        btn.innerHTML = origHtml;
      }
    });
  }

  function setupDelegatedEvents() {
    document.getElementById('itemSearchInput')?.addEventListener('input', () => renderItemsGrid());
    document.getElementById('verifyModal')?.addEventListener('click', (e) => {
      if (e.target.id === 'verifyModal') closeModal();
    });
    document.getElementById('itemModal')?.addEventListener('click', (e) => {
      if (e.target.id === 'itemModal') closeItemModal();
    });

    document.addEventListener('click', (e) => {
      const el = e.target.closest('[data-action], [data-nav], [data-item-filter], [data-match-filter], [data-desk-filter]');
      if (!el) return;

      if (el.dataset.nav) {
        ui.switchView(el.dataset.nav);
        return;
      }
      if ('itemFilter' in el.dataset) {
        setItemFilter(el.dataset.itemFilter);
        return;
      }
      if ('matchFilter' in el.dataset) {
        setMatchFilter(el.dataset.matchFilter);
        return;
      }
      if ('deskFilter' in el.dataset) {
        desk.setDeskFilter(el.dataset.deskFilter);
        return;
      }

      switch (el.dataset.action) {
        case 'switch-view':
          if (el.getAttribute('href')) e.preventDefault();
          ui.switchView(el.dataset.view);
          break;
        case 'toggle-sidebar':
          ui.toggleMobileSidebar(el.dataset.open === 'true');
          break;
        case 'open-report':
          ui.openReportShortcut(el.dataset.reportType);
          break;
        case 'toggle-notifs':
          toggleNotificationsPopover();
          break;
        case 'notif-view-matches':
          ui.closeNotificationsPopover();
          ui.switchView('matches');
          break;
        case 'mark-notif-read':
          markNotificationRead(el.dataset.notifId);
          break;
        case 'refresh-all':
          refreshAll();
          break;
        case 'hide-banner':
          ui.hideBanner();
          break;
        case 'clear-image':
          ui.clearSelectedImage(true);
          break;
        case 'reset-report-form':
          ui.resetReportForm();
          break;
        case 'open-item':
          openItemModal(el.dataset.itemId);
          break;
        case 'close-item':
          closeItemModal();
          break;
        case 'open-verify':
          openVerifyModal(el.dataset.matchId);
          break;
        case 'close-verify':
          closeModal();
          break;
        case 'complete-verify':
          closeModal();
          refreshAll();
          break;
        case 'copy-pin':
          ui.copyPin(el.dataset.pin, el);
          break;
        case 'clear-staff':
          desk.clearStaffSession();
          break;
        case 'load-desk':
          desk.loadStaffDesk();
          break;
        case 'desk-review':
          desk.submitManualReview(el.dataset.matchId, el.dataset.decision);
          break;
        case 'reset-demo':
          resetDemoData();
          break;
        case 'run-demo':
          runLiveDemo();
          break;
        default:
          break;
      }
    });
  }

  function bootstrap() {
    ui.setupDropzone();
    setupReportSubmission();
    desk.setupDeskEvents();
    setupDelegatedEvents();
    ui.switchView('overview');
    a11y.syncSidebarAccessibility(false);

    Promise.all([loadItems(''), loadMatches(), loadAuditLogs(), loadNotifications()]).catch((err) => {
      ui.showBanner(err.message || 'Unable to connect to backend.', 'error');
    });
  }

  window.ReclaimApp = { refreshAll, bootstrap };
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', bootstrap);
  } else {
    bootstrap();
  }
})();
