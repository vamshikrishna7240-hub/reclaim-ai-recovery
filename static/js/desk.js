/**
 * Security Desk staff authentication, queue rendering, single-use PIN redemption,
 * and manual review adjudication workflows.
 */
(function initReclaimDesk() {
  const api = window.ReclaimAPI;

  function renderComparison(label, accent, item, fallback) {
    return window.ReclaimUI.renderComparisonCard(label, accent, item, fallback);
  }

  function clearStaffSession() {
    api.clearStaffToken();
    api.state.deskMatches = [];
    document.getElementById('deskAuthCard')?.classList.remove('hidden');
    document.getElementById('deskWorkspace')?.classList.add('hidden');
    document.getElementById('deskSignOutBtn')?.classList.add('hidden');
  }

  function setDeskFilter(status) {
    api.state.currentDeskFilter = status;
    document.querySelectorAll('.desk-filter-btn').forEach((btn) => {
      const active = btn.dataset.deskFilter === status;
      btn.classList.toggle('bg-[#FAFAFA]', active);
      btn.classList.toggle('text-[#09090B]', active);
      btn.classList.toggle('text-[#A1A1AA]', !active);
      btn.setAttribute('aria-pressed', String(active));
    });
    renderDeskQueue();
  }

  function renderDeskQueue() {
    const container = document.getElementById('deskQueueList');
    if (!container) return;
    const { escapeHtml, formatDate } = window.ReclaimUI;
    const { deskMatches, currentDeskFilter } = api.state;
    const items = currentDeskFilter ? deskMatches.filter((m) => m.status === currentDeskFilter) : deskMatches;

    if (!items.length) {
      container.innerHTML = '<div class="bg-[#141416] border border-[#27272A] rounded-lg p-8 text-center text-[13px] text-[#A1A1AA]">No records in this queue.</div>';
      return;
    }

    container.innerHTML = items.map((m) => {
      const isVerified = m.status === 'VERIFIED';
      const isManual = m.status === 'MANUAL_REVIEW_REQUIRED' || m.status === 'PENDING_VERIFICATION';
      const isRecovered = m.status === 'RECOVERED';
      const isRejected = m.status === 'REJECTED';
      const statusBadge = (isVerified || isRecovered)
        ? 'border-emerald-900/60 bg-emerald-950/30 text-emerald-300'
        : ((m.status === 'MANUAL_REVIEW_REQUIRED' || isRejected)
            ? 'border-red-900/60 bg-red-950/30 text-red-300'
            : 'border-amber-900/60 bg-amber-950/30 text-amber-300');

      return `
        <article class="bg-[#141416] border border-[#27272A] rounded-lg p-4 sm:p-5 space-y-4">
          <div class="flex flex-wrap items-center justify-between gap-2">
            <div class="flex flex-wrap items-center gap-2">
              <span class="px-2 py-0.5 rounded bg-[#09090B] border border-[#27272A] text-[11px] font-mono text-[#FAFAFA] tabular-nums">${m.confidence_score}% match</span>
              <span class="px-2 py-0.5 rounded border text-[11px] font-medium ${statusBadge}">${escapeHtml(m.status)}</span>
            </div>
            <span class="text-[11px] font-mono text-[#94949E]">#${escapeHtml(m.id.slice(0, 8))}</span>
          </div>

          <div class="grid grid-cols-1 md:grid-cols-2 gap-3">
            ${renderComparison('Lost Report', 'text-amber-400', m.lost_item, 'Lost Item')}
            ${renderComparison('Found Report', 'text-emerald-400', m.found_item, 'Found Item')}
          </div>

          <div class="p-3.5 rounded-md bg-[#09090B] border border-[#27272A] space-y-1.5 text-[12px]">
            <p class="text-[#A1A1AA] break-words"><span class="text-[#94949E] font-medium">Visual / Description: </span>${escapeHtml(m.visual_match_notes || m.match_reasoning)}</p>
            <p class="text-[#A1A1AA] break-words"><span class="text-[#94949E] font-medium">Location &amp; Timing: </span>${escapeHtml(m.spatial_temporal_notes)}</p>
          </div>

          ${isVerified ? `
            <form data-desk-redeem="${escapeHtml(m.id)}" class="p-4 rounded-md bg-[#09090B] border border-[#27272A] space-y-3">
              <p class="text-[12px] font-medium text-[#FAFAFA]">Confirm Physical Handover (Single-Use PIN Redemption)</p>
              <div class="flex flex-col sm:flex-row gap-2.5">
                <label for="pin_${escapeHtml(m.id)}" class="sr-only">6-digit recovery PIN</label>
                <input id="pin_${escapeHtml(m.id)}" type="text" inputmode="numeric" maxlength="6" required placeholder="Enter 6-digit PIN"
                  class="h-9 flex-1 rounded-md border border-[#27272A] bg-[#141416] px-3 text-[13px] font-mono tracking-widest text-[#FAFAFA] placeholder:text-[#94949E] focus:border-[#FAFAFA] focus:outline-none" />
                <button type="submit" class="px-4 h-9 rounded-md bg-[#FAFAFA] hover:bg-[#E4E4E7] text-[#09090B] text-[12px] font-medium ui-transition shrink-0 focus-ring">
                  Confirm Handover &amp; Redeem PIN
                </button>
              </div>
            </form>
          ` : ''}

          ${isManual ? `
            <div class="p-4 rounded-md bg-[#09090B] border border-[#27272A] space-y-3">
              <p class="text-[12px] font-medium text-[#FAFAFA]">Manual Staff Adjudication (Audit Reason Required)</p>
              <label for="reason_${escapeHtml(m.id)}" class="sr-only">Audit reason</label>
              <textarea id="reason_${escapeHtml(m.id)}" rows="2" placeholder="Record in-person verification notes or rejection reason (min 5 characters)..."
                class="w-full rounded-md border border-[#27272A] bg-[#141416] p-2.5 text-[12px] text-[#FAFAFA] placeholder:text-[#94949E] focus:border-[#FAFAFA] focus:outline-none"></textarea>
              <div class="flex flex-wrap items-center justify-end gap-2">
                <button type="button" data-action="desk-review" data-match-id="${escapeHtml(m.id)}" data-decision="REJECT"
                  class="px-3.5 h-8 rounded-md border border-red-900/60 bg-red-950/30 text-red-200 hover:bg-red-950/50 text-[12px] font-medium ui-transition focus-ring">
                  Reject Claim
                </button>
                <button type="button" data-action="desk-review" data-match-id="${escapeHtml(m.id)}" data-decision="APPROVE"
                  class="px-3.5 h-8 rounded-md bg-[#FAFAFA] hover:bg-[#E4E4E7] text-[#09090B] text-[12px] font-medium ui-transition focus-ring">
                  Approve &amp; Issue PIN
                </button>
              </div>
            </div>
          ` : ''}

          ${isRecovered ? `
            <div class="p-3.5 rounded-md bg-[#09090B] border border-emerald-900/60 text-[12px] text-emerald-300 flex flex-wrap items-center justify-between gap-2">
              <span>Handover completed by ${escapeHtml(m.pin_redeemed_by || 'staff')}</span>
              <span class="font-mono text-[11px] text-[#94949E]">${formatDate(m.recovered_at || m.pin_redeemed_at)}</span>
            </div>
          ` : ''}

          ${isRejected ? `
            <div class="p-3.5 rounded-md bg-[#09090B] border border-[#27272A] text-[12px] text-[#A1A1AA]">
              <span class="text-[#94949E] font-medium">Review Note: </span>${escapeHtml(m.manual_review_reason || 'Closed')}
            </div>
          ` : ''}
        </article>`;
    }).join('');
  }

  async function loadStaffDesk() {
    const token = api.getStaffToken();
    if (!token) {
      clearStaffSession();
      return;
    }
    try {
      const data = await api.requestJson('/api/staff/desk', { headers: { 'X-Staff-Token': token } }, 'Staff authentication failed');
      api.state.deskMatches = data.matches || [];
      const c = data.counts || {};
      document.getElementById('deskCountPending').textContent = c.pending ?? 0;
      document.getElementById('deskCountManual').textContent = c.manual_review ?? 0;
      document.getElementById('deskCountVerified').textContent = c.verified ?? 0;
      document.getElementById('deskCountRecovered').textContent = c.recovered ?? 0;
      document.getElementById('deskCountRejected').textContent = c.rejected ?? 0;

      document.getElementById('deskAuthCard')?.classList.add('hidden');
      document.getElementById('deskWorkspace')?.classList.remove('hidden');
      document.getElementById('deskSignOutBtn')?.classList.remove('hidden');
      renderDeskQueue();
    } catch (err) {
      clearStaffSession();
      window.ReclaimUI.showBanner(err.message || 'Unable to load Security Desk.', 'error');
    }
  }

  async function redeemDeskPin(matchId) {
    const pin = (document.getElementById(`pin_${matchId}`)?.value || '').trim();
    const token = api.getStaffToken();
    if (!token) return;
    try {
      await api.requestJson(
        `/api/matches/${encodeURIComponent(matchId)}/redeem`,
        {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', 'X-Staff-Token': token },
          body: JSON.stringify({ pin, staff_id: api.getStaffId() }),
        },
        'PIN redemption failed'
      );
      window.ReclaimUI.showBanner('Handover confirmed. Match and items marked RECOVERED.', 'success');
      await Promise.all([loadStaffDesk(), window.ReclaimApp.refreshAll()]);
    } catch (err) {
      window.ReclaimUI.showBanner(err.message || 'PIN redemption failed.', 'error');
    }
  }

  async function submitManualReview(matchId, decision) {
    const reason = (document.getElementById(`reason_${matchId}`)?.value || '').trim();
    const token = api.getStaffToken();
    if (!token) return;
    if (reason.length < 5) {
      window.ReclaimUI.showBanner('Please enter an audit reason (at least 5 characters).', 'error');
      document.getElementById(`reason_${matchId}`)?.focus();
      return;
    }
    try {
      const data = await api.requestJson(
        `/api/matches/${encodeURIComponent(matchId)}/manual-review`,
        {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', 'X-Staff-Token': token },
          body: JSON.stringify({ decision, audit_reason: reason, staff_id: api.getStaffId() }),
        },
        'Manual review submission failed'
      );
      if (decision === 'APPROVE' && data.handoff?.handoff_pin) {
        window.ReclaimUI.showBanner(`Approved. Issued single-use pickup PIN: ${data.handoff.handoff_pin}`, 'success');
      } else {
        window.ReclaimUI.showBanner(`Manual review recorded: ${decision}.`, 'neutral');
      }
      await Promise.all([loadStaffDesk(), window.ReclaimApp.refreshAll()]);
    } catch (err) {
      window.ReclaimUI.showBanner(err.message || 'Manual review failed.', 'error');
    }
  }

  function setupDeskEvents() {
    document.getElementById('staffAuthForm')?.addEventListener('submit', async (e) => {
      e.preventDefault();
      const token = document.getElementById('staffTokenInput').value.trim();
      const staffId = document.getElementById('staffIdInput').value.trim() || 'desk-officer-1';
      if (!token) return;
      api.setStaffSession(token, staffId);
      await loadStaffDesk();
    });

    document.getElementById('deskQueueList')?.addEventListener('submit', (e) => {
      const form = e.target.closest('form[data-desk-redeem]');
      if (!form) return;
      e.preventDefault();
      redeemDeskPin(form.dataset.deskRedeem);
    });
  }

  window.ReclaimDesk = {
    clearStaffSession,
    setDeskFilter,
    loadStaffDesk,
    renderDeskQueue,
    submitManualReview,
    setupDeskEvents,
  };
})();
