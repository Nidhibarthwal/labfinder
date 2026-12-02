/**
 * Enquiry Now – interactive chips, tabs, guest auth bridge
 */
(function () {
  function qs(sel, root) { return (root || document).querySelector(sel); }
  function qsa(sel, root) { return Array.prototype.slice.call((root || document).querySelectorAll(sel)); }

  function setActivePill(group, value) {
    qsa('[data-pill-group="' + group + '"]').forEach(function (el) {
      el.classList.toggle('is-active', el.getAttribute('data-value') === value);
    });
  }

  function initPills() {
    qsa('[data-pill-group]').forEach(function (pill) {
      pill.addEventListener('click', function () {
        var group = pill.getAttribute('data-pill-group');
        var value = pill.getAttribute('data-value') || '';
        setActivePill(group, value);
        var target = qs('[data-pill-target="' + group + '"]');
        if (target) {
          target.value = value;
          target.dispatchEvent(new Event('change', { bubbles: true }));
        }
      });
    });
  }

  function initOptions() {
    // Toggle switch for Compare prices with other accredited labs
    var multiToggle = qs('#id_allow_multiple_labs');
    var hiddenQuotationType = qs('#id_quotation_type');
    if (multiToggle && hiddenQuotationType) {
      var syncMultiToggle = function () {
        hiddenQuotationType.value = multiToggle.checked ? 'multiple_labs' : 'selected_lab';
      };
      multiToggle.addEventListener('change', syncMultiToggle);
      syncMultiToggle();
    }

    qsa('.enq-option').forEach(function (opt) {
      // Checkbox support (e.g. allow_multiple_labs)
      var checkbox = qs('input[type="checkbox"]', opt);
      if (checkbox) {
        var syncCheckbox = function () {
          opt.classList.toggle('is-selected', checkbox.checked);
          var hiddenQuotationType = qs('#id_quotation_type');
          if (hiddenQuotationType && checkbox.name === 'allow_multiple_labs') {
            hiddenQuotationType.value = checkbox.checked ? 'multiple_labs' : 'selected_lab';
          }
        };
        checkbox.addEventListener('change', syncCheckbox);
        syncCheckbox();
        return;
      }

      // Radio support
      var input = qs('input[type="radio"]', opt);
      if (input && !input.disabled) {
        opt.addEventListener('click', function (e) {
          if (e.target.tagName === 'INPUT') return;
          input.checked = true;
          input.dispatchEvent(new Event('change', { bubbles: true }));
        });
        var sync = function () {
          var group = opt.getAttribute('data-option-group');
          if (group) {
            qsa('.enq-option[data-option-group="' + group + '"]').forEach(function (o) {
              var r = qs('input[type="radio"]', o);
              if (r) o.classList.toggle('is-selected', r.checked);
            });
          }
        };
        input.addEventListener('change', sync);
        sync();
      }
    });
  }

  function initTabs() {
    qsa('[data-enq-tab]').forEach(function (tab) {
      tab.addEventListener('click', function () {
        var name = tab.getAttribute('data-enq-tab');
        qsa('[data-enq-tab]').forEach(function (t) {
          t.classList.toggle('is-active', t === tab);
        });
        qsa('[data-enq-panel]').forEach(function (p) {
          p.classList.toggle('is-active', p.getAttribute('data-enq-panel') === name);
        });
      });
    });
  }

  function initTermsGate() {
    var terms = qs('#enq-terms');
    var submitBtns = qsa('[data-enq-submit]');
    function sync() {
      var ok = !terms || terms.checked;
      submitBtns.forEach(function (b) { b.disabled = !ok; });
      var side = qs('#enq-sidebar-submit');
      if (side) {
        side.classList.toggle('is-ready', ok);
        side.disabled = !ok;
      }
    }
    if (terms) {
      terms.addEventListener('change', sync);
      sync();
    }
  }

  function initSidebarSubmit() {
    var side = qs('#enq-sidebar-submit');
    var main = qs('#enq-main-submit') || qs('[data-enq-submit="main"]');
    if (side && main) {
      side.addEventListener('click', function (e) {
        e.preventDefault();
        if (side.disabled) return;
        // Prefer main form submit trigger (handles guest modal)
        if (main.tagName === 'BUTTON') {
          main.click();
        } else {
          var form = qs('#main-enquiry-form') || qs('.enq-form');
          if (form) form.requestSubmit ? form.requestSubmit() : form.submit();
        }
      });
    }
  }

  function initCatalogRemove() {
    qsa('[data-remove-service]').forEach(function (btn) {
      btn.addEventListener('click', function () {
        var chip = btn.closest('.enq-chip-selected');
        if (chip) chip.remove();
        var hidden = qs('#id_preferred_services');
        if (hidden) hidden.value = '';
      });
    });
  }

  document.addEventListener('DOMContentLoaded', function () {
    document.body.classList.add('enquiry-now-page');
    initPills();
    initOptions();
    initTabs();
    initTermsGate();
    initSidebarSubmit();
    initCatalogRemove();

    // Sign In / Sign up → global auth modal
    function openAuth(mode) {
      if (window.GlobalAuth && typeof window.GlobalAuth.openModal === 'function') {
        window.GlobalAuth.openModal(null, null, null, 'Customer', mode || 'login');
        return true;
      }
      var modal = document.getElementById('authPromptModal');
      if (modal) {
        modal.classList.add('is-open');
        modal.style.display = 'flex';
        return true;
      }
      console.warn('Auth modal not available');
      return false;
    }
    var signIn = document.getElementById('enq-btn-signin');
    if (signIn) {
      signIn.addEventListener('click', function (e) {
        e.preventDefault();
        e.stopPropagation();
        openAuth('login');
      });
    }
    document.querySelectorAll('[data-open-auth]').forEach(function (el) {
      el.addEventListener('click', function (e) {
        e.preventDefault();
        openAuth(el.getAttribute('data-open-auth') || 'login');
      });
    });

    // Skip for now, continue as guest -> reveal "Your Details" section
    var skipGuestBtn = document.getElementById('enq-skip-guest');
    var detailsSection = document.getElementById('enq-your-details-section');
    if (skipGuestBtn && detailsSection) {
      skipGuestBtn.addEventListener('click', function () {
        detailsSection.style.display = 'block';
        detailsSection.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
        var nameInput = document.getElementById('guest_contact_name');
        if (nameInput) {
          setTimeout(function () { nameInput.focus(); }, 200);
        }
      });
    }
  });
})();
