document.addEventListener('DOMContentLoaded', function () {
  var menuButton = document.getElementById('menuButton');
  var navMenu = document.getElementById('navMenu');
  if (menuButton && navMenu) {
    menuButton.addEventListener('click', function () {
      var open = navMenu.classList.toggle('nav-open');
      menuButton.textContent = open ? 'Close menu' : 'Menu';
    });
  }

  // Generic unobtrusive confirmation dialog for forms with data-confirm
  document.querySelectorAll('form[data-confirm]').forEach(function (form) {
    form.addEventListener('submit', function (e) {
      var message = form.getAttribute('data-confirm') || 'Are you sure you want to proceed?';
      if (!confirm(message)) {
        e.preventDefault();
      }
    });
  });

  // Logout confirmation modal wiring
  var logoutForm = document.getElementById('navLogoutForm');
  var logoutModal = document.getElementById('logoutConfirmModal');
  var confirmLogoutBtn = document.getElementById('confirmLogoutBtn');
  var cancelLogoutBtn = document.getElementById('cancelLogoutBtn');
  var closeLogoutModal = document.getElementById('closeLogoutModal');

  function openLogoutModal() {
    if (!logoutModal) return;
    logoutModal.classList.add('active');
    logoutModal.setAttribute('aria-hidden', 'false');
    if (cancelLogoutBtn) cancelLogoutBtn.focus();
  }

  function hideLogoutModal() {
    if (!logoutModal) return;
    logoutModal.classList.remove('active');
    logoutModal.setAttribute('aria-hidden', 'true');
  }

  if (logoutForm && logoutModal) {
    logoutForm.addEventListener('submit', function (e) {
      if (logoutForm.dataset.confirmed === 'true') {
        return;
      }
      e.preventDefault();
      openLogoutModal();
    });

    if (confirmLogoutBtn) {
      confirmLogoutBtn.addEventListener('click', function () {
        logoutForm.dataset.confirmed = 'true';
        logoutForm.submit();
      });
    }

    if (cancelLogoutBtn) {
      cancelLogoutBtn.addEventListener('click', hideLogoutModal);
    }

    if (closeLogoutModal) {
      closeLogoutModal.addEventListener('click', hideLogoutModal);
    }

    logoutModal.addEventListener('click', function (e) {
      if (e.target === logoutModal) {
        hideLogoutModal();
      }
    });

    document.addEventListener('keydown', function (e) {
      if (e.key === 'Escape' && logoutModal.classList.contains('active')) {
        hideLogoutModal();
      }
    });
  }
});
