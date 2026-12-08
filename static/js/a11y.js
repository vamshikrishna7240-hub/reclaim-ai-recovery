/**
 * Shared accessibility helpers: dialog focus trapping, focus restoration,
 * off-canvas mobile drawer inertness, Escape handling, and screen-reader announcements.
 */
(function initReclaimA11y() {
  const FOCUSABLE_SELECTOR = [
    'a[href]',
    'button:not([disabled])',
    'input:not([disabled]):not([type="hidden"])',
    'select:not([disabled])',
    'textarea:not([disabled])',
    '[tabindex]:not([tabindex="-1"])',
  ].join(', ');

  let activeContainer = null;
  let lastFocusedElement = null;
  let onCloseCallback = null;

  function getFocusableElements(container) {
    if (!container) return [];
    return Array.from(container.querySelectorAll(FOCUSABLE_SELECTOR)).filter(
      (el) => el.offsetParent !== null || el.getClientRects().length > 0
    );
  }

  /**
   * Announce status or alert messages to assistive technologies without stealing focus.
   */
  function announceStatus(message, priority = 'polite') {
    const id = priority === 'assertive' ? 'srAssertive' : 'srAnnouncer';
    const region = document.getElementById(id);
    if (!region) return;
    region.textContent = '';
    requestAnimationFrame(() => {
      region.textContent = message;
    });
  }

  /**
   * Open a modal or dialog container cleanly, trap Tab navigation, and save prior focus.
   */
  function openDialog(containerId, closeHandler, preferredFocusEl = null) {
    const container = document.getElementById(containerId);
    if (!container) return;
    if (!lastFocusedElement && document.activeElement instanceof HTMLElement) {
      lastFocusedElement = document.activeElement;
    }
    container.classList.remove('hidden');
    container.removeAttribute('aria-hidden');
    activeContainer = container;
    onCloseCallback = closeHandler || null;

    requestAnimationFrame(() => {
      focusDialogInitial(preferredFocusEl);
    });
  }

  /**
   * Focus a preferred control or first focusable descendant inside the active dialog.
   */
  function focusDialogInitial(preferredFocusEl = null) {
    if (!activeContainer) return;
    if (preferredFocusEl && activeContainer.contains(preferredFocusEl)) {
      preferredFocusEl.focus();
      return;
    }
    const focusables = getFocusableElements(activeContainer);
    if (focusables.length) {
      focusables[0].focus();
    }
  }

  /**
   * Close a dialog container and restore focus to the opener element.
   */
  function closeDialog(containerId) {
    const container = document.getElementById(containerId);
    if (!container || container.classList.contains('hidden')) return;
    container.classList.add('hidden');
    container.setAttribute('aria-hidden', 'true');
    if (activeContainer === container) {
      activeContainer = null;
      onCloseCallback = null;
      const toRestore = lastFocusedElement;
      lastFocusedElement = null;
      if (toRestore && typeof toRestore.focus === 'function' && document.contains(toRestore)) {
        toRestore.focus();
      }
    }
  }

  /**
   * Keep closed off-canvas sidebar non-focusable on mobile viewports (<1024px)
   * while keeping desktop navigation always interactive.
   */
  function syncSidebarAccessibility(isOpen) {
    const sidebar = document.getElementById('sidebar');
    const menuBtn = document.getElementById('mobileMenuBtn');
    const isMobile = window.innerWidth < 1024;
    if (!sidebar) return;

    if (menuBtn) {
      menuBtn.setAttribute('aria-expanded', String(Boolean(isOpen && isMobile)));
    }
    if (isMobile && !isOpen) {
      sidebar.setAttribute('aria-hidden', 'true');
      sidebar.inert = true;
    } else {
      sidebar.removeAttribute('aria-hidden');
      sidebar.inert = false;
    }
  }

  document.addEventListener('keydown', (e) => {
    if (e.key === 'Tab' && activeContainer && !activeContainer.classList.contains('hidden')) {
      const focusables = getFocusableElements(activeContainer);
      if (!focusables.length) return;
      const first = focusables[0];
      const last = focusables[focusables.length - 1];
      if (e.shiftKey) {
        if (document.activeElement === first || !activeContainer.contains(document.activeElement)) {
          e.preventDefault();
          last.focus();
        }
      } else if (document.activeElement === last || !activeContainer.contains(document.activeElement)) {
        e.preventDefault();
        first.focus();
      }
      return;
    }

    if (e.key === 'Escape') {
      if (onCloseCallback) {
        onCloseCallback();
        return;
      }
      if (typeof window.ReclaimUI?.closeAllOverlays === 'function') {
        window.ReclaimUI.closeAllOverlays();
      }
    }
  });

  window.addEventListener('resize', () => {
    const backdrop = document.getElementById('sidebarBackdrop');
    const drawerOpen = Boolean(backdrop && !backdrop.classList.contains('hidden'));
    syncSidebarAccessibility(drawerOpen);
  });

  window.ReclaimA11y = {
    announceStatus,
    openDialog,
    focusDialogInitial,
    closeDialog,
    syncSidebarAccessibility,
  };
})();
